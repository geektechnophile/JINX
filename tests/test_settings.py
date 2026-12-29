"""Configuration is a typed thing, checked before anything listens, and it says what is wrong.

A wrong port or a typo in an environment variable used to be a default: the service started, and
answered nobody. These are the sentences a person gets instead.
"""
import pytest

from jinx_runtime import config, settings
from jinx_runtime.errors import Fault


# ---------- the environment ----------
def test_the_defaults_are_the_compose_values():
    found = settings.settings({})
    assert found.brain_url == "http://brain:8000" and found.avatar_port == 8765
    assert found.jinx_config == "/config/jinx.yaml" and found.voice_fake is False


def test_a_url_without_a_scheme_is_a_sentence_not_a_default():
    assert any("brain_url" in p and "http" in p for p in settings.problems({"BRAIN_URL": "brain:8000"}))


def test_credentials_in_a_url_are_refused():
    assert any("credentials" in p for p in settings.problems({"MEMORY_URL": "http://user:pw@memory:8000"}))


def test_a_port_outside_the_range_is_refused():
    assert any("avatar_port" in p for p in settings.problems({"AVATAR_PORT": "70000"}))


def test_a_relative_path_is_refused():
    assert any("models_dir" in p for p in settings.problems({"MODELS_DIR": "models"}))


def test_a_missing_index_key_is_named():
    assert any("QDRANT_KEY" in p for p in settings.problems({}))


def test_a_key_is_never_printed():
    """`repr` of the settings must not contain the key: it ends up in logs and tracebacks."""
    found = settings.settings({"QDRANT_KEY": "a" * 64})
    assert "a" * 64 not in repr(found) and "a" * 64 not in str(found)


def test_a_broken_environment_stops_the_start_with_one_error():
    with pytest.raises(Fault) as e:
        settings.load({"BRAIN_URL": "nope"})
    assert e.value.code == "E_CONFIG" and "http" in e.value.message


# ---------- the file ----------
def test_the_shipped_config_is_clean():
    assert config.problems(config.config()) == []


def test_a_typo_in_a_model_is_named_with_its_section():
    cfg = config.config() | {"models": {**config.config()["models"], "day": {"name": "x", "num_ctx": 10}}}
    assert any(p.startswith("models.day.num_ctx") for p in config.problems(cfg))


def test_an_unknown_role_in_never_evict_is_named():
    cfg = config.config() | {"residency": {**config.config()["residency"], "never_evict": ["day", "tiny"]}}
    assert any("never_evict" in p and "tiny" in p for p in config.problems(cfg))


def test_a_model_without_an_estimate_is_refused_by_the_broker_check():
    cfg = config.config()
    cfg = cfg | {"residency": {**cfg["residency"], "estimates_mb": {"qwen3.5-text:9b": 6300}}}
    assert any("estimate" in p for p in config.problems(cfg))


def test_a_broken_file_raises_e_config_with_every_problem(tmp_path):
    bad = tmp_path / "jinx.yaml"
    bad.write_text("models: {day: {name: x, num_ctx: 1}}\n")
    with pytest.raises(Fault) as e:
        config.load(str(bad))
    assert e.value.code == "E_CONFIG"


def test_the_schema_allows_a_new_key_before_the_code_that_reads_it():
    """The file is also where a limit is tried first: an unknown key is not an error."""
    cfg = config.config() | {"tomorrow": {"something": 1}}
    assert config.problems(cfg) == []
