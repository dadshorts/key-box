"""Naming convention for keys (SPEC 3.2)."""

from __future__ import annotations

import re

NAME_RE = re.compile(r"^[A-Z][A-Z0-9]*(_[A-Z0-9]+)+$")


def is_valid(name: str) -> bool:
    return bool(NAME_RE.fullmatch(name))


def suggest(raw: str, prefix: str | None = None) -> str | None:
    """Best-effort fixed version of a bad name, or None if nothing usable is left.

    `prefix` (for example a project folder name) is used when the name has only
    one part, so `TOKEN` in the folder `travel` becomes `TRAVEL_TOKEN`.
    """
    parts = _parts(raw)
    if not parts:
        return None
    if len(parts) == 1:
        lead = _parts(prefix or "")
        parts = lead + parts if lead else parts + ["KEY"]
    if parts[0][0].isdigit():
        parts = ["KEY"] + parts
    candidate = "_".join(parts)
    return candidate if is_valid(candidate) else None


def _parts(raw: str) -> list[str]:
    # split camelCase, then anything that is not a letter or digit
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", raw)
    return [p for p in re.split(r"[^A-Za-z0-9]+", spaced.upper()) if p]
