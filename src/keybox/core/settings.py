"""Settings: they change only with a yes proven by Windows Hello.

There is no settings screen (spec gap 8, accepted default). You ask your AI,
Key Box opens a one-line window and asks for Windows Hello. Every change goes
through the `approve` callback: the window plus Windows Hello in production,
a fake in tests. It returns the box's data key only after Hello said yes;
without it nothing is written.

The values live inside the encrypted box (vault.kbx), not in a plain file,
so no program can switch a protection off by editing a file (decided in the
1.3 build). Reading them needs the box open. Wherever Key Box can't read
them, which is every moment without a Windows Hello yes, it uses the safe
value: damage or tampering can only turn a protection back on, never off.

Switching a protection off is a look-closely moment (EVALS amendment 5, as
recommended): your AI may open the window, and you type the setting's name,
then Windows Hello. Switching one back on is a plain yes. One plain warning
right after switching off, then silence (UX-11).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from keybox import errors

FILE = "settings.json"  # 1.3 before the build decision kept them here; never read now


@dataclass(frozen=True)
class Setting:
    name: str
    default: bool  # True is the protected state
    ask_on: str  # the one line in the window when switching on
    ask_off: str  # the one line in the window when switching off
    warning: str  # said once, right after it is switched off
    applies: str  # where it applies, named in the window's sentence (UX-13, repair 11)


SETTINGS = {
    s.name: s
    for s in (
        Setting(
            "git-guard",
            True,
            ask_on="Add the git guard to each new project again?",
            ask_off="Stop adding the git guard to new projects?",
            warning="The git guard won't be added to new projects. Projects that have it keep it.",
            applies="new git projects on this PC",
        ),
        Setting(
            "pause-ai-browser",
            True,
            ask_on="Block your AI's browser and screen tools while you change a key?",
            ask_off="Let your AI use the browser and screen while you change a key?",
            warning="Your AI can now see your browser and screen while you change a key.",
            applies="adding, replacing and removing keys on this PC",
        ),
    )
}


@dataclass(frozen=True)
class Ask:
    line: str  # the one line the window shows
    word: str  # what you type first ("" for a plain yes): the setting's name when switching off
    switch: str = ""  # "on" or "off"
    applies: str = ""  # where the setting applies


@dataclass(frozen=True)
class Changed:
    changed: bool
    line: str  # the one line to show afterwards ("" for none)


def _setting(name: str) -> Setting:
    if name not in SETTINGS:
        raise errors.error(f'there is no setting "{name}".', "settings: " + ", ".join(SETTINGS))
    return SETTINGS[name]


def _read(data_dir: Path, data_key: bytes | bytearray | None) -> dict[str, Any]:
    if not data_key:
        return {}
    from keybox.core.vault import Vault

    try:
        return Vault(data_dir).read_settings(data_key)
    except errors.KeyboxError:
        return {}


def ask(name: str, on: bool) -> Ask:
    """What the window asks for switching `name` on or off."""
    setting = _setting(name)
    switching_off = on != setting.default
    return Ask(setting.ask_on if on else setting.ask_off, name if switching_off else "",
               "on" if on else "off", setting.applies)


def get(data_dir: Path, name: str, data_key: bytes | bytearray | None = None) -> bool:
    """The setting's value. Without the box's data key (no Hello yes at hand)
    it can't be read, so it is the safe value."""
    setting = _setting(name)
    value = _read(data_dir, data_key).get(name)
    return value if isinstance(value, bool) else setting.default


def change(
    data_dir: Path, name: str, on: bool,
    approve: Callable[[Ask], bytes | bytearray | None],
) -> Changed:
    """Switch a setting on or off.

    `approve` shows the one line (and, when switching off, the name to type)
    and returns the box's data key only after Windows Hello said yes.
    """
    from keybox.core.vault import Vault

    setting = _setting(name)
    switching_off = on != setting.default
    data_key = approve(ask(name, on))
    if not isinstance(data_key, (bytes, bytearray)) or not data_key:
        raise errors.denied()
    vault = Vault(data_dir)
    current = vault.read_settings(data_key)
    now = current.get(name)
    if (now if isinstance(now, bool) else setting.default) == on:
        return Changed(False, f"{name} is already {'on' if on else 'off'}.")
    current[name] = on
    vault.write_settings(bytes(data_key), current)
    return Changed(True, setting.warning if switching_off else f"{name} is on.")
