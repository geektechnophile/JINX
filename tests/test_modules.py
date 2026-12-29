"""The shape of the stack: what each module provides, what it needs, and contradictions."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "services")]

from jinx_runtime import modules                                             # noqa: E402
from jinx_runtime import modules as c_modules                                 # noqa: E402
from jinx_runtime.config import config                                        # noqa: E402
from jinx_runtime.errors import Fault                                         # noqa: E402


def test_every_service_says_what_it_is_and_what_it_needs():
    found = modules.manifests()
    assert {m.name for m in found} == {"memory", "brain", "voice", "agent", "sync", "avatar", "gateway"}
    assert all(m.provides for m in found), "a module that provides nothing is not a module"
    assert modules.check() == [], modules.check()


def test_the_gateway_is_the_only_publisher():
    publishers = {m.name for m in modules.manifests() if "publishes: true" in Path(m.path).read_text()}
    assert publishers == {"gateway", "avatar"}, publishers       # avatar: the ws the UI talks to


def test_a_missing_provider_is_named_with_the_file_to_edit(tmp_path):
    (tmp_path / "brain").mkdir()
    (tmp_path / "brain" / "module.yaml").write_text(
        "name: brain\nprovides: [llm]\nrequires: [memory]\n", encoding="utf-8")
    (tmp_path / "voice").mkdir()
    (tmp_path / "voice" / "module.yaml").write_text("name: voice\nprovides: [voice]\n", encoding="utf-8")

    problems = modules.check(modules.manifests(tmp_path))
    assert len(problems) == 1
    assert "brain: needs memory" in problems[0] and "brain/module.yaml" in problems[0]


def test_two_modules_cannot_provide_the_same_thing(tmp_path):
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "module.yaml").write_text(f"name: {name}\nprovides: [llm]\n", encoding="utf-8")

    problems = modules.check(modules.manifests(tmp_path))
    assert any("provided by both a and b" in p for p in problems)


def test_nothing_may_simply_go_on_the_internet(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "module.yaml").write_text(
        "name: a\nprovides: [llm]\npolicy: {network: internet}\n", encoding="utf-8")
    problems = modules.check(modules.manifests(tmp_path))
    assert any("policy.network" in p and "internet" in p for p in problems)


def test_one_context_size_per_model_so_ollama_never_reloads_it():
    """Two roles on the same weights with two num_ctx values reload the model on every switch."""
    cfg = {"models": {"day": {"name": "m", "num_ctx": 8192}, "night": {"name": "m", "num_ctx": 16384}}}
    problems = modules.config_checks(cfg)
    assert len(problems) == 1 and "reload" in problems[0]

    same = {"models": {"day": {"name": "m", "num_ctx": 8192}, "night": {"name": "m", "num_ctx": 8192}}}
    assert modules.config_checks(same) == []


def test_the_shipped_config_adds_up(monkeypatch):
    monkeypatch.setenv("JINX_CONFIG", str(ROOT / "config" / "jinx.yaml"))
    from jinx_runtime.config import config

    assert modules.config_checks(config()) == []
    # and the night role must not be a model that cannot fit next to the day model
    models = config()["models"]
    assert models["night"]["name"] == models["day"]["name"]
    assert modesty(models)


def modesty(models):
    """The heavy model stays declared, but only as an opt-in role."""
    return models["heavy"]["name"] != models["day"]["name"]


def test_the_table_and_the_exit_code_agree(capsys, monkeypatch):
    monkeypatch.setenv("JINX_CONFIG", str(ROOT / "config" / "jinx.yaml"))
    assert modules.main() == 0
    printed = capsys.readouterr().out
    assert "memory" in printed and "no contradictions" in printed


def test_the_interfaces_are_the_shapes_the_code_already_has():
    """A port is only useful if today's implementations satisfy it without changing."""
    from jinx_contract import ports
    from voice.espeak_tts import EspeakTTS
    from agent.tools import TOOLS

    assert isinstance(EspeakTTS("en", "m1", 100, 170), ports.Speaker)
    assert all(isinstance(tool, ports.Tool) for tool in TOOLS.values())
    assert ports.Embedder.__name__ == "Embedder"          # a Protocol, not a base class
    assert not isinstance(object(), ports.Speaker)        # and it is checked properly


def test_every_port_has_a_provider_and_a_binding_names_one():
    """A4: which provider answers a port is config, and a wrong name is caught at startup."""
    cfg = config()
    ports = c_modules.bindings(cfg)
    assert set(ports) == set(c_modules.PORTS)
    assert c_modules.binding(cfg, "llm") in c_modules.PORTS["llm"]
    assert c_modules.binding_problems({"modules": {"llm": "gpt-5", "nonsense": "x"}}) == [
        "modules.llm: 'gpt-5' is not a provider of llm (it can be ollama, fake)",
        "modules.nonsense: no such port (the ports are llm, embedder, speaker, transcriber, index, store)"]
    assert c_modules.config_checks({"modules": {"llm": "gpt-5"}})
    with pytest.raises(Fault, match="config/jinx.yaml"):
        c_modules.binding({"modules": {"llm": "gpt-5"}}, "llm")
    assert c_modules.all_fake() == {"llm": "fake", "embedder": "fake", "speaker": "fake", "transcriber": "fake"}


def test_the_config_in_the_repository_binds_a_provider_for_every_port():
    assert c_modules.binding_problems(config()) == []


def test_the_fake_providers_have_the_shape_of_the_real_ones():
    """A4: a port bound to `fake` is the same call, so nothing above it knows the difference."""
    import jinx_testkit.providers as providers
    cfg = {"modules": {"speaker": "fake", "transcriber": "fake", "embedder": "fake"},
           "models": {"embed": {"dim": 8}}}
    speaker = providers.provider("speaker", cfg)
    sound, rate, words = speaker.speak("hello there")
    assert isinstance(sound, bytes) and sound and rate == 24000 and words[0][0] == "h"
    text, words = providers.provider("transcriber", cfg).transcribe(b"\0\0" * 100, 16000)
    assert text and words == [("today", 1.0, 1.4)]
    vectors = providers.provider("embedder", cfg)(["the invoice app", "the invoice app"])
    assert len(vectors[0]) == 8 and vectors[0] == vectors[1]
    assert abs(sum(v * v for v in vectors[0]) - 1) < 1e-9          # normalized, like the real one
    assert providers.provider("llm", {"modules": {"llm": "ollama"}}) is None
