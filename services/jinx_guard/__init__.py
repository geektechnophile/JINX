"""When is it polite for a background job to use the machine?

The rules of the host guard (section 8.4) are not about this product: any workload that shares a
laptop with its owner has to answer the same question. They live here, as one function with its
limits as arguments, so the answer can be tested and reused, and the agent only has to remember the
last thing the desktop app said about the machine.

Nothing here reads a sensor, opens a socket, or imports a service: give it a heartbeat.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

# The defaults the product ships with (config/jinx.yaml, host_guard). A caller may pass its own.
LIMITS = {
    "beat_within_seconds": 30,       # the app reports every 10 s; older than this and we do not know
    "pause_gpu_temp_c": 83,          # too hot to start anything
    "stop_gpu_temp_c": 75,           # warm already: only continue if the fan is coping
    "gpu_busy_mb": 1500,             # somebody else (a game, a video call) is using the card
    "require_ac": True,              # on battery, the laptop is not a server
}


def _when(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def safe_to_work(heartbeat, now=None, limits=None) -> bool:
    """True when background work may run right now.

    `heartbeat` is what the desktop app last reported: {"at", "on_ac", "gpu_temp_c", "gpu_used_mb",
    "_cooling"}. Anything missing is treated as unknown, and unknown is "not safe" for the two
    readings that matter (on_ac when required, and the age of the report).
    """
    rules = {**LIMITS, **(limits or {})}
    if not heartbeat:
        return False
    beat = _when(heartbeat.get("at"))
    if beat is None:
        return False
    now = now or datetime.now(timezone.utc)
    if now - beat > timedelta(seconds=float(rules["beat_within_seconds"])):
        return False
    if rules["require_ac"] and not heartbeat.get("on_ac"):
        return False
    gpu = heartbeat.get("gpu_temp_c")
    if gpu is not None and gpu >= float(rules["pause_gpu_temp_c"]):
        return False
    if gpu is not None and heartbeat.get("_cooling") and gpu >= float(rules["stop_gpu_temp_c"]):
        return False
    used = heartbeat.get("gpu_used_mb")
    if used is not None and used > float(rules["gpu_busy_mb"]):
        return False
    return True


def why_not(heartbeat, now=None, limits=None) -> str:
    """The same decision, said out loud, for a log line or the doctor: '' when it is safe."""
    rules = {**LIMITS, **(limits or {})}
    if not heartbeat:
        return "the desktop app has never reported the machine"
    beat = _when(heartbeat.get("at"))
    if beat is None:
        return "the machine report has no readable time"
    now = now or datetime.now(timezone.utc)
    if now - beat > timedelta(seconds=float(rules["beat_within_seconds"])):
        return f"the last machine report is {(now - beat).total_seconds():.0f} s old"
    if rules["require_ac"] and not heartbeat.get("on_ac"):
        return "the laptop is on battery"
    gpu = heartbeat.get("gpu_temp_c")
    if gpu is not None and gpu >= float(rules["pause_gpu_temp_c"]):
        return f"the GPU is at {gpu}°C"
    if gpu is not None and heartbeat.get("_cooling") and gpu >= float(rules["stop_gpu_temp_c"]):
        return f"the GPU is at {gpu}°C and already cooling"
    used = heartbeat.get("gpu_used_mb")
    if used is not None and used > float(rules["gpu_busy_mb"]):
        return f"{used} MB of the GPU is in use by something else"
    return ""
