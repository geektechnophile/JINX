"""Refuses to write when the disk is nearly full, instead of failing halfway through a turn.

A full disk used to surface as a broken turn, a half-written backup, or a database error with no
explanation. One check at the point where writes start (the memory vault's transaction) turns it
into E_DISK: a plain sentence, and nothing half-done.
"""
import shutil

from jinx_runtime.errors import Fault

FLOOR_MB = 2048                     # below this the dream cycle and the backups stop being safe
MEMORY_MB = 64                      # still enough for a turn: the memory stays usable


def free_mb(path=".") -> int:
    try:
        return int(shutil.disk_usage(str(path)).free // (1024 * 1024))
    except OSError:
        return 0


def enough(path=".", floor_mb=FLOOR_MB) -> bool:
    return free_mb(path) >= floor_mb


def check(path=".", floor_mb=MEMORY_MB) -> None:
    """Raises E_DISK when there is no room left at all. The memory may still read."""
    free = free_mb(path)
    if free < floor_mb:
        raise Fault("E_DISK", f"The disk is full: {free} MB left. Free some space, then try again. "
                              f"Nothing was written.")
