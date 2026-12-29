"""Every module says what it provides and what it needs, and the stack refuses to start if that does not add up.

Each service folder carries a `module.yaml` (a single-file module uses `<name>.module.yaml`):
what it provides, what it needs, where its data lives, what it may do on the network. A
missing provider is a message naming the file to edit, at startup, instead of a 500 later.

Nothing here talks to Docker: it reads the files and the config, so it works in a test, in a
container, and in `scripts/jinx modules`.
"""
import functools
from dataclasses import dataclass
from pathlib import Path

import yaml

from jinx_runtime.errors import Fault

ROOT = Path(__file__).resolve().parents[1]          # the services folder, in the repo and in /app
NETWORKS = ("none", "lan")                          # "internet" is deliberately not a value

# The ports this build can answer, and the providers it has for each. A binding in config/jinx.yaml
# names one of these; "fake" is always available, so a test or a demo needs no model and no GPU.
PORTS = {
    "llm": ("ollama", "fake"),
    "embedder": ("bge-small", "fake"),
    "speaker": ("kokoro", "fake"),
    "transcriber": ("faster-whisper", "fake"),
    "index": ("qdrant",),
    "store": ("sqlite",),
}
DEFAULT_BINDING = {"llm": "ollama", "embedder": "bge-small", "speaker": "kokoro",
                   "transcriber": "faster-whisper", "index": "qdrant", "store": "sqlite"}
FAKE = "fake"


def bindings(cfg=None) -> dict:
    """Port -> provider, from `modules:` in the config, with this build's default for the rest."""
    given = (cfg or {}).get("modules") or {}
    return {port: str(given.get(port) or DEFAULT_BINDING[port]) for port in PORTS}


def binding(cfg, port) -> str:
    """The provider for one port. An unknown one is a message naming the file, not a 500 later."""
    if port not in PORTS:
        raise Fault("E_CONFIG", f"{port} is not a port. The ports are: {', '.join(PORTS)}")
    name = bindings(cfg)[port]
    if name not in PORTS[port]:
        raise Fault("E_CONFIG", f"modules.{port} is {name!r}. It can be: {', '.join(PORTS[port])} "
                                f"(edit config/jinx.yaml)")
    return name


def using_fake(cfg, port) -> bool:
    return bindings(cfg)[port] == FAKE


def all_fake(cfg=None) -> dict:
    """Every port on its fake, for tests and demos: the same code, no weights."""
    return {port: FAKE for port in PORTS if FAKE in PORTS[port]}


def binding_problems(cfg) -> list:
    """What `scripts/jinx modules` and the startup check say about the bindings."""
    problems, given = [], (cfg or {}).get("modules") or {}
    for port, name in given.items():
        if port not in PORTS:
            problems.append(f"modules.{port}: no such port (the ports are {', '.join(PORTS)})")
        elif str(name) not in PORTS[port]:
            problems.append(f"modules.{port}: {name!r} is not a provider of {port} "
                            f"(it can be {', '.join(PORTS[port])})")
    return problems


@dataclass(frozen=True)
class Manifest:
    name: str
    provides: tuple
    requires: tuple
    data: tuple = ()
    external: tuple = ()                            # things outside the stack, such as qdrant
    network: str = "none"
    health: str = ""
    version: str = "1"
    path: str = ""


def _files(folder: Path) -> list:
    return sorted([*folder.glob("*/module.yaml"), *folder.glob("*.module.yaml")])


def _read(path: Path) -> Manifest:
    body = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    requires = body.get("requires") or {}
    if isinstance(requires, list):                  # the short form: requires: [memory]
        requires = {"modules": requires}
    default = path.parent.name if path.name == "module.yaml" else path.name.removesuffix(".module.yaml")
    return Manifest(
        name=str(body.get("name") or default),
        provides=tuple(str(p) for p in body.get("provides") or ()),
        requires=tuple(str(p) for p in requires.get("modules") or ()),
        data=tuple(str(d) for d in body.get("data") or ()),
        external=tuple(str(e) for e in requires.get("external") or ()),
        network=str((body.get("policy") or {}).get("network") or "none"),
        health=str((body.get("health") or "")),
        version=str(body.get("version") or "1"),
        path=str(path),
    )


@functools.cache
def manifests(folder=None) -> tuple:
    """Every module in the stack, read once. With JINX_MODULES=fake, only the fakes answer."""
    root = Path(folder) if folder else ROOT
    return tuple(_read(p) for p in _files(root))


def check(modules=None) -> list:
    """The problems that would make the stack wrong. Empty means it adds up."""
    found = list(manifests() if modules is None else modules)
    problems, names = [], set()
    provided: dict = {}
    for module in found:
        if module.name in names:
            problems.append(f"{module.name}: two modules with this name ({module.path})")
        names.add(module.name)
        for port in module.provides:
            if port in provided:
                problems.append(f"{port}: provided by both {provided[port]} and {module.name}")
            provided[port] = module.name
        if module.network not in NETWORKS:
            problems.append(f"{module.name}: policy.network must be one of {', '.join(NETWORKS)}, "
                            f"not {module.network!r}")
    for module in found:
        for need in module.requires:
            if need not in provided and need not in names:
                problems.append(f"{module.name}: needs {need}, and no module provides it "
                                f"(edit {module.path})")
    return problems


def config_checks(cfg) -> list:
    """Facts about config/jinx.yaml that cost time or memory when they are wrong."""
    problems = binding_problems(cfg)
    models = (cfg or {}).get("models") or {}
    seen: dict = {}
    for role, spec in models.items():
        if not isinstance(spec, dict) or "num_ctx" not in spec:
            continue                                 # embed, stt and tts have their own keys
        if not spec.get("name"):
            problems.append(f"models.{role}: needs a name")
            continue
        name, ctx = spec["name"], spec["num_ctx"]
        if name in seen and seen[name][1] != ctx:
            # Ollama reloads a model when the context changes: two roles with two values means
            # a full reload (seconds, and the card held twice) every time the lanes alternate.
            problems.append(f"models.{role}: {name} is loaded with num_ctx {ctx}, but "
                            f"models.{seen[name][0]} loads the same model with {seen[name][1]}; "
                            f"one value per model, or it reloads on every switch")
        seen.setdefault(name, (role, ctx))
    return problems


def summary(folder=None) -> str:
    """The table `scripts/jinx modules` prints."""
    found = manifests(folder)
    width = max([len("module")] + [len(m.name) for m in found])
    lines = [f"{'module':<{width}}  {'provides':<34}  {'needs':<24}  network"]
    for m in found:
        lines.append(f"{m.name:<{width}}  {', '.join(m.provides):<34}  "
                     f"{', '.join(m.requires):<24}  {m.network}")
    for m in found:
        if m.data:
            lines.append(f"{'':<{width}}  data: {', '.join(m.data)}")
    return "\n".join(lines)


def main(argv=()) -> int:
    """`python -m jinx_runtime.modules` — the table, then the problems, with a non-zero exit code."""
    from jinx_runtime.config import config

    print(summary())
    bound = bindings(config())
    print("\nbindings: " + ", ".join(f"{port}={name}" for port, name in bound.items()))
    problems = check() + config_checks(config())
    print()
    if problems:
        for problem in problems:
            print(f"STOP  {problem}")
        return 1
    print(f"{len(manifests())} modules, no contradictions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
