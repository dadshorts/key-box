"""Key Box's colors, fonts and sizes, read from `data/tokens.json` (BRAND.md).

That file is the one source. Window code asks for a token by name (`ink`,
`odd`) and never writes a color itself (BRAND-01). Nothing here needs a
display, so it is tested on any machine.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any

MODES = ("light", "dark", "contrast_theme")

# Font jobs in tokens.json: words (Segoe UI Variable Text), title (Display
# Semibold), exact and exact_strong (Cascadia Mono, for key names, folders and
# commands).
FONT_JOBS = ("words", "title", "exact", "exact_strong")

# What each part of the approval window is painted with: (text or shape token,
# background token, size class). "text" needs 4.5:1, "large" (24 px and up)
# and "shape" need 3:1 (WCAG 2.2 AA, BRAND.md "Contrast").
_EVERYDAY = {
    "sentence": ("soft", "paper", "text"),
    "sentence_fact": ("ink", "paper", "text"),
    "card": ("ink", "paper", "shape"),
    "card_text": ("paper", "ink", "large"),
    "command": ("ink", "paper", "text"),
    "footer": ("soft", "wash", "text"),
}
_ODD = {
    **_EVERYDAY,
    "bar": ("odd", "paper", "shape"),
    "heading": ("ink", "paper", "large"),
    "card": ("odd", "paper", "shape"),
    "card_text": ("on_odd", "odd", "large"),
    "label": ("soft", "paper", "text"),
    "value": ("ink", "paper", "text"),
    "note": ("ink", "paper", "text"),
    "ask": ("ink", "paper", "text"),
    "word": ("odd", "paper", "large"),
    "field": ("ink", "paper", "text"),
    "field_edge": ("edge", "paper", "shape"),
    "mismatch": ("ink", "paper", "text"),
}


@lru_cache(maxsize=1)
def tokens() -> dict[str, Any]:
    text = resources.files("keybox").joinpath("data/tokens.json").read_text(encoding="utf-8")
    return json.loads(text)


def colors(mode: str) -> dict[str, str]:
    """Token name -> Tk color for "light", "dark" or "contrast_theme"."""
    if mode not in MODES:
        raise ValueError(f"unknown color mode {mode!r}")
    return dict(tokens()["color"][mode])


def paint(kind: str) -> dict[str, tuple[str, str, str]]:
    """Window part -> (color token, background token, size class).

    The everyday moment has no `odd` anywhere: magenta means "look closely"
    and nothing else (BRAND "The accent rule").
    """
    return dict(_ODD if kind == "odd" else _EVERYDAY)


def font_candidates(job: str) -> list[str]:
    """The Tk family for a job, then its named fallback (never a silent Arial)."""
    font = tokens()["font"][job]
    return [font["tk"], font["tk_fallback"]]


def choose_family(candidates: list[str], installed: set[str] | list[str]) -> str | None:
    """First candidate this PC has, compared without regard to case, or None."""
    have = {name.casefold(): name for name in installed}
    for name in candidates:
        if name.casefold() in have:
            return have[name.casefold()]
    return None


def px(size: str, scale: float) -> int:
    """A tokens.json size as Tk wants it: negative pixels, times the display scale."""
    return -round(tokens()["size_px"][size][0] * scale)


def _luminance(color: str) -> float:
    value = color.lstrip("#")
    channels = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first: str, second: str) -> float:
    """WCAG contrast ratio of two #rrggbb colors."""
    a, b = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (a + 0.05) / (b + 0.05)


MINIMUM = {"text": 4.5, "large": 3.0, "shape": 3.0}
