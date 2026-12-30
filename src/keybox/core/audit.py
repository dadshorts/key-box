"""Append-only audit log: one JSON line per event, never values (SPEC 3.9)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from keybox import errors
from keybox.core.vault import now_stamp
from keybox.platform.filelock import FileLock

RESULTS = ("allowed", "denied", "failed", "saved, pointer not written")  # the last: repair 4


def append(
    log_path: Path,
    lock_path: Path,
    *,
    action: str,
    result: str,
    agent: str = "",
    keys: list[str] | None = None,
    command: str = "",
    folder: str = "",
    proof: str = "",
    answer: str = "",
    which: str = "",
    masking: str = "",
) -> None:
    """One line. `answer` is what a key test said ("works", "dead", "not
    tested"); `which` says "old" or "new" key in a replace; `masking` is "off" for a run with
    --no-scrub. Plain words only:
    a value, or anything worked out from one, never goes in (SEC-14)."""
    if result not in RESULTS:
        raise ValueError(result)
    event = {
        "time": now_stamp(),
        "action": action,
        "agent": agent,
        "keys": list(keys or []),
        "command": command,
        "folder": folder,
        "result": result,
    }
    if proof:  # how Key Box knows: "proven dead", or "you told me" when it could not test (so-k6)
        event["proof"] = proof
    if answer:
        event["answer"] = answer
    if which:
        event["which"] = which
    if masking:
        event["masking"] = masking
    # ASCII only: every odd character (U+2028, form feed, ...) is written as
    # an escape, so one event is always exactly one line.
    line = (json.dumps(event, ensure_ascii=True) + "\n").encode("ascii")
    lock = FileLock(lock_path, timeout=2.0)
    try:
        lock.acquire()
        locked = True
    except errors.KeyboxError:
        locked = False  # never lose an audit line just because the box is busy
    try:
        fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
    finally:
        if locked:
            lock.release()


def check_writable(log_path: Path) -> None:
    """Raises OSError when a line could not be added right now."""
    os.close(os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600))


def read(log_path: Path, limit: int | None = None) -> list[dict[str, Any]]:
    if not log_path.exists():
        return []
    events: list[dict[str, Any]] = []
    for raw in log_path.read_text(encoding="utf-8").split("\n"):  # never splitlines(): see guard
        if not raw.strip():
            continue
        try:
            events.append(json.loads(raw))
        except ValueError:
            events.append({"time": "?", "action": "?", "result": "unreadable line"})
    return events[-limit:] if limit else events
