"""The git guard installs itself (decision 4, SEC-09, UX-11).

The first time you add a key, or approve one for a run, inside a git repo, Key Box adds
its pre-commit guard there and says so in one line, with "Don't add it here".
Each repo is recorded by its top folder, so the line shows once per project
and never again. "Don't add it here" is recorded too, and that project is
never asked again. Outside a git repo nothing happens.

The caller passes `install_hook(hook_path)`, the same writer `keybox guard
install` uses, so there is one hook format.

Use it in two steps: `plan()` before the approval window (its line goes in
the window), `apply()` after the yes.

Before the yes nothing runs in the project: `plan()` only looks for a `.git`
folder or file on disk. git itself runs only in `apply()`, after the yes, and
is found the way the approved command is (`runner.resolve_program`): on PATH,
never in the current folder, where anything could plant a `git.exe`.

Any record that stops the guard being added ("Don't add it here", "the
setting was off", "added already", "has its own hooks") is kept inside the
encrypted box, like the protective settings (repair 6). The plain file only
holds a "quiet" list that hides the line; if the box's record can't be read,
the guard is added after the yes. Editing the plain file can hide the line,
never stop the guard.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from keybox import errors
from keybox.core import runner, settings, state
from keybox.core.vault import normalize_folder

FILE = "guard-projects.json"
ADDED, DECLINED, OFF, MANUAL = "added", "declined", "off", "manual"  # what apply() did
DONE = "done"  # apply() had nothing to do: ADDED or MANUAL before
QUIET = "quiet"  # plain: the line was shown and answered; only hides the line
SEALED = "guard-projects"  # the key of the per-project record inside the box's encrypted settings
SHELLS = frozenset({"sh", "bash", "dash", "zsh", "ksh", "ash"})


@dataclass(frozen=True)
class Plan:
    repo: Path  # the repo's top folder
    folder: Path  # where the approval happened: git runs here, after the yes
    line: str  # the one line to show, next to "Don't add it here"


def _repo_top(folder: Path) -> Path | None:
    """The nearest folder at or above `folder` holding `.git` (a folder, or a
    file for a worktree). Reads the disk only; stops at GIT_CEILING_DIRECTORIES
    as git does."""
    ceilings = {
        os.path.normcase(os.path.abspath(entry))
        for entry in os.environ.get("GIT_CEILING_DIRECTORIES", "").split(os.pathsep) if entry
    }
    here = Path(os.path.abspath(folder))
    while True:
        if (here / ".git").exists():
            return here
        if here.parent == here or os.path.normcase(str(here.parent)) in ceilings:
            return None
        here = here.parent


def _git(folder: Path, *args: str) -> str | None:
    """Run git in `folder`. Only after the yes."""
    try:
        program = runner.resolve_program(["git"])
        done = subprocess.run([program, *args], cwd=folder, capture_output=True)
    except (OSError, errors.KeyboxError):  # git missing, or the folder is gone
        return None
    if done.returncode != 0:
        return None
    return done.stdout.decode("utf-8", "surrogateescape").strip()


def plan(data_dir: Path, folder: Path, data_key: bytes | bytearray | None = None) -> Plan | None:
    """What to add in this folder, or None: not a git repo, the git guard
    setting is off, already added once, or you said "Don't add it here".

    The setting lives encrypted in the box: pass the box's key to read it.
    Without it the setting reads as on, its safe value."""
    if not settings.get(data_dir, "git-guard", data_key):
        return None
    repo = _repo_top(folder)
    if repo is None:
        return None
    record = state.read(data_dir / FILE)
    key = normalize_folder(repo)
    if data_key and _sealed_kind(data_dir, data_key, key):
        return None
    if key in record.get(QUIET, []):  # answered before: no line; after the yes the box decides
        return Plan(repo, Path(folder), "")
    return Plan(repo, Path(folder), f"Key Box adds its git guard to {repo.name}. It only stops a commit that holds a key.")


def _sealed(data_dir: Path, data_key: bytes | bytearray) -> dict[str, list[str]]:
    from keybox.core.vault import Vault

    try:
        record = Vault(data_dir).read_settings(data_key).get(SEALED)
    except errors.KeyboxError:
        return {}
    return record if isinstance(record, dict) else {}


def _sealed_kind(data_dir: Path, data_key: bytes | bytearray, key: str) -> str:
    """What the box's own record says of this project, or "" (also when unreadable)."""
    record = _sealed(data_dir, data_key)
    for kind in (DECLINED, OFF, ADDED, MANUAL):
        names = record.get(kind)
        if isinstance(names, list) and key in names:
            return kind
    return ""


def _change_sealed(data_dir: Path, data_key: bytes | bytearray, change: Callable[[dict], None]) -> None:
    from keybox.core.vault import Vault

    vault = Vault(data_dir)
    current = vault.read_settings(data_key)
    record = current.get(SEALED)
    record = record if isinstance(record, dict) else {}
    change(record)
    current[SEALED] = record
    vault.write_settings(bytes(data_key), current)


def _is_shell_script(hook: Path) -> bool:
    """Does the hook's first line run it with a shell (#!/bin/sh, #!/usr/bin/env bash)?"""
    try:
        with hook.open("rb") as handle:
            first = handle.readline(512).decode("utf-8", "replace").strip()
    except OSError:
        return False
    if not first.startswith("#!"):
        return False
    words = first[2:].replace("\\", "/").split()
    program = words[0].rsplit("/", 1)[-1].lower() if words else ""
    if program in ("env", "env.exe") and len(words) > 1:
        program = words[1].rsplit("/", 1)[-1].lower()
    return program.removesuffix(".exe") in SHELLS


def manual_line(project: str) -> str:
    """Repair 5: said once, instead of adding the guard over the project's own hooks."""
    return (f"Key Box didn't add its git guard to {project}, because that project has its own "
            "git hook setup. To add it, have its pre-commit hook run: keybox guard scan")


def apply(
    data_dir: Path, chosen: Plan, install_hook: Callable[[Path], None], *, declined: bool = False,
    off: bool = False, data_key: bytes | bytearray | None = None,
) -> str:
    """After the yes. Adds the guard, or records "Don't add it here". Returns
    what it did: ADDED, DECLINED, OFF or MANUAL, or DONE for nothing.

    `off`: the git-guard setting turned out to be off once the box was open
    (before the yes it can't be read, so the line showed). Nothing is added,
    and the project is not asked again while the setting stays off.

    MANUAL (repair 5): the project sets core.hooksPath, or already has a
    pre-commit hook that isn't a shell script. Nothing is added; the caller
    shows `manual_line` once, to the person too: the approval window said the
    guard would be added, because git can't be asked before the yes.

    `data_key`: the box's key, which Key Box has after the yes. The record is
    read from and written to the box with it (repair 6); without it nothing
    that stops the guard can be kept."""
    key = normalize_folder(chosen.repo)
    kind = OFF if off else DECLINED if declined else ADDED
    if not declined and data_key:
        before = _sealed_kind(data_dir, data_key, key)
        if before:  # kept in the box: nothing to do
            return DONE if before in (ADDED, MANUAL) else before
    if kind == ADDED:
        if _git(chosen.folder, "config", "--get", "core.hooksPath"):
            kind = MANUAL
        else:
            hooks = _git(chosen.folder, "rev-parse", "--git-path", "hooks")
            if not hooks:
                raise errors.error("git could not say where this project's hooks go.",
                                   "keybox guard install, in that project.")
            hook = (chosen.folder / hooks).resolve() / "pre-commit"
            if hook.exists() and not _is_shell_script(hook):
                kind = MANUAL
            else:
                install_hook(hook)

    def add_to(data: dict, name: str) -> None:
        names = data.setdefault(name, [])
        if key not in names:
            names.append(key)

    if data_key:
        _change_sealed(data_dir, data_key, lambda record: add_to(record, kind))
    elif kind in (DECLINED, OFF):
        return kind  # can't be kept without the box: the line shows again next time
    state.update(data_dir / FILE, lambda data: add_to(data, QUIET))
    return kind


def setting_on_again(data_dir: Path, data_key: bytes | bytearray) -> None:
    """The git-guard setting was switched back on: projects passed over while
    it was off get their one line again."""
    passed_over = _sealed(data_dir, data_key).get(OFF)
    passed_over = passed_over if isinstance(passed_over, list) else []
    _change_sealed(data_dir, data_key, lambda record: record.pop(OFF, None))

    def unquiet(data: dict) -> None:
        data[QUIET] = [name for name in data.get(QUIET, []) if name not in passed_over]

    state.update(data_dir / FILE, unquiet)
