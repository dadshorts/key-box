"""The box on disk (SPEC 3.1).

Three small JSON files live in the data folder:

* ``meta.json``  names, kinds and dates. Not secret, so `list` and the
                 unattended daily `check` work without Windows Hello.
* ``vault.kbx``  the wrapped data key (twice) and one AES-GCM ciphertext per
                 value. Nothing in it is readable without an owner gesture.
* ``guard.idx``  salted SHA-256 hashes of full values, for the git guard.

Every read-modify-write holds the OS lock ``.lock``. Writes are atomic (temp
file + rename). Each save that changes ``vault.kbx`` first copies all three
files to ``*.bak``; `restore` puts that set back.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Iterable

from keybox import errors
from keybox.core import crypto, guard
from keybox.platform.filelock import FileLock

FORMAT = 1
KINDS = ("api_key", "password", "token", "db_url", "other")


def normalize_folder(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def now_stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# --- data model -------------------------------------------------------------


@dataclass
class Entry:
    name: str
    added: date
    kind: str = "other"
    expires: date | None = None
    replace_by: date | None = None
    last_used: str | None = None
    notes: str = ""
    warned: list[int] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)
    # folder -> the programs approved there with this key (S4). An empty list: the key
    # was added from that project, which counts as its first time, so the first
    # program is welcome. No list (a box from before this): every program is new.
    programs: dict[str, list[str]] = field(default_factory=dict)
    guarded: bool = True  # has a fingerprint in guard.idx (see guard.indexable)
    # 1.3: which built-in service tests it, and what Key Box knows (no value,
    # never written to `--json` except as plain words). Empty on 1.2 boxes.
    service: str = ""  # an id from services.SERVICES, "" for one Key Box doesn't know
    # No last four here: they are part of the value, so they live only inside
    # the encrypted box and are worked out after the yes (repair 3).
    # "works", "not tested" (test at next use), "not sure" (the service wouldn't
    # say; asked again once a day at use), "refused" or "can't check"
    tested: str = ""
    unsure_on: date | None = None  # the last day the service wouldn't say
    replaced: date | None = None  # the day a replace saved the new key
    # "" none kept; "kept" (waiting for the delete), "still works", "not sure";
    # or keychange.TOLD_OLD: erased on your word, never proven
    old_state: str = ""
    old_dead: date | None = None  # the day Key Box proved the old key dead
    was: dict[str, Any] = field(default_factory=dict)  # what a replace reset, for going back
    went_back: date | None = None  # the day a replace was undone; cleared by the next one
    watch: str = ""  # sha256 of the one-time token the old-key watcher must show
    # WORK-06: moved in from a plain file by migrate (the side door), so it may
    # have been seen; cleared when the key is replaced
    replace_soon: bool = False

    def new_program(self, folder: str, program: str) -> bool:
        met = self.programs.get(normalize_folder(folder))
        return met is None or (bool(met) and normalize_folder(program) not in met)

    def to_json(self) -> dict[str, Any]:
        more: dict[str, Any] = {
            "programs": self.programs,
            "service": self.service, "tested": self.tested,
            "unsure_on": self.unsure_on.isoformat() if self.unsure_on else "",
            "replaced": self.replaced.isoformat() if self.replaced else "",
            "old_state": self.old_state,
            "old_dead": self.old_dead.isoformat() if self.old_dead else "", "watch": self.watch,
            "replace_soon": self.replace_soon, "was": self.was,
            "went_back": self.went_back.isoformat() if self.went_back else "",
        }
        return {**self._base_json(), **{k: v for k, v in more.items() if v}}

    def _base_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "expires": self.expires.isoformat() if self.expires else None,
            "replace_by": self.replace_by.isoformat() if self.replace_by else None,
            "added": self.added.isoformat(),
            "last_used": self.last_used,
            "notes": self.notes,
            "warned": sorted(self.warned, reverse=True),
            "folders": list(self.folders),
            "guarded": self.guarded,
        }

    @classmethod
    def from_json(cls, name: str, raw: dict[str, Any]) -> "Entry":
        def opt_date(key: str) -> date | None:
            return date.fromisoformat(raw[key]) if raw.get(key) else None

        return cls(
            name=name,
            added=date.fromisoformat(raw["added"]),
            kind=str(raw.get("kind", "other")),
            expires=opt_date("expires"),
            replace_by=opt_date("replace_by"),
            last_used=raw.get("last_used"),
            notes=str(raw.get("notes", "")),
            warned=[int(t) for t in raw.get("warned", [])],
            folders=[str(f) for f in raw.get("folders", [])],
            programs={str(f): [str(p) for p in met] for f, met in raw.get("programs", {}).items()},
            # boxes from before 1.2 have no such field: there, every kind but
            # password was fingerprinted
            guarded=bool(raw.get("guarded", str(raw.get("kind", "other")) not in guard.UNINDEXED_KINDS)),
            service=str(raw.get("service", "")),
            tested=str(raw.get("tested", "")),
            unsure_on=opt_date("unsure_on"),
            replaced=opt_date("replaced"),
            old_state=str(raw.get("old_state", "")),
            old_dead=opt_date("old_dead"),
            was=dict(raw["was"]) if isinstance(raw.get("was"), dict) else {},
            went_back=opt_date("went_back"),
            watch=str(raw.get("watch", "")),
            replace_soon=bool(raw.get("replace_soon", False)),
        )


@dataclass
class Meta:
    vault_id: str
    created: str
    entries: dict[str, Entry] = field(default_factory=dict)
    # folder -> what the terminal or AI app brought along there when the person
    # said yes (runner.mark), so only something new gets the look-closely window
    seen: dict[str, list[str]] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        out = {
            "format": FORMAT,
            "vault_id": self.vault_id,
            "created": self.created,
            "entries": {n: e.to_json() for n, e in sorted(self.entries.items())},
        }
        return {**out, "seen": self.seen} if self.seen else out


@dataclass
class Sealed:
    """Contents of vault.kbx. `hello` is None when Windows Hello is off."""

    vault_id: str
    recovery: dict[str, Any]
    hello: dict[str, Any] | None = None
    entries: dict[str, dict[str, str]] = field(default_factory=dict)
    # 1.3: an old key kept during a replace, under the same name (so going back
    # to it is a move, no unlock), until the service refuses it
    retired: dict[str, dict[str, str]] = field(default_factory=dict)
    settings: dict[str, str] | None = None  # protective settings, encrypted (core.settings)

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "format": FORMAT,
            "vault_id": self.vault_id,
            "wraps": {"hello": self.hello, "recovery": self.recovery},
            "entries": dict(sorted(self.entries.items())),
        }
        if self.retired:
            out["retired"] = dict(sorted(self.retired.items()))
        if self.settings is not None:
            out["settings"] = self.settings
        return out


# (name, value, build): see Vault.put
Change = tuple[str, str, Callable[[Entry | None], Entry]]


def _settings_aad(vault_id: str) -> bytes:
    return b"|".join([b"keybox/v1/settings", vault_id.encode("utf-8")])


# --- wraps ------------------------------------------------------------------


def make_recovery_wrap(vault_id: str, data_key: bytes, passphrase: str) -> dict[str, Any]:
    salt = crypto.random_bytes(crypto.SALT_LEN)
    n, r, p = crypto.SCRYPT_N, crypto.SCRYPT_R, crypto.SCRYPT_P
    key = crypto.recovery_wrapping_key(passphrase, salt, n, r, p)
    wrap = crypto.wrap_key(key, data_key, crypto.recovery_wrap_aad(vault_id))
    return {"kdf": "scrypt", "n": n, "r": r, "p": p, "salt": crypto.b64e(salt), **wrap}


def make_hello_wrap(
    vault_id: str, data_key: bytes, credential: str, challenge: bytes, signature: bytes
) -> dict[str, Any]:
    salt = crypto.random_bytes(crypto.SALT_LEN)
    key = crypto.hello_wrapping_key(signature, salt, vault_id)
    wrap = crypto.wrap_key(key, data_key, crypto.hello_wrap_aad(vault_id))
    return {
        "credential": credential,
        "challenge": crypto.b64e(challenge),
        "salt": crypto.b64e(salt),
        **wrap,
    }


def data_key_from_passphrase(sealed: Sealed, passphrase: str) -> bytes:
    """Raises crypto.WrongKey if the passphrase is wrong."""
    w = sealed.recovery
    try:
        key = crypto.recovery_wrapping_key(
            passphrase, crypto.b64d(w["salt"]), int(w["n"]), int(w["r"]), int(w["p"])
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise errors.damaged("recovery wrap unreadable") from exc
    return crypto.unwrap_key(key, w, crypto.recovery_wrap_aad(sealed.vault_id))


def data_key_from_signature(sealed: Sealed, signature: bytes | bytearray) -> bytes:
    """Raises crypto.WrongKey if the signature does not match enrollment."""
    w = sealed.hello
    if w is None:
        raise crypto.WrongKey("no hello wrap")
    key = crypto.hello_wrapping_key(signature, crypto.b64d(w["salt"]), sealed.vault_id)
    try:
        return crypto.unwrap_key(key, w, crypto.hello_wrap_aad(sealed.vault_id))
    finally:
        crypto.wipe(key)


# --- files ------------------------------------------------------------------


@dataclass(frozen=True)
class Paths:
    root: Path

    @property
    def meta(self) -> Path:
        return self.root / "meta.json"

    @property
    def vault(self) -> Path:
        return self.root / "vault.kbx"

    @property
    def guard(self) -> Path:
        return self.root / "guard.idx"

    @property
    def lock(self) -> Path:
        return self.root / ".lock"

    @property
    def approve_lock(self) -> Path:
        """Held while an approval window is open, so only one can exist at a time."""
        return self.root / "approve.lock"

    @property
    def audit(self) -> Path:
        return self.root / "audit.log"

    @property
    def migrate_backups(self) -> Path:
        return self.root / "migrate-backup"


def _bak(path: Path) -> Path:
    return path.with_name(path.name + ".bak")


def _replace(src: Path, dst: Path) -> None:
    # On Windows a scanner or another reader can hold the target for a moment.
    for attempt in range(10):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05)


def atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}-{secrets.token_hex(4)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        _replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _dump(obj: dict[str, Any]) -> bytes:
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _read(path: Path) -> bytes:
    for attempt in range(10):
        try:
            return path.read_bytes()
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05)
    raise AssertionError("unreachable")


def _parse_meta(raw: bytes) -> Meta:
    try:
        obj = json.loads(raw.decode("utf-8"))
        if obj["format"] != FORMAT:
            raise ValueError("unknown format")
        entries = {n: Entry.from_json(n, e) for n, e in obj["entries"].items()}
        seen = {str(f): [str(m) for m in marks] for f, marks in obj.get("seen", {}).items()}
        return Meta(vault_id=str(obj["vault_id"]), created=str(obj["created"]), entries=entries, seen=seen)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise errors.damaged("meta.json unreadable") from exc


def _parse_sealed(raw: bytes) -> Sealed:
    try:
        obj = json.loads(raw.decode("utf-8"))
        if obj["format"] != FORMAT:
            raise ValueError("unknown format")
        wraps = obj["wraps"]
        recovery = wraps["recovery"]
        for key in ("n", "r", "p", "salt", "nonce", "wrapped"):
            recovery[key]
        hello = wraps.get("hello")
        if hello is not None:
            for key in ("credential", "challenge", "salt", "nonce", "wrapped"):
                hello[key]
        entries = obj["entries"]
        retired = obj.get("retired", {})
        settings = obj.get("settings")
        for blob in [*entries.values(), *retired.values(), *([settings] if settings else [])]:
            blob["nonce"], blob["ct"]
        return Sealed(
            vault_id=str(obj["vault_id"]), recovery=recovery, hello=hello, entries=dict(entries),
            retired=dict(retired), settings=settings,
        )
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise errors.damaged("vault.kbx unreadable") from exc


def _parse_guard(raw: bytes) -> dict[str, Any]:
    try:
        index = json.loads(raw.decode("utf-8"))
        crypto.b64d(index["salt"])
        if not isinstance(index["hashes"], dict):
            raise ValueError("hashes")
        return index
    except (ValueError, KeyError, TypeError) as exc:
        raise errors.damaged("guard.idx unreadable") from exc


OLD = " (old)"  # guard.idx name for an old key kept during a replace
SET_ASIDE = " (set aside)"  # guard.idx name for a key of a box set aside by start over




def _keep_hash(name: str, meta: Meta, retired: dict[str, Any]) -> bool:
    """Which fingerprints guard.idx keeps: guarded keys, and old keys still kept
    (an old key works until the service refuses it, so the git guard watches it)."""
    if name.endswith(OLD):
        return name[: -len(OLD)] in retired
    if name.endswith(SET_ASIDE):  # decided in the 1.3 build: the git guard keeps watching
        return True  # the old keys, which work until deleted and can't be proven dead
    return name in meta.entries and meta.entries[name].guarded


def _index_value(index: dict[str, Any], entry: Entry, value: str) -> None:
    """Give the git guard this value's fingerprint, unless it must not have one:
    a password, or anything short or simple enough to be guessed from a fast
    hash (guard.indexable). The entry remembers which it was."""
    entry.guarded = guard.set_value(index, entry.name, value, entry.kind)


class Vault:
    def __init__(self, root: Path) -> None:
        self.paths = Paths(Path(root))

    # -- basics --

    def exists(self) -> bool:
        return self.paths.meta.exists() or self.paths.vault.exists()

    def lock(self) -> FileLock:
        return FileLock(self.paths.lock)

    def load_meta(self) -> Meta:
        if not self.exists():
            raise errors.no_vault()
        if not self.paths.meta.exists():
            raise errors.damaged("meta.json is missing")
        return _parse_meta(_read(self.paths.meta))

    def load_sealed(self) -> Sealed:
        if not self.exists():
            raise errors.no_vault()
        if not self.paths.vault.exists():
            raise errors.damaged("vault.kbx is missing")
        return _parse_sealed(_read(self.paths.vault))

    def load_guard(self) -> dict[str, Any]:
        if not self.paths.guard.exists():
            return guard.new_index()
        return _parse_guard(_read(self.paths.guard))

    def load_all(self) -> tuple[Meta, Sealed]:
        """Both files, checked against each other."""
        meta, sealed = self.load_meta(), self.load_sealed()
        if meta.vault_id != sealed.vault_id:
            raise errors.damaged("meta.json and vault.kbx are from different boxes")
        missing = sorted(set(meta.entries) - set(sealed.entries))
        if missing:
            raise errors.damaged(f"value for {missing[0]} is missing")
        return meta, sealed

    # -- saving --

    def _backup(self) -> None:
        for live in (self.paths.vault, self.paths.meta, self.paths.guard):
            if live.exists():
                tmp = live.with_name(live.name + ".bak.tmp")
                shutil.copyfile(live, tmp)
                _replace(tmp, _bak(live))

    def _save_all(
        self, meta: Meta, sealed: Sealed, index: dict[str, Any], *, meta_first: bool = False
    ) -> None:
        """Structural save: back up the current set, then write all three files.

        Order keeps "every name in meta.json has a value in vault.kbx" true at
        every instant: values land before names when adding, names go before
        values when removing (`meta_first`).
        """
        sealed.entries = {n: b for n, b in sealed.entries.items() if n in meta.entries}
        sealed.retired = {n: b for n, b in sealed.retired.items() if n in meta.entries}
        index["hashes"] = {
            n: h for n, h in index["hashes"].items() if _keep_hash(n, meta, sealed.retired)
        }
        self._backup()
        self._forget_in_backup(meta)
        writes = [
            (self.paths.vault, _dump(sealed.to_json())),
            (self.paths.guard, _dump(index)),
        ]
        meta_write = (self.paths.meta, _dump(meta.to_json()))
        for path, data in ([meta_write] + writes) if meta_first else (writes + [meta_write]):
            atomic_write(path, data)

    def _forget_in_backup(self, meta: Meta) -> None:
        """A fingerprint that was dropped on purpose must not live on in guard.idx.bak."""
        backup = _bak(self.paths.guard)
        if not backup.exists():
            return
        try:
            index = _parse_guard(_read(backup))
        except errors.KeyboxError:
            return
        dropped = [n for n in index["hashes"] if n in meta.entries and not meta.entries[n].guarded]
        if dropped:
            for name in dropped:
                del index["hashes"][name]
            atomic_write(backup, _dump(index))

    def _save_meta(self, meta: Meta) -> None:
        """Dates and usage only. No backup: vault.kbx did not change."""
        atomic_write(self.paths.meta, _dump(meta.to_json()))

    def drop_plain_last4(self) -> None:
        """Repair 3: boxes written before it kept each key's last four
        characters in plain meta.json (and its .bak). Take them out on open.
        A box with none (1.2.1 never had them) is left untouched."""
        files = (self.paths.meta, _bak(self.paths.meta))

        def has_fours(path: Path) -> bool:
            try:
                return b'last4"' in _read(path)
            except OSError:
                return False

        if not any(has_fours(path) for path in files):
            return  # the usual case: no lock taken, so a running command never slows this one
        with self.lock():
            for path in files:
                try:
                    obj = json.loads(_read(path).decode("utf-8"))
                    entries = obj["entries"].values()
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    continue  # missing or damaged: the command itself reports it
                found = [e for e in entries if isinstance(e, dict) and ({"last4", "old_last4"} & e.keys())]
                for raw in found:
                    raw.pop("last4", None)
                    raw.pop("old_last4", None)
                if found:
                    atomic_write(path, _dump(obj))

    # -- operations (each takes the lock for its whole read-modify-write) --

    def create(
        self, vault_id: str, recovery: dict[str, Any], hello: dict[str, Any] | None,
        index: dict[str, Any] | None = None,
    ) -> None:
        """A new, empty box. `index`: a guard index to start from (start over
        keeps the old keys' fingerprints)."""
        self.paths.root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.paths.root, 0o700)
        except OSError:
            pass
        with self.lock():
            if self.exists():
                raise errors.error(
                    f"a vault already exists in {self.paths.root}.", "keybox list"
                )
            meta = Meta(vault_id=vault_id, created=date.today().isoformat())
            sealed = Sealed(vault_id=vault_id, recovery=recovery, hello=hello)
            self._save_all(meta, sealed, index or guard.new_index())

    def set_hello_wrap(self, hello: dict[str, Any] | None) -> None:
        with self.lock():
            meta, sealed = self.load_all()
            sealed.hello = hello
            self._save_all(meta, sealed, self.load_guard())

    def rekey(self, old_key: bytes, new_key: bytes, recovery: dict[str, Any], hello: dict[str, Any]) -> None:
        """A new data key for the same box, with new paper words (start over while
        Hello works). Everything in the folder that the old data key opened is
        encrypted again, and the .bak set is replaced: no copy here opens with
        the lost words. Read in full first, so a damaged value changes nothing."""
        with self.lock():
            meta, sealed = self.load_all()
            box = sealed.vault_id

            def again(name: str, blob: dict[str, str]) -> dict[str, str]:
                return crypto.encrypt_value(new_key, box, name, crypto.decrypt_value(old_key, box, name, blob))

            def blob_again(aad: bytes, blob: dict[str, str]) -> dict[str, str]:
                return crypto.encrypt_blob(new_key, aad, crypto.decrypt_blob(old_key, aad, blob))

            backups = []
            try:
                sealed.entries = {n: again(n, b) for n, b in sealed.entries.items()}
                sealed.retired = {n: again(n, b) for n, b in sealed.retired.items()}
                if sealed.settings is not None:
                    sealed.settings = blob_again(_settings_aad(box), sealed.settings)
                for path in self.paths.migrate_backups.glob("*.kbxbak"):
                    record = json.loads(_read(path).decode("utf-8"))
                    record.update(blob_again(crypto.backup_aad(box, str(record["path"])), record))
                    backups.append((path, record))
            except (crypto.WrongKey, ValueError, KeyError, TypeError) as exc:
                raise errors.damaged("something in the box does not decrypt") from exc
            sealed.recovery, sealed.hello = recovery, hello
            self._save_all(meta, sealed, self.load_guard())
            for path, record in backups:
                atomic_write(path, json.dumps(record).encode("utf-8"))
            self._backup()  # the .bak set made just now still had the old lock

    def put(self, data_key: bytes, changes: list[Change]) -> None:
        """Add or replace entries with their values, in one save.

        Each change is (name, value, build). `build` gets the entry as it is on
        disk right now (or None) and returns the entry to store, so the whole
        read-modify-write happens under the lock and a concurrent `run` or
        `check` cannot lose its update.
        """
        with self.lock():
            meta, sealed = self.load_all()
            index = self.load_guard()
            for name, value, build in changes:
                entry = build(meta.entries.get(name))
                if entry.name != name:
                    raise ValueError("entry name mismatch")
                sealed.entries[name] = crypto.encrypt_value(data_key, sealed.vault_id, name, value)
                _index_value(index, entry, value)
                meta.entries[name] = entry
            self._save_all(meta, sealed, index)

    def remove(self, name: str, *, scrub_backup: bool = False) -> None:
        """Take a key out. `scrub_backup` also takes its encrypted copy out of
        vault.kbx.bak, for a key proven dead or forgotten on purpose."""
        with self.lock():
            meta, sealed = self.load_all()
            if name not in meta.entries:
                raise errors.unknown_key(name)
            del meta.entries[name]
            self._save_all(meta, sealed, self.load_guard(), meta_first=True)
            if scrub_backup:
                self._scrub_backup(name, "all")

    # -- 1.3: replace keeps the old key until it is proven dead --

    def swap_in(self, data_key: bytes, name: str, value: str,
                build: Callable[[Entry], Entry]) -> None:
        """Save a new value for `name` and keep the current one as its old key."""
        with self.lock():
            meta, sealed = self.load_all()
            if name not in meta.entries:
                raise errors.unknown_key(name)
            if name in sealed.retired:
                raise errors.error(f"{name} still has an old key waiting to be proven dead.",
                                   f"keybox replace {name}")
            index = self.load_guard()
            sealed.retired[name] = sealed.entries[name]
            if name in index["hashes"]:
                index["hashes"][name + OLD] = index["hashes"][name]
            entry = build(meta.entries[name])
            sealed.entries[name] = crypto.encrypt_value(data_key, sealed.vault_id, name, value)
            _index_value(index, entry, value)
            meta.entries[name] = entry
            self._save_all(meta, sealed, index)

    def back_to_old(self, name: str, build: Callable[[Entry], Entry]) -> None:
        """The new key was refused: put the old one back. A move, no unlock."""
        with self.lock():
            meta, sealed = self.load_all()
            if name not in sealed.retired:
                raise errors.error(f"{name} has no old key to go back to.")
            index = self.load_guard()
            sealed.entries[name] = sealed.retired.pop(name)
            old_hash = index["hashes"].pop(name + OLD, None)
            if old_hash is None:
                index["hashes"].pop(name, None)
            else:
                index["hashes"][name] = old_hash
            meta.entries[name] = build(meta.entries[name])
            self._save_all(meta, sealed, index)
            self._scrub_backup(name, "back")  # the new key is dead: no copy anywhere

    def erase_old(self, name: str, build: Callable[[Entry], Entry]) -> None:
        """The old key is proven dead: erase Key Box's copy, here and in the backup."""
        with self.lock():
            meta, sealed = self.load_all()
            index = self.load_guard()
            sealed.retired.pop(name, None)
            index["hashes"].pop(name + OLD, None)
            if name in meta.entries:
                meta.entries[name] = build(meta.entries[name])
            self._save_all(meta, sealed, index)
            self._scrub_backup(name, "old")

    def update_entry(self, name: str, build: Callable[[Entry], Entry]) -> None:
        """Change what Key Box knows about a key (no value): meta.json only."""
        with self.lock():
            meta = self.load_meta()
            if name in meta.entries:
                meta.entries[name] = build(meta.entries[name])
                self._save_meta(meta)

    def decrypt_old(self, data_key: bytes | bytearray, name: str) -> str:
        sealed = self.load_sealed()
        try:
            return crypto.decrypt_value(data_key, sealed.vault_id, name, sealed.retired[name])
        except (crypto.WrongKey, ValueError, KeyError) as exc:
            raise errors.damaged(f"the old value for {name} does not decrypt") from exc

    def _scrub_backup(self, name: str, how: str) -> None:
        """Make vault.kbx.bak (and meta.json.bak) agree, so an erased key has no
        copy left and `restore` still works. `how`: "old" drops the old key,
        "back" puts the old key where the dead new one was, "all" drops the key."""
        backup = _bak(self.paths.vault)
        try:
            old = _parse_sealed(_read(backup))
        except (OSError, errors.KeyboxError):
            return
        kept = old.retired.pop(name, None)
        if how == "back" and kept is not None:
            old.entries[name] = kept
        if how == "all":
            old.entries.pop(name, None)
            try:
                meta = _parse_meta(_read(_bak(self.paths.meta)))
                meta.entries.pop(name, None)
                atomic_write(_bak(self.paths.meta), _dump(meta.to_json()))
            except (OSError, errors.KeyboxError):
                pass
            try:
                index = _parse_guard(_read(_bak(self.paths.guard)))
                index["hashes"].pop(name, None)
                atomic_write(_bak(self.paths.guard), _dump(index))
            except (OSError, errors.KeyboxError):
                pass
        atomic_write(backup, _dump(old.to_json()))

    # -- 1.3: protective settings live encrypted in the box --

    def read_settings(self, data_key: bytes | bytearray) -> dict[str, Any]:
        sealed = self.load_sealed()
        if sealed.settings is None:
            return {}
        try:
            raw = crypto.decrypt_blob(data_key, _settings_aad(sealed.vault_id), sealed.settings)
            data = json.loads(raw.decode("utf-8"))
        except (crypto.WrongKey, ValueError, KeyError):
            return {}  # unreadable means the safe values
        return data if isinstance(data, dict) else {}

    def write_settings(self, data_key: bytes, data: dict[str, Any]) -> None:
        with self.lock():
            meta, sealed = self.load_all()
            raw = json.dumps(data, sort_keys=True).encode("utf-8")
            sealed.settings = crypto.encrypt_blob(data_key, _settings_aad(sealed.vault_id), raw)
            self._save_all(meta, sealed, self.load_guard())

    def decrypt(self, data_key: bytes | bytearray, names: list[str]) -> dict[str, str]:
        """Decrypt only the named values (SPEC 3.1: `run` opens only what it was asked for)."""
        meta, sealed = self.load_all()
        out: dict[str, str] = {}
        for name in names:
            if name not in meta.entries:
                raise errors.unknown_key(name)
            try:
                out[name] = crypto.decrypt_value(
                    data_key, sealed.vault_id, name, sealed.entries[name]
                )
            except (crypto.WrongKey, ValueError, KeyError) as exc:
                raise errors.damaged(f"value for {name} does not decrypt") from exc
        return out

    def record_use(
        self, values: dict[str, str], folder: str, also: dict[str, list[str]] | None = None,
        program: str = "", brought: Iterable[str] = (),
    ) -> None:
        """After an approved run: stamp last-used, remember the folders, the program and what the
        terminal brought along, and make sure the git guard knows these values.

        `also` gives more folders per key (the folders of the env files that
        asked for it). guard.idx can always be rebuilt from the values, so if it
        was lost, damaged or left behind by a restore, it heals here, key by
        key, the next time each key is used.
        """
        with self.lock():
            meta = self.load_meta()
            stamp = now_stamp()
            for name in values:
                entry = meta.entries.get(name)
                if entry is None:
                    continue
                entry.last_used = stamp
                for used in [folder, *(also or {}).get(name, [])]:
                    used = normalize_folder(used)
                    if used not in entry.folders:
                        entry.folders.append(used)
                if program:
                    met = entry.programs.setdefault(normalize_folder(folder), [])
                    if normalize_folder(program) not in met:
                        met.append(normalize_folder(program))
            if brought:
                here = normalize_folder(folder)
                meta.seen[here] = sorted({*meta.seen.get(here, []), *brought})

            try:
                index = self.load_guard()
            except errors.KeyboxError:
                index = guard.new_index()
            before = dict(index["hashes"])
            for name, value in values.items():
                if name in meta.entries:
                    _index_value(index, meta.entries[name], value)
            for entry in meta.entries.values():
                if entry.kind in guard.UNINDEXED_KINDS:
                    entry.guarded = False
            try:
                retired = self.load_sealed().retired
            except errors.KeyboxError:
                retired = {}
            index["hashes"] = {
                n: h for n, h in index["hashes"].items() if _keep_hash(n, meta, retired)
            }
            self._save_meta(meta)
            if index["hashes"] != before or not self.paths.guard.exists():
                atomic_write(self.paths.guard, _dump(index))
            self._forget_in_backup(meta)

    def welcome(self, names: Iterable[str], folder: str, brought: Iterable[str]) -> None:
        """A key added from inside a project may be used there (decision 5), so its
        first run is an everyday one: the folder, its first program and what the
        AI app brought along all count as met."""
        here = normalize_folder(folder)
        with self.lock():
            meta = self.load_meta()
            for name in names:
                entry = meta.entries[name]
                if here not in entry.folders:
                    entry.folders.append(here)
                    entry.programs.setdefault(here, [])  # empty: see Entry.new_program
            meta.seen[here] = sorted({*meta.seen.get(here, []), *brought})
            self._save_meta(meta)

    def mark_warned(self, fired: dict[str, list[int]]) -> None:
        if not fired:
            return
        with self.lock():
            meta = self.load_meta()
            for name, thresholds in fired.items():
                entry = meta.entries.get(name)
                if entry is not None:
                    entry.warned = sorted(set(entry.warned) | set(thresholds), reverse=True)
            self._save_meta(meta)

    # -- restore --

    def has_backup(self) -> bool:
        return _bak(self.paths.vault).exists() and _bak(self.paths.meta).exists()

    def compare_backup(self) -> tuple[list[str], list[str], list[str]]:
        """Names a restore would bring back, lose, and put on an earlier value."""
        def values(path: Path) -> dict[str, Any]:
            try:
                return _parse_sealed(_read(path)).entries
            except (OSError, errors.KeyboxError):
                return {}

        live, kept = values(self.paths.vault), values(_bak(self.paths.vault))
        return (sorted(set(kept) - set(live)), sorted(set(live) - set(kept)),
                sorted(n for n in set(live) & set(kept) if live[n] != kept[n]))

    def restore(self) -> int:
        """Put the .bak set back. Returns the number of keys in the restored box.

        The settings stay as they are now: going back to an earlier "off" would
        switch a protection off without Windows Hello. If the live box can't be
        read they go back to their safe values.
        """
        with self.lock():
            if not self.has_backup():
                raise errors.error("no backup to restore from.", "nothing was changed.")
            broken = errors.error("the backup is damaged too.", "nothing was changed.")
            try:
                meta = _parse_meta(_read(_bak(self.paths.meta)))
                sealed = _parse_sealed(_read(_bak(self.paths.vault)))
            except errors.KeyboxError as exc:
                raise broken from exc
            if meta.vault_id != sealed.vault_id or set(meta.entries) - set(sealed.entries):
                raise broken
            try:
                live = self.load_sealed()
                sealed.settings = live.settings if live.vault_id == sealed.vault_id else None
            except (OSError, errors.KeyboxError):
                sealed.settings = None
            atomic_write(self.paths.vault, _dump(sealed.to_json()))
            guard_bak = _bak(self.paths.guard)
            try:
                _parse_guard(_read(guard_bak))
                atomic_write(self.paths.guard, _read(guard_bak))
            except (OSError, errors.KeyboxError):
                pass  # keep the current index; it heals as keys are used (see record_use)
            atomic_write(self.paths.meta, _read(_bak(self.paths.meta)))
            return len(meta.entries)
