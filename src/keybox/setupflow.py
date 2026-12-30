"""`keybox setup` and `keybox start-over` (JOURNEY-SPEC flow 1, start over).

Setup, 5 stops (UX-01): open the installer; write six words on paper (or
"Use my own phrase", 12+ characters); type them back; Windows Hello (up to
three prompts, with one sentence recommending a PIN or fingerprint); Enter
to connect the AI tools, each found tool listed ticked. Nothing is written
before Windows Hello, so quitting before stop 4 leaves no box and running
setup again just works (WORK-02). After the box exists, running setup again
goes straight to the AI tools. With no Windows Hello (no PIN), Windows' own
sign-in page opens.

`keybox setup --undo` puts each AI tool's settings back (amendment 1): a
file unchanged since setup byte for byte, a changed one minus Key Box's
marked text and entries only. The uninstaller runs it.

Start over (WORK-11), for when the paper is lost: Windows Hello first. If it
opens the box, new words and nothing else (case A). If not, Key Box asks
whether Hello was reset or you just cancelled; only "reset" sets the old box
aside (never deleted) and builds a new one with new words (case B). The old
list (names, dates, folders) shows; each key is added again under its old
name. The git guard keeps watching the old keys.

Both are for the person only: an agent, or a caller Key Box can't see, is
refused before any window (S5). A program that could summon the words
window could teach the person to type their words into a fake one.
"""

from __future__ import annotations

import argparse
import secrets
import sys
from pathlib import Path
from typing import Any

from keybox import cli, errors
from keybox.core import aitools, crypto, pause, startover, words
from keybox.core.vault import Vault, make_recovery_wrap
from keybox.platform.base import Platform, printable

TITLE = "Key Box \u2014 setup"
HELLO_SENTENCE = (
    "Approve with your PIN or fingerprint. Key Box recommends them over your face. "
    "Windows may ask up to three times."
)
HELLO_AGAIN = "The six words or phrase you just wrote down are still good. Try Windows Hello again?"
BACKUP_DIR = "aitools-backup"  # in the KeyBox folder: copies of each AI tool's settings file
TYPE_BACK = "Type the six words back, in order, one space apart."
NOT_MATCHING = "Those weren't the six words. Here they are again."
OWN_PHRASE = (f"Type your own recovery phrase: {crypto.MIN_PASSPHRASE_LEN} characters or more. "
              "Write it on paper and keep it somewhere safe.")


UNDO_ASK = ("Take Key Box's rules out of your AI tools? Your AI is then no longer told to keep out of your .env "
            "files, and its browser isn't paused while you change a key. Your keys stay in the box.")


def _person_only(plat: Platform, what: str) -> None:
    cli._owner_only(cli._who(plat), what)


def _where(plat: Platform) -> str:
    """Said in the window when the box is not in its normal folder."""
    return plat.data_dir_note + " " if plat.data_dir_note else ""


def choose_phrase(plat: Platform, vault: Vault) -> str | None:
    """Stops 2 and 3: six picked words, written down and typed back; or the
    person's own phrase. None: closed, so nothing is made."""
    note, where = "", _where(plat)
    while True:
        picked = words.pick()
        with cli._one_window(vault):  # nothing of Key Box's may open over the words
            choice = plat.ui.show_words(picked.reveal())
        if choice is None:
            return None
        if choice == "own":
            return _own_phrase(plat, vault)
        typed = cli._secret(plat, vault, TITLE, where + note + TYPE_BACK)
        if typed is None:
            return None
        if words.check_back(picked, typed):
            return picked.phrase()
        note = NOT_MATCHING + " "  # su-k4: shown again (new words: the old ones may be half-copied)


def _own_phrase(plat: Platform, vault: Vault) -> str | None:
    note, where = "", _where(plat)
    while True:
        typed = cli._secret(plat, vault, TITLE, where + note + OWN_PHRASE, confirm=True)
        if typed is None:
            return None
        problem = words.own_phrase_problem(typed, typed)
        if problem is None:
            return typed
        note = problem + " "


def _enroll(plat: Platform, vault: Vault, vault_id: str, data_key: bytes) -> dict[str, Any]:
    """Windows Hello, asked again after a miss, so the words on paper aren't wasted."""
    while True:
        try:
            return cli._enroll_hello(plat, vault_id, data_key, HELLO_SENTENCE)
        except errors.KeyboxError as exc:
            if not cli._confirm(plat, vault, TITLE, f"{exc.message} {HELLO_AGAIN}"):
                raise


def hook_command() -> list[str]:
    """What each AI tool's hook runs: Key Box's own Python, isolated (-I)."""
    return [str(Path(sys.executable)), "-I", "-m", "keybox", "_pause-hook"]


# --- setup ---------------------------------------------------------------------------


def cmd_setup(args: argparse.Namespace, plat: Platform) -> int:
    _person_only(plat, "keybox setup --undo" if args.undo else "keybox setup")
    vault = Vault(plat.data_dir)
    if args.undo:
        return _undo(plat)
    if vault.exists():
        cli.out("Key Box is already set up. Next: connect your AI tools.")
        return _connect(plat)
    if not plat.hello.available():  # one more stop with no PIN: Windows' own page
        plat.open_signin_options()
        raise errors.error("Windows Hello isn't set up on this PC, so Windows' sign-in page opened.",
                           "set up a PIN there, then run setup again.")
    phrase = choose_phrase(plat, vault)
    if phrase is None:
        raise errors.error("setup stopped. Nothing was made.", "run setup again.")
    vault_id = secrets.token_hex(8)
    data_key = crypto.new_data_key()
    hello = _enroll(plat, vault, vault_id, data_key)  # stop 4: nothing written before
    vault.create(vault_id, make_recovery_wrap(vault_id, data_key, phrase), hello)
    phrase = ""
    who = cli._who(plat)
    cli._log(vault, action="setup", result="allowed", agent=who.label, folder=str(plat.data_dir))
    try:
        cli.out("Daily check: " + plat.scheduler.install())
    except errors.KeyboxError as exc:
        cli.out(f"WARNING: {exc.message} Next: {exc.next_step}")
    return _connect(plat)


def _connect(plat: Platform) -> int:
    """Stop 5: each AI tool found, ticked; untick to leave one alone; Enter."""
    if plat.home is None:
        raise errors.error("Key Box can't tell where your AI tools keep their settings.",
                           "paste this line into each tool's instructions: " + aitools.PASTE_LINE)
    found = aitools.detect(plat.home)
    offered = [(tool, aitools.LABELS[tool], found[tool]) for tool in aitools.TOOLS]
    ticked = plat.ui.choose_tools(offered)
    outcomes = aitools.connect(plat.home, ticked or set(), plat.data_dir / BACKUP_DIR, hook_command(),
                               seal=plat.seal, unseal=plat.unseal)
    lines = []
    for outcome in outcomes:
        label = aitools.LABELS[outcome.tool]
        if outcome.status == "connected":
            without = f", but Key Box can't set its {' or '.join(outcome.skipped)} yet" if outcome.skipped else ""
            lines.append(f"Connected {label}{without}.")
            continue
        where = outcome.paste.where if outcome.paste else aitools.instruction_file(outcome.tool, plat.home)
        why = {"not found": f"{label} wasn't found",
               "left alone": f"Left {label} alone",
               "needs paste": (f"Key Box can't connect {label} itself yet" if outcome.detail == "unverified"
                               else f"Key Box couldn't connect {label}: {outcome.detail}")}[outcome.status]
        lines.append(f"{why}. To connect it, paste this line into {where}: {aitools.PASTE_LINE}")
    lines.append("Ready. Ask your AI to add a key, like \"Add my OpenAI key.\"")
    for line in lines:
        cli.out(line)
    plat.ui.notify("Key Box is ready", lines)
    return 0


def _undo(plat: Platform) -> int:
    """Amendment 1: put the AI tools' settings back, keeping the person's edits."""
    if plat.home is None:
        raise errors.error("Key Box can't tell where your AI tools keep their settings.",
                           "take the lines between the keybox marks out of each tool's instructions")
    for odd in aitools.not_ours(plat.data_dir / BACKUP_DIR, plat.home):
        cli.err(f"keybox: left alone: {printable(odd)}. It's in Key Box's undo list, but setup never changes that "
                "file, so another program may have edited the list. Next: the person checks what else changed.")
    # Taking the AI's rules and its browser pause away switches protections off, so a person
    # says yes in a window, whatever started this. A click and not Hello: the uninstaller
    # runs this too, and must work when Hello is broken.
    if aitools.to_undo(plat.data_dir / BACKUP_DIR, plat.home) and not cli._confirm(
            plat, Vault(plat.data_dir), TITLE, UNDO_ASK):
        raise errors.error("undo cancelled, so nothing was changed.", "keybox setup --undo")
    restored = aitools.uninstall(plat.data_dir / BACKUP_DIR, plat.home, plat.unseal)
    left = aitools.left_alone(plat.data_dir / BACKUP_DIR)
    if not restored and not left:
        cli.out("No AI tool settings to put back.")
        return 0
    for path in restored:
        cli.out(f"Put back {path}")
    for path in left:
        cli.err(f"keybox: NOT put back: {path}. It changed since setup and Key Box can't read it now, so "
                "Key Box's lines are still in it. Next: fix the file (a .json file must be valid JSON), then run "
                "keybox setup --undo again.")
    return errors.EXIT_ERROR if left else 0


def cmd_pause_hook(args: argparse.Namespace, plat: Platform) -> int:
    """`keybox _pause-hook`: Claude Code's PreToolUse hook (T12). Blocks the
    AI's browser and screen tools while Key Box changes a key."""
    code, text = pause.claude_code_hook(sys.stdin.read() if sys.stdin else "",
                                        pause.marker_path(plat.data_dir))
    if text:
        cli.err(text)
    return code


# --- start over ------------------------------------------------------------------------


def cmd_start_over(args: argparse.Namespace, plat: Platform) -> int:
    _person_only(plat, "keybox start-over")
    vault = Vault(plat.data_dir)
    sealed = vault.load_sealed()

    signed: list[bytes] = []

    def sign(credential: str, challenge: bytes) -> bytes:
        signed.append(plat.ui.with_window(
            TITLE, "Windows Hello first: if it still opens your box, nothing is lost.",
            lambda hwnd: plat.hello.sign(credential, challenge, hwnd)))
        return signed[-1]

    data_key = startover.open_with_hello(sealed, sign)  # so-k1
    if data_key is not None:  # case A: same box, new words
        phrase = choose_phrase(plat, vault)
        if phrase is None:
            raise errors.error("start over stopped. Your box and your old words are unchanged.",
                               "keybox start-over")
        startover.new_words(vault, data_key, signed[-1], phrase)
        cli._log(vault, action="start-over", result="allowed", agent=cli._who(plat).label,
                 proof="new words")
        cli.out("Windows Hello still opens your box, so nothing was lost. Your new words are set, and "
                "the box has a new lock that the lost ones don't open. An older copy of the KeyBox folder, such as "
                "a PC backup, still opens with them. Next: if someone could have both, replace your keys.")
        return 0
    reset = cli._confirm(
        plat, vault, TITLE,
        "Windows Hello didn't open your box. Was Windows Hello reset, on a new PC or after "
        "Windows was reinstalled? Choose Yes only if it was. If you just cancelled, choose No: "
        "nothing changes.")
    if not reset:
        raise errors.error("Windows Hello didn't open the box, and you said it wasn't reset, so "
                           "nothing changed.", "keybox start-over, and approve with Windows Hello")
    phrase = choose_phrase(plat, vault)
    if phrase is None:
        raise errors.error("start over stopped. Your box is unchanged.", "keybox start-over")
    _, aside, old = startover.start_over(  # a failed Hello here leaves the old box in place
        vault, phrase, lambda vault_id, key: _enroll(plat, vault, vault_id, key))
    cli._log(vault, action="start-over", result="allowed", agent=cli._who(plat).label,
             proof="old box set aside")
    cli.out(f"Your old box is set aside, not deleted: {aside}. If the paper turns up, your old "
            "words still open it: set KEYBOX_HOME to that folder, then run keybox init --repair-hello.")
    if old:
        cli.out("Your keys from before (names only; Key Box can't read them):")
        for key in old:
            used = ", ".join(Path(f).name for f in key.folders) or "no project yet"
            cli.out(f"  {key.name}  ({used})")
        cli.out("Next: for each, make a new key at its service and ask your AI to add it under "
                "the same name, like \"Add my OPENAI_API_KEY\" (keybox add NAME). Then delete the "
                "old key there. keybox list shows the ones still to do.")
        blind = [key.name for key in old if not key.guarded]
        cli.out("The git guard keeps watching the old keys" + (
            f", except {', '.join(blind)}: it can't watch passwords, or values that are short, simple or in many pieces."
            if blind else "."))
    return 0
