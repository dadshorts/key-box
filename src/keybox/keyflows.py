"""`keybox add`, `replace`, `remove` and `setting`: the 1.3 key flows (JOURNEY-SPEC flows 2, 4, 5).

Each one happens in Key Box's own window, which your AI may open (S5 as
narrowed, decision 12). You make the key at the service in your normal
browser, paste it into Key Box's window and approve with Windows Hello. The
AI hears one plain line: never the key, never its last four characters.

* add: paste, one yes, test first, save second (offline: saved "not tested",
  tested at its first use). Started from a project, it lets that project use
  the key and writes the pointer line itself (amendment 2).
* replace: one yes covers saving the new key, testing it, and testing the
  old one until it is dead, for these two keys and this swap only (SEC-03).
  The old key is kept until the service refuses it, then erased with the date.
  The wait for the delete runs in its own small Key Box process, so your AI
  can start your app (stop 5) meanwhile.
* remove: shows where the key is used; if something still uses it, "Replace
  it instead?". After the yes, Key Box tests the key until it is dead, then
  erases it and takes the pointer lines out. `--forget` drops it on this PC
  only: a warning, the name typed, then Hello.

The decisions live in `core.keychange`; the windows in
`platform.windows.keywindow`. The browser and screen tools of the AI are
paused (`core.pause`) for the whole change.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable

from keybox import cli, errors
from keybox.core import (audit, autoguard, crypto, expiry, guard, keychange, migrate, online, pause, pointers,
                         services, settings, startover)
from keybox.core.keychange import (ADD, CHECK, ERASE_OLD, FINISH, FORGET, GO_BACK, REMOVE, REPLACE, GuardAsk, KeyJob,
                                   Outcome)
from keybox.core.scrubber import Scrubber
from keybox.core.vault import Entry, Sealed, Vault, normalize_folder
from keybox.platform.base import ApprovalRequest, HelloError, HelloTimeout, KeyAsk, KeyResult, Platform

ENV_FILE = ".env"


# --- small helpers ----------------------------------------------------------------


def _service(name: str, chosen: str | None) -> services.Service | None:
    """The built-in service for a key. Only ids from the built-in list are
    taken, so no address can be slipped in (SEC-13)."""
    if chosen:
        found = services.find(chosen)
        if found is None:
            known = ", ".join(s.id for s in services.SERVICES)
            raise errors.error(f'Key Box has no built-in service "{chosen}", and takes no address.',
                               f"use one of: {known}. Leave it out for a service Key Box doesn't know.")
        return found
    return services.for_name(name)


def _project(folder: Path) -> str:
    """The project's name: the folder the AI is working in. A drive, the home folder,
    the big folders in it and Windows' own count only with a .env file or git there."""
    if (folder / ENV_FILE).exists() or (folder / ".git").exists():
        return folder.name
    home, windows = Path.home(), Path(os.environ.get("SYSTEMROOT") or folder / "none")
    shared = (folder in (home, *home.parents) or windows in (folder, *folder.parents)
              or folder.name.casefold() in ("desktop", "documents", "downloads"))
    return "" if shared else folder.name


def _request(plat: Platform, who: Any, args: argparse.Namespace, action: str, name: str) -> ApprovalRequest:
    return ApprovalRequest(
        agent=who.label, agent_detail=who.detail, keys=(KeyAsk(name, False),),
        command=cli._command_line(["keybox", *args.argv]), folder=os.getcwd(),
        notes=tuple(n for n in [plat.data_dir_note] if n), action=action,
    )


def _event(vault: Vault, who: Any, args: argparse.Namespace, action: str, name: str) -> dict[str, Any]:
    argv = ["keybox", *args.argv]
    return dict(action=action, agent=who.label, keys=[name], command=cli._loggable(vault, argv),
                folder=os.getcwd(), argv=argv)


def _log_line(vault: Vault, **event: Any) -> None:
    try:
        audit.append(vault.paths.audit, vault.paths.lock, **event)
    except OSError as exc:
        cli.err(f"keybox: warning: could not write the audit log ({exc.strerror or exc}).")


def _test(vault: Vault, service: services.Service, value: str, name: str, agent: str,
          which: str = "") -> str:
    """One key test, with its line in the audit log (SEC-14): never the value."""
    answer = online.check_key(service.id, value)
    _log_line(vault, action="test", result="allowed", agent=agent, keys=[name],
              command=f"key test with {service.name}", answer=answer, which=which)
    return answer


def _not_its_key(service: services.Service, entry: Entry, value: str) -> bool:
    """Is the service only a guess from the key's name, and does the key look
    like somebody else's? Then it's never sent there: the wrong service refusing
    it proves nothing, and Key Box would erase a key that still works."""
    return entry.service != service.id and not service.looks_right(value)


def _answered(entry: Entry, answer: str) -> None:
    """Put a test's answer in the key's record, exactly as the service gave it."""
    entry.tested = "refused" if answer == online.DEAD else answer
    entry.unsure_on = date.today() if answer == online.UNSURE else None


def test_untested(vault: Vault, values: dict[str, str], agent: str) -> None:
    """A key saved "not tested" (offline when it was added) is tested the
    first time it is used, and its record says what the service answered. A
    key the service won't speak for ("not sure") is asked about again at its
    next use, once a day at most, so it settles without you."""
    entries = vault.load_meta().entries
    for name, value in values.items():
        entry = entries.get(name)
        if entry is not None and entry.tested == "refused":
            cli.err(f"keybox: note: {name} was refused when Key Box last tested it. Next: keybox replace {name}")
        if entry is None or not (entry.tested == online.NOT_TESTED or (
                entry.tested == online.UNSURE and entry.unsure_on != date.today())):
            continue
        service = services.find(entry.service)
        if service is None:
            continue
        first_time = entry.tested == online.NOT_TESTED
        answer = _test(vault, service, value, name, agent)
        if answer == online.NOT_TESTED:
            if first_time:
                cli.err(f"keybox: note: {name} still isn't tested: no clear answer from {service.name}. "
                        "Key Box tries again the next time it's used.")
            continue

        def tested(current: Entry, answer: str = answer) -> Entry:
            _answered(current, answer)
            return current

        vault.update_entry(name, tested)
        if answer == online.UNSURE and first_time:
            cli.err(f"keybox: note: {service.name} answered, but won't say if {name} works: it may be limited, "
                    f"or blocked. If this command runs, the key is good. If not: keybox replace {name}")
        if answer == online.DEAD:
            cli.err(f"keybox: note: {service.name} refused {name}. Next: keybox replace {name}")


class _Pause:
    """Pause the AI's browser and screen tools for the whole key change (T12).
    Set before the window opens: the setting that could switch it off can only
    be read after the yes, so until then the safe value holds."""

    def __init__(self, plat: Platform) -> None:
        self.marker = pause.marker_path(plat.data_dir)
        self.own: Path | None = None  # this command's marker: never another's
        self.handed_on = False

    def __enter__(self) -> "_Pause":
        try:
            self.own = pause.start_key_change(self.marker)
        except OSError as exc:
            cli.err("keybox: note: Key Box couldn't pause your AI's browser and screen tools "
                    f"({exc.strerror or exc}). Next: the person keeps the AI out of the browser until this is done.")
        return self

    def setting_read(self, data_dir: Path, data_key: bytes | bytearray) -> None:
        if self.own and not settings.get(data_dir, "pause-ai-browser", data_key):
            pause.end_key_change(self.own)

    def __exit__(self, *exc: object) -> None:
        if self.own and not self.handed_on:
            pause.end_key_change(self.own)


def _window(plat: Platform, vault: Vault, sealed: Sealed, job: KeyJob, event: dict[str, Any],
            after_yes: Callable[[str | None, bytes], Outcome], refused: list[str]) -> KeyResult:
    """Key Box's own window, then Windows Hello, then `after_yes` with the box's key.

    A no, silence, a cancelled or failed Hello: nothing changes, and the AI is
    told which (exit 2, 9 or 5).
    """
    if sealed.hello is None:
        raise errors.hello_off()
    cli._log_ready(vault)
    credential = sealed.hello["credential"]
    challenge = crypto.b64d(sealed.hello["challenge"])

    def with_key(value: str | None, signature: Any) -> Outcome:
        if not signature:
            raise errors.hello_failed("no signature")
        held = crypto.held(signature)
        data_key = crypto.held(cli._key_from_signature(sealed, held))
        try:
            return after_yes(value, bytes(data_key))
        finally:
            crypto.wipe(held, data_key)

    try:
        with cli._one_window(vault):
            result = plat.ui.change_key(job, cli._signer(plat, credential, challenge), with_key)
    except errors.KeyboxError:
        cli._log_refused(vault, "failed", event)
        raise
    if result.decision in ("denied", "timeout", "cancelled"):
        cli._log_refused(vault, "denied", event)
        if refused:
            raise errors.error(refused[-1], "make a new key, then ask again.")
        if result.decision == "timeout":
            raise errors.no_answer()
        if result.decision == "cancelled":
            what = "nothing was added" if job.kind == ADD else "nothing changed"
            raise errors.error(f"cancelled, so {what}.", job.request.command)
        raise errors.denied()
    if result.error is not None:
        cli._log_refused(vault, "failed", event)
        if isinstance(result.error, HelloTimeout):
            raise errors.no_answer()
        if isinstance(result.error, HelloError):
            raise errors.hello_failed(str(result.error))
        raise result.error
    return result


def _dates(args: argparse.Namespace) -> tuple[date | None, date | None]:
    today = date.today()
    expires, replace_by = cli._dates(args, today)
    if expires is None and replace_by is None:
        replace_by = expiry.default_replace_by(today)  # wall W7
    return expires, replace_by


# --- add -------------------------------------------------------------------------------


def _meant(name: str, entries: dict[str, Entry]) -> str:
    """The key a name means here: a project with a key of its own (`add --own`,
    migrate) keeps it in the box under another name, and its .env says which."""
    try:
        key = pointers.find_pointers(pointers.read_text(Path.cwd() / ENV_FILE)[0]).get(name, name)
    except (OSError, errors.KeyboxError):
        return name
    return key if key in entries else name


def _connect(vault: Vault, who: Any, args: argparse.Namespace, name: str, project: str) -> int:
    """The key is in the box already: point this project at it. No value moves,
    so there is no window; the first run here still asks for the folder's name."""
    taken = errors.error(f"{name} is already in the box.", f"keybox replace {name}")
    if not project:
        raise taken
    try:
        did = pointers.add_pointer(Path.cwd() / ENV_FILE, name, name)
    except (OSError, errors.KeyboxError):
        raise errors.error("Key Box couldn't write to this project's .env.",
                           f"the person adds this line to it: {name}=keybox:{name}") from None
    if did == "already":
        raise taken
    if did == "taken":
        raise errors.error(f"this project's .env already sets {name} to something else, so Key Box left it.",
                           "if that is a key, move it in with: keybox migrate .env")
    cli._log(vault, result="allowed", **_event(vault, who, args, "connect", name))
    cli.out(f"{project} now uses the {name} already in Key Box: nothing to paste. Commands that need it: "
            "keybox run -- <command>. The first time, the person types this folder's name. If they want a separate "
            f"key for this project, to bill it on its own: keybox add {name} --own")
    return 0


def cmd_add(args: argparse.Namespace, plat: Platform) -> int:
    name = env_name = args.name  # what the app calls it; with --own the box calls it something else
    cli._check_name(name)
    vault = Vault(plat.data_dir)
    meta, sealed = vault.load_all()
    folder = Path.cwd()
    project = _project(folder)
    if _meant(name, meta.entries) != name:
        raise errors.error(f"{project} already has its own {name}.", f"keybox replace {name}")
    if args.own:
        if not project:
            raise errors.error("--own is for a project's own key, and this folder isn't a project.",
                               f"run it from the project's folder, or keybox add {name}")
        name = migrate.own_name(name, project, lambda taken: taken in meta.entries)
    elif name in meta.entries:
        return _connect(vault, cli._who(plat), args, name, project)
    if args.kind == "other" and migrate.guess_kind(env_name, "") == "password":
        args.kind = "password"
    service = _service(env_name, args.service)
    expires, replace_by = _dates(args)
    old = startover.latest_old(plat.data_dir, name)
    guard_plan = autoguard.plan(plat.data_dir, folder) if project else None
    brought = cli._brought(plat, meta.vault_id)[1].values() if project else ()
    who = cli._who(plat)
    request = _request(plat, who, args, f"add {name} to the box", name)
    job = KeyJob(ADD, name, service, request, project=project, unwatched=args.kind in guard.UNINDEXED_KINDS,
                 guard=GuardAsk(guard_plan.line) if guard_plan and guard_plan.line else None)
    event = _event(vault, who, args, "add", name)
    saved: dict[str, Any] = {}
    refused: list[str] = []

    def after_yes(value: str | None, data_key: bytes) -> Outcome:
        assert value is not None
        guard_notes(args.kind, value)
        pause_guard.setting_read(plat.data_dir, data_key)
        answer = _test(vault, service, value, name, who.label) if service else "can't check"
        if answer == online.DEAD:  # test first, save second: a refused key never gets in
            refused.append(f"{service.name} refused the key you pasted, so nothing was saved.")
            return Outcome(False, False, f"{service.name} refused this key. Nothing was saved. "
                                         "Copy the right key and paste again.")
        entry = Entry(name=name, added=date.today(), kind=args.kind, expires=expires,
                      replace_by=replace_by, notes=args.notes or "",
                      service=service.id if service else "")
        _answered(entry, answer)
        if old is not None:  # so-k5: added again after start over, under its old name
            entry.folders = list(old.folders)
            entry.kind = old.kind if args.kind == "other" else args.kind
        if project:  # decision 5: adding from a project lets that project use it
            here = normalize_folder(folder)
            entry.folders = [*entry.folders, here] if here not in entry.folders else entry.folders
            entry.programs = {here: []}  # its first program here is welcome (see Entry.new_program)

        def build(existing: Entry | None) -> Entry:
            if existing is not None:
                raise errors.error(f"{name} is already in the box.", f"keybox replace {name}")
            return entry

        vault.put(data_key, [(name, value, build)])
        saved["entry"] = entry
        if project:
            vault.welcome([name], str(folder), brought)
            try:
                saved["pointer"] = pointers.add_pointer(folder / ENV_FILE, env_name, name, repoint=args.own)
            except (OSError, errors.KeyboxError):  # repair 4: saved all the same
                saved["pointer"] = "not written"
        if guard_plan:  # SEC-09: the first yes in a project, before the key can be committed
            saved["unguarded"] = cli._apply_guard(plat, guard_plan, data_key,
                                                  bool(job.guard and job.guard.declined))
        if answer == online.WORKS:
            line = "Saved. It works."
        elif answer == online.UNSURE:
            line = (f"Saved, but {service.name} won't say if it works: the key may be limited, or blocked. "
                    "Start your app: if it runs, the key is good.")
        elif answer == online.NOT_TESTED:
            line = (f"Saved, but not tested: Key Box got no clear answer from {service.name}. "
                    "It tests the key the first time it's used.")
        else:
            line = f"Saved. {keychange.CANT_CHECK} {keychange.USE_IT_ONCE}"
        return Outcome(True, True, line)

    with _Pause(plat) as pause_guard:
        _window(plat, vault, sealed, job, event, after_yes, refused)
    if "entry" not in saved:
        raise errors.error("nothing was saved.", f"keybox add {name}")
    if saved.get("unguarded"):
        tell_unguarded(plat, saved["unguarded"])
    pointer = saved.get("pointer")
    cli._log(vault, result="saved, pointer not written" if pointer == "not written" else "allowed", **event)
    entry = saved["entry"]
    said = {"works": "It works.",
            "not sure": f"{service.name if service else ''} answered, but won't say if it works: the key may be "
                        "limited, or blocked. Next: start the app with keybox run. If it runs, the key is good. "
                        f"If it fails on the key: keybox replace {name}.",
            "not tested": f"Key Box got no clear answer from {service.name if service else ''} (offline or busy), "
                          "so it is marked not tested and gets tested at its first use.",
            "can't check": f"{keychange.CANT_CHECK} {keychange.USE_IT_ONCE}"}[entry.tested]
    lines = [f"Saved {name}. {said}"]
    if pointer == "not written":
        lines.append(f"Key Box couldn't write to this project's .env. Add this line to it yourself: "
                     f"{env_name}=keybox:{name}")
    elif pointer == "added":
        lines.append(f"Key Box added {env_name}=keybox:{name} to this project's .env. "
                     "Commands that need it: keybox run -- <command>.")
    elif pointer == "taken":
        lines.append(f"This project's .env already sets {env_name} to something else, so Key Box left it. "
                     "If that is a key, move it in with: keybox migrate .env")
    when = expiry.deadline(entry)
    if when:
        lines.append(f"{when[1].capitalize()}: {when[0]}.")
    if old is not None:  # so-k6: the old one can't be read, so only the person can end it
        lines.append(f"The {name} from your old box still works until it's deleted. Next: the person deletes "
                     f"it at {service.name if service else 'its service'}.")
    cli.out(" ".join(lines))
    return 0


def _saved(entry: Entry) -> str:
    """The day the key was saved, for the window before the yes (repair 3)."""
    return (entry.replaced or entry.added).isoformat()


def guard_notes(kind: str, value: str) -> None:
    cli._short_value_warning(value)
    if len(value) >= guard.MIN_GUARD_LEN:  # shorter: the line above said it all
        cli._guard_note(kind, value)


# --- replace ---------------------------------------------------------------------------


def cmd_replace(args: argparse.Namespace, plat: Platform) -> int:
    vault = Vault(plat.data_dir)
    meta, sealed = vault.load_all()
    name = args.name = _meant(args.name, meta.entries)
    if name not in meta.entries:
        raise errors.unknown_key(name)
    entry = meta.entries[name]
    settle = ERASE_OLD if getattr(args, "old_deleted", False) else GO_BACK if getattr(args, "back", False) else ""
    if name in sealed.retired:  # an old key from an earlier replace, not yet proven dead
        if settle or entry.was.get("no_test") or _service(name, entry.service or None) is None:
            return _settle_old(args, plat, vault, sealed, entry, settle or ERASE_OLD)
        return _finish(args, plat, vault, sealed, entry)
    if settle:
        raise errors.error(f"Key Box keeps no old {name} key, so there is nothing to settle.",
                           f"keybox replace {name}, to swap it for a new one.")
    who = cli._who(plat)
    chosen = getattr(args, "service", None)
    if chosen and chosen != entry.service:  # repair 7: which service a key belongs to is the owner's call
        cli._owner_only(who, f"keybox replace {name} --service {chosen}")
    service = _service(name, chosen or entry.service or None)
    folder = Path.cwd()
    request = _request(plat, who, args, f"replace {name} with a new key", name)
    job = KeyJob(REPLACE, name, service, request, project=_project(folder), saved=_saved(entry))
    event = _event(vault, who, args, "replace", name)
    done: dict[str, Any] = {}
    refused: list[str] = []

    def after_yes(value: str | None, data_key: bytes) -> Outcome:
        assert value is not None
        guard_notes(entry.kind, value)
        pause_guard.setting_read(plat.data_dir, data_key)
        old = vault.decrypt(data_key, [name])[name]
        if value == old:
            return Outcome(False, False, "That's the key Key Box already has. Make a new key, copy it "
                                         "and paste again.")
        answer = _test(vault, service, value, name, who.label, "new") if service else "can't check"
        if answer == online.DEAD:
            refused.append(f"{service.name} refused the new key you pasted, so nothing changed.")
            return Outcome(False, False, f"{service.name} refused this key. Nothing changed: you're "
                                         "still on the old key. Copy the right one and paste again.")
        odd_old = service is not None and _not_its_key(service, entry, old)
        token = secrets.token_hex(16)
        old_four, new_four = keychange.last4(old), keychange.last4(value)

        def build(current: Entry) -> Entry:
            current.service = service.id if service else ""
            current.was = {"replace_soon": current.replace_soon, "service": entry.service, "no_test": odd_old,
                           "replace_by": current.replace_by.isoformat() if current.replace_by else ""}
            current.old_state, current.old_dead, current.went_back = "kept", None, None
            current.replaced = date.today()
            current.replace_soon = False
            _answered(current, answer)
            current.watch = hashlib.sha256(token.encode("ascii")).hexdigest()
            if current.expires is None:
                current.replace_by = expiry.default_replace_by(date.today())  # a fresh key, a fresh clock
            current.warned = []
            return current

        vault.swap_in(data_key, name, value, build)
        done.update(old=old, new=value, token=token, answer=answer, old_four=old_four, new_four=new_four,
                    odd_old=odd_old,
                    pause=settings.get(plat.data_dir, "pause-ai-browser", data_key))
        if answer == online.WORKS:
            line = f"Saved. The new key works. The old one stays until it's proven dead. {keychange.HOST_LINE}"
        elif answer == online.UNSURE:
            line = (f"Saved, but {service.name} won't say if the new key works: it may be limited, or blocked. "
                    f"Keep the old one until your app runs. {keychange.HOST_LINE}")
        else:
            line = (f"Saved. Key Box couldn't test the new key, so it keeps the old one too. "
                    f"{keychange.HOST_LINE}")
        return Outcome(True, True, line)

    with _Pause(plat) as pause_guard:
        _window(plat, vault, sealed, job, event, after_yes, refused)
        if "token" not in done:
            raise errors.error("nothing changed.", f"keybox replace {name}")
        cli._log(vault, result="allowed", **event)
        if service is None or done["answer"] not in (online.WORKS, online.UNSURE):
            reason = ("Key Box can't check this service" if service is None
                      else f"Key Box got no clear answer from {service.name} (offline or busy)")
            cli.out(f"Saved the new {name}, but it isn't tested. {reason}, so the old key is kept too. "
                    f"Next: start the app with keybox run. If it runs, the person deletes the old key, then you "
                    f"run keybox replace {name} to finish. If it fails on the key: keybox replace {name} --back. "
                    "Key Box reminds the person until it's settled.")
            return 0
        if done["odd_old"]:
            cli.out(f"Saved the new {name}. The old key is kept: it doesn't look like {keychange._a(service.name)} "
                    "key, so Key Box won't ask them about it. Next: start the app with keybox run. If it runs, the "
                    f"person deletes the old key where it came from, then you run keybox replace {name} to finish. "
                    f"If it fails on the key: keybox replace {name} --back.")
            return 0
        payload = {"name": name, "token": done["token"], "old": done["old"], "new": done["new"],
                   "service": service.id, "agent": who.label, "pause": done["pause"],
                   "marker": pause_guard.own.name if pause_guard.own else ""}
        pause_guard.handed_on = _start_watcher(plat, payload)
    if done["answer"] == online.WORKS:
        cli.out(f"Saved the new {name}, and it works. The old key is kept until it's proven dead. "
                "Next: start the app with keybox run, so the person can see it runs on the new key.")
    else:
        cli.out(f"Saved the new {name}, but {service.name} won't say if it works: it may be limited, or blocked. "
                "The old key is kept. Next: start the app with keybox run. If it runs, the new key is good. "
                f"If it fails on the key: keybox replace {name} --back.")
    cli.out(f"Key Box then waits up to {keychange.WATCH_SECONDS[REPLACE] // 60} minutes for them to delete the old "
            f"key at {service.name}, testing it. keybox list --json shows how it ended: old_key, or went_back if "
            "the new key was the one deleted. Until the old key is settled, Key Box reminds the person.")
    if not pause_guard.handed_on:  # no separate process: wait here
        return _run_watch(plat, payload)
    return 0


def _finish(args: argparse.Namespace, plat: Platform, vault: Vault, sealed: Sealed, entry: Entry) -> int:
    """Replace again while the old key is kept: prove it dead (a new yes, SEC-03)."""
    name = entry.name
    service = _service(name, entry.service or None)
    who = cli._who(plat)
    request = _request(plat, who, args, f"finish replacing {name}", name)
    job = KeyJob(FINISH, name, service, request, saved=_saved(entry))
    event = _event(vault, who, args, "replace", name)
    held: dict[str, str] = {}

    def after_yes(value: str | None, data_key: bytes) -> Outcome:
        pause_guard.setting_read(plat.data_dir, data_key)
        held["old"] = vault.decrypt_old(data_key, name)
        held["new"] = vault.decrypt(data_key, [name])[name]
        told = dataclasses.replace(job, old_last4=keychange.last4(held["old"]))  # rp-k7: after the yes
        return Outcome(True, True, keychange.watch_line(told, keychange.Watcher(FINISH, 0.0)))

    with _Pause(plat) as pause_guard:
        _window(plat, vault, sealed, job, event, after_yes, [])
        cli._log(vault, result="allowed", **event)
        job = dataclasses.replace(job, old_last4=keychange.last4(held.get("old", "")))
        assert service is not None  # cmd_replace sends a service it can't test to _settle_old
        outcome = _watch(plat, vault, job, service, held["old"], held["new"], who.label)
    return _said(outcome)


def _settle_old(args: argparse.Namespace, plat: Platform, vault: Vault, sealed: Sealed, entry: Entry,
                kind: str) -> int:
    """The way out when a test can't settle the old key (the owner, 21 Dec: "provide
    the user an outlet"). ERASE_OLD: you deleted it at its service, so Key Box
    erases its copy on your word. GO_BACK: the new key fails, so the old one
    goes back in. Each is one yes with Windows Hello. The old key is tested
    once first, and a clear answer from the service wins over your word."""
    name = entry.name
    service = None if entry.was.get("no_test") else _service(name, entry.service or None)
    who = cli._who(plat)
    action = f"erase the old {name} key" if kind == ERASE_OLD else f"put the old {name} key back"
    job = KeyJob(kind, name, service, _request(plat, who, args, action, name))
    event = _event(vault, who, args, "replace", name)
    where = job.service_name
    done: dict[str, Outcome] = {}

    def erased(state: str, dead: date | None) -> Callable[[Entry], Entry]:
        def build(current: Entry) -> Entry:
            current.old_state, current.watch, current.old_dead = state, "", dead
            return current
        return build

    def settle(answer: str) -> Outcome:
        if answer == online.DEAD:
            vault.erase_old(name, erased("", date.today()))
            _log_line(vault, action="dead", result="allowed", agent=who.label, keys=[name],
                      proof="proven dead", which="old")
            if kind == ERASE_OLD:
                return Outcome(True, True, "The old key is dead. Key Box erased its copy.",
                               f"The old {name} key is proven dead. Key Box erased its copy.")
            return Outcome(True, False, "The old key is dead, so there's nothing to go back to. Make a new key.",
                           f"The old {name} key is dead at {where}, so there is nothing to go back to. "
                           f"Next: keybox replace {name}, with a new key.")
        if kind == GO_BACK:
            vault.back_to_old(name, lambda current: _back(current, answer))
            tested = {online.WORKS: "It works.",
                      online.NOT_TESTED: "It isn't tested: Key Box tests it at its next use.",
                      }.get(answer, "Key Box can't tell if it works, so start your app to check.")
            return Outcome(True, True, f"You're back on the old key. {tested} Delete the new one at {where}.",
                           f"{name} is back on the old key. {tested} Next: start the app with keybox run, and "
                           f"the person deletes the new key at {where}.")
        if answer == online.WORKS:
            vault.update_entry(name, lambda current: dataclasses.replace(current, old_state="still works"))
            return Outcome(True, False, f"The old key still works at {where}, so Key Box kept it. Delete it there first.",
                           f"The old {name} key still works at {where}, so Key Box kept it. Next: the person "
                           f"deletes it there, then you run keybox replace {name}.")
        if answer == online.NOT_TESTED:
            return Outcome(True, False, f"Key Box got no clear answer from {where}, so it kept the old key. Ask again later.",
                           f"Key Box got no clear answer from {where} (offline or busy), so it kept the old "
                           f"{name} key. Next: ask again later with keybox replace {name} --old-deleted.")
        vault.erase_old(name, erased(keychange.TOLD_OLD, None))
        _log_line(vault, action="dead", result="allowed", agent=who.label, keys=[name],
                  proof="you told me", which="old")
        return Outcome(True, True, "Key Box erased the old key on your word. It can't prove the key is dead.",
                       f"Key Box erased its copy of the old {name} key. It can't prove the key is dead at {where}, "
                       "so the record says \"you told me\", not proven.")

    def after_yes(value: str | None, data_key: bytes) -> Outcome:
        old = vault.decrypt_old(data_key, name)
        done["said"] = settle(_test(vault, service, old, name, who.label, "old") if service else "can't check")
        return done["said"]

    with _Pause(plat):
        _window(plat, vault, sealed, job, event, after_yes, [])
        cli._log(vault, result="allowed", **event)
    return _said(done["said"])


# --- the old-key watch -------------------------------------------------------------


def _watch(plat: Platform, vault: Vault, job: KeyJob, service: services.Service,
           old: str, new: str | None, agent: str) -> Outcome:
    """Test the key until the service refuses it, then act on what it proved."""
    name = job.name
    watcher = keychange.Watcher(job.kind, time.monotonic())
    started = vault.load_meta().entries.get(name)

    def settled() -> bool:
        """Was the old key settled another way while this watch ran?"""
        if job.kind == REMOVE:
            return False
        meta, sealed = vault.load_all()
        now = meta.entries.get(name)
        return now is None or name not in sealed.retired or started is None or now.watch != started.watch

    def test_round() -> tuple[str, str | None]:
        if settled():
            watcher.outcome = keychange.SETTLED
            return online.NOT_TESTED, None
        first = _test(vault, service, old, name, agent, "old" if new is not None else "")
        second = None
        if new is not None and first != online.NOT_TESTED:
            second = _test(vault, service, new, name, agent, "new")
        return first, second

    result = plat.ui.watch(job, watcher, test_round) or watcher.outcome or keychange.UNREACHABLE
    if result == keychange.SETTLED or settled():
        return Outcome(True, True, "", f"The old {name} key was already settled. Nothing left to do.")
    today = date.today()
    new_four = keychange.last4(new) if new else ""
    outcome = keychange.watch_lines(job, result, new_four, today)

    def logged(proof: str, which: str = "old") -> None:
        _log_line(vault, action="dead", result="allowed", agent=agent, keys=[name], proof=proof,
                  which=which if job.kind != REMOVE else "")

    if job.kind == REMOVE:
        if result == keychange.DEAD:
            entry = vault.load_meta().entries.get(name)
            vault.remove(name, scrub_backup=True)
            logged("proven dead")
            left = _take_pointers_out(entry.folders if entry else [], name) + _backup_note(vault)
            outcome = dataclasses.replace(outcome, say=f"{outcome.say} {left}")
    elif result in (keychange.DEAD, keychange.BOTH_DEAD):
        def erased(entry: Entry) -> Entry:
            entry.old_state, entry.watch = "", ""
            entry.old_dead = today
            if result == keychange.BOTH_DEAD:
                entry.tested = "refused"
            return entry

        vault.erase_old(name, erased)
        logged("proven dead")
    elif result == keychange.BACK:
        vault.back_to_old(name, lambda entry: _back(entry, watcher.last_old))
        logged("proven dead", "new")
    elif result in (keychange.STILL_WORKS, keychange.UNSURE):
        def still(entry: Entry) -> Entry:
            entry.old_state = result
            return entry

        vault.update_entry(name, still)
    plat.ui.show_result(job, outcome.line)
    return outcome


def _back(entry: Entry, answer: str) -> Entry:
    """The record of a key that is back on its old value: what the service
    last said about it, and its own age again, so it still comes due."""
    entry.old_state, entry.watch, entry.replaced = "", "", None
    entry.went_back = date.today()
    _answered(entry, answer)
    if entry.was:
        entry.replace_soon = bool(entry.was.get("replace_soon"))
        entry.service = str(entry.was.get("service", entry.service))
        entry.replace_by = date.fromisoformat(entry.was["replace_by"]) if entry.was.get("replace_by") else None
        entry.was = {}
    return entry


def _take_pointers_out(folders: list[str], name: str) -> str:
    """rm-a4, amendment 2: Key Box takes the pointer lines out itself. Returns
    the sentence that says so, or names the files it couldn't change."""
    left = []
    for folder in sorted({*folders, normalize_folder(Path.cwd())}):
        try:
            pointers.remove_pointers(Path(folder) / ENV_FILE, name)
        except (OSError, errors.KeyboxError):
            left.append(str(Path(folder) / ENV_FILE))
    if left:
        return f"Key Box couldn't change every file. Next: take the {name} line out of {', '.join(left)}."
    return "Key Box took its pointer lines out of the projects it was used in."


def _backup_note(vault: Vault) -> str:
    """A key that came from a .env file may have a copy in migrate's backups."""
    if not migrate.pending_backups(vault):
        return ""
    return (" An encrypted copy of the .env it came from may still be in the migrate backups. "
            "Next: keybox migrate --cleanup.")


def _start_watcher(plat: Platform, payload: dict[str, Any]) -> bool:
    """Hand the old-key watch to its own small Key Box process, so the AI's
    command returns and it can start the app (stop 5). The two keys go to it
    through a pipe, never a file or an argument. False: wait in this process."""
    return _own_process("_watch", payload)


def _own_process(what: str, payload: dict[str, Any]) -> bool:
    """Start `keybox WHAT` as a process of its own, with `payload` on its stdin."""
    if sys.platform != "win32":
        return False
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    command = [str(windowless if windowless.exists() else python), "-I", "-m", "keybox", what]
    detached, new_group, breakaway = 0x00000008, 0x00000200, 0x01000000
    for flags in (detached | new_group | breakaway, detached | new_group):
        try:
            child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
        except OSError:
            continue  # this job object doesn't allow breaking away: try without
        try:
            assert child.stdin is not None
            child.stdin.write(json.dumps(payload).encode("utf-8"))
            child.stdin.close()
        except OSError:
            child.kill()
            return False
        return True
    return False


UNGUARDED = "Key Box didn't add its git guard"


def tell_unguarded(plat: Platform, project: str) -> None:
    """The window said the guard would be added, and it wasn't: tell the person,
    not only the AI. In a process of its own, so the command doesn't wait for OK."""
    if not _own_process("_guard-notice", {"project": project}):
        plat.ui.notify(UNGUARDED, [autoguard.manual_line(project)])


def cmd_guard_notice(args: argparse.Namespace, plat: Platform) -> int:
    """`keybox _guard-notice`: shows that one notice. It opens nothing and takes
    only the project's name, so a program that starts it can say nothing else."""
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        payload = {}
    project = payload.get("project") if isinstance(payload, dict) else None
    if not isinstance(project, str) or not project:
        raise errors.error("this notice wasn't started by Key Box.", "keybox --help")
    plat.ui.notify(UNGUARDED, [autoguard.manual_line(project[:100])])
    return 0


def cmd_watch(args: argparse.Namespace, plat: Platform) -> int:
    """`keybox _watch`: the old-key watch process. Reads its job from stdin and
    refuses unless the one-time token matches what the replace stored."""
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        payload = {}
    return _run_watch(plat, payload)


def _run_watch(plat: Platform, payload: dict[str, Any]) -> int:
    name = str(payload.get("name", ""))
    vault = Vault(plat.data_dir)
    entry = vault.load_meta().entries.get(name)
    token = str(payload.get("token", ""))
    if (entry is None or not entry.watch or not token
            or hashlib.sha256(token.encode("ascii", "replace")).hexdigest() != entry.watch):
        raise errors.error("this watch wasn't started by a replace.", "keybox replace NAME")
    service = services.find(str(payload.get("service", "")))
    if service is None:
        raise errors.error("this watch has no service to test with.", f"keybox replace {name}")
    agent = str(payload.get("agent", ""))
    who = cli._who(plat)
    request = ApprovalRequest(agent=agent or who.label, agent_detail=who.detail,
                              keys=(KeyAsk(name, False),), command=f"keybox replace {name}",
                              folder=os.getcwd(), action=f"replace {name} with a new key")
    job = KeyJob(REPLACE, name, service, request, old_last4=keychange.last4(str(payload.get("old", ""))))
    marker = pause.marker_path(plat.data_dir)
    own = pause.start_key_change(marker) if payload.get("pause", True) else None  # a fresh start for the delete step
    handed = str(payload.get("marker", ""))  # the replace's own marker, now that this one is up
    if handed in {path.name for path in pause.markers(marker)}:
        pause.end_key_change(marker.with_name(handed))
    try:
        outcome = _watch(plat, vault, job, service, str(payload["old"]), str(payload["new"]), agent)
    finally:
        if own:
            pause.end_key_change(own)
        payload.clear()
    cli.out(outcome.say)
    return 0


# --- remove ----------------------------------------------------------------------------


def cmd_remove(args: argparse.Namespace, plat: Platform) -> int:
    vault = Vault(plat.data_dir)
    meta, sealed = vault.load_all()
    name = args.name = _meant(args.name, meta.entries)
    if name not in meta.entries:
        raise errors.unknown_key(name, "keybox list")
    entry = meta.entries[name]
    if args.forget:
        return _forget(args, plat, vault, sealed, entry)
    if name in sealed.retired:  # removing it would drop the old key, which may still work, unsaid
        raise errors.error(f"{name} still has an old key that isn't proven dead.",
                           f"keybox replace {name} to finish with the old key, then remove it.")
    service = _service(name, entry.service or None)
    who = cli._who(plat)
    folders = list(entry.folders)
    here = normalize_folder(Path.cwd())
    in_use = [f for f in dict.fromkeys([*folders, here]) if pointers.points_at(Path(f) / ENV_FILE, name)]
    request = _request(plat, who, args, f"remove {name} from the box for good", name)
    job = KeyJob(REMOVE, name, service, request, saved=_saved(entry), folders=tuple(folders),
                 in_use=tuple(in_use), last_used=entry.last_used or "")
    event = _event(vault, who, args, "remove", name)
    held: dict[str, str] = {}
    kept: list[Outcome] = []  # why Key Box kept the key instead of testing it

    def after_yes(value: str | None, data_key: bytes) -> Outcome:
        pause_guard.setting_read(plat.data_dir, data_key)
        held["value"] = vault.decrypt(data_key, [name])[name]
        if service is None:
            return Outcome(True, True, keychange.CANT_CHECK)
        if _not_its_key(service, entry, held["value"]):
            what = f"{name} doesn't look like {keychange._a(service.name)} key, so Key Box didn't ask them about it."
            kept.append(Outcome(
                True, False, f"{what} Nothing was removed. Delete it where it came from, then tell your AI to forget it.",
                f"{what} Nothing was removed. Next: the person deletes it where it came from, then you run "
                f"keybox remove {name} --forget."))
            return kept[0]
        return Outcome(True, True, keychange.watch_line(job, keychange.Watcher(REMOVE, 0.0)))

    with _Pause(plat) as pause_guard:
        result = _window(plat, vault, sealed, job, event, after_yes, [])
        if result.decision == "switch":  # "Replace it instead?": one click switches flows
            cli._log_refused(vault, "denied", event)
            replace_args = argparse.Namespace(**{**vars(args), "argv": ["replace", name], "service": None})
        else:
            replace_args = None
            cli._log(vault, result="allowed", **event)
            value = held["value"]
            job = KeyJob(REMOVE, name, service, request, old_last4=keychange.last4(value),  # rm-k3
                         folders=tuple(folders), in_use=tuple(in_use), last_used=entry.last_used or "")
            if kept:
                outcome = kept[0]
            elif service is None:
                outcome = _told_me_gone(plat, vault, job, who.label)
            else:
                outcome = _watch(plat, vault, job, service, value, None, who.label)
            held.clear()
    if replace_args is not None:
        return cmd_replace(replace_args, plat)
    return _said(outcome)


def _said(outcome: Outcome) -> int:
    """Done goes to stdout; anything else to stderr with its next step, exit 1."""
    if outcome.ok:
        cli.out(outcome.say)
        return 0
    cli.err(f"keybox: {outcome.say}")
    return errors.EXIT_ERROR


def _told_me_gone(plat: Platform, vault: Vault, job: KeyJob, agent: str) -> Outcome:
    name = job.name
    entry = vault.load_meta().entries.get(name)
    vault.remove(name, scrub_backup=True)
    left = _take_pointers_out(entry.folders if entry else [], name) + _backup_note(vault)
    _log_line(vault, action="dead", result="allowed", agent=agent, keys=[name], proof="you told me")
    line = f"{name} is gone from Key Box. It can't prove the key is dead at its service."
    plat.ui.show_result(job, line)
    return Outcome(True, True, line,
                   f"{name} is gone from Key Box. {left} Key Box can't check this service, so the record "
                   "says \"you told me\", not proven dead.")


def _forget(args: argparse.Namespace, plat: Platform, vault: Vault, sealed: Sealed, entry: Entry) -> int:
    """Decision 6: drop Key Box's copy on this PC only. Nothing stops the key at
    its service; you type its name to go on, then Windows Hello."""
    name = entry.name
    service = _service(name, entry.service or None)
    who = cli._who(plat)
    request = _request(plat, who, args, f"forget {name} on this PC only", name)
    job = KeyJob(FORGET, name, service, request, folders=tuple(entry.folders), old_kept=name in sealed.retired)
    event = _event(vault, who, args, "forget", name)

    def after_yes(value: str | None, data_key: bytes) -> Outcome:
        vault.remove(name, scrub_backup=True)
        return Outcome(True, True, f"Key Box forgot {name} on this PC. It wasn't stopped at {job.service_name}.")

    with _Pause(plat):
        _window(plat, vault, sealed, job, event, after_yes, [])
        left = _take_pointers_out(list(entry.folders), name) + _backup_note(vault)
        cli._log(vault, result="allowed", **event)
    where = job.service_name
    cli.out(f"Key Box forgot {name} on this PC. {left} It wasn't stopped at {where}: "
            "whoever else has it can keep using it."
            + (" Its old key wasn't proven dead either. Next: the person deletes both there." if job.old_kept else ""))
    return 0


# --- a service Key Box doesn't know: your AI's one-address test (uk-k1 to uk-k5) --------


def cmd_test(args: argparse.Namespace, plat: Platform) -> int:
    """WORK-12, T13. Your AI writes the test as one address plus where the key
    goes. Key Box says it can't check this one, shows the address large, asks
    once with Windows Hello and makes the one request itself (`online.py`).
    The AI hears only "worked" or "failed"; the record says "checked by your
    AI's test", never proven."""
    name = args.name
    vault = Vault(plat.data_dir)
    meta, sealed = vault.load_all()
    if name not in meta.entries:
        raise errors.unknown_key(name)
    entry = meta.entries[name]
    known = _service(name, entry.service or None)
    if known is not None:
        raise errors.error(f"Key Box tests {name} with {known.name} itself, when it's added or replaced.",
                           f"keybox run, or keybox replace {name}")
    if bool(args.header) == bool(args.query):
        raise errors.error("say where the key goes: --header NAME or --query NAME.",
                           f"keybox test {name} --address https://... --header Authorization --prefix \"Bearer \"")
    test = {"address": args.address, "key_in": "header" if args.header else "query",
            "name": args.header or args.query, "prefix": args.prefix or ""}
    online.check_test(args.address, test)  # refused before any window: nothing to approve
    who = cli._who(plat)
    request = _request(plat, who, args, f"test {name} by sending it once to {args.address}", name)
    job = KeyJob(CHECK, name, None, request, address=args.address)
    event = _event(vault, who, args, "test", name)
    said: dict[str, str] = {}

    def after_yes(value: str | None, data_key: bytes) -> Outcome:
        key = vault.decrypt(data_key, [name])[name]
        hide = Scrubber([key]).scrub_text  # the address may hold a key: this one, or a watched one
        event["command"] = hide(event["command"])
        cli._log(vault, must=True, result="allowed", **event)  # no line, no test
        answer = online.check_unknown(args.address, test, key)
        said["answer"] = answer
        _log_line(vault, action="test", result="allowed", agent=who.label, keys=[name],
                  command="your AI's test, sent once to " + hide(cli._loggable(vault, [args.address])),
                  answer=answer,
                  proof=keychange.CHECKED if answer == online.WORKED else "")
        if answer == online.WORKED:
            def checked(current: Entry) -> Entry:
                current.tested = keychange.CHECKED
                return current

            vault.update_entry(name, checked)
            return Outcome(True, True, f"It worked. Key Box records it as {keychange.CHECKED}, not proven.")
        return Outcome(True, False, "It failed: the address refused the key, or couldn't be reached. "
                                    "Nothing changed in Key Box.")

    _window(plat, vault, sealed, job, event, after_yes, [])
    if said.get("answer") == online.WORKED:
        cli.out("worked")
        return 0
    cli.err("failed")
    return errors.EXIT_ERROR


# --- settings ---------------------------------------------------------------------------


def cmd_setting(args: argparse.Namespace, plat: Platform) -> int:
    """Gap 8 and amendment 5: ask your AI, Key Box opens a one-line window.
    Switching a protection off: type its name, then Windows Hello."""
    vault = Vault(plat.data_dir)
    _, sealed = vault.load_all()
    who = cli._who(plat)
    name = args.setting
    on = args.value == "on"
    event = dict(action="setting", agent=who.label, keys=[],
                 command=cli._command_line(["keybox", *args.argv]), folder=os.getcwd(),
                 argv=["keybox", *args.argv])

    def approve(ask: settings.Ask) -> bytes | None:
        request = ApprovalRequest(agent=who.label, agent_detail=who.detail, keys=(),
                                  command=event["command"], folder=os.getcwd(),
                                  notes=tuple(n for n in [plat.data_dir_note] if n),
                                  action=f"switch {name} {'on' if on else 'off'}")
        job = KeyJob(keychange.SETTING, name, None, request, typed=ask.word, notes=(ask.line,),
                     switch=ask.switch, applies=ask.applies)
        got: dict[str, bytes] = {}

        def after_yes(value: str | None, data_key: bytes) -> Outcome:
            got["key"] = data_key
            return Outcome(True, True, ask.line)

        _window(plat, vault, sealed, job, event, after_yes, [])
        opened["key"] = got.get("key")
        return opened["key"]

    opened: dict[str, bytes | None] = {}
    with _Pause(plat):  # the AI's browser and screen tools wait out the whole window
        done = settings.change(plat.data_dir, name, on, approve)
    if done.changed and name == "git-guard" and on:
        autoguard.setting_on_again(plat.data_dir, opened["key"] or b"")
    cli._log(vault, result="allowed", **event)
    cli.out(done.line)
    return 0
