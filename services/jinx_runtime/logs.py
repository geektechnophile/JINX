"""One line of JSON per event, with the request that caused it, and no secrets in it.

Container logs are read by `docker compose logs`, by a person at 2am, and by anything that scrapes
them. `%(levelname)s %(message)s` gives the first two a paragraph with no way to tell which request
it belongs to. This gives every line the same five keys, the id of the request, and a redaction step
that removes the words that must never be written down: a Bearer token, a vault key, a Qdrant key.

Nothing here imports FastAPI, so the container healthcheck and the CLI can log the same way.
"""
from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
import time
import uuid

request_id = contextvars.ContextVar("request_id", default="")     # one id per request, in every line

# What must not reach a log line. Each is replaced by the word REDACTED, never dropped, so the shape
# of the line still says what happened.
SECRET = [
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"(?i)\b(token|key|secret|password|recovery_code)\b(\"?\s*[:=]\s*\"?)[^\s\",}]{6,}"),
    re.compile(r"\b[0-9a-f]{64}\b"),                                  # a 32 byte key printed as hex
    re.compile(r"\bx'[0-9a-f]{64}'"),                                # the SQLCipher pragma form
]


def redact(text: str) -> str:
    """The same sentence with every secret-shaped run replaced. Used on every message and field."""
    for pattern in SECRET:
        text = pattern.sub(lambda m: "".join(g or "" for g in m.groups()) + "REDACTED", text)
    return text


class JsonFormatter(logging.Formatter):
    """The five keys that never change, then whatever the caller added."""

    def __init__(self, service="jinx"):
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
                "level": record.levelname.lower(), "service": self.service, "msg": redact(record.getMessage())}
        if rid := getattr(record, "request_id", "") or request_id.get():
            line["request_id"] = rid
        for key, value in getattr(record, "fields", {}).items():
            line[key] = value if isinstance(value, (int, float, bool)) else redact(str(value))
        if record.exc_info and record.exc_info[0]:                     # the traceback goes to the log, never to a client
            line["error"] = type(record.exc_info[1]).__name__
            line["traceback"] = redact(self.formatException(record.exc_info))
        return json.dumps(line, ensure_ascii=False, separators=(",", ":"))


def setup(service="jinx", level="INFO"):
    """Called once, by run() and by the CLI. Idempotent, so a test can call it too."""
    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        if getattr(handler, "jinx_json", False):
            root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stdout)
    handler.jinx_json = True  # type: ignore[attr-defined]
    handler.setFormatter(JsonFormatter(service))
    root.addHandler(handler)
    logging.getLogger("httpx").setLevel("WARNING")        # its own lines are not this format and carry URLs
    logging.getLogger("uvicorn.access").setLevel("WARNING")
    return handler


def new_id() -> str:
    return uuid.uuid4().hex[:16]
