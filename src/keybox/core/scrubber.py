"""Output scrubbing (SPEC 3.6).

Any literal secret value of 8+ characters, plus its URL-encoded and base64
forms, is replaced with `****` in the child's output. Shorter values are left
alone so that a value like `true` does not mangle everything.

This is best-effort protection against accidents (wall W4). A program that
wants to leak a key it was given can always transform it first.
"""

from __future__ import annotations

import base64
import json
import re
import urllib.parse
from typing import Iterable

MIN_SCRUB_LEN = 8
MASK = b"****"
MASK_WIDE = "****".encode("utf-16-le")
_MAX_HELD = 64 * 1024  # longest stretch held back while waiting for a line end


def _base64_forms(raw: bytes) -> set[bytes]:
    """The secret as it shows up inside base64 text, wherever it sits.

    Base64 turns 3 bytes into 4 characters, so the characters a secret becomes
    depend on whether it starts 0, 1 or 2 bytes into a group, as in
    `Authorization: Basic base64("user:" + secret)`. For each of the three
    cases this takes the "stable core": the characters that depend on the
    secret alone, without the first and last character that also carry bits of
    whatever comes before or after it. Both alphabets (standard and URL-safe).
    """
    forms: set[bytes] = set()
    for encode in (base64.b64encode, base64.urlsafe_b64encode):
        whole = encode(raw)
        forms.add(whole)  # the secret alone, with and without padding
        forms.add(whole.rstrip(b"="))
        for lead in (0, 1, 2):
            text = encode(b"\0" * lead + raw).rstrip(b"=")
            core = text[(4 * lead + 2) // 3 :]  # drop characters shared with what comes before
            if (lead + len(raw)) % 3:
                core = core[:-1]  # drop the character shared with what comes after
            forms.add(core)
    return forms


def variants(value: str) -> set[bytes]:
    """Every byte form of one secret that gets masked. Empty for short values."""
    if len(value) < MIN_SCRUB_LEN:
        return set()
    raw = value.encode("utf-8")
    forms: set[bytes] = {raw}
    # each line of a multi-line secret (a PEM key prints line by line)
    forms.update(line.strip().encode("utf-8") for line in value.splitlines())
    # URL-encoded, strict and lenient, upper- and lower-case hex
    for quoted in (
        urllib.parse.quote(value, safe=""),
        urllib.parse.quote(value),
        urllib.parse.quote_plus(value, safe=""),
    ):
        forms.add(quoted.encode("ascii"))
        forms.add(re.sub(r"%[0-9A-F]{2}", lambda m: m.group(0).lower(), quoted).encode("ascii"))
    forms |= _base64_forms(raw)
    # as it appears inside a JSON string, also the way PHP, Go, PowerShell 5.1 and .NET write one
    for text in (json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1]):
        written = [text, text.replace("/", "\\/")]
        for signs, code in (("<>&", "\\u%04x"), ("<>&'", "\\u%04x"), ("<>&'+`", "\\u%04X")):
            written.append(re.sub(f"[{signs}]", lambda m, code=code: code % ord(m[0]), text))
        forms.update(form.encode("utf-8") for form in written)
    return {f for f in forms if len(f) >= MIN_SCRUB_LEN}


class Scrubber:
    def __init__(self, values: Iterable[str]) -> None:
        forms: set[bytes] = set()
        wide: set[bytes] = set()
        for value in values:
            forms |= variants(value)
            # the same text as UTF-16, which some Windows programs write to a pipe, whole and line by line
            wide |= {text.encode("utf-16-le", "surrogatepass")
                     for text in (value, *map(str.strip, value.splitlines())) if len(text) >= MIN_SCRUB_LEN}
        self._wide = wide - forms
        ordered = sorted(forms | wide, key=len, reverse=True)  # longest first
        self.max_len = len(ordered[0]) if ordered else 0
        self._pattern = re.compile(b"|".join(re.escape(f) for f in ordered)) if ordered else None

    def _mask(self, match: re.Match[bytes]) -> bytes:
        return MASK_WIDE if match.group(0) in self._wide else MASK

    def scrub(self, data: bytes) -> bytes:
        if self._pattern is None:
            return data
        return self._pattern.sub(self._mask, data)

    def scrub_text(self, text: str) -> str:
        return self.scrub(text.encode("utf-8", "surrogateescape")).decode(
            "utf-8", "surrogateescape"
        )

    def split_safe(self, data: bytes, cut: int) -> int:
        """Move `cut` forward so it does not fall inside a match."""
        if self._pattern is None:
            return cut
        for m in self._pattern.finditer(data):
            if m.start() >= cut:
                break
            if m.end() > cut:
                return m.end()
        return cut


class StreamScrubber:
    """Line-buffered scrubbing of a byte stream.

    Complete lines (ending in \\n or \\r) are scrubbed and released at once.
    A partial line is held until its end arrives, so a secret split across two
    reads is still caught.
    """

    def __init__(self, scrubber: Scrubber) -> None:
        self._scrubber = scrubber
        self._held = b""

    def feed(self, chunk: bytes) -> bytes:
        data = self._held + chunk
        cut = max(data.rfind(b"\n"), data.rfind(b"\r")) + 1
        if cut == 0 and len(data) > _MAX_HELD:
            # A huge line with no end in sight: release most of it, but keep
            # enough tail that a secret straddling the cut stays whole.
            cut = self._scrubber.split_safe(data, max(0, len(data) - self._scrubber.max_len))
        self._held = data[cut:]
        return self._scrubber.scrub(data[:cut])

    def flush(self) -> bytes:
        data, self._held = self._held, b""
        return self._scrubber.scrub(data)
