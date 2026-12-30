"""Pause the AI's browser and screen tools during a key change (T12, SEC-12).

While Key Box adds, replaces or removes a key it keeps a small marker file,
one per command, so a command that ends never ends another one's pause.
Each AI tool's hook (written by `aitools`) asks `decide()` before the tool
uses a browser or screen tool, and is told no while any marker is there.
"Off again right after": the marker is removed when the change ends, and a
marker older than MAX_AGE_SECONDS is ignored, so a crash mid-change can't
leave the browser blocked for good.

This is a strong nudge with a record, not a wall (JOURNEY-SPEC): if the hook
itself can't run, Claude Code, Codex and Antigravity user hooks all let the
action through.

The marker holds only the start time. No key, no key name.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

# The paste wait (300 s) plus the approval (100 s) plus the key test, with
# room to spare. Proposed, not a spec number. The old-key watch after a
# replace (10 minutes) writes the marker again when it starts.
MAX_AGE_SECONDS = 900

MARKER_NAME = "keychange"  # in the KeyBox folder, which the AI tools are kept out of


def marker_path(data_dir: Path) -> Path:
    return data_dir / MARKER_NAME

# Words that mark a tool as a browser or screen tool, matched against the
# tool's name without regard to case. Claude Code names MCP tools
# `mcp__<server>__<tool>`, e.g. mcp__claude-in-chrome__navigate,
# mcp__computer-use__screenshot, mcp__plugin_playwright_playwright__browser_click.
BROWSER_WORDS = ("browser", "chrome", "playwright", "puppeteer", "computer", "screen")

BLOCK_MESSAGE = (
    "Key Box is changing a key right now, so browser and screen tools are paused. "
    "Wait for the person to finish in Key Box's window, then try again."
)


def claude_code_matcher() -> str:
    """The PreToolUse matcher: MCP tools whose name has a browser word, in any
    case. Written without inline flags (`[Bb][Rr]...`), so it reads the same as
    a JavaScript regex and a Python one."""
    words = "|".join("".join(f"[{c.upper()}{c}]" for c in w) for w in BROWSER_WORDS)
    return f"mcp__.*({words})"


def is_browser_tool(tool_name: str) -> bool:
    name = tool_name.lower()
    return any(word in name for word in BROWSER_WORDS)


def markers(marker: Path) -> list[Path]:
    """Every command's marker. (`.tmp`: one being written.)"""
    return [path for path in marker.parent.glob(marker.name + "*") if path.suffix != ".tmp"]


def start_key_change(marker: Path, now: float | None = None) -> Path:
    """Put up this command's own marker and return it, for `end_key_change`."""
    marker.parent.mkdir(parents=True, exist_ok=True)
    for old in markers(marker):  # left by a crash
        if not _in_progress(old, now):
            end_key_change(old)
    own = marker.with_name(f"{marker.name}-{secrets.token_hex(8)}")
    tmp = own.with_name(own.name + ".tmp")
    tmp.write_text(json.dumps({"started": time.time() if now is None else now}), encoding="ascii")
    os.replace(tmp, own)
    return own


def end_key_change(marker: Path) -> None:
    try:
        marker.unlink()
    except FileNotFoundError:
        pass


def key_change_in_progress(marker: Path, now: float | None = None) -> bool:
    """True while any command is changing a key."""
    return any(_in_progress(path, now) for path in markers(marker))


def _in_progress(marker: Path, now: float | None = None) -> bool:
    """Is this marker still good? One that can't be read counts
    as in progress (fail closed); only a missing or stale one counts as not."""
    try:
        text = marker.read_text(encoding="ascii")
    except FileNotFoundError:
        return False
    except OSError:
        return True
    try:
        started = float(json.loads(text)["started"])
    except (ValueError, KeyError, TypeError):
        return True
    now = time.time() if now is None else now
    return now - started < MAX_AGE_SECONDS


@dataclass(frozen=True)
class Decision:
    block: bool
    message: str = ""


def decide(tool_name: str | None, marker: Path, now: float | None = None) -> Decision:
    """Block a browser or screen tool while a key change is in progress.
    An unknown tool name during a key change is blocked too."""
    if not key_change_in_progress(marker, now):
        return Decision(False)
    if tool_name is None or is_browser_tool(tool_name):
        return Decision(True, BLOCK_MESSAGE)
    return Decision(False)


def claude_code_hook(stdin_text: str, marker: Path, now: float | None = None) -> tuple[int, str]:
    """Claude Code PreToolUse hook: reads the hook's JSON from stdin and returns
    (exit code, stderr text). Exit code 2 blocks the tool call and shows the
    text to Claude; 0 lets it run."""
    try:
        tool_name = json.loads(stdin_text).get("tool_name")
        if not isinstance(tool_name, str):
            tool_name = None
    except (ValueError, AttributeError):
        tool_name = None
    decision = decide(tool_name, marker, now)
    return (2, decision.message) if decision.block else (0, "")

