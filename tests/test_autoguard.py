"""The git guard installs itself (SEC-09, UX-11, decision 4)."""

import subprocess
from pathlib import Path

import pytest

from keybox.cli import _HOOK_START, _install_hook
from keybox.core import autoguard, settings


@pytest.fixture(autouse=True)
def no_parent_repo(tmp_path, monkeypatch):
    # git must never find a repo above the test folder
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))


def make_repo(path):
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def approve_in(data_dir, folder, decline=False, data_key=None):
    """One approval in `folder`: the line it shows ("" for none)."""
    chosen = autoguard.plan(data_dir, folder)
    if chosen is None:
        return ""
    autoguard.apply(data_dir, chosen, _install_hook, declined=decline, data_key=data_key)
    return chosen.line


def test_installs_on_the_first_approval_and_says_so_once(tmp_path):
    data, repo = tmp_path / "KeyBox", make_repo(tmp_path / "work" / "app")
    (repo / "src").mkdir()
    line = approve_in(data, repo / "src")
    assert line == "Key Box adds its git guard to app. It only stops a commit that holds a key."
    hook = repo / ".git" / "hooks" / "pre-commit"
    assert _HOOK_START in hook.read_text(encoding="utf-8")
    # the same project, from any folder in it: never said again
    assert approve_in(data, repo) == ""
    assert approve_in(data, repo / "src") == ""


def test_never_installs_outside_a_git_repo(tmp_path):
    data, folder = tmp_path / "KeyBox", tmp_path / "plain"
    folder.mkdir()
    assert autoguard.plan(data, folder) is None
    assert not (data / autoguard.FILE).exists()
    assert list(folder.rglob("*")) == []


def test_dont_add_it_here_is_respected_and_never_asked_again(tmp_path):
    # Repair 6: the "no" is kept inside the box, so it is read with the box's key
    data, repo = tmp_path / "KeyBox", make_repo(tmp_path / "app")
    key = new_box(data)
    line = approve_in(data, repo, decline=True, data_key=key)
    assert line  # it was asked once
    for _ in range(5):
        assert approve_in(data, repo, data_key=key) == ""
    assert not (repo / ".git" / "hooks" / "pre-commit").exists()


def test_the_git_guard_setting_off_adds_nothing(tmp_path):
    # Decided in the 1.3 build: the setting lives encrypted in the box, so it is
    # read with the box's key, which Key Box has after the approval's Hello.
    from keybox.core.vault import Vault, make_recovery_wrap

    data, repo = tmp_path / "KeyBox", make_repo(tmp_path / "app")
    key = bytes(range(32))
    Vault(data).create("ab" * 8, make_recovery_wrap("ab" * 8, key, "correct horse battery staple"), None)
    settings.change(data, "git-guard", False, lambda ask: key)
    assert autoguard.plan(data, repo, key) is None
    assert autoguard.plan(data, repo) is not None  # unreadable without the key: the safe value
    assert not (repo / ".git" / "hooks" / "pre-commit").exists()


def test_ux11_three_new_projects_one_line_each_then_silence(tmp_path):
    data = tmp_path / "KeyBox"
    repos = [make_repo(tmp_path / f"p{i}") for i in range(3)]
    shown = [approve_in(data, repo) for repo in repos for _ in range(10)]
    assert [line for line in shown if line] == [
        f"Key Box adds its git guard to p{i}. It only stops a commit that holds a key." for i in range(3)
    ]


def test_an_existing_hook_of_someone_else_is_kept(tmp_path):
    data, repo = tmp_path / "KeyBox", make_repo(tmp_path / "app")
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho theirs\n", encoding="utf-8")
    approve_in(data, repo)
    text = hook.read_text(encoding="utf-8")
    assert _HOOK_START in text and "echo theirs" in text


def test_nothing_runs_in_the_project_before_the_yes_and_git_is_never_taken_from_it(tmp_path, monkeypatch):
    # Repair 1: a git.exe planted in the project must never run. Before the
    # yes nothing runs at all; after it, git comes from PATH by full path.
    data, repo = tmp_path / "KeyBox", make_repo(tmp_path / "app")
    (repo / "git.exe").write_bytes(b"MZ planted")
    monkeypatch.chdir(repo)
    calls = []
    real_run = subprocess.run

    def spy(argv, *args, **kwargs):
        calls.append(list(argv))
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(autoguard.subprocess, "run", spy)
    chosen = autoguard.plan(data, repo)
    assert chosen is not None and calls == []  # before the yes: nothing ran
    autoguard.apply(data, chosen, _install_hook)
    assert calls and all(Path(argv[0]).is_absolute() for argv in calls)
    assert all(not Path(argv[0]).resolve().is_relative_to(repo.resolve()) for argv in calls)
    assert _HOOK_START in (repo / ".git" / "hooks" / "pre-commit").read_text(encoding="utf-8")


# --- repair 5: never added by itself over a hook setup of the project's own --------------------


def test_repair5_a_project_with_core_hookspath_gets_the_how_to_line_once(tmp_path):
    data, repo = tmp_path / "KeyBox", make_repo(tmp_path / "app")
    key = new_box(data)
    subprocess.run(["git", "-C", str(repo), "config", "core.hooksPath", ".githooks"], check=True)
    chosen = autoguard.plan(data, repo)
    assert autoguard.apply(data, chosen, _install_hook, data_key=key) == autoguard.MANUAL
    assert autoguard.apply(data, chosen, _install_hook, data_key=key) == autoguard.DONE  # said once
    assert not (repo / ".githooks").exists() and not (repo / ".git" / "hooks" / "pre-commit").exists()
    assert "keybox guard scan" in autoguard.manual_line("app")
    assert autoguard.plan(data, repo).line == ""  # not asked again


@pytest.mark.parametrize("first_line, added", [
    ("#!/usr/bin/env python", False),
    ("#!C:/Program Files/nodejs/node.exe", False),
    ("echo no shebang", False),
    ("#!/usr/bin/env bash", True),
    ("#!/bin/sh", True),
])
def test_repair5_an_existing_hook_that_is_not_a_shell_script_is_left_alone(tmp_path, first_line, added):
    data, repo = tmp_path / "KeyBox", make_repo(tmp_path / "app")
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"{first_line}\nprint('theirs')\n", encoding="utf-8")
    chosen = autoguard.plan(data, repo)
    kind = autoguard.apply(data, chosen, _install_hook)
    assert (kind == autoguard.ADDED) is added and (kind == autoguard.MANUAL) is not added
    assert (_HOOK_START in hook.read_text(encoding="utf-8")) is added


# --- repair 6: "Don't add it here" and "off" live inside the encrypted box ----------------------


def new_box(data):
    from keybox.core.vault import Vault, make_recovery_wrap

    key = bytes(range(32))
    Vault(data).create("ab" * 8, make_recovery_wrap("ab" * 8, key, "correct horse battery staple"), None)
    return key


def test_repair6_a_planted_plain_record_cannot_switch_the_guard_off(tmp_path):
    import json

    from keybox.core.vault import normalize_folder

    data, repo = tmp_path / "KeyBox", make_repo(tmp_path / "app")
    key = new_box(data)
    (data / autoguard.FILE).write_text(json.dumps({"declined": [normalize_folder(repo)],
                                                   "off": [normalize_folder(repo)]}), encoding="utf-8")
    chosen = autoguard.plan(data, repo)
    assert chosen is not None  # unreadable means guard on
    assert autoguard.apply(data, chosen, _install_hook, data_key=key) == autoguard.ADDED
    assert _HOOK_START in (repo / ".git" / "hooks" / "pre-commit").read_text(encoding="utf-8")


def test_repair6_dont_add_it_here_is_kept_in_the_box_and_still_asked_once(tmp_path):
    from keybox.core.vault import Vault

    data, repo = tmp_path / "KeyBox", make_repo(tmp_path / "app")
    key = new_box(data)
    chosen = autoguard.plan(data, repo)
    assert chosen.line
    autoguard.apply(data, chosen, _install_hook, declined=True, data_key=key)
    plain = (data / autoguard.FILE).read_text(encoding="utf-8")
    assert "declined" not in plain and '"off"' not in plain
    assert Vault(data).read_settings(key)[autoguard.SEALED]["declined"]
    again = autoguard.plan(data, repo)
    assert again is None or again.line == ""  # not asked again
    if again is not None:
        assert autoguard.apply(data, again, _install_hook, data_key=key) == autoguard.DECLINED
    assert autoguard.plan(data, repo, key) is None
    assert not (repo / ".git" / "hooks" / "pre-commit").exists()


# --- a planted plain "added" or "manual" record -------------------------------------------------


@pytest.mark.parametrize("kind", ["added", "manual", "quiet"])
def test_a_planted_plain_record_cannot_stop_the_guard_being_added(tmp_path, kind):
    import json

    from keybox.core.vault import normalize_folder

    data, repo = tmp_path / "KeyBox", make_repo(tmp_path / "app")
    key = new_box(data)
    (data / autoguard.FILE).write_text(json.dumps({kind: [normalize_folder(repo)]}), encoding="utf-8")
    chosen = autoguard.plan(data, repo)
    assert chosen is not None  # the plain file can hide the line, never stop the guard
    assert autoguard.apply(data, chosen, _install_hook, data_key=key) == autoguard.ADDED
    assert _HOOK_START in (repo / ".git" / "hooks" / "pre-commit").read_text(encoding="utf-8")


def test_a_guard_you_took_out_yourself_is_not_put_back(tmp_path):
    # added once per project: the box's own record says so, not the plain file
    data, repo = tmp_path / "KeyBox", make_repo(tmp_path / "app")
    key = new_box(data)
    assert approve_in(data, repo, data_key=key)
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.unlink()
    again = autoguard.plan(data, repo)
    assert again.line == ""
    assert autoguard.apply(data, again, _install_hook, data_key=key) == autoguard.DONE
    assert not hook.exists()
    assert autoguard.plan(data, repo, key) is None
