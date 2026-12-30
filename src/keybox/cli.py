"""The `keybox` command (SPEC 3.4).

Every command ends in one of two ways: it does its job, or it prints exactly
one line that says what went wrong and what to do next, and exits non-zero.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any, Iterable

from keybox import SET_ASIDE, __version__, errors
from keybox.core import agent as agent_mod
from keybox.core import audit, autoguard, crypto, expiry, guard, naming, pointers, runner, services, startover
from keybox.core import daily as daily_mod
from keybox.core import settings as settings_mod
from keybox.core import migrate as migrate_mod
from keybox.core.scrubber import Scrubber
from keybox.core.vault import (
    KINDS,
    Entry,
    Sealed,
    Vault,
    now_stamp,
    data_key_from_passphrase,
    data_key_from_signature,
    make_hello_wrap,
    normalize_folder,
)
from keybox.platform.base import (
    OTHER_BOX,
    ApprovalRequest,
    ApprovalResult,
    HelloError,
    HelloTimeout,
    KeyAsk,
    Platform,
    printable,
)
from keybox.platform.filelock import FileLock

WINDOW_TITLE = "Key Box"

from keybox import keyflows, setupflow  # noqa: E402  (the 1.3 flows use the helpers below)


# --- output -----------------------------------------------------------------


def _write(stream: Any, text: str) -> None:
    if stream is None:  # pythonw.exe (the scheduled check) has no console
        return
    try:
        try:
            stream.write(text + "\n")
        except UnicodeEncodeError:  # an old console code page: say it in plain ASCII
            stream.write(text.encode("ascii", "replace").decode("ascii") + "\n")
        stream.flush()
    except (OSError, ValueError):
        pass


def _utf8_when_piped() -> None:
    """Agents read our output as UTF-8; a Windows pipe would default to a code page."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        try:
            if reconfigure is not None and not stream.isatty():
                reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass


def out(text: str = "") -> None:
    _write(sys.stdout, text)


def err(text: str) -> None:
    _write(sys.stderr, text)


JSON_SCHEMA = "keybox/1"


def _out_json(command: str, items: list[dict[str, Any]]) -> None:
    """The one shape every `--json` answer has (docs/json.md).

    Built only from meta.json and audit.log, which never hold a value or
    anything worked out from one. Nothing here unlocks the box. ASCII only, so
    it survives any pipe or code page.
    """
    out(json.dumps(
        {"schema": JSON_SCHEMA, "command": command, "generated": now_stamp(), "items": items},
        ensure_ascii=True, indent=2,
    ))


def _command_line(argv: list[str]) -> str:
    return subprocess.list2cmdline(argv) if sys.platform == "win32" else shlex.join(argv)


# --- who is asking, and the one approval window ------------------------------

APPROVAL_WAIT = 150.0  # seconds to wait for another keybox's approval window to be answered


def _who(plat: Platform) -> agent_mod.Agent:
    return agent_mod.detect(plat.processes.ancestors())


def _owner_only(who: agent_mod.Agent, what: str) -> None:
    """Some commands are never an agent's business: they show values, write
    values back to plain files, or take the recovery passphrase."""
    if who.known or who.orphan:
        # orphan: no parent process could be seen (a detached process, or the
        # process list could not be read). Not provably the owner, so: no.
        raise errors.not_for_agents(who.label, what)


def _no_log(exc: OSError) -> errors.KeyboxError:
    return errors.error(f"can't write the audit log ({exc.strerror or exc}), so nothing was released.",
                        "free some disk space, or close the program that has audit.log open, then try again.")


def _log_ready(vault: Vault) -> None:
    """No log, no key (S7). Asked before a window opens, so nobody approves in vain."""
    try:
        audit.check_writable(vault.paths.audit)
    except OSError as exc:
        raise _no_log(exc) from exc


def _log(vault: Vault, *, must: bool = False, **event: Any) -> None:
    """`must`: a key is about to be released, so no line means no release."""
    event.pop("argv", None)  # only _log_refused looks at it
    try:
        audit.append(vault.paths.audit, vault.paths.lock, **event)
    except OSError as exc:
        if must:
            raise _no_log(exc) from exc
        err(f"keybox: warning: could not write the audit log ({exc.strerror or exc}).")


def _loggable(vault: Vault, argv: list[str]) -> str:
    """A command line that is safe to write to the audit log.

    Any argument (or piece of one) that is a box value is replaced by ****,
    using the guard's fingerprints, so this works before anything is unlocked:
    a denied or failed run is logged as safely as an allowed one.
    """
    try:
        index = vault.load_guard()
    except errors.KeyboxError:
        return "(command not logged: guard.idx cannot be read)"
    return _command_line([guard.redact(index, arg) for arg in argv])


def _one_window(vault: Vault) -> FileLock:
    """The lock that lets only one Key Box window exist on this PC at a time.

    Without it, a second request's window could open on top of the first and
    catch the click meant for it. It covers every window that takes a decision
    or a secret: the approval window, the value and passphrase windows and the
    yes/no windows. A second keybox waits until the first window has been
    answered, or gives up with the busy error. (The expiry pop-up is left out:
    it only informs, and may stay open for hours.)
    """
    return FileLock(vault.paths.approve_lock, timeout=APPROVAL_WAIT, busy=errors.busy_window)


def _secret(plat: Platform, vault: Vault, title: str, prompt: str, **options: Any) -> str | None:
    with _one_window(vault):
        return plat.ui.ask_secret(title, prompt, **options)


def _confirm(plat: Platform, vault: Vault, title: str, message: str) -> bool:
    with _one_window(vault):
        return plat.ui.confirm(title, message)


def _ask(
    plat: Platform, vault: Vault, request: ApprovalRequest, unlock: Any, event: dict[str, Any]
) -> ApprovalResult:
    """Show the approval window (one at a time: see `_one_window`).

    "You said no" and "no one answered" are different messages (1.3 SPEC
    rule 2): after a no the agent stops, after silence it checks you're there.
    """
    _log_ready(vault)
    try:
        with _one_window(vault):
            result = plat.ui.approve(request, unlock)
    except errors.KeyboxError:
        _log_refused(vault, "failed", event)
        raise
    if not result.allowed:
        _log_refused(vault, "denied", event)
        raise errors.no_answer() if result.decision == "timeout" else errors.denied()
    return result


def _log_refused(vault: Vault, result: str, event: dict[str, Any]) -> None:
    """Log a denied or failed command with its program and argument count only.

    Nothing was unlocked, so there is no sure way to tell whether an argument
    is a box value (a password has no fingerprint to know it by). The window
    showed the whole command; the log keeps what is safe to keep.
    """
    short = dict(event)
    argv = short.pop("argv", None)
    if argv:
        try:
            first = guard.redact(vault.load_guard(), argv[0])
        except errors.KeyboxError:
            first = "(program)"
        count = len(argv) - 1
        short["command"] = f"{first} [{count} argument{'s' if count != 1 else ''} not logged]"
    _log(vault, result=result, **short)


# --- unlocking --------------------------------------------------------------


def _signer(plat: Platform, credential: str, challenge: bytes) -> Any:
    """The unlock step: Windows Hello, given only what is left of the window's
    100 s (walking away ends at 100 s in total, Hello included)."""

    def sign(hwnd: int | None, seconds_left: float | None = None) -> bytes:
        return plat.hello.sign(credential, challenge, hwnd, timeout=seconds_left)

    return sign


def _hello_key_gone() -> errors.KeyboxError:
    return errors.KeyboxError(
        errors.EXIT_UNLOCK_FAILED,
        "Windows Hello answered, but its key no longer opens this box (was Hello reset?).",
        "run `keybox init --repair-hello` yourself, in your own terminal.",
    )


def _key_from_signature(sealed: Sealed, signature: bytes | bytearray) -> bytes:
    try:
        return data_key_from_signature(sealed, signature)
    except crypto.WrongKey:
        raise _hello_key_gone() from None


def _key_from_passphrase(plat: Platform, vault: Vault, sealed: Sealed) -> bytes:
    passphrase = _secret(
        plat, vault,
        f"{WINDOW_TITLE} — recovery passphrase",
        "Type your recovery passphrase to turn Windows Hello back on for this box.",
    )
    if not passphrase:
        raise errors.recovery_failed()
    try:
        return data_key_from_passphrase(sealed, passphrase)
    except crypto.WrongKey:
        raise errors.recovery_failed() from None


def _open_box(
    plat: Platform,
    vault: Vault,
    sealed: Sealed,
    who: agent_mod.Agent,
    args: argparse.Namespace,
    *,
    action: str,
    log_as: str,
    keys: list[str] | None = None,
    files: list[str] | None = None,
    notes: list[str] | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """The way in for every command that changes or opens the box (add, edit,
    remove, migrate, undo): the approval window first, then Windows Hello.

    The window says who is asking and what they want to do, exactly as it does
    for `keybox run`. Deny, Esc, closing it or 100 seconds of silence all mean
    no, and then Windows Hello is never asked. Returns the data key and the
    audit event to log once the command has done its work.
    """
    if sealed.hello is None:
        raise errors.hello_off()
    folder = os.getcwd()
    keybox_argv = ["keybox", *args.argv]
    request = ApprovalRequest(
        agent=who.label,
        agent_detail=who.detail,
        keys=tuple(KeyAsk(name, False) for name in keys or []),
        command=_command_line(keybox_argv),
        folder=folder,
        notes=tuple(note for note in [plat.data_dir_note, *(notes or [])] if note),
        action=action,
        files=tuple(files or []),
    )
    event: dict[str, Any] = dict(
        action=log_as, agent=who.label, keys=list(keys or []),
        command=_loggable(vault, keybox_argv), folder=folder, argv=keybox_argv,
    )
    credential = sealed.hello["credential"]
    challenge = crypto.b64d(sealed.hello["challenge"])
    result = _ask(
        plat, vault, request, _signer(plat, credential, challenge), event
    )
    try:
        if result.error is not None:
            if isinstance(result.error, HelloError):
                raise errors.hello_failed(str(result.error))
            raise result.error
        return _key_from_signature(sealed, result.value), event
    except BaseException:
        _log_refused(vault, "failed", event)
        raise


def _enroll_hello(plat: Platform, vault_id: str, data_key: bytes, message: str = "") -> dict[str, Any]:
    """Create this box's Hello key and wrap the data key with it.

    Signs twice to prove this PC's signatures repeat, because the wrap only
    works if they do. Raises instead of returning a box that cannot be opened.
    """
    credential = f"keybox-{vault_id}"
    challenge = crypto.random_bytes(crypto.CHALLENGE_LEN)

    def work(hwnd: int | None) -> bytes:
        plat.hello.enroll(credential, hwnd)
        first = plat.hello.sign(credential, challenge, hwnd)
        second = plat.hello.sign(credential, challenge, hwnd)
        if first != second:
            raise HelloError("this PC's Hello signatures are not repeatable")
        return first

    try:
        signature = plat.ui.with_window(
            WINDOW_TITLE,
            message or "Setting up Windows Hello for your Key Box. "
            "Windows will ask you to confirm up to three times.",
            work,
        )
    except HelloError as exc:
        raise errors.hello_failed(str(exc)) from None
    return make_hello_wrap(vault_id, data_key, credential, challenge, signature)


# --- init -------------------------------------------------------------------


def _need_hello(plat: Platform) -> None:
    if not plat.hello.available():
        raise errors.error(
            "Windows Hello is not set up on this PC, and Key Box needs it.",
            "set it up in Settings > Accounts > Sign-in options, then run this again.",
        )


def cmd_init(args: argparse.Namespace, plat: Platform) -> int:
    vault = Vault(plat.data_dir)
    if args.repair_hello:
        return _repair_hello(args, plat, vault)
    args.undo = False
    return setupflow.cmd_setup(args, plat)  # `init` alone is another name for `setup` (the owner, 21 Dec 2026)


def _repair_hello(args: argparse.Namespace, plat: Platform, vault: Vault) -> int:
    """The only place the recovery passphrase is ever asked for after setup.

    For when Windows Hello was reset, or the box moved to a new PC. Never for
    an agent: a program that can make the owner type the passphrase on demand could
    as well show them a fake window to type it into.
    """
    sealed = vault.load_sealed()
    who = _who(plat)
    _owner_only(who, "keybox init --repair-hello")
    _need_hello(plat)
    folder = os.getcwd()
    keybox_argv = ["keybox", *args.argv]
    request = ApprovalRequest(
        agent=who.label,
        agent_detail=who.detail,
        keys=(),
        command=_command_line(keybox_argv),
        folder=folder,
        unlock_with="your recovery passphrase",
        notes=tuple(note for note in [
            plat.data_dir_note,
            "You will be asked for your recovery passphrase. Only go on if you started this yourself.",
        ] if note),
        action="turn Windows Hello back on for this box",
    )
    event: dict[str, Any] = dict(
        action="repair-hello", agent=who.label, keys=[],
        command=_command_line(keybox_argv), folder=folder, argv=keybox_argv,
    )
    _ask(plat, vault, request, None, event)
    try:
        data_key = _key_from_passphrase(plat, vault, sealed)
        vault.set_hello_wrap(_enroll_hello(plat, sealed.vault_id, data_key))
    except BaseException:
        _log_refused(vault, "failed", event)
        raise
    _log(vault, result="allowed", **event)
    out("Windows Hello is on again for this box.")
    return 0


# --- add / edit / remove / list --------------------------------------------


def _check_name(name: str) -> None:
    if not naming.is_valid(name):
        raise errors.bad_name(name, naming.suggest(name))


def _short_value_warning(value: str) -> None:
    if len(value) < guard.MIN_GUARD_LEN:
        err(
            "keybox: note: this value is under 8 characters, so it cannot be scrubbed "
            "from output or caught by the git guard."
        )


def _dates(args: argparse.Namespace, today: date) -> tuple[date | None, date | None]:
    expires = expiry.parse_date(args.expires, today) if args.expires else None
    replace_by = expiry.parse_date(args.replace_by, today) if args.replace_by else None
    return expires, replace_by


_PASSWORD_NOTE = (
    "keybox: note: a password is not covered by the git guard. Its fingerprint would make "
    "it easy to guess, so none is kept. Output masking still applies."
)


_WEAK_NOTE = (
    "keybox: note: this value is too short or too simple to fingerprint safely, or in too many "
    "pieces or lines to find, so the git guard does not cover it. Output masking still applies."
)


def _guard_note(kind: str, value: str) -> None:
    """Say so when a value will not be watched for by the git guard."""
    if kind in guard.UNINDEXED_KINDS:
        err(_PASSWORD_NOTE)
    elif len(value) >= guard.MIN_GUARD_LEN and not guard.indexable(kind, value):
        err(_WEAK_NOTE)


def cmd_edit(args: argparse.Namespace, plat: Platform) -> int:
    who = _who(plat)
    _owner_only(who, f"keybox edit {args.name}")  # edit shows the value on screen
    vault = Vault(plat.data_dir)
    meta, sealed = vault.load_all()
    if args.name not in meta.entries:
        raise errors.unknown_key(args.name)
    today = date.today()
    dates_given = args.expires is not None or args.replace_by is not None
    new_expires = new_replace_by = None
    if args.expires not in (None, "none"):
        new_expires = expiry.parse_date(args.expires, today)
    if args.replace_by not in (None, "none"):
        new_replace_by = expiry.parse_date(args.replace_by, today)

    data_key, event = _open_box(
        plat, vault, sealed, who, args,
        action=f"open {args.name} to view or change it", log_as="edit", keys=[args.name],
    )
    current = vault.decrypt(data_key, [args.name])[args.name]
    value = _secret(
        plat, vault,
        f"{WINDOW_TITLE} — edit {args.name}",
        f"Value for {args.name}. Tick Show to see it. Save keeps or replaces it.",
        initial=current,
    )
    if not value:
        _log_refused(vault, "failed", event)
        raise errors.error("cancelled — nothing was changed.", f"keybox edit {args.name}")

    changed_value = value != current
    if changed_value:
        _short_value_warning(value)
    saved: list[Entry] = []

    def build(entry: Entry | None) -> Entry:
        if entry is None:
            raise errors.unknown_key(args.name)
        if args.expires is not None:
            entry.expires = new_expires
        if args.replace_by is not None:
            entry.replace_by = new_replace_by
        if changed_value and not dates_given and entry.expires is None:
            entry.replace_by = expiry.default_replace_by(today)  # a fresh key gets a fresh clock
        if entry.expires is None and entry.replace_by is None:
            entry.replace_by = expiry.default_replace_by(today)  # every key has a date (W7)
        if changed_value or dates_given:
            entry.warned = []  # warnings fire again for the new date
        if changed_value and entry.tested:  # what the service said was about the old value
            entry.tested = "not tested" if entry.service else "can't check"
            entry.unsure_on = None
        if args.kind:
            entry.kind = args.kind
        if args.notes is not None:
            entry.notes = args.notes
        saved.append(entry)
        return entry

    vault.put(data_key, [(args.name, value, build)])
    entry = saved[0]
    _log(vault, result="allowed", **event)
    if entry.kind in guard.UNINDEXED_KINDS:
        err(_PASSWORD_NOTE)
    elif not entry.guarded and len(value) >= guard.MIN_GUARD_LEN:
        err(_WEAK_NOTE)
    when = expiry.deadline(entry)
    out(
        f"Saved {args.name} ({'new value' if changed_value else 'value unchanged'})."
        + (f" {when[1].capitalize()}: {when[0]}." if when else "")
    )
    if changed_value and entry.expires and not dates_given:
        out(f"Note: expires is still {entry.expires}. Change it with --expires if the new key differs.")
    return 0


def _pending_backups(vault: Vault, only: list[Path] | None = None) -> int:
    return len(migrate_mod.pending_backups(vault, only))


def _still_open(name: str, entry: Entry) -> list[str]:
    """What isn't settled about this key, each with its next step, so nobody
    has to remember it."""
    again = f"keybox replace {name}"
    return [f"  {name}: {line}" for on, line in (
        (entry.tested == "not tested", "not tested yet. Key Box tests it the next time it's used."),
        (entry.tested == "not sure", "its service won't say if it works. Next: start your app. "
                                     f"If it fails on the key: {again}"),
        (entry.tested == "refused", f"its service refused it. Next: {again}"),
        (daily_mod.waiting(entry), "its old key isn't proven dead. Next: delete the old one at its service, "
                                   f"then {again}"),
        (entry.went_back, f"back on its old key since {entry.went_back}. Next: {again}, with a new key"),
    ) if on]


def cmd_list(args: argparse.Namespace, plat: Platform) -> int:
    vault = Vault(plat.data_dir)
    meta = vault.load_meta()
    today = date.today()
    if args.json:
        _out_json("list", [
            {
                "name": name,
                "kind": entry.kind,
                "expires": entry.expires.isoformat() if entry.expires else None,
                "replace_by": entry.replace_by.isoformat() if entry.replace_by else None,
                "days_left": expiry.days_left(entry, today),
                "added": entry.added.isoformat(),
                "last_used": entry.last_used,
                "folders": list(entry.folders),
                "warned": sorted(entry.warned, reverse=True),
                # 1.3 (UX-07): which service, whether it tested, and the swap's
                # date and the old key's state; never any part of a key
                "service": entry.service or None,
                "tested": entry.tested or None,
                "replaced": entry.replaced.isoformat() if entry.replaced else None,
                "old_key": ("proven dead" if entry.old_dead else entry.old_state or None),
                "old_key_dead": entry.old_dead.isoformat() if entry.old_dead else None,
                "went_back": entry.went_back.isoformat() if entry.went_back else None,
                # WORK-06: moved in from a plain file, so replace it soon
                "replace_soon": entry.replace_soon,
            }
            for name, entry in sorted(meta.entries.items())
        ])
        return 0
    if not meta.entries:
        out("The box is empty. Add a key with: keybox add NAME")
    else:
        rows = [("NAME", "KIND", "EXPIRES", "REPLACE BY", "DAYS LEFT", "LAST USED")]
        for name, entry in sorted(meta.entries.items()):
            left = expiry.days_left(entry, today)
            rows.append((
                f"{name} (replace soon)" if entry.replace_soon else name,
                entry.kind,
                str(entry.expires or "-"),
                str(entry.replace_by or "-"),
                "-" if left is None else ("PAST DUE" if left < 0 else str(left)),
                (entry.last_used or "never")[:16].replace("T", " "),
            ))
        widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
        for row in rows:
            out("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())
        still_open = [line for name, entry in sorted(meta.entries.items()) for line in _still_open(name, entry)]
        if still_open:
            out("Still open:")
            for line in still_open:
                out(line)
    try:
        if vault.load_sealed().hello is None:
            out("WARNING: Windows Hello is off for this box, so it cannot be opened. "
                "Next: run `keybox init --repair-hello` yourself.")
    except errors.KeyboxError:
        out("WARNING: vault.kbx cannot be read. Next: keybox restore")
    waiting = [old.name for old in startover.not_added_again(vault)]
    if waiting:
        out(f"From your old box, not added again yet: {', '.join(waiting)}. Those keys still work until they're "
            "deleted at their services. Next: add each one again (keybox add NAME).")
    kept = _pending_backups(vault)
    if kept:
        out(f"{kept} encrypted backup(s) from `keybox migrate` are kept. "
            "Undo: keybox migrate --undo   Delete: keybox migrate --cleanup")
    return 0


# --- run --------------------------------------------------------------------


def _split_run(argv: list[str]) -> tuple[list[str], list[str]]:
    if "--" not in argv:
        raise errors.error('put "--" before the command.', "keybox run -- <command>")
    at = argv.index("--")
    command = argv[at + 1 :]
    if not command:
        raise errors.error("no command given.", "keybox run -- <command>")
    return argv[:at], command


# saved keys too: `add` then only connects this project to the key (nothing to paste)
CONNECT = "in the project's folder, keybox add NAME for each key it needs, also one already in Key Box"


def _read_pointers(env_files: list[str]) -> list[tuple[Path, dict[str, str]]]:
    """Each env file with its pointers (environment variable name -> key name)."""
    paths = [Path(p) for p in env_files] if env_files else [Path(".env")]
    found: list[tuple[Path, dict[str, str]]] = []
    for path in paths:
        if not path.is_file():
            raise errors.error(
                f"no env file at {path}.", f"{CONNECT}, or use --env-file PATH."
            )
        text, _ = pointers.read_text(path)
        found.append((path.resolve(), pointers.find_pointers(text)))
    if not any(mapping for _, mapping in found):
        shown = ", ".join(str(p) for p in paths)
        raise errors.error(
            f"no keybox: pointers in {shown}, so there is nothing to unlock.",
            f"{CONNECT}, or run the command directly if it needs none.",
        )
    return found


def _risky_first(names: list[str], limit: int) -> str:
    """Every name that could send a key elsewhere, then up to `limit` others.
    An AI app sets dozens of harmless ones: only those may hide behind a count."""
    risky = [name for name in names if runner.can_redirect(name)]
    rest = [name for name in names if name not in risky]
    more = f" and {len(rest) - limit} more" if len(rest) > limit else ""
    return ", ".join(map(printable, [*risky, *rest[:limit]])) + more


def _brought(plat: Platform, box: str) -> tuple[dict[str, str], dict[tuple[str, str], str]]:
    """The environment a command gets, and what the terminal or AI app brought along:
    (sort, name) -> its mark (Meta.seen). No name holds "=", so none can pass for
    a mark of another sort."""
    # The command gets the caller's environment minus everything that would
    # make it load extra code on start-up (NODE_OPTIONS, PYTHONPATH, ...).
    env, removed = runner.clean_environment({**os.environ, **SET_ASIDE})
    changed, new_path = runner.changed_from_login(env, plat.login_environment())
    marks = {("changed", name): runner.mark(name, env[name], box) for name in changed}
    marks |= {("path", place): "=path " + os.path.normcase(place) for place in new_path}
    marks |= {("removed", name): "=removed " + name.upper() for name in removed}
    return env, marks


def _approved_values(
    plat: Platform,
    vault: Vault,
    sealed: Sealed,
    request: ApprovalRequest,
    event: dict[str, Any],
    names: list[str],
    folder: str,
    wanted_in: dict[str, list[str]],
    guard_plan: autoguard.Plan | None = None,
    program: str = "",
    brought: Iterable[str] = (),
) -> dict[str, str]:
    """Approval window, Windows Hello, then only the values that were asked for.

    Approving these keys must expose these keys only. The Hello signature and
    the data key (which opens the whole box) exist only inside this function,
    in bytearrays that are overwritten with zeros before it returns, so
    neither is in this process any more while the approved command runs. What
    this cannot reach is listed in SECURITY.md (copies made inside Windows and
    the crypto library, and Python strings).
    """
    credential = sealed.hello["credential"] if sealed.hello else ""
    challenge = crypto.b64d(sealed.hello["challenge"]) if sealed.hello else b""
    # one window per run, never one per key (W8)
    result = _ask(
        plat, vault, request, _signer(plat, credential, challenge), event
    )
    signature = bytearray()
    data_key = bytearray()
    unguarded = ""
    try:
        if result.error is not None:
            if isinstance(result.error, HelloTimeout):
                raise errors.no_answer()  # silence at the Hello prompt is silence too
            if isinstance(result.error, HelloError):
                raise errors.hello_failed(str(result.error))
            raise result.error
        raw, result.value = result.value, None
        signature = crypto.held(raw)
        del raw
        data_key = crypto.held(_key_from_signature(sealed, signature))
        values = vault.decrypt(data_key, names)  # only the keys that were asked for
        vault.record_use(values, folder, wanted_in, program, brought)  # Allow adds these to what each key has met
        if guard_plan is not None:  # the setting can only be read now, with the box open
            unguarded = _apply_guard(plat, guard_plan, data_key, result.skip_guard)
    except BaseException:
        _log_refused(vault, "failed", event)
        raise
    finally:
        result.value = None
        crypto.wipe(signature, data_key)
    if unguarded:  # only now: the box's key is out of memory before a notice opens
        keyflows.tell_unguarded(plat, unguarded)
    keyflows.test_untested(vault, values, event["agent"])  # saved offline: tested at first use
    return values


def _apply_guard(plat: Platform, chosen: autoguard.Plan, data_key: bytes | bytearray, skip: bool) -> str:
    """SEC-09, decision 4: after the first yes in a git project, add the git
    guard there, or record "Don't add it here". It never stops the run.
    Returns the project's name when it has its own git hook setup, so the guard
    is not on: the caller tells the person (`keyflows.tell_unguarded`)."""
    off = not settings_mod.get(plat.data_dir, "git-guard", data_key)
    try:
        did = autoguard.apply(plat.data_dir, chosen, _install_hook, declined=skip, off=off, data_key=data_key)
    except (OSError, errors.KeyboxError) as exc:
        err(f"keybox: note: couldn't add the git guard to {chosen.repo.name} ({exc}). "
            "Next: keybox guard install, in that project.")
        return ""
    if did == autoguard.ADDED:
        err(f"keybox: added the git guard to {chosen.repo.name}. It only stops a commit that holds a key.")
    elif did == autoguard.MANUAL:
        err("keybox: " + autoguard.manual_line(chosen.repo.name))
        return chosen.repo.name
    return ""


def cmd_run(args: argparse.Namespace, plat: Platform) -> int:
    command: list[str] = args.command
    by_file = _read_pointers(args.env_file)
    env_to_key: dict[str, str] = {}
    for _, mapping in by_file:
        env_to_key.update(mapping)
    names = sorted(set(env_to_key.values()))

    vault = Vault(plat.data_dir)
    meta, sealed = vault.load_all()
    for name in names:
        if name not in meta.entries:
            raise errors.unknown_key(name)
    program = runner.resolve_program(command)
    runner.check_batch_arguments(program, command)
    if sealed.hello is None:
        raise errors.hello_off()

    folder = os.getcwd()
    env, marks = _brought(plat, meta.vault_id)
    # those are shown as keys
    marks = {what: mark for what, mark in marks.items() if what[0] != "changed" or what[1] not in env_to_key}
    # What was here at an earlier yes in this folder is routine: only the rest is said.
    seen = set(meta.seen.get(normalize_folder(folder), ()))
    new = [what for what, mark in marks.items() if mark not in seen]
    changed, new_path, removed = ([name for sort, name in new if sort == wanted]
                                  for wanted in ("changed", "path", "removed"))
    warnings = [plat.data_dir_note]
    inside = runner.is_inside(program, folder)
    if inside:
        warnings.append(
            f"This program is a file inside this project, where anything can put one: {program}"
        )
    if removed:
        warnings.append(
            "Left out, because it can make a program load other code: " + ", ".join(removed) + "."
        )
    if changed:
        warnings.append(
            "New or changed here: " + _risky_first(changed, 3)
            + ". If you didn't expect that, press Esc."
        )
    if new_path:
        warnings.append("Programs can now also come from: " + ", ".join(map(printable, new_path)) + ".")
    public = tuple(sorted(name for name in env_to_key if pointers.is_public_build_name(name)))
    for name in public:
        warnings.append(
            f"{name}: this name gets baked into a public website build. "
            f"The value of {env_to_key[name]} would be published."
        )
    loading = sorted(name for name in env_to_key if runner.loads_code(name))
    if loading:
        warnings.append("Your .env puts a key into " + ", ".join(loading) + ". A setting like that can make a "
                        "program load other code.")
    who = _who(plat)
    # A key is routine only where it has been used before: this working folder
    # AND the folder of every env file that asks for it. Otherwise it is NEW.
    wanted_in: dict[str, list[str]] = {name: [] for name in names}
    for path, mapping in by_file:
        for name in set(mapping.values()) & wanted_in.keys():  # a later file may have overridden it
            wanted_in[name].append(str(path.parent))
    known_places = {name: set(meta.entries[name].folders) for name in names}
    keys = tuple(
        KeyAsk(
            name,
            new_here=not {normalize_folder(place) for place in [folder, *wanted_in[name]]}
            <= known_places[name],
            env_vars=tuple(sorted(env for env, key in env_to_key.items() if key == name)),
        )
        for name in names
    )
    guard_plan = autoguard.plan(plat.data_dir, Path(folder))  # before the yes: the safe value, on
    request = ApprovalRequest(
        agent=who.label,
        agent_detail=who.detail,
        keys=keys,
        command=_command_line(command),
        program=program,
        folder=folder,
        no_scrub=args.no_scrub,
        public_names=public,
        program_inside=inside,
        program_new=any(meta.entries[name].new_program(folder, program) for name in names),
        notes=tuple(note for note in warnings if note),
        env_files=tuple(str(path) for path, _ in by_file),
        guard_line=guard_plan.line if guard_plan else "",
    )
    event: dict[str, Any] = dict(
        action="run", agent=who.label, keys=names, command=_loggable(vault, command),
        folder=folder, argv=command, masking="off" if args.no_scrub else "",
    )
    values = _approved_values(plat, vault, sealed, request, event, names, folder, wanted_in, guard_plan, program,
                              marks.values())
    # From here on this process holds the requested values and nothing else:
    # the Hello signature and the box's data key were dropped inside
    # _approved_values, before the command starts.
    del sealed
    # with the values in hand, mask them exactly too (covers kinds the guard does not index)
    event["command"] = Scrubber(values.values()).scrub_text(event["command"])
    _log(vault, must=True, result="allowed", **event)

    if sys.platform == "win32":  # names are case-insensitive there: no stale twin may survive
        ours = {name.upper() for name in env_to_key}
        env = {name: value for name, value in env.items() if name.upper() not in ours}
    env.update({env_name: values[key] for env_name, key in env_to_key.items()})
    scrub = None if args.no_scrub else list(values.values())
    return runner.run_child(program, command, env, scrub)


# --- check ------------------------------------------------------------------


def cmd_check(args: argparse.Namespace, plat: Platform) -> int:
    if args.install:
        if args.json:
            raise errors.error("--install and --json do not go together.", "use one of them.")
        out(plat.scheduler.install())
        return 0
    vault = Vault(plat.data_dir)
    meta = vault.load_meta()
    due = expiry.due_report(list(meta.entries.values()), date.today())
    if args.json:
        # A look, not a warning: no pop-up, and nothing is marked as warned, so
        # the real daily check still shows everything it would have shown.
        _out_json("check", [
            {
                "name": item.name,
                "which": "expires" if item.which == "expires" else "replace_by",
                "date": item.when.isoformat(),
                "days_left": item.days,
                "status": "past_due" if item.days < 0 else "due_today" if item.days == 0 else "upcoming",
                "threshold": min(t for t in expiry.THRESHOLDS if item.days <= t),
                "new_thresholds": sorted(item.fired, reverse=True),
                "message": item.line(),
            }
            for item in due
        ])
        return 0
    if not due and not any(daily_mod.waiting(entry) for entry in meta.entries.values()):
        out("keybox: nothing is due.")
        return 0
    # WORK-14: one notice a day at most (14, 7 and 1 days, then daily once
    # due), and it leads into the replace flow.
    chosen = {"replace": False}

    def show(title: str, lines: list[str]) -> None:
        for line in lines:
            out(line)
        chosen["replace"] = bool(plat.ui.notify(title, lines, offer=daily_mod.OFFERS[title]))

    notice = daily_mod.run(vault, date.today(), show)
    if notice is None:
        out("keybox: nothing new to show today.")
        return 0
    if chosen["replace"]:
        name = notice.replace[0]
        return keyflows.cmd_replace(argparse.Namespace(name=name, service=None, argv=["replace", name]), plat)
    return 0


# --- migrate ----------------------------------------------------------------


def _review_plan(plan: list[migrate_mod.Item], assume_yes: bool) -> None:
    while True:
        out("Plan (names only; values are never shown):")
        for item in plan:
            action = f"move into the box as {item.key_name}" if item.secret else "leave as it is"
            out(f"  {item.path}: {item.pair.name}  ->  {action}{item.note}")
        if assume_yes:
            return
        out("Press Enter to go ahead, type names to flip (comma-separated), or q to quit.")
        try:
            answer = input("> ").strip()
        except EOFError:
            raise errors.error(
                "migrate needs an answer.", "run it in a terminal, or add --yes."
            ) from None
        if not answer:
            return
        if answer.lower() == "q":
            raise errors.error("migrate cancelled — nothing was changed.")
        flip = {part.strip() for part in answer.split(",")}
        for item in plan:
            if item.pair.name in flip:
                migrate_mod.flip(item)


def cmd_migrate(args: argparse.Namespace, plat: Platform) -> int:
    vault = Vault(plat.data_dir)
    only = [Path(p) for p in args.paths] or None  # with --cleanup / --undo: just these files
    if args.cleanup:
        return _migrate_cleanup(plat, vault, only)
    if args.undo:
        return _migrate_undo(args, plat, vault, only)
    if not args.paths:
        raise errors.error("no files given.", "keybox migrate path\\to\\.env")
    meta, sealed = vault.load_all()

    files = [migrate_mod.read_file(Path(p)) for p in args.paths]
    plan = [item for source in files for item in migrate_mod.plan_file(source)]
    look = [(source.path, lines) for source in files if (lines := migrate_mod.look_at(source))]
    if not plan:
        if look:
            return _say_look_at(look)
        out("Nothing to migrate: no values found (or they are already pointers).")
        return 0
    _review_plan(plan, args.yes)
    chosen = [item for item in plan if item.secret]
    if not chosen:
        out("Nothing chosen. No files were changed.")
        return _say_look_at(look)

    data_key, event = _open_box(
        plat, vault, sealed, _who(plat), args,
        action=f"move {len(chosen)} value(s) from .env files into the box",
        log_as="migrate",
        keys=sorted({item.key_name for item in chosen}),
        files=sorted({str(item.path.resolve()) for item in chosen}),
    )
    try:
        done = migrate_mod.apply(vault, data_key, files, chosen, date.today())
    except BaseException:
        _log_refused(vault, "failed", event)
        raise
    event["keys"] = sorted({item.key_name for item in chosen})
    _log(vault, result="allowed", **event)
    brought = _brought(plat, meta.vault_id)[1].values()
    for project in {item.path.resolve().parent for item in chosen}:  # keys moved in from here may be used here
        vault.welcome({item.key_name for item in chosen if item.path.resolve().parent == project},
                      str(project), brought)

    for line in done.lines:
        out(line)
    out(f"Moved {done.moved} value(s) into the box."
        + ("" if look else " The files now hold keybox: pointers."))
    out("Each one is marked \"replace soon\": it sat in a plain file. Replace it with: keybox replace NAME")
    out("The original files are kept as encrypted backups inside the box.")
    out("Test your apps with `keybox run -- <command>`. Then either:")
    out("  keybox migrate --cleanup   delete the backups (all good)")
    out("  keybox migrate --undo      put the original files back (you only, not an agent)")
    out("Any key that was ever committed or pasted in a chat should be replaced with a new one.")
    return _say_look_at(look)


def _say_look_at(look: list[tuple[Path, list[int]]]) -> int:
    """The lines migrate can't vouch for, by number only: the text may be a key."""
    for path, lines in look:
        numbers = ("line " if len(lines) == 1 else "lines ") + ", ".join(map(str, lines))
        err(f"keybox: NOT clean: {path} {numbers}. Key Box couldn't fully read that, or a comment there may hold a "
            "key, so a key may still be there in plain text. Next: the person opens the file and fixes or deletes "
            f"{'it' if len(lines) == 1 else 'them'}, then you run keybox migrate {path} again.")
    return errors.EXIT_ERROR if look else 0


def _migrate_undo(
    args: argparse.Namespace, plat: Platform, vault: Vault, only: list[Path] | None
) -> int:
    who = _who(plat)
    _owner_only(who, "keybox migrate --undo")  # it writes values back into plain files
    sealed = vault.load_sealed()
    targets = migrate_mod.backup_targets(vault, only)
    if not targets:
        out("No migrate backups to put back.")
        return 0
    data_key, event = _open_box(
        plat, vault, sealed, who, args,
        action=f"put {len(targets)} original .env file(s) back, with their values in plain text",
        log_as="migrate-undo",
        files=targets,
        notes=["This writes secrets back into plain files."],
    )
    try:
        restored = migrate_mod.undo(vault, data_key, only)
    except BaseException:
        _log_refused(vault, "failed", event)
        raise
    _log(vault, result="allowed", **event)
    for path in restored:
        out(f"Restored {path}")
    out("The values are also still in the box. Remove any you do not want with: keybox remove NAME")
    return 0


def _migrate_cleanup(plat: Platform, vault: Vault, only: list[Path] | None) -> int:
    vault.load_meta()
    count = _pending_backups(vault, only)
    if not count:
        out("No migrate backups to delete.")
        return 0
    if not _confirm(
        plat, vault,
        f"{WINDOW_TITLE} — delete backups",
        f"Delete the {count} backup(s) of original .env files that `keybox migrate` kept? "
        "Do this once your apps work with `keybox run`.",
    ):
        raise errors.error("kept the backups — nothing was deleted.")
    migrate_mod.delete_backups(vault, only)
    _log(vault, action="migrate-cleanup", result="allowed")
    out("Backups deleted.")
    return 0


# --- guard ------------------------------------------------------------------

_HOOK_START = "# >>> keybox guard >>>"
_HOOK_END = "# <<< keybox guard <<<"
_IGNORE_LINES = (".env*", "!.env*.example")


def _git(*args: str) -> str:
    """Run git here, found on PATH by full path: Windows would take a `git.exe`
    from the current folder first, where anything could plant one. A project's
    own settings can name programs for git to run, so those two are off."""
    off = ["-c", "log.showSignature=false", "-c", "core.fsmonitor=false",
           "-c", "diff.relative=false"]  # that one would leave out files outside this folder
    try:
        done = subprocess.run([runner.resolve_program(["git"]), *off, *args], capture_output=True)
    except (OSError, errors.KeyboxError):
        raise errors.error("git is not installed or not on PATH.") from None
    if done.returncode != 0:
        said = done.stderr.decode("utf-8", "replace").strip()
        if said and "not a git repository" not in said:
            raise errors.error(f"git failed: {printable(said.splitlines()[0])}", "fix that in git, then try again.")
        raise errors.error("this folder is not inside a git repo.", "cd into the repo first.")
    return done.stdout.decode("utf-8", "surrogateescape")


def _hook_block() -> str:
    python = Path(sys.executable).as_posix()
    return "\n".join([
        _HOOK_START,
        "# Blocks commits that contain a Key Box value. Managed by `keybox guard install`.",
        f'KEYBOX_PY="{python}"',
        'if [ ! -x "$KEYBOX_PY" ]; then',
        '  echo "keybox guard: Python not found at $KEYBOX_PY. Next: keybox guard install" >&2',
        "  exit 1",
        "fi",
        # -I: do not import anything from the repo being committed, or from PYTHONPATH
        'if ! "$KEYBOX_PY" -I -c "import keybox" 2>/dev/null; then',
        '  echo "keybox guard: Key Box is not installed for $KEYBOX_PY, so the commit was stopped. '
        'Next: keybox guard install" >&2',
        "  exit 1",
        "fi",
        '"$KEYBOX_PY" -I -m keybox guard scan || exit 1',
        _HOOK_END,
    ])


def _install_hook(hook: Path) -> None:
    """The guard, in pre-commit and again in commit-msg. The second look is for
    files the project's own pre-commit hook adds after the first one."""
    _write_hook(hook)
    try:
        _write_hook(hook.with_name("commit-msg"))
    except errors.KeyboxError:
        err("keybox: note: this project has its own commit-msg hook that isn't a shell script, so Key Box left it "
            "alone. The guard is on, but doesn't see files your own pre-commit hook adds. "
            "Next: have the commit-msg hook run: keybox guard scan")


def _write_hook(hook: Path) -> None:
    block = _hook_block()
    if hook.exists():
        text = hook.read_text(encoding="utf-8", errors="surrogateescape")
        if _HOOK_START in text and _HOOK_END in text:
            head, rest = text.split(_HOOK_START, 1)
            text = head + block + rest.split(_HOOK_END, 1)[1]
        else:  # someone else's hook: run the guard first, keep the rest
            lines = text.split("\n")
            if lines[0].startswith("#!") and not autoguard._is_shell_script(hook):
                raise errors.error(f"{hook} isn't a shell script, so Key Box left it alone and the guard is NOT on.",
                                   "have that hook run `keybox guard scan` and stop the commit if it fails.")
            at = 1 if lines and lines[0].startswith("#!") else 0
            text = "\n".join(lines[:at] + [block] + lines[at:])
            if at == 0:
                text = "#!/bin/sh\n" + text
    else:
        text = "#!/bin/sh\n" + block + "\n"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_bytes(text.encode("utf-8", "surrogateescape"))
    try:
        hook.chmod(0o755)
    except OSError:
        pass


def _ensure_ignored(gitignore: Path) -> bool:
    text = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    present = {line.strip() for line in text.splitlines()}
    missing = [line for line in _IGNORE_LINES if line not in present]
    if not missing:
        return False
    if text and not text.endswith("\n"):
        text += "\n"
    text += "# Key Box: never commit env files (pointer files are harmless, but stay safe)\n"
    text += "\n".join(_IGNORE_LINES) + "\n"
    gitignore.write_text(text, encoding="utf-8", newline="\n")
    return True


def cmd_guard(args: argparse.Namespace, plat: Platform) -> int:
    vault = Vault(plat.data_dir)
    if args.guard_command == "scan":
        return _guard_scan(plat, vault, history=False)
    if args.guard_command == "history":
        return _guard_scan(plat, vault, history=True)
    if args.guard_command == "refresh":
        return _guard_refresh(vault, args.paths)
    if args.paths:
        raise errors.error("folders only go with `keybox guard refresh`.", "keybox guard --help")
    top = Path(_git("rev-parse", "--show-toplevel").strip())
    hook = Path(_git("rev-parse", "--git-path", "hooks").strip()) / "pre-commit"
    _install_hook(hook)
    added = _ensure_ignored(top / ".gitignore")
    out(f"Guard installed: {hook.resolve()}")
    out(".gitignore " + ("now ignores .env* (except *.example)." if added else "already ignores .env*."))
    if not vault.exists():
        out("Note: there is no vault yet, so there is nothing to check against. Next: keybox setup")
    return 0


def _repo_of(folder: Path) -> Path | None:
    for place in (folder, *folder.parents):
        if (place / ".git").is_dir():
            return place
    return None


def _guard_refresh(vault: Vault, extra: list[str]) -> int:
    """Point existing Key Box hooks at the Python that is running right now.

    A hook holds the full path of the Python it was installed with. After Key
    Box moves (a new install, an upgrade), that path is stale and the hook
    stops every commit. The repos are found from the folders keys were used
    in (meta.json), plus any folders given. Only hooks that already carry the
    Key Box block are touched; nothing is unlocked.
    """
    folders = [Path(text) for text in extra]
    if vault.exists():
        for entry in vault.load_meta().entries.values():
            folders.extend(Path(text) for text in entry.folders)
    repos: list[Path] = []
    for folder in folders:
        try:
            repo = _repo_of(folder.resolve())
        except OSError:
            continue
        if repo is not None and repo not in repos:
            repos.append(repo)
    updated = failed = 0
    for repo in sorted(repos):
        hook = repo / ".git" / "hooks" / "pre-commit"
        try:
            text = hook.read_text(encoding="utf-8", errors="surrogateescape")
        except OSError:
            continue
        if _HOOK_START not in text or _HOOK_END not in text:
            continue
        try:
            _install_hook(hook)
        except OSError as exc:
            failed += 1
            out(f'NOT updated ({exc.strerror or exc}): {repo}   Fix: cd "{repo}"; keybox guard install')
            continue
        updated += 1
        out(f"updated: {repo}")
    out(f"Guard hooks updated: {updated}." + (f" Not updated: {failed}." if failed else ""))
    out('A repo that is not listed and stops a commit: cd "<that repo>"; keybox guard install')
    return 1 if failed else 0


def _guard_scan(plat: Platform, vault: Vault, history: bool) -> int:
    """`scan` is the pre-commit hook (staged changes); `history` checks every commit.

    Neither unlocks the vault: they only read the fingerprints in guard.idx.
    """
    if plat.data_dir_note.startswith(OTHER_BOX):
        # Another box doesn't know your keys. Checking against it, or against
        # none, would switch the guard off without a word.
        err(f"keybox guard: {plat.data_dir_note} It can't check for the keys in your normal box, so "
            + ("the check" if history else "the commit") + " was stopped. Next: unset KEYBOX_HOME and "
            + ("check" if history else "commit") + " again.")
        return 1
    if not vault.exists():
        if history:
            raise errors.no_vault()
        return 0
    try:
        index = vault.load_guard()
    except errors.KeyboxError:
        err("keybox guard: guard.idx cannot be read, so the commit was stopped. "
            "Next: the person runs keybox restore.")
        return 1
    try:
        should = sorted(n for n, entry in vault.load_meta().entries.items() if entry.guarded)
    except errors.KeyboxError:
        # Without the list of keys there is no telling whether guard.idx lost one.
        err("keybox guard: meta.json cannot be read, so Key Box can't tell which keys to check for and "
            + ("the check" if history else "the commit") + " was stopped. "
            "Next: the person runs keybox restore.")
        return 1
    missing = [n for n in should if n not in index["hashes"]]
    if missing and index["hashes"]:
        # One key used after guard.idx was lost must not read as "all watched".
        err(f"keybox guard: Key Box lost the fingerprint of {', '.join(missing)}, so it can't check for "
            + ("them" if len(missing) > 1 else "it") + " and " + ("the check" if history else "the commit")
            + " was stopped. Next: use each once with `keybox run`, which rebuilds it.")
        return 1
    if missing:
        # An emptied or deleted guard.idx would otherwise wave every commit through.
        err(f"keybox guard: guard.idx is missing or empty, but the box has {len(should)} "
            "key(s) it should be watching for, so nothing can be checked and "
            + ("the check" if history else "the commit") + " was stopped. "
            "Next: use each key once with `keybox run`, which rebuilds its fingerprint, "
            "or the person runs keybox restore.")
        return 1
    # --no-textconv and --no-ext-diff: look at the real file contents, never at
    # what a repo-configured filter or diff program says they are.
    # --text: a .gitattributes line such as `*.js -diff` or `binary` must not be
    # able to hide a file's contents from the guard.
    common = ["--no-color", "--no-ext-diff", "--no-textconv", "--text", "--unified=0"]
    # --diff-filter=d: everything but deletions, so also a file that replaces a link.
    look = [*(["log", "--all", "-m", "--format="] if history else ["diff", "--cached"]), "--diff-filter=d"]
    try:
        findings = guard.scan_diff(index, _git("-c", "core.quotepath=off", *look, "-p", *common))
    except guard.DiffUnreadable:
        err("keybox guard: Key Box couldn't follow what git printed, so " + ("the check" if history else "the commit")
            + " was stopped. Next: look for unusual diff settings with `git config --list`.")
        return 1
    paths = _git(*look, "--name-only", "-z").split("\0")
    named = guard.scan_names(index, paths)
    hidden = "a file with a key in its name"  # never print that name: it is the value
    findings = [guard.Finding(hidden, f.line_no, f.key_name) if guard.scan_names(index, [f.path]) else f
                for f in findings]
    if history:
        seen = sorted({(found.path, found.key_name) for found in findings}
                      | {(hidden, key_name) for key_name in named.values()})
        for path, key_name in seen:
            out(f"keybox guard: FOUND — the value of {key_name} is in this repo's history ({path}).")
        if seen:
            out("keybox guard: replace those keys with new ones; git history keeps the old values.")
            return 1
        watched = len(index["hashes"])
        unwatched = sorted(set(vault.load_meta().entries) - set(index["hashes"]))
        if watched:
            out(f"keybox guard: none of the {watched} value{'s' if watched != 1 else ''} the guard watches was "
                "found in any commit on this repo's branches or tags.")
        if unwatched:
            out(f"NOT checked: {', '.join(unwatched)}. The guard can't watch passwords, or values that are short "
                "or simple. Next: search the repo's history for those yourself.")
        elif not watched:
            out("keybox guard: the box has no value the guard watches, so nothing was checked.")
        return 0
    if not findings and not named:
        return 0
    for key_name in sorted(set(named.values())):
        err(f"keybox guard: BLOCKED — the name of a file contains the value of {key_name}.")
    for found in findings:
        err(f"keybox guard: BLOCKED — {found.path} line {found.line_no} "
            f"contains the value of {found.key_name}.")
    err("keybox guard: commit stopped. Next: replace the value with a keybox: pointer, "
        "`git add` the file again, and commit.")
    return 1


# --- log / restore ----------------------------------------------------------


_LOG_TEXT_FIELDS = ("time", "action", "result", "agent", "command", "folder")
_LOG_EXTRA_FIELDS = ("which", "answer", "proof", "masking")  # a key test, how a key's end is known, --no-scrub


def _log_item(event: dict[str, Any]) -> dict[str, Any]:
    """One audit event for `log --json`: the known fields only, with fixed types."""
    item: dict[str, Any] = {name: str(event.get(name) or "") for name in _LOG_TEXT_FIELDS}
    keys = event.get("keys")
    item["keys"] = [str(key) for key in keys] if isinstance(keys, list) else []
    item.update({name: str(event[name]) for name in _LOG_EXTRA_FIELDS if event.get(name)})
    return item


def cmd_log(args: argparse.Namespace, plat: Platform) -> int:
    vault = Vault(plat.data_dir)
    vault.load_meta()
    events = audit.read(vault.paths.audit, args.lines)
    if args.json:
        _out_json("log", [_log_item(event) for event in events])
        return 0
    if not events:
        out("The audit log is empty.")
    for event in events:
        # printable(): a command with a newline or an escape code in it must
        # not be able to draw a fake log line on the screen
        parts = [
            printable(str(event.get("time", "?"))),
            printable(str(event.get("result", "?"))).upper().ljust(7),
            printable(str(event.get("action", "?"))),
        ]
        if event.get("agent"):
            parts.append(f"by {printable(str(event['agent']))}")
        if event.get("keys"):
            parts.append("keys=" + ",".join(printable(str(key)) for key in event["keys"]))
        parts += [f"{name}={printable(str(event[name]))}" for name in _LOG_EXTRA_FIELDS if event.get(name)]
        if event.get("command"):
            parts.append(f"cmd=`{printable(str(event['command']))}`")
        if event.get("folder"):
            parts.append(f"in {printable(str(event['folder']))}")
        out("  ".join(parts))
    return 0


def _restore_lines(back: list[str], lost: list[str], changed: list[str]) -> list[str]:
    """What a restore would do to the keys, by name: never a promise it can't keep."""
    lines = [f"{text}: {', '.join(names)}." for text, names in (
        ("Comes back", back), ("Will be lost", lost), ("Goes back to its earlier value", changed)) if names]
    return lines or ["No key changes; only dates may."]


def cmd_restore(args: argparse.Namespace, plat: Platform) -> int:
    _owner_only(_who(plat), "keybox restore")  # it can drop a key that was just added
    vault = Vault(plat.data_dir)
    if not vault.exists():
        raise errors.no_vault()
    if not vault.has_backup():
        raise errors.error("no backup to restore from.", "nothing was changed.")
    if not _confirm(
        plat, vault,
        f"{WINDOW_TITLE} — restore",
        "Put the box back to its last backup? " + " ".join(_restore_lines(*vault.compare_backup())),
    ):
        raise errors.error("restore cancelled — nothing was changed.")
    count = vault.restore()
    _log(vault, action="restore", result="allowed")
    out(f"Restored the box from backup ({count} key{'s' if count != 1 else ''}).")
    return 0


# --- argument parsing -------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        # argparse would exit with 2, which in Key Box means "denied"
        raise errors.error(f"{message}.", "keybox --help")


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="keybox",
        description="One locked box for your keys and passwords. Agents ask every time.",
    )
    parser.add_argument("--version", action="version", version=f"keybox {__version__}")
    sub = parser.add_subparsers(dest="cmd", metavar="command")

    p = sub.add_parser("setup", help="set up Key Box: six recovery words, Windows Hello, your AI tools "
                                     "(for you only)")
    p.add_argument("--undo", action="store_true",
                   help="put your AI tools' settings back, keeping your own edits (the uninstaller runs it)")
    p.set_defaults(func=setupflow.cmd_setup)

    p = sub.add_parser("start-over", help="lost the paper with your six words? New words, or a new box "
                                          "if Windows Hello was reset too (for you only)")
    p.set_defaults(func=setupflow.cmd_start_over)

    p = sub.add_parser("_pause-hook")  # the AI tools' hook (T12); not listed in --help
    p.add_argument("tool", nargs="?")  # setup writes the tool's id at the end (aitools.plan)
    p.set_defaults(func=setupflow.cmd_pause_hook)

    p = sub.add_parser("init", help="with --repair-hello: turn Windows Hello on again; alone: the same as setup")
    p.add_argument("--repair-hello", action="store_true",
                   help="turn Windows Hello on again for an existing box, using the recovery "
                        "passphrase (after a Windows reset or on a new PC; for you only)")
    p.set_defaults(func=cmd_init)

    service_ids = ", ".join(s.id for s in services.SERVICES)
    p = sub.add_parser("add", help="add a key: Key Box's window opens the service's page; you paste "
                                   "and approve (up to 7 minutes). A key "
                                   "already in the box is connected to this project, with nothing to paste")
    p.add_argument("name")
    p.add_argument("--own", action="store_true",
                   help="give this project a separate key under this name, for example to bill it on its own")
    p.add_argument("--service", metavar="ID",
                   help=f"which built-in service tests it ({service_ids}); "
                        "by default from the name, like OPENAI_API_KEY")
    p.add_argument("--expires", metavar="DATE", help="YYYY-MM-DD or +90d")
    p.add_argument("--replace-by", metavar="DATE", help="YYYY-MM-DD or +180d (default: 180 days from today)")
    p.add_argument("--kind", choices=KINDS, default="other")
    p.add_argument("--notes")
    p.set_defaults(func=keyflows.cmd_add)

    p = sub.add_parser("replace", help="swap a key for a new one; the old one is kept until it is "
                                       "proven dead (up to 7 minutes)")
    p.add_argument("name")
    p.add_argument("--service", metavar="ID", help=f"which built-in service tests it ({service_ids})")
    old = p.add_mutually_exclusive_group()
    old.add_argument("--old-deleted", action="store_true",
                     help="the service won't say if the old key is dead, and the person deleted it there: "
                          "erase Key Box's copy on their word")
    old.add_argument("--back", action="store_true", help="the new key fails: put the old one back")
    p.set_defaults(func=keyflows.cmd_replace)

    p = sub.add_parser("list", help="show names and dates (never values)")
    p.add_argument("--json", action="store_true", help="print one JSON object for other programs (see docs/json.md); never values")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("run", help="run a command with keys, after you approve",
                       usage="keybox run [--env-file PATH] [--no-scrub] -- <command...>")
    p.add_argument("--env-file", action="append", default=[], metavar="PATH",
                   help="file with keybox: pointers (default: .env in this folder)")
    p.add_argument("--no-scrub", action="store_true",
                   help="do not mask keys in the output (you type the folder's name first)")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("edit", help="view or change a key's value or dates")
    p.add_argument("name")
    p.add_argument("--expires", metavar="DATE", help="YYYY-MM-DD, +90d or none")
    p.add_argument("--replace-by", metavar="DATE", help="YYYY-MM-DD, +180d or none")
    p.add_argument("--kind", choices=KINDS)
    p.add_argument("--notes")
    p.set_defaults(func=cmd_edit)

    p = sub.add_parser("remove", help="kill a key at its service and take it out of the box")
    p.add_argument("name")
    p.add_argument("--forget", action="store_true",
                   help="forget it on this PC only: it keeps working at the service")
    p.set_defaults(func=keyflows.cmd_remove)

    p = sub.add_parser("test", help="test a key for a service Key Box doesn't know: your test, one "
                                    "address, approved with Windows Hello; you hear worked or failed")
    p.add_argument("name")
    p.add_argument("--address", required=True, metavar="URL", help="the one https address the key goes to")
    p.add_argument("--header", metavar="NAME", help="send the key in this header")
    p.add_argument("--prefix", metavar="TEXT", help='text before the key in the header, like "Bearer "')
    p.add_argument("--query", metavar="NAME", help="send the key as this query parameter instead")
    p.set_defaults(func=keyflows.cmd_test)

    p = sub.add_parser("setting", help="switch a setting on or off (Windows Hello; off needs its name typed)")
    p.add_argument("setting", choices=tuple(settings_mod.SETTINGS))
    p.add_argument("value", choices=("on", "off"))
    p.set_defaults(func=keyflows.cmd_setting)

    p = sub.add_parser("_guard-notice")  # "didn't add its git guard", shown beside the command; not listed either
    p.set_defaults(func=keyflows.cmd_guard_notice)

    p = sub.add_parser("_watch")  # the old-key watch after a replace; not listed in --help
    p.set_defaults(func=keyflows.cmd_watch)
    sub._choices_actions = [a for a in sub._choices_actions if a.dest not in ("_watch", "_pause-hook", "_guard-notice")]

    p = sub.add_parser("check", help="pop up a warning for keys that are close to their date")
    p.add_argument("--install", action="store_true", help="(re)register the daily + at-login check")
    p.add_argument("--json", action="store_true",
                   help="print what is due as one JSON object: no pop-up, and nothing is marked as warned")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("migrate", help="move values from .env files into the box")
    p.add_argument("paths", nargs="*", metavar="PATH")
    p.add_argument("--yes", action="store_true", help="accept the plan without asking")
    p.add_argument("--cleanup", action="store_true",
                   help="delete the backups migrate kept (all, or only for the given files)")
    p.add_argument("--undo", action="store_true",
                   help="put the original files back from the backups (all, or only the given files)")
    p.set_defaults(func=cmd_migrate)

    p = sub.add_parser("guard", help="git pre-commit guard against committing a key")
    p.add_argument("guard_command", choices=("install", "scan", "history", "refresh"),
                   help="install: add the hook to this repo; scan: what the hook runs; "
                        "history: check every commit of this repo for box values; "
                        "refresh: point the hooks in your known repos at this install "
                        "(after an upgrade or a move)")
    p.add_argument("paths", nargs="*", metavar="FOLDER",
                   help="refresh only: more folders to look in")
    p.set_defaults(func=cmd_guard)

    p = sub.add_parser("log", help="show the audit log")
    p.add_argument("-n", "--lines", type=int, default=30, help="how many events (default 30)")
    p.add_argument("--json", action="store_true", help="print one JSON object for other programs (see docs/json.md); never values")
    p.set_defaults(func=cmd_log)

    p = sub.add_parser("restore", help="put the box back from its automatic backup")
    p.set_defaults(func=cmd_restore)
    return parser


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = _parser()
    typed = list(argv)  # as typed, for the approval window and the audit log
    command: list[str] = []
    if argv and argv[0] == "run" and not {"-h", "--help"} & set(argv[1:2]):
        options, command = _split_run(argv[1:])
        argv = ["run", *options]
    args = parser.parse_args(argv)
    if args.cmd is None:
        parser.print_help()
        raise SystemExit(0)
    args.command = command
    args.argv = typed
    return args


def _drop_plain_last4(platform: Platform) -> None:
    """Repair 3: on open, a box from before it loses the plain last fours."""
    try:
        Vault(platform.data_dir).drop_plain_last4()
    except errors.KeyboxError:
        pass  # busy: the next command does it


def main(argv: list[str] | None = None, platform: Platform | None = None) -> int:
    _utf8_when_piped()
    try:
        args = _parse(list(sys.argv[1:] if argv is None else argv))
        if platform is None:
            from keybox.platform import get_platform

            platform = get_platform()
        _drop_plain_last4(platform)
        return int(args.func(args, platform) or 0)
    except errors.KeyboxError as exc:
        err(exc.line())
        return exc.code
    except KeyboardInterrupt:
        err("keybox: stopped.")
        return 130
    except SystemExit as exc:  # argparse: --help, --version, bad flags
        code = exc.code
        return code if isinstance(code, int) else (0 if code is None else 1)
    except Exception as exc:  # never a traceback, never silence (A5)
        if os.environ.get("KEYBOX_DEBUG"):
            raise
        err(f"keybox: unexpected error ({type(exc).__name__}: {exc}). "
            "Next: run again with KEYBOX_DEBUG=1 to see details.")
        return errors.EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
