"""What the stack actually did, one line per event, in a file that stays small.

The memory service owns it, because it is the only service allowed to write to /data: the
brain posts its numbers there, and scripts/doctor.sh reads them back. Numbers only — never
the text of a message, so the file is safe to paste into an issue.

Nothing here may ever raise: telemetry is not allowed to be the reason a turn fails.
"""
import json
import os
import time
from pathlib import Path

MAX_BYTES = 2 * 1024 * 1024          # about 10 000 turns; the oldest lines go first
DEFAULT = "/data/metrics.jsonl"


def path() -> Path:
    return Path(os.environ.get("JINX_METRICS") or DEFAULT)


def record(kind, fields=None, when=None, file=None, max_bytes=None) -> dict:
    """Appends one event. Returns what was written, even when writing failed."""
    entry = {"ts": round(time.time() if when is None else when, 3), "kind": str(kind)[:32]}
    for key, value in (fields or {}).items():
        if not isinstance(key, str):
            continue
        if value is None or isinstance(value, (str, int, float, bool)):
            entry[key[:32]] = value
    target = Path(file) if file else path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, separators=(",", ":"), ensure_ascii=False) + "\n")
        _rotate(target, max_bytes if max_bytes is not None else MAX_BYTES)
    except OSError:
        pass
    return entry


def tail(n=20, file=None) -> list:
    """The last n events, oldest first. Unreadable or damaged lines are skipped."""
    target = Path(file) if file else path()
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()[-max(0, n):]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            out.append(entry)
    return out


def _rotate(target: Path, max_bytes: int) -> None:
    """Keeps the newest MAX_BYTES by rewriting the tail. Cheap: the size check happens first."""
    try:
        if target.stat().st_size <= max_bytes:
            return
        kept = []
        size = 0
        for line in reversed(target.read_text(encoding="utf-8", errors="replace").splitlines()):
            size += len(line) + 1
            if size > max_bytes // 2:            # half the cap, so this runs rarely
                break
            kept.append(line)
        temp = target.with_suffix(target.suffix + ".tmp")
        temp.write_text("\n".join(reversed(kept)) + "\n", encoding="utf-8")
        os.replace(temp, target)                 # atomic: a reader never sees half a file
    except OSError:
        pass
