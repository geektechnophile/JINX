"""Limits come from config/jinx.yaml, so nothing has to be changed in code.

The file is read once and then *checked*: every section the services index into has a typed shape
here, and `problems()` turns a typo into a sentence that names the key, at startup, instead of a
`KeyError` in the middle of an answer. Unknown keys are allowed on purpose — the file is also the
place to try a new limit before the code that reads it exists — but a known key with the wrong type
or an impossible number is refused.
"""
import functools, os
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


class Section(BaseModel):
    """A section of the config: the keys below are the ones the code indexes into."""

    model_config = ConfigDict(extra="allow", frozen=True)


class ModelSpec(Section):
    name: str
    num_ctx: int = Field(default=8192, ge=512, le=1_000_000)
    think: bool | Literal["low", "medium", "high"] = False


class Models(Section):
    day: ModelSpec
    night: ModelSpec
    small: ModelSpec
    heavy: ModelSpec | None = None
    embed: Section
    stt: Section
    tts: Section


class Chat(Section):
    fast_prompt_tokens: int = Field(ge=256)
    deep_prompt_tokens: int = Field(ge=512)
    max_answer_tokens: dict[str, int]
    structure_role: str = "small"
    boardroom_cues: list[str] = Field(default_factory=list)


class Residency(Section):
    vram_mb: int = Field(default=8192, ge=1024)
    estimates_mb: dict[str, float] = Field(default_factory=dict)
    resolve: Literal["fits-or-smaller"] = "fits-or-smaller"
    release_after_idle_minutes: float = Field(default=0, ge=0)
    never_evict: list[str] = Field(default_factory=list)

    @field_validator("never_evict")
    @classmethod
    def _roles(cls, value):
        known = {"day", "night", "small", "heavy"}
        if bad := set(value) - known:
            raise ValueError(f"{', '.join(sorted(bad))} is not a role (the roles are {', '.join(sorted(known))})")
        return value


class Observe(Section):
    budget: dict[str, int] = Field(default_factory=dict)


class Search(Section):
    quantize: Literal["int8", "off"] = "int8"
    candidates: int = Field(default=20, ge=1, le=200)
    keep: int = Field(default=8, ge=1, le=100)
    min_similarity: float = Field(default=0.0, ge=0.0, le=1.0)
    recent_half_life_days: float = Field(default=30, gt=0)


class AgentSection(Section):
    breaker: Section


class Voice(Section):
    end_of_speech_ms: int = Field(default=700, ge=50)
    barge_in_ms: int = Field(default=250, ge=0)


class Settings(BaseModel):
    """The whole file. `modules` and `residency` are validated by jinx_runtime.modules too."""

    model_config = ConfigDict(extra="allow", frozen=True)

    models: Models
    modules: dict[str, str] = Field(default_factory=dict)
    residency: Residency | None = None
    observe: Observe | None = None
    chat: Chat
    search: Search
    agent: AgentSection
    voice: Voice | None = None


def _read(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


@functools.cache
def config() -> dict:
    """The parsed file. Validation is a separate call, so a test can hold a deliberately odd dict."""
    return _read(os.environ.get("JINX_CONFIG", "/config/jinx.yaml"))


def problems(cfg=None) -> list:
    """What is wrong with the file, in the words a person editing it needs. Empty means usable."""
    from jinx_runtime import modules

    cfg = config() if cfg is None else cfg
    out = []
    try:
        Settings.model_validate(cfg)
    except ValidationError as e:
        out += [f"{'.'.join(str(p) for p in error['loc'])}: {error['msg']}" for error in e.errors()]
    if "models" in cfg:
        out += modules.config_checks(cfg)                   # one num_ctx per model
        out += modules.binding_problems(cfg)                # every port names a provider it has
        out += _residency_checks(cfg)
    return out


def _residency_checks(cfg) -> list:
    """The broker reads these, so a missing estimate or an unknown role is a startup problem."""
    found = []
    residency = cfg.get("residency") or {}
    models = cfg.get("models") or {}
    estimates = residency.get("estimates_mb") or {}
    names = {spec.get("name") for role, spec in models.items() if isinstance(spec, dict) and "num_ctx" in spec}
    if residency and names - set(estimates):
        missing = ", ".join(sorted(n for n in names - set(estimates) if n))
        found.append(f"residency.estimates_mb: no estimate for {missing}; the broker cannot say whether it fits")
    if residency and not residency.get("vram_mb"):
        found.append("residency.vram_mb: needs the size of the card, in MB")
    return found


def load(path=None) -> dict:
    """The config, checked. Raises E_CONFIG with every problem at once, not just the first."""
    from jinx_runtime.errors import Fault

    cfg = _read(path or os.environ.get("JINX_CONFIG", "/config/jinx.yaml"))
    if found := problems(cfg):
        raise Fault("E_CONFIG", f"{path or os.environ.get('JINX_CONFIG')}: " + "; ".join(found))
    return cfg
