"""The six recovery words, and the own-phrase option (decision 2, SEC-07).

Key Box picks six words from the EFF large word list (7,776 words, shipped in
`keybox/data`, never fetched) with `secrets`, which draws from the same
operating-system random source as Key Box's encryption keys (`os.urandom`).
Six words from 7,776 is about 77.5 bits.

Word list: EFF, CC BY 3.0 US (see `keybox/data/NOTICE.txt`).

This module never writes anything: no file, no log, no clipboard, no print.
The picked words live in a `RecoveryWords` object whose `str()` and `repr()`
hide them and which `json` refuses to encode, so a slip like logging the
object or putting it in `--json` output shows nothing. Only `reveal()` gives
the words, for Key Box's own window and for building the recovery wrap.
"""

from __future__ import annotations

import hmac
import secrets
from functools import lru_cache
from importlib import resources

from keybox.core import crypto

WORD_COUNT = 6
LIST_SIZE = 7776


@lru_cache(maxsize=1)
def word_list() -> tuple[str, ...]:
    """The 7,776 words, in list order. Each line is `11111<TAB>abacus`."""
    text = resources.files("keybox").joinpath("data/eff_large_wordlist.txt").read_text("utf-8")
    words = tuple(line.split("\t")[1].strip() for line in text.splitlines() if line.strip())
    if len(words) != LIST_SIZE or len(set(words)) != LIST_SIZE:
        raise RuntimeError("the built-in word list is damaged; reinstall Key Box")
    return words


class RecoveryWords:
    """Six picked words. Hidden unless `reveal()` is called."""

    __slots__ = ("_words",)

    def __init__(self, words: tuple[str, ...]) -> None:
        self._words = words

    def reveal(self) -> tuple[str, ...]:
        return self._words

    def phrase(self) -> str:
        """The words as the recovery passphrase: lower case, one space apart."""
        return " ".join(self._words)

    def __repr__(self) -> str:
        return f"<RecoveryWords: {len(self._words)} words, hidden>"

    __str__ = __repr__

    def __format__(self, spec: str) -> str:
        return repr(self)

    def __reduce__(self):  # no pickling to a file or across processes
        raise TypeError("recovery words cannot be saved")


def pick() -> RecoveryWords:
    words = word_list()
    return RecoveryWords(tuple(secrets.choice(words) for _ in range(WORD_COUNT)))


def canonical(typed: str) -> str:
    """What the person typed, the way it is compared and used as a passphrase:
    lower case, words one space apart. A comma between words counts as a
    space. Dashes are kept: four words on the list have one (t-shirt)."""
    return " ".join(crypto.normalize_passphrase(typed.replace(",", " ")).lower().split())


def check_back(words: RecoveryWords, typed: str) -> bool:
    """True when the person typed back all six words in order. False means
    show the words again."""
    return hmac.compare_digest(canonical(typed).encode("utf-8"), words.phrase().encode("utf-8"))


def own_phrase_problem(first: str, second: str) -> str | None:
    """None when the own phrase is fine; otherwise the one line to show."""
    if len(crypto.normalize_passphrase(first)) < crypto.MIN_PASSPHRASE_LEN:
        return f"That phrase is too short. It needs {crypto.MIN_PASSPHRASE_LEN} characters or more."
    if not hmac.compare_digest(
        crypto.normalize_passphrase(first).encode("utf-8"),
        crypto.normalize_passphrase(second).encode("utf-8"),
    ):
        return "The two phrases don't match. Type it twice again."
    return None
