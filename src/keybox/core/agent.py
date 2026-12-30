"""Guess which agent is asking, from the parent process tree (SPEC 3.5).

Process names can be faked, so the approval window labels the result
"looks like". It is a hint for the owner, not a security check.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

# (text to look for, label shown in the window)
KNOWN_AGENTS = (
    ("claude", "Claude Code"),
    ("codex", "Codex"),
    ("antigravity", "Antigravity"),
    ("grok", "Grok"),
)
_INTERPRETERS = ("node", "bun", "deno", "python", "pythonw", "py", "electron")
_OWN = ("keybox",)


@dataclass(frozen=True)
class ProcInfo:
    pid: int
    name: str
    cmdline: tuple[str, ...] = ()


@dataclass(frozen=True)
class Agent:
    label: str  # "Claude Code", or the parent process name when nothing matches
    detail: str  # "claude.exe (pid 1234)"
    known: bool
    orphan: bool = False  # no parent process could be seen at all


def _stem(name: str) -> str:
    base = os.path.basename(name.replace("\\", "/")).lower()
    return base[:-4] if base.endswith(".exe") else base


def _match(text: str) -> str | None:
    lowered = text.lower()
    for needle, label in KNOWN_AGENTS:
        if needle in lowered:
            return label
    return None


_LAUNCHERS = ("py", "python", "pythonw")


def _is_own(proc: ProcInfo) -> bool:
    """Key Box's own launcher (`keybox.exe`, or `py -m keybox ...`), whose command
    line holds whatever the owner typed, key names included. It says nothing about who
    is asking."""
    stem = _stem(proc.name)
    if stem.startswith(_OWN):
        return True
    if stem in _LAUNCHERS:
        return any(arg == "keybox" or _stem(arg).startswith(_OWN) for arg in proc.cmdline[1:])
    # the cmd.exe that Windows starts to run keybox.cmd (the `keybox` command since 1.2.1)
    return stem == "cmd" and any("keybox.cmd" in arg.lower() for arg in proc.cmdline[1:])


def detect(ancestors: list[ProcInfo]) -> Agent:
    """`ancestors` is nearest parent first."""
    chain = [p for p in ancestors if not _is_own(p)]
    for proc in chain:
        label = _match(_stem(proc.name))
        if label is None:
            # e.g. `node C:\\...\\@anthropic-ai\\claude-code\\cli.js`, or a shell that an
            # agent started with its name somewhere on the command line
            label = next((hit for arg in proc.cmdline if (hit := _match(arg))), None)
        if label is not None:
            return Agent(label, f"{proc.name} (pid {proc.pid})", True)
    if chain:
        return Agent(chain[0].name, f"{chain[0].name} (pid {chain[0].pid})", False)
    return Agent("an unknown program", "no parent process found", False, orphan=True)
