"""Every environment variable this stack reads, in one typed place, checked at startup.

The services used to call `os.environ.get` in nineteen files with a default each. That is how a
typo becomes a running service pointed at the wrong port: nothing validates a default, and nothing
says which variables exist. This module is the schema. `problems()` returns the sentences a person
can act on, and `load()` refuses to start on anything wrong.

Defaults are the docker-compose values, so `python -m brain` on a laptop behaves like the container
without a single export. Nothing here is a secret: keys and tokens arrive as files or from the
memory service, never as environment variables that `docker inspect` would print.
"""
from __future__ import annotations

import functools
import os
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator

from jinx_runtime.errors import Fault

Flag = Literal["0", "1", "true", "false", "yes", "no", ""]


class Settings(BaseModel):
    """The environment, typed. Every field has the value the shipped compose file uses."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    # where the config file and the things it names live
    jinx_config: str = "/config/jinx.yaml"
    models_dir: str = "/models"
    data_dir: str = "/data/agent"
    metrics_file: str = "/data/metrics.jsonl"

    # the stack, by name on the internal network
    brain_url: str = "http://brain:8000"
    memory_url: str = "http://memory:8000"
    voice_url: str = "http://voice:8000"
    agent_url: str = "http://agent:8000"
    ollama_url: str = "http://ollama:11434"
    qdrant_url: str = "http://qdrant:6333"
    avatar_event_url: str = "http://avatar:8765/internal/v1/avatar/event"

    # credentials are values here, never logged and never in a URL
    qdrant_key: str = Field(default="", repr=False)

    # the avatar router
    avatar_host: str = "0.0.0.0"
    avatar_port: int = Field(default=8765, ge=1, le=65535)

    # health
    health_port: int = Field(default=8000, ge=1, le=65535)
    health_deps: str = ""

    # the one switch that is meant to be turned up in a demo
    voice_fake: bool = False

    @field_validator("brain_url", "memory_url", "voice_url", "agent_url", "ollama_url", "qdrant_url",
                     "avatar_event_url")
    @classmethod
    def _url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError(f"{value!r} is not an http(s) URL with a host")
        if parsed.username or parsed.password:
            raise ValueError("credentials belong in the config, not in a URL")
        return value.rstrip("/")

    @field_validator("jinx_config", "models_dir", "data_dir", "metrics_file")
    @classmethod
    def _path(cls, value: str) -> str:
        if not value.startswith("/"):
            raise ValueError(f"{value!r} must be an absolute path (a container has no working directory to trust)")
        return value


def _flag(value: str) -> bool:
    return value.strip().lower() in ("1", "true", "yes", "on")


def settings(environ=None) -> Settings:
    """Reads the environment once. `environ` is for tests; production passes nothing."""
    env = os.environ if environ is None else environ
    raw = {
        "jinx_config": env.get("JINX_CONFIG", "/config/jinx.yaml"),
        "models_dir": env.get("MODELS_DIR", "/models"),
        "data_dir": env.get("DATA_DIR", "/data/agent"),
        "metrics_file": env.get("JINX_METRICS", "/data/metrics.jsonl"),
        "brain_url": env.get("BRAIN_URL", "http://brain:8000"),
        "memory_url": env.get("MEMORY_URL", "http://memory:8000"),
        "voice_url": env.get("VOICE_URL", "http://voice:8000"),
        "agent_url": env.get("AGENT_URL", "http://agent:8000"),
        "ollama_url": env.get("OLLAMA_URL", "http://ollama:11434"),
        "qdrant_url": env.get("QDRANT_URL", "http://qdrant:6333"),
        "avatar_event_url": env.get("AVATAR_EVENT_URL", "http://avatar:8765/internal/v1/avatar/event"),
        "qdrant_key": env.get("QDRANT_KEY", ""),
        "avatar_host": env.get("AVATAR_HOST", "0.0.0.0"),
        "avatar_port": env.get("AVATAR_PORT", "8765"),
        "health_port": env.get("HEALTH_PORT", "8000"),
        "health_deps": env.get("HEALTH_DEPS", ""),
        "voice_fake": _flag(env.get("VOICE_FAKE", "")),
    }
    return Settings.model_validate(raw)


@functools.lru_cache(maxsize=1)
def cached() -> Settings:
    return settings()


def problems(env=None) -> list:
    """The sentences a person can act on. Empty means the environment is usable."""
    from pydantic import ValidationError
    try:
        found = settings(env)
    except ValidationError as e:
        return [f"{'.'.join(str(p) for p in error['loc']) or 'env'}: {error['msg']}"
                for error in e.errors()]
    out = []
    if found.qdrant_key == "":
        out.append("QDRANT_KEY is empty: the memory service cannot open its index "
                   "(scripts/setup_idempotent.sh writes .env)")
    return out


def load(env=None) -> Settings:
    """The settings, or E_CONFIG with the list of what is wrong. Called before a service listens."""
    try:
        return settings(env)
    except Exception as e:                                   # noqa: BLE001 - pydantic's message is the value
        raise Fault("E_CONFIG", f"{e}") from None
