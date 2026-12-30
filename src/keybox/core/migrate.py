"""Move values out of existing `.env` files into the box (SPEC 3.4 `migrate`).

Order of work, chosen so that a failure half way never loses a value:

1. the values go into the box (one atomic save),
2. each original file is kept as an ENCRYPTED backup in the box folder
   (outside every repo; opened only with an owner gesture, by `migrate --undo`),
3. each file is rewritten with `keybox:` pointers.

Values never leave the PC, are never printed, and migrate leaves no plaintext
copy behind.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable

from keybox import errors
from keybox.core import crypto, expiry, guard, naming, pointers
from keybox.core.vault import Change, Entry, Vault, atomic_write

# A name looks secret when one of its words is one of these (whole words, so
# KEYBOARD_LAYOUT and MONKEY_MODE are not caught by "KEY").
_SECRET_WORDS = {
    "KEY", "KEYS", "APIKEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "PWD", "PASS",
    "CREDENTIAL", "CREDENTIALS", "AUTH", "PRIVATE", "DSN", "COOKIE", "SESSION", "SALT",
}
_PLAIN_VALUES = {"true", "false", "yes", "no", "on", "off", "none", "null"}
_URL_WITH_LOGIN = re.compile(r"^[a-z][a-z0-9+.\-]*://[^/\s:@]+:[^/\s@]+@", re.I)


@dataclass
class Source:
    path: Path
    raw: bytes  # the file exactly as it was read; this is what gets backed up
    text: str
    encoding: str


@dataclass
class Item:
    path: Path
    pair: pointers.Pair
    secret: bool  # move it into the box?
    key_name: str  # the name it will have in the box
    note: str = ""


@dataclass
class Outcome:
    moved: int = 0
    lines: list[str] = field(default_factory=list)


def read_file(path: Path) -> Source:
    if not path.is_file():
        raise errors.error(f"no file at {path}.", "check the path.")
    raw = path.read_bytes()
    text, encoding = pointers.decode(raw, path)
    return Source(path, raw, text, encoding)


def _words(name: str) -> set[str]:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    return {word for word in re.split(r"[^A-Za-z0-9]+", spaced.upper()) if word}


def looks_secret(name: str, value: str) -> bool:
    """A first guess only. The owner sees the plan and can flip any line."""
    if not value or value.lower() in _PLAIN_VALUES or (value.isdigit() and len(value) < 6):
        return False  # a switch or a small number, whatever it is called
    if _words(name) & _SECRET_WORDS or _URL_WITH_LOGIN.match(value):
        return True
    # long and random-looking: letters and digits mixed, no spaces
    return (
        len(value) >= 24
        and not re.search(r"\s", value)
        and bool(re.search(r"[A-Za-z]", value))
        and bool(re.search(r"\d", value))
    )


def _holds_secret(comment: str) -> bool:
    """A commented-out NAME=value, or a long random-looking word."""
    old = re.match(r"[#\s]*(?:export\s+)?([A-Za-z_][\w.\-]*)\s*[=:]\s*(\S{8,})$", comment)
    if old and not old[2].strip("\"'").startswith(pointers.POINTER_PREFIX) and looks_secret(old[1], old[2]):
        return True
    return any(looks_secret("", word) and "://" not in word for word in re.split(r"[\s=\"'`]+", comment)
               if not word.startswith(pointers.POINTER_PREFIX)) or any(
        _URL_WITH_LOGIN.match(word) for word in re.split(r"[\s=\"'`]+", comment))


def look_at(source: Source) -> list[int]:
    """Lines where a key may still sit after migrate: what the reader couldn't
    follow, and comments that seem to hold one. Never moved, never called clean."""
    hidden = [number for number, comment in pointers.comments(source.text) if _holds_secret(comment)]
    return sorted({*pointers.not_understood(source.text), *hidden})


def guess_kind(name: str, value: str) -> str:
    upper = name.upper()
    if _URL_WITH_LOGIN.match(value) or re.search(r"URL|URI(?!T)|DSN", upper):
        return "db_url"
    if re.search(r"PWD|(?<!COM)(?<!BY)PASS(?!PORT)", upper):
        return "password"
    if "TOKEN" in upper:
        return "token"
    if re.search(r"KEY|SECRET", upper):
        return "api_key"
    return "other"


def _box_name(env_name: str, folder: str) -> str | None:
    return env_name if naming.is_valid(env_name) else naming.suggest(env_name, prefix=folder)


def plan_file(source: Source) -> list[Item]:
    folder = source.path.resolve().parent.name
    items: list[Item] = []
    unclear = set(pointers.not_understood(source.text))
    for pair in pointers.parse(source.text):
        if pair.line_no in unclear:
            continue  # moving the half that was read would leave the other half behind
        if not pair.value or pair.value.startswith(pointers.POINTER_PREFIX):
            continue
        name = _box_name(pair.name, folder)
        if name is None:
            items.append(Item(source.path, pair, False, "", "  (no usable name)"))
            continue
        note = "" if name == pair.name else "  (renamed to fit the naming rule)"
        items.append(Item(source.path, pair, looks_secret(pair.name, pair.value), name, note))
    return items


def flip(item: Item) -> None:
    if item.key_name:
        item.secret = not item.secret


class _Taken:
    """Values already under a name: in the box (decrypted only when a name
    clashes, never shown) or added earlier in this same migrate."""

    def __init__(self, vault: Vault, data_key: bytes, in_box: set[str]) -> None:
        self._vault, self._data_key, self._in_box = vault, data_key, in_box
        self._known: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        if name not in self._known and name in self._in_box:
            self._known[name] = self._vault.decrypt(self._data_key, [name])[name]
        return self._known.get(name)

    def add(self, name: str, value: str) -> None:
        self._known[name] = value


def _free_name(wanted: str, value: str, taken: _Taken, folder: str) -> str:
    """A box name for this value: reuse an identical one, sidestep a different one."""
    if taken.get(wanted) in (None, value):
        return wanted
    return own_name(wanted, folder, lambda name: taken.get(name) not in (None, value))


def own_name(wanted: str, folder: str, used: Callable[[str], bool]) -> str:
    """The box name of a project's own key: SHOP_KEY in two-shop is TWO_SHOP_SHOP_KEY."""
    base = naming.suggest(f"{folder}_{wanted}") or wanted
    candidate, n = base, 2
    while used(candidate):
        candidate, n = f"{base}_{n}", n + 1
    return candidate


def _only_if_new(entry: Entry, value: str) -> Change:
    def build(existing: Entry | None) -> Entry:
        if existing is not None:  # something else added this name a moment ago
            raise errors.error(
                f"{entry.name} was added to the box while migrate was running.",
                "run migrate again.",
            )
        return entry

    return (entry.name, value, build)


def apply(vault: Vault, data_key: bytes, files: list[Source], chosen: list[Item], today: date) -> Outcome:
    outcome = Outcome()
    meta, sealed = vault.load_all()
    taken = _Taken(vault, data_key, set(meta.entries))
    new: list[Change] = []
    for item in chosen:
        folder = item.path.resolve().parent.name
        name = _free_name(item.key_name, item.pair.value, taken, folder)
        if name != item.key_name:
            outcome.lines.append(
                f"  {item.pair.name} in {item.path}: {item.key_name} already holds a different "
                f"value, so this one is stored as {name}."
            )
            item.key_name = name
        if pointers.is_public_build_name(item.pair.name):
            outcome.lines.append(
                f"  WARNING: {item.pair.name} looks like a secret, but a name starting like that "
                "gets baked into a public website build. If the value is secret, rename the "
                "variable in your code; if it is meant to be public, it does not belong in the box "
                f"(keybox migrate --undo {item.path})."
            )
        if taken.get(name) is None:
            entry = Entry(
                name=name, added=today, kind=guess_kind(item.pair.name, item.pair.value),
                replace_by=expiry.default_replace_by(today),
                notes=f"migrated from {item.path.name}",
                replace_soon=True,  # WORK-06: it sat in a plain file
            )
            new.append(_only_if_new(entry, item.pair.value))
            taken.add(name, item.pair.value)
            if entry.kind in guard.UNINDEXED_KINDS:
                outcome.lines.append(
                    f"  note: {name} is a password, so it is not covered by the git guard "
                    "(output masking still applies). If it is really an API key: "
                    f"keybox edit {name} --kind api_key"
                )
            elif len(item.pair.value) >= guard.MIN_GUARD_LEN and not guard.indexable(
                entry.kind, item.pair.value
            ):
                outcome.lines.append(
                    f"  note: {name} is too short or too simple to fingerprint safely, or in too "
                    "many pieces or lines to find, so it is not covered by the git guard (output masking still applies)."
                )
        if len(item.pair.value) < 8:
            outcome.lines.append(
                f"  note: {name} is under 8 characters, so it cannot be scrubbed from output "
                "or caught by the git guard."
            )
    if new:
        vault.put(data_key, new)  # 1. values are safe in the box before any file changes

    backups = vault.paths.migrate_backups
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for number, source in enumerate(files):
        mine = {item.pair.start: item.key_name for item in chosen if item.path == source.path}
        if not mine:
            continue
        original = str(source.path.resolve())
        backups.mkdir(parents=True, exist_ok=True)
        record = {
            "format": 1,
            "path": original,
            **crypto.encrypt_blob(  # 2. the original file, encrypted with the box's key
                data_key, crypto.backup_aad(sealed.vault_id, original), source.raw
            ),
        }
        atomic_write(backups / f"{stamp}-{number}.kbxbak", json.dumps(record).encode("utf-8"))
        rewritten = pointers.rewrite(source.text, mine)
        try:
            atomic_write(source.path, rewritten.encode(source.encoding))  # 3. pointers only
        except OSError as exc:
            raise errors.error(
                f"could not rewrite {source.path} ({exc.strerror or exc}). Its values are "
                "already safe in the box.",
                "close any program that has the file open, then run migrate again.",
            ) from exc
        outcome.moved += len(mine)
    return outcome


def _backup_target(backup: Path) -> str | None:
    try:
        return str(json.loads(backup.read_text(encoding="utf-8"))["path"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def pending_backups(vault: Vault, only: list[Path] | None = None) -> list[Path]:
    """Backup files, oldest first. `only` limits them to these original files."""
    folder = vault.paths.migrate_backups
    found = sorted(folder.glob("*.kbxbak")) if folder.is_dir() else []
    if only:
        wanted = {str(path.resolve()) for path in only}
        found = [backup for backup in found if _backup_target(backup) in wanted]
    return found


def backup_targets(vault: Vault, only: list[Path] | None = None) -> list[str]:
    """The files `undo` would write, without opening anything."""
    targets = {_backup_target(backup) for backup in pending_backups(vault, only)}
    return sorted(target for target in targets if target)


def undo(vault: Vault, data_key: bytes, only: list[Path] | None = None) -> list[str]:
    """Put backed-up files back as they were. Returns the paths that were restored."""
    sealed = vault.load_sealed()
    restored: list[str] = []
    for backup in reversed(pending_backups(vault, only)):  # newest first: the oldest copy wins
        try:
            record = json.loads(backup.read_text(encoding="utf-8"))
            original = str(record["path"])
            data = crypto.decrypt_blob(
                data_key, crypto.backup_aad(sealed.vault_id, original), record
            )
        except (ValueError, KeyError, TypeError, crypto.WrongKey) as exc:
            raise errors.error(
                f"backup {backup.name} cannot be read. "
                + (f"Already put back: {', '.join(restored)}." if restored else "No file was put back."),
                "keybox migrate --undo PATH for each other file; its values are still in the box.",
            ) from exc
        atomic_write(Path(original), data)
        backup.unlink()
        restored.append(original)
    _tidy(vault)
    return restored


def delete_backups(vault: Vault, only: list[Path] | None = None) -> None:
    for backup in pending_backups(vault, only):
        backup.unlink()
    _tidy(vault)


def _tidy(vault: Vault) -> None:
    folder = vault.paths.migrate_backups
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
