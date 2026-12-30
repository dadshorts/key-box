"""Small JSON records Key Box keeps beside the box: never a value.

Used for the settings, the git guard's per-project record and the day of the
last daily notice. Each file has its own lock, so writing one never waits on
the box's own lock (it can be held by the command that is running).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, TypeVar

from keybox.core.vault import atomic_write
from keybox.platform.filelock import FileLock

T = TypeVar("T")


def read(path: Path) -> dict[str, Any]:
    """The record, or {} when it is missing or unreadable. Callers fall back
    to their safe defaults, so a damaged file never switches anything off."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def update(path: Path, change: Callable[[dict[str, Any]], T]) -> T:
    """Read, change and write the record under its own lock."""
    with FileLock(path.with_name(path.name + ".lock")):
        data = read(path)
        result = change(data)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8"))
        return result
