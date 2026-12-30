"""The daily check leads into replace (WORK-14, rp-y1 trigger, 1.2.1 A2).

A key due within 14 days gets a notice when it crosses 14, 7 and 1 days left,
and every day once it is due or past due (expiry.due_report). On top of that
there is at most one notice a day, however often the check runs (at login and
on the daily timer). Each notice ends with the words that start a replace.

An old key that was replaced but never proven dead may still work, so Key Box
remembers it for you: a line the day after the replace, then once a week until
it is settled.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Callable

from keybox.core import expiry, state
from keybox.core.vault import Entry, Vault

FILE = "daily.json"
TITLE = "Key Box: a key is due"
OFFER = "Replace it now"
OLD_TITLE = "Key Box: an old key may still work"
OFFERS = {TITLE: OFFER, OLD_TITLE: "Finish it now"}
OLD_KEYS = "old_keys"  # in FILE: the last day each old key was mentioned
REMIND_DAYS = 7


@dataclass(frozen=True)
class Notice:
    title: str
    lines: list[str]
    replace: tuple[str, ...]  # the keys to replace, most urgent first


def waiting(entry: Entry) -> bool:
    """Does Key Box still keep an old key it couldn't prove dead?"""
    return entry.old_state in ("kept", "still works", "not sure")


def old_report(entries: list[Entry], said: dict[str, str], today: date) -> list[Entry]:
    """The old keys to mention today: from the day after the replace, weekly."""
    def last(entry: Entry) -> date | None:
        try:
            return date.fromisoformat(said[entry.name])
        except (KeyError, TypeError, ValueError):
            return None

    found = []
    for entry in entries:
        if not waiting(entry) or entry.replaced is None or entry.replaced >= today:
            continue
        before = last(entry)
        if before is None or before < entry.replaced or (today - before).days >= REMIND_DAYS:
            found.append(entry)
    return sorted(found, key=lambda entry: (entry.replaced or today, entry.name))


def build(due: list[expiry.Due], old: list[Entry] | None = None) -> Notice | None:
    old = old or []
    names = (*(item.name for item in due), *(entry.name for entry in old))
    if not names:
        return None
    lines = [item.line() for item in due]
    lines += [f"{entry.name} was replaced on {entry.replaced}, but its old key isn't proven dead" for entry in old]
    if due:
        lines.append(f'To replace it, tell your AI: "Replace my {names[0]}."')
        return Notice(TITLE, lines, names)
    lines.append(f'Delete the old one at its service, then tell your AI: "Finish replacing my {names[0]}."')
    return Notice(OLD_TITLE, lines, names)


def run(vault: Vault, today: date, notify: Callable[[str, list[str]], None]) -> Notice | None:
    """Show today's notice, once. Returns it, or None when there is nothing
    to show or it was already shown today."""
    record = vault.paths.root / FILE
    before = state.read(record)
    if before.get("last_notice") == today.isoformat():
        return None
    entries = list(vault.load_meta().entries.values())
    due = expiry.due_report(entries, today)
    said = before.get(OLD_KEYS)
    old = old_report(entries, said if isinstance(said, dict) else {}, today)
    notice = build(due, old)
    if notice is None:
        return None
    notify(notice.title, notice.lines)
    # Marked only after it was shown, so a warning is never lost unseen.
    vault.mark_warned({item.name: list(item.fired) for item in due if item.fired})

    def shown(data: dict) -> None:
        data["last_notice"] = today.isoformat()
        mentioned = data.get(OLD_KEYS)
        data[OLD_KEYS] = {**(mentioned if isinstance(mentioned, dict) else {}),
                          **{entry.name: today.isoformat() for entry in old}}

    state.update(record, shown)
    return notice
