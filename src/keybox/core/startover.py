"""Start over (WORK-11, so-k1 to so-k6).

For when the paper with the six words is lost.

* so-k1 Try Windows Hello first. If it opens the box, nothing is lost:
  `new_words()` gives the same box a new lock and a new set of words.
* so-k3 If Hello was reset too, `start_over()` sets the old box aside in
  `set-aside/<time>/` (deletes nothing) and builds an empty one with new
  words and a new Hello lock. The old words, if the paper turns up, still
  open the set-aside box.
* so-k4 `old_list()` reads the old box's list: names, dates and project
  folders. Never a value; it cannot, the values are locked.
* so-k5 `readd()` saves each new key under its old name, so the projects'
  pointers keep working.
* so-k6 Key Box can't read an old key, so it can't prove it dead.
  `told_me_deleted()` logs your word for it: "you told me".

Hello is reached through callbacks (`sign`, `hello_wrap`), so this module
never opens a prompt itself.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

from keybox import errors
from keybox.core import audit, crypto, expiry
from keybox.core.vault import (
    SET_ASIDE as SET_ASIDE_MARK, Entry, Sealed, Vault, data_key_from_signature, make_hello_wrap,
    make_recovery_wrap,
)
from keybox.core.words import RecoveryWords
from keybox.platform.base import HelloError

SET_ASIDE = "set-aside"
TOLD_ME = "you told me"
# Everything that belongs to the old box. audit.log stays: it is the history.
_BOX_PARTS = (
    "vault.kbx", "meta.json", "guard.idx",
    "vault.kbx.bak", "meta.json.bak", "guard.idx.bak",
    "migrate-backup",
)


@dataclass(frozen=True)
class OldKey:
    """One line of the old list. There is no field for a value."""

    name: str
    kind: str
    added: date
    replace_by: date | None
    expires: date | None
    folders: tuple[str, ...]
    guarded: bool = True  # does the git guard watch its value?


def open_with_hello(sealed: Sealed, sign: Callable[[str, bytes], bytes]) -> bytes | None:
    """so-k1: the box's data key if Windows Hello still opens it, else None.

    None covers a reset and a cancel alike (Windows can't tell them apart for
    us), so the caller asks the person before anything is set aside.
    """
    if sealed.hello is None:
        return None
    try:
        signature = sign(sealed.hello["credential"], crypto.b64d(sealed.hello["challenge"]))
        return data_key_from_signature(sealed, signature)
    except (HelloError, crypto.WrongKey):
        return None


def _phrase(words: RecoveryWords | str) -> str:
    """Six picked words, or the person's own phrase (12+ characters)."""
    return words.phrase() if isinstance(words, RecoveryWords) else words


def new_words(vault: Vault, data_key: bytes, signature: bytes, words: RecoveryWords | str) -> None:
    """Case A: Hello works, the paper is lost. Same box, same keys, new words.
    The box gets a new data key too: the lost words plus an old copy of the box
    give the old one, which must not open what is saved from now on. That old
    copy itself still opens with the lost words; nothing can change that."""
    sealed = vault.load_sealed()
    hello = sealed.hello
    assert hello is not None  # `signature` opened it
    fresh = crypto.new_data_key()
    vault.rekey(data_key, fresh, make_recovery_wrap(sealed.vault_id, fresh, _phrase(words)),
                make_hello_wrap(sealed.vault_id, fresh, hello["credential"], crypto.b64d(hello["challenge"]),
                                signature))


def set_aside(vault: Vault) -> Path:
    """so-k3: move the old box into its own folder. Nothing is deleted."""
    with vault.lock():
        if not vault.exists():
            raise errors.no_vault()
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
        target = vault.paths.root / SET_ASIDE / stamp
        while target.exists():
            target = target.with_name(f"{stamp}-{secrets.token_hex(2)}")
        target.mkdir(parents=True)
        for part in _BOX_PARTS:
            source = vault.paths.root / part
            if source.exists():
                os.replace(source, target / part)
        return target


def old_list(aside: Path) -> list[OldKey]:
    """so-k4: names, dates and folders from the set-aside box's meta.json."""
    meta = Vault(aside).load_meta()
    return [
        OldKey(e.name, e.kind, e.added, e.replace_by, e.expires, tuple(e.folders), e.guarded)
        for e in sorted(meta.entries.values(), key=lambda e: e.name)
    ]


def start_over(
    vault: Vault, words: RecoveryWords | str, hello_wrap: Callable[[str, bytes], dict[str, Any]]
) -> tuple[bytes, Path, list[OldKey]]:
    """Case B: Hello was reset and the paper is lost.

    The new Hello lock is made first (so-w3), so if Windows Hello fails here
    the old box is still in place. Returns the new box's data key, the
    set-aside folder and the old list.

    The git guard keeps the old keys' fingerprints, as "NAME (set aside)"
    (decided in the build): those keys still work at their services until
    you delete them, and Key Box can't read them to prove they're dead.
    """
    vault_id = secrets.token_hex(8)
    data_key = crypto.new_data_key()
    hello = hello_wrap(vault_id, data_key)
    recovery = make_recovery_wrap(vault_id, data_key, _phrase(words))
    old_index = vault.load_guard()
    index = {**old_index, "hashes": {
        (name if name.endswith(SET_ASIDE_MARK) else name + SET_ASIDE_MARK): digest
        for name, digest in old_index.get("hashes", {}).items()
    }}
    aside = set_aside(vault)
    vault.create(vault_id, recovery, hello, index)
    return data_key, aside, old_list(aside)


def latest_old(data_dir: Path, name: str) -> OldKey | None:
    """so-k5: this name in the most recent set-aside box, if there is one,
    so a key added again under its old name keeps its old projects."""
    root = Path(data_dir) / SET_ASIDE
    if not root.is_dir():
        return None
    for folder in sorted((p for p in root.iterdir() if p.is_dir()), reverse=True):
        try:
            found = {old.name: old for old in old_list(folder)}
        except errors.KeyboxError:
            continue
        return found.get(name)
    return None


def not_added_again(vault: Vault) -> list[OldKey]:
    """The to-do list after a start over, for `keybox list`: the newest
    set-aside box's keys that the box doesn't have again yet."""
    root = vault.paths.root / SET_ASIDE
    have = vault.load_meta().entries
    for folder in sorted((p for p in root.iterdir() if p.is_dir()), reverse=True) if root.is_dir() else []:
        try:
            return [old for old in old_list(folder) if old.name not in have]
        except errors.KeyboxError:
            continue
    return []


def readd(vault: Vault, data_key: bytes, old: OldKey, value: str, today: date) -> None:
    """so-k5: the new key, tested by the add flow, saved under the old name
    with the old folders. Its dates start today."""

    def build(_existing: Entry | None) -> Entry:
        return Entry(
            name=old.name,
            added=today,
            kind=old.kind,
            replace_by=expiry.default_replace_by(today),
            folders=list(old.folders),
        )

    vault.put(data_key, [(old.name, value, build)])


def told_me_deleted(vault: Vault, name: str) -> None:
    """so-k6: the old key can't be tested, so the record says "you told me"."""
    audit.append(
        vault.paths.audit, vault.paths.lock,
        action="old-key-deleted", result="allowed", keys=[name], proof=TOLD_ME,
    )
