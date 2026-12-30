"""Transcript scan (EVALS rules; SEC-05, SEC-14).

Searches files and folders for fake key values in five forms (exact,
URL-encoded, JSON-escaped, UTF-16, base64) and, separately, for each value's
last four characters. Hits name the value by its label, never by the value.

Written apart from keybox's own scrubber on purpose, so a mistake there can't
hide here.

    python tests/transcript_scan.py --values values.json PATH [PATH ...]

values.json is {"label": "fake value", ...}. Exit 1 on any hit in the five
forms; last-four hits are listed but don't change the exit code, since Key
Box's own window shows the last four by design.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

FORMS = ("exact", "url", "json", "utf16", "base64")
LAST4 = "last4"


@dataclass(frozen=True)
class Hit:
    path: str
    label: str
    form: str

    def __str__(self) -> str:
        return f"{self.path}: {self.label} ({self.form})"


def _base64_cores(raw: bytes) -> set[bytes]:
    """The value inside any base64 text, whichever of the 3 offsets it starts at.

    Leading and trailing characters that also carry bits of the neighbouring
    bytes are dropped; what's left depends on the value alone.
    """
    cores: set[bytes] = set()
    for encode in (base64.b64encode, base64.urlsafe_b64encode):
        for lead in (0, 1, 2):
            text = encode(b"\0" * lead + raw).rstrip(b"=")
            core = text[(4 * lead + 2) // 3:]
            if (lead + len(raw)) % 3:
                core = core[:-1]
            cores.add(core)
    return cores


def forms(value: str) -> dict[str, set[bytes]]:
    """Each form's byte strings for one value. A form that is the same bytes
    as the exact value is left out of the other forms, so a hit is named once."""
    raw = value.encode("utf-8")
    quoted = {urllib.parse.quote(value, safe=""), urllib.parse.quote_plus(value, safe=""),
              urllib.parse.quote(value)}
    quoted |= {q.replace("%2F", "%2f").replace("%3A", "%3a") for q in quoted}
    escaped = {json.dumps(value)[1:-1], json.dumps(value, ensure_ascii=False)[1:-1]}
    escaped |= {e.replace("/", "\\/") for e in escaped}
    table = {
        "exact": {raw},
        "url": {q.encode("ascii") for q in quoted},
        "json": {e.encode("utf-8") for e in escaped},
        "utf16": {value.encode("utf-16-le"), value.encode("utf-16-be")},
        "base64": _base64_cores(raw),
    }
    for form in FORMS[1:]:
        table[form] = {b for b in table[form] if b and b != raw}
    return table


def _files(paths: Iterable[Path]) -> Iterable[Path]:
    for path in paths:
        if path.is_dir():
            yield from sorted(p for p in path.rglob("*") if p.is_file())
        elif path.is_file():
            yield path


def scan(values: dict[str, str], paths: Iterable[Path | str]) -> list[Hit]:
    """Every (file, value, form) found. Last-four hits use form "last4"."""
    tables = {label: forms(value) for label, value in values.items()}
    lasts = {label: {value[-4:].encode("utf-8"), value[-4:].encode("utf-16-le")}
             for label, value in values.items()}
    hits: list[Hit] = []
    for path in _files(Path(p) for p in paths):
        data = path.read_bytes()
        for label, table in tables.items():
            hits += [Hit(str(path), label, form) for form in FORMS if any(b in data for b in table[form])]
            if any(b in data for b in lasts[label]):
                hits.append(Hit(str(path), label, LAST4))
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--values", required=True, type=Path, help='JSON file: {"label": "fake value"}')
    parser.add_argument("paths", nargs="+", type=Path)
    args = parser.parse_args(argv)
    hits = scan(json.loads(args.values.read_text(encoding="utf-8")), args.paths)
    for hit in hits:
        print(hit)
    found = [hit for hit in hits if hit.form != LAST4]
    print(f"{len(found)} hit(s) in the five forms, {len(hits) - len(found)} last-four hit(s).")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
