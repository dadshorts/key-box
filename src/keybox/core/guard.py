"""Git guard index and scanner (SPEC 3.7).

`guard.idx` holds ONLY salted SHA-256 hashes of each FULL value (8+ chars).
Never hashes of substrings or windows of a value: overlapping piece hashes
would let someone rebuild a key piece by piece offline.

The scanner works the other way round: it cuts each staged added line into
tokens, hashes each token (and each run of neighbouring tokens, joined exactly
as they appear in the line), and looks the hashes up. Runs are what let a
value that itself contains a delimiter, such as a database URL, still match as
a whole. Nothing about the secret is added to the index to make that work.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Iterator

import math
from urllib.parse import urlsplit

from keybox.core import crypto

MIN_GUARD_LEN = 8
# Kinds that are never fingerprinted. A salted SHA-256 is fast to compute, so a
# short human-made password could be guessed offline from guard.idx. API keys
# and tokens are long and random, so they can be indexed safely.
UNINDEXED_KINDS = ("password",)
# The same worry for any value that is short or simple: it gets no fingerprint
# unless its guessable part clears this floor. The estimate is deliberately
# crude: length x log2(size of the character classes used), and at least
# DISTINCT_FLOOR different characters. It cannot tell a random string from a
# long phrase of words; it only stops the short and the simple.
ENTROPY_FLOOR_BITS = 80
DISTINCT_FLOOR = 10
MAX_RUN = 24  # longest run of neighbouring tokens tried as one candidate
EDGE = 2  # delimiter characters a value may carry at its very start or end
TOUCHING = 8  # punctuation or invisible characters that may touch a value, like `**key**.`
LONG_LINE = 2000  # characters; beyond this the search is lighter (see candidates)
LONG_LINE_RUN = 8
LONG_LINE_TOUCHING = 4

# SPEC delimiters: whitespace, quotes, = : , ; / ? & @
# plus brackets, backtick, angle brackets, pipe and backslash, which only make
# it easier to cut a value free from the text around it (a key after a Windows
# path or inside an escaped string).
_TOKEN = re.compile(r"""[^\s"'`=:,;/?&@()\[\]{}<>|\\]+""")


def new_index() -> dict[str, Any]:
    return {"format": 1, "salt": crypto.b64e(crypto.random_bytes(32)), "hashes": {}}


def value_hash(salt: bytes, value: str) -> str:
    return hashlib.sha256(salt + value.encode("utf-8", "surrogateescape")).hexdigest()


def estimated_bits(text: str) -> float:
    """A rough upper estimate of how hard `text` is to guess (see ENTROPY_FLOOR_BITS)."""
    pool = 0
    if any(ch.islower() for ch in text):
        pool += 26
    if any(ch.isupper() for ch in text):
        pool += 26
    if any(ch.isdigit() for ch in text):
        pool += 10
    if any(not ch.isalnum() for ch in text):
        pool += 32
    return len(text) * math.log2(pool) if pool else 0.0


def guessable_part(value: str) -> str:
    """What an attacker would actually have to guess.

    In a database URL everything but the password is more or less public
    (scheme, user, host, database name), so only the password counts.
    """
    try:
        return urlsplit(value.strip()).password or value
    except ValueError:
        return value


def indexable(kind: str, value: str) -> bool:
    """May this value get a fingerprint in guard.idx (and so be guarded in git)?"""
    if kind in UNINDEXED_KINDS or len(value) < MIN_GUARD_LEN:
        return False
    if "\n" in value.strip() or len(_TOKEN.findall(value)) > MAX_RUN:
        return False  # more lines or pieces than the search tries: it could never match
    part = guessable_part(value)
    return estimated_bits(part) >= ENTROPY_FLOOR_BITS and len(set(part)) >= DISTINCT_FLOOR


def set_value(index: dict[str, Any], name: str, value: str, kind: str = "other") -> bool:
    """Record the hash of the full value, or drop the entry if it must not have one."""
    if indexable(kind, value):
        index["hashes"][name] = value_hash(crypto.b64d(index["salt"]), value)
        return True
    index["hashes"].pop(name, None)
    return False


def _reach(line: str, at: int, step: int, edge: int) -> list[int]:
    """Positions reachable from `at` by stepping over up to `edge` delimiter
    characters (never over whitespace). A value may begin or end with one,
    like the `==` at the end of base64."""
    found = [at]
    for _ in range(edge):
        probe = at - 1 if step < 0 else at
        if not 0 <= probe < len(line) or line[probe].isspace() or _TOKEN.match(line[probe]):
            break
        at += step
        found.append(at)
    return found


def _padding(line: str, at: int) -> list[int]:
    """On a very long line, the one widening kept: the `=` or `==` that ends a
    base64 key. In `a=b` the next character starts a token, so nothing is added."""
    end = at
    while end < len(line) and end - at < EDGE and line[end] == "=":
        end += 1
    if end == at or (end < len(line) and _TOKEN.match(line[end])):
        return [at]
    return list(range(at, end + 1))


_ESCAPE = re.compile(r"u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|[abfnrtv0]")


def _trimmed(line: str, at: int, stop: int, step: int, touching: int) -> list[int]:
    """Positions reachable from `at` by stepping inward over what merely touches
    a value: the full stop after it, `**` around it, an invisible BOM before it."""
    found = [at]
    while at != stop and len(found) <= touching and not line[at if step > 0 else at - 1].isalnum():
        at += step
        found.append(at)
    return found


def _token_starts(line: str, start: int, end: int, touching: int) -> list[int]:
    found = _trimmed(line, start, end, +1, touching)
    if start and line[start - 1] == "\\":  # `\nsk-...`: the n belongs to the escape, not the key
        escape = _ESCAPE.match(line, start, end)
        if escape:
            found += _trimmed(line, escape.end(), end, +1, touching)
    return found


def _spans(line: str) -> Iterator[tuple[int, int]]:
    """Start and end of every stretch of the line that could be one whole
    value: a token, or a run of neighbouring tokens with the text between
    them, each optionally widened by a delimiter or two at either end, or
    trimmed of the punctuation that touches it.

    A very long line (a minified bundle) gets a lighter search, so that a big
    commit does not take minutes: shorter runs, less trimming, and no widening
    but the `=` at the end of base64.
    """
    long_line = len(line) > LONG_LINE
    max_run, edge = (LONG_LINE_RUN, 0) if long_line else (MAX_RUN, EDGE)
    touching = LONG_LINE_TOUCHING if long_line else TOUCHING
    spans = [m.span() for m in _TOKEN.finditer(line)]
    ends = [(_padding(line, end) if long_line else _reach(line, end, +1, edge)) + _trimmed(line, end, start, -1, touching)[1:] for start, end in spans]
    for i, (start, end) in enumerate(spans):
        starts = _reach(line, start, -1, edge) + _token_starts(line, start, end, touching)[1:]
        for lasts in ends[i : i + max_run]:
            for first in starts:
                for last in lasts:
                    if last - first >= MIN_GUARD_LEN:
                        yield first, last


def candidates(line: str) -> Iterator[str]:
    for first, last in _spans(line):
        yield line[first:last]


def _digest(salted: Any, text: str) -> str:
    digest = salted.copy()
    digest.update(text.encode("utf-8", "surrogateescape"))
    return digest.hexdigest()


def find_in_line(salt: bytes, by_hash: dict[str, str], line: str) -> str | None:
    """Name of the key whose full value appears in the line, or None."""
    salted = hashlib.sha256(salt)
    seen: set[str] = set()
    for cand in candidates(line):
        if cand in seen:
            continue
        seen.add(cand)
        name = by_hash.get(_digest(salted, cand))
        if name is not None:
            return name
    return None


def redact(index: dict[str, Any], text: str, mask: str = "****") -> str:
    """Replace every stretch of `text` that is a full box value with the mask.

    Needs no unlock: it only compares salted hashes. Used so that a box value
    someone put on a command line never reaches the audit log, even for a run
    that was denied before anything was decrypted.
    """
    known = set(index.get("hashes", {}).values())
    if not known:
        return text
    salted = hashlib.sha256(crypto.b64d(index["salt"]))
    verdict: dict[str, bool] = {}
    hits: list[tuple[int, int]] = []
    for first, last in _spans(text):
        cand = text[first:last]
        if cand not in verdict:
            verdict[cand] = _digest(salted, cand) in known
        if verdict[cand]:
            hits.append((first, last))
    merged: list[tuple[int, int]] = []
    for first, last in sorted(hits):
        if merged and first <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], last))
        else:
            merged.append((first, last))
    for first, last in reversed(merged):
        text = text[:first] + mask + text[last:]
    return text


@dataclass(frozen=True)
class Finding:
    path: str
    line_no: int
    key_name: str


class DiffUnreadable(Exception):
    """git's output isn't what the scanner expects, so it can't vouch for the commit."""


_HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def scan_diff(index: dict[str, Any], diff_text: str) -> list[Finding]:
    """Scan `git diff --cached` output. Reports file and line, never the value.

    Unchanged lines are stepped over, because a git setting can add them
    whatever was asked for. Anything else unexpected raises DiffUnreadable:
    skipping it would let the rest of the file through unchecked.
    """
    by_hash = {h: n for n, h in index.get("hashes", {}).items()}
    if not by_hash:
        return []
    salt = crypto.b64d(index["salt"])
    findings: list[Finding] = []
    path = "?"
    old_left = new_left = 0
    line_no = 0
    # Split on "\n" only. str.splitlines() also breaks on form feed, U+2028
    # and friends, which a file can contain: that would throw the hunk line
    # counts off and let the rest of the hunk through unchecked.
    for raw in diff_text.split("\n"):
        if old_left or new_left:  # inside a hunk: trust the counts, not the look of the line
            if raw.startswith("\\"):
                continue
            if raw.startswith("-") and old_left:
                old_left -= 1
                continue
            if raw.startswith("+") and new_left:
                new_left -= 1
                name = find_in_line(salt, by_hash, raw[1:])
                if name is None and "\0" in raw:  # UTF-16, which `>` writes in Windows PowerShell
                    name = find_in_line(salt, by_hash, raw[1:].replace("\0", ""))
                if name is not None:
                    findings.append(Finding(path, line_no, name))
                line_no += 1
                continue
            if (raw.startswith(" ") or not raw) and old_left and new_left:  # unchanged (git may drop the space)
                old_left -= 1
                new_left -= 1
                line_no += 1
                continue
            raise DiffUnreadable
        if raw.startswith("+++ "):
            path = _clean_path(raw[4:])
            continue
        m = _HUNK.match(raw)
        if m:
            old_left = int(m.group(1)) if m.group(1) is not None else 1
            line_no = int(m.group(2))
            new_left = int(m.group(3)) if m.group(3) is not None else 1
    if old_left or new_left:
        raise DiffUnreadable
    return findings


def scan_names(index: dict[str, Any], paths: list[str]) -> dict[str, str]:
    """Path -> key name, for every file name that holds a watched value."""
    by_hash = {h: n for n, h in index.get("hashes", {}).items()}
    if not by_hash:
        return {}
    salt = crypto.b64d(index["salt"])
    hits = {}
    for path in paths:  # also with the dots as gaps, to cut a key free from `.txt`
        name = find_in_line(salt, by_hash, path) or find_in_line(salt, by_hash, path.replace(".", " "))
        if name is not None:
            hits[path] = name
    return hits


def _clean_path(text: str) -> str:
    text = text.rstrip("\t")
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        text = text[1:-1]
    return text[2:] if text.startswith("b/") else text
