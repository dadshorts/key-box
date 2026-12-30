"""`.env` files and `keybox:` pointers (SPEC 3.3).

A migrated `.env` keeps every name; secret values become pointers:

    OPENAI_API_KEY=keybox:OPENAI_API_KEY

The parser follows the common dotenv rules (optional `export`, single quotes
literal, double quotes with backslash escapes and possibly several lines,
`#` comments). Anything it does not recognise is kept byte for byte.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from keybox import errors
from keybox.core import naming

POINTER_PREFIX = "keybox:"

# Front-end build tools copy every variable whose name starts like this into
# the JavaScript they ship to browsers. A secret under such a name ends up on
# a public website. (Next.js, Vite, Create React App, Expo, Gatsby, Nuxt, Vue
# CLI, SvelteKit/Astro, Storybook.) This is the one list; everything asks here.
PUBLIC_BUILD_PREFIXES = (
    "NEXT_PUBLIC_", "VITE_", "REACT_APP_", "EXPO_PUBLIC_", "GATSBY_", "NUXT_PUBLIC_",
    "VUE_APP_", "PUBLIC_", "STORYBOOK_",
)


def is_public_build_name(env_name: str) -> bool:
    return env_name.upper().startswith(PUBLIC_BUILD_PREFIXES)

_PAIR = re.compile(r"([ \t]*(?:export[ \t]+)?)([A-Za-z_][A-Za-z0-9_.\-]*)([ \t]*=[ \t]*)")
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"', "'": "'", "$": "$"}


@dataclass(frozen=True)
class Pair:
    """One NAME=value assignment and where its value sits in the text."""

    name: str
    value: str  # decoded, as a dotenv loader would hand it to the program
    start: int  # value span in the text (quotes included)
    end: int
    line_no: int


def read_text(path: Path) -> tuple[str, str]:
    """Text and its encoding. Handles UTF-8, UTF-8 with BOM and UTF-16 with BOM."""
    return decode(path.read_bytes(), path)


def decode(raw: bytes, path: Path) -> tuple[str, str]:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16"), "utf-16"
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8"), "utf-8-sig"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        raise errors.error(
            f"{path} is not a UTF-8 text file.", "save it as UTF-8 and try again."
        ) from None


def parse(text: str) -> list[Pair]:
    return _read(text)[0]


# a NAME=value line inside a quoted value: a missing quote took it in
_SWALLOWED = re.compile(r"\n[ \t]*(?:export[ \t]+)?[A-Za-z_][A-Za-z0-9_.\-]*[ \t]*=[ \t]*[^\s=]")


def not_understood(text: str) -> list[int]:
    """Numbers of the lines `parse` could not fully read. A key may still sit
    there, so nobody may call the file clean."""
    return _read(text)[1]


def comments(text: str) -> list[tuple[int, str]]:
    """(line number, comment) for every comment, after a value or on its own."""
    return _read(text)[2]


def _read(text: str) -> tuple[list[Pair], list[int], list[tuple[int, str]]]:
    pairs: list[Pair] = []
    unclear: list[int] = []
    notes: list[tuple[int, str]] = []
    pos = 0
    line_no = 0
    while pos < len(text):
        line_no += 1
        eol = text.find("\n", pos)
        line_end = len(text) if eol == -1 else eol
        next_pos = line_end + 1
        m = _PAIR.match(text, pos, line_end)
        if m is None:
            line = text[pos:line_end].strip()
            if line.startswith("#"):
                notes.append((line_no, line))
            elif line and not re.fullmatch(r"export[ \t]+[A-Za-z_]\w*", line):
                unclear.append(line_no)
            pos = next_pos
            continue
        vstart = m.end()
        first_line = line_no
        quote = text[vstart] if vstart < line_end else ""
        if quote in ('"', "'"):
            close = _find_close(text, vstart + 1, quote)
            if close == -1:  # unterminated quote: leave the line alone
                unclear.append(line_no)
                pos = next_pos
                continue
            body = text[vstart + 1 : close]
            value = _unescape(body) if quote == '"' else body
            vend = close + 1
            line_no += text.count("\n", vstart, vend)
            eol = text.find("\n", vend)
            next_pos = len(text) if eol == -1 else eol + 1
            after = text[vend : len(text) if eol == -1 else eol].strip()
            if after.startswith("#"):
                notes.append((line_no, after))
            elif after or _SWALLOWED.search(body):
                unclear.append(first_line)
        else:
            segment = text[vstart:line_end].rstrip("\r")
            hash_at = re.search(r"\s#", segment)
            if hash_at:
                notes.append((line_no, segment[hash_at.start() :].strip()))
                segment = segment[: hash_at.start()]
            if quote == "`":  # some loaders read these as quotes, over several lines
                unclear.append(line_no)
            value = segment.rstrip()
            vend = vstart + len(value)
        pairs.append(Pair(m.group(2), value, vstart, vend, first_line))
        pos = next_pos
    return pairs, unclear, notes


def _find_close(text: str, start: int, quote: str) -> int:
    i = start
    while i < len(text):
        ch = text[i]
        if ch == "\\" and quote == '"':
            i += 2
            continue
        if ch == quote:
            return i
        i += 1
    return -1


def _unescape(body: str) -> str:
    return re.sub(r"\\(.)", lambda m: _ESCAPES.get(m.group(1), m.group(0)), body, flags=re.S)


def find_pointers(text: str) -> dict[str, str]:
    """Environment variable name -> key name, for every `keybox:` pointer."""
    found: dict[str, str] = {}
    for pair in parse(text):
        if not pair.value.startswith(POINTER_PREFIX):
            continue
        key = pair.value[len(POINTER_PREFIX) :]
        if not naming.is_valid(key):
            # never the text itself: it can be a key that a broken line left behind
            raise errors.KeyboxError(
                errors.EXIT_BAD_NAME, f"line {pair.line_no} of the env file doesn't point at a key name.",
                "the person fixes that line. It should read NAME=keybox:KEY_NAME and nothing more.")
        found[pair.name] = key
    return found


def rewrite(text: str, mapping: dict[int, str]) -> str:
    """Replace the value of chosen pairs with pointers.

    `mapping` is value-start offset (Pair.start) -> key name. Everything else in
    the file (comments, order, blank lines, line endings) stays as it is.
    """
    out: list[str] = []
    pos = 0
    for pair in sorted(parse(text), key=lambda p: p.start):
        if pair.start not in mapping:
            continue
        out.append(text[pos : pair.start])
        out.append(POINTER_PREFIX + mapping[pair.start])
        pos = pair.end
    out.append(text[pos:])
    return "".join(out)


# --- 1.3: Key Box writes and takes out pointer lines itself (amendment 2) ---
# The AI's keep-out rule stops it opening .env, so after the yes Key Box does
# it. Only whole `NAME=keybox:KEY` lines are added or taken out; every other
# byte of the file stays as it was.


def _write(path: Path, text: str, encoding: str) -> None:
    from keybox.core.vault import atomic_write

    data = text.encode("utf-16" if encoding == "utf-16" else encoding)
    atomic_write(path, data)


def add_pointer(path: Path, env_name: str, key: str, repoint: bool = False) -> str:
    """Add `env_name=keybox:key` to a .env file (made if missing).

    Returns "added", "already" (the pointer is there) or "taken" (that name
    already holds something else, maybe a loose key: left alone). `repoint`:
    a pointer to another key is turned to this one.
    """
    line = f"{env_name}={POINTER_PREFIX}{key}"
    if not path.exists():
        _write(path, line + "\n", "utf-8")
        return "added"
    text, encoding = read_text(path)
    for pair in parse(text):
        if pair.name == env_name:
            if repoint and pair.value.startswith(POINTER_PREFIX):
                _write(path, rewrite(text, {pair.start: key}), encoding)
                return "added"
            return "already" if pair.value == POINTER_PREFIX + key else "taken"
    newline = "\r\n" if "\r\n" in text else "\n"
    joiner = "" if not text or text.endswith("\n") else newline
    _write(path, text + joiner + line + newline, encoding)
    return "added"


def remove_pointers(path: Path, key: str) -> int:
    """Take every `NAME=keybox:key` line out of a .env file. Returns how many."""
    if not path.is_file():
        return 0
    text, encoding = read_text(path)
    spans = []
    for pair in parse(text):
        if pair.value == POINTER_PREFIX + key:
            start = text.rfind("\n", 0, pair.start) + 1
            end = text.find("\n", pair.end)
            spans.append((start, len(text) if end == -1 else end + 1))
    if not spans:
        return 0
    out, pos = [], 0
    for start, end in spans:
        out.append(text[pos:start])
        pos = end
    out.append(text[pos:])
    _write(path, "".join(out), encoding)
    return len(spans)


def points_at(path: Path, key: str) -> bool:
    """Does this .env file still point at `key`?"""
    if not path.is_file():
        return False
    try:
        text, _ = read_text(path)
    except errors.KeyboxError:
        return False
    return any(pair.value == POINTER_PREFIX + key for pair in parse(text))
