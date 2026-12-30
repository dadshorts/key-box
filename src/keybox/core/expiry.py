"""Dates and the 14 / 7 / 1 day warnings (SPEC 3.4 `check`, wall W7)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from keybox import errors
from keybox.core.vault import Entry

THRESHOLDS = (14, 7, 1)
DEFAULT_REPLACE_DAYS = 180


def parse_date(text: str, today: date | None = None) -> date:
    """`YYYY-MM-DD`, or `+90d` for "90 days from today"."""
    text = text.strip()
    relative = re.fullmatch(r"\+(\d{1,5})d", text)
    if relative:
        return (today or date.today()) + timedelta(days=int(relative.group(1)))
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise errors.error(
            f'bad date "{text}".', "use YYYY-MM-DD (like 2027-03-31) or +90d."
        ) from None


def default_replace_by(added: date) -> date:
    return added + timedelta(days=DEFAULT_REPLACE_DAYS)


def deadline(entry: Entry) -> tuple[date, str] | None:
    """The earlier of expires / replace_by, with a word for which one it is."""
    options = []
    if entry.expires:
        options.append((entry.expires, "expires"))
    if entry.replace_by:
        options.append((entry.replace_by, "replace by"))
    return min(options) if options else None


def days_left(entry: Entry, today: date) -> int | None:
    found = deadline(entry)
    return (found[0] - today).days if found else None


@dataclass(frozen=True)
class Due:
    name: str
    days: int
    which: str  # "expires" or "replace by"
    when: date
    fired: tuple[int, ...]  # thresholds crossed for the first time in this check

    def line(self) -> str:
        verb = "expires" if self.which == "expires" else "needs replacing"
        if self.days < 0:
            ago = -self.days
            past = "expired" if self.which == "expires" else "was due for replacing"
            return f"{self.name} {past} {ago} day{'s' if ago != 1 else ''} ago ({self.when})"
        if self.days == 0:
            return f"{self.name} {verb} TODAY ({self.when})"
        return f"{self.name} {verb} in {self.days} day{'s' if self.days != 1 else ''} ({self.when})"


def due_report(entries: list[Entry], today: date) -> list[Due]:
    """What the daily check should show.

    A key is listed when it has just crossed 14, 7 or 1 days (each threshold
    fires once per key, tracked in `warned`), and every time once it is due
    today or past due.
    """
    report: list[Due] = []
    for entry in entries:
        found = deadline(entry)
        if found is None:
            continue
        when, which = found
        left = (when - today).days
        fired = tuple(t for t in THRESHOLDS if left <= t and t not in entry.warned)
        if fired or left <= 0:
            report.append(Due(entry.name, left, which, when, fired))
    return sorted(report, key=lambda d: (d.days, d.name))
