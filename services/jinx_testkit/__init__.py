"""The test kit: recorded model answers, and the prompt budget gate that keeps them small.

Two things break a prompt quietly: a changed prompt that nobody meant to change, and a prompt that
grows a little every month until the model reloads. Both are caught without a GPU:

* `Replay` keys an answer by the hash of the prompt that produced it, so a test replays the same
  conversation byte for byte and fails loudly when the prompt moved.
* `Budget` measures the assembled prompt against `observe.budget` in the config, so creep is a
  failing test instead of a slower laptop.

Nothing here talks to a model, a socket or a service.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from jinx_runtime.util import tokens


class MissingAnswer(LookupError):
    """The prompt was never recorded. The message says so in a way that points at the change."""


def canonical(messages, options=None) -> str:
    """The exact bytes a prompt is: key order sorted, so two equal prompts hash alike."""
    return json.dumps({"messages": messages, "options": options or {}}, sort_keys=True,
                      ensure_ascii=False, separators=(",", ":"))


def prompt_key(messages, options=None) -> str:
    return hashlib.sha256(canonical(messages, options).encode()).hexdigest()[:32]


class Replay:
    """Answers by prompt hash. A prompt with no recorded answer is an error, never a guess."""

    def __init__(self, answers=None):
        self.answers: dict[str, str] = dict(answers or {})

    def __len__(self):
        return len(self.answers)

    def record(self, messages, answer, options=None) -> str:
        key = prompt_key(messages, options)
        self.answers[key] = answer
        return key

    def lookup(self, messages, options=None) -> str:
        key = prompt_key(messages, options)
        if key not in self.answers:
            head = next((m["content"] for m in messages if m.get("role") == "system"), "")
            raise MissingAnswer(
                f"no recorded answer for this prompt ({key}). If the prompt changed on purpose, "
                f"re-record the fixture; if not, something edited the system block.\n"
                f"first system line: {head.splitlines()[0][:120] if head else '(none)'}")
        return self.answers[key]

    def save(self, path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(sorted(self.answers.items())), indent=1, ensure_ascii=False) + "\n",
                        encoding="utf-8")
        return path

    @classmethod
    def load(cls, path) -> "Replay":
        path = Path(path)
        if not path.exists():
            return cls()
        return cls(json.loads(path.read_text(encoding="utf-8")))

    def keys_for(self, named: dict) -> dict:
        """{name: key} for named prompts, which is what a fixture compares against."""
        return {name: prompt_key(messages, options) for name, (messages, options) in named.items()}


class Budget:
    """The prompt budget gate: a name, a limit in tokens, and the prompt it must hold."""

    def __init__(self, limits: dict):
        self.limits = {str(k): int(v) for k, v in (limits or {}).items()}

    def measure(self, name, messages) -> dict:
        size = sum(tokens(m["content"]) for m in messages)
        limit = self.limits.get(name)
        return {"name": name, "tokens": size, "limit": limit,
                "over": limit is not None and size > limit}

    def check(self, name, messages) -> dict:
        """Raises when the prompt is over its limit, so the failing test names the part that grew."""
        found = self.measure(name, messages)
        if found["over"]:
            raise AssertionError(f"the {name} prompt is {found['tokens']} tokens, over its "
                                 f"{found['limit']}: something grew without meaning to")
        return found
