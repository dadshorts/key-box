"""`keybox guard`: a real git repo, a real pre-commit hook, real commits."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import FAKE_KEY, FAKE_URL, PASSPHRASE

from keybox import cli, errors

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

REAL_GIT = shutil.which("git")
LAUNCHER = Path(__file__).with_name("kb_fake_cli.py")


def git(repo, *args, env=None, check=True):
    done = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8", env=env)
    if check:
        assert done.returncode == 0, done.stderr
    return done


@pytest.fixture
def repo(box, tmp_path, monkeypatch):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.add("SUPABASE_DB_URL", FAKE_URL)
    folder = tmp_path / "travelapp"
    folder.mkdir()
    git(folder, "init", "-q")
    git(folder, "config", "user.email", "test@example.test")
    git(folder, "config", "user.name", "Test")
    monkeypatch.chdir(folder)

    # Point the hook at the test launcher, which uses the fake platform + this box.
    wrapper = tmp_path / "hook-python"
    wrapper.write_text(f'#!/bin/sh\n[ "$2" = "-c" ] && exit 0\nshift; shift; shift\nKB_ROOT="{tmp_path}" exec "{sys.executable}" "{LAUNCHER}" "$@"\n')
    wrapper.chmod(0o755)
    monkeypatch.setattr(cli.sys, "executable", str(wrapper))
    assert box.cli("guard", "install")[0] == 0
    return folder


def test_install_writes_hook_and_gitignore(repo):
    hook = repo / ".git" / "hooks" / "pre-commit"
    text = hook.read_text()
    assert text.startswith("#!/bin/sh\n") and "-m keybox guard scan" in text
    assert os.access(hook, os.X_OK)
    ignore = (repo / ".gitignore").read_text().splitlines()
    assert ".env*" in ignore and "!.env*.example" in ignore


def test_gitignore_ignores_env_files_but_not_examples(repo):
    for name in (".env", ".env.local", ".env.example", ".env.local.example", "app.py"):
        (repo / name).write_text("x=1\n")
    ignored = git(repo, "status", "--porcelain", "--ignored").stdout
    assert "!! .env\n" in ignored and "!! .env.local\n" in ignored
    assert "?? .env.example\n" in ignored and "?? .env.local.example\n" in ignored


def test_install_twice_is_idempotent(repo, box):
    hook = repo / ".git" / "hooks" / "pre-commit"
    first, first_ignore = hook.read_text(), (repo / ".gitignore").read_text()
    code, out, _ = box.cli("guard", "install")
    assert code == 0 and "already ignores" in out
    assert hook.read_text() == first and (repo / ".gitignore").read_text() == first_ignore


def test_install_keeps_an_existing_hook(repo, box):
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho custom hook ran\nexit 0\n")
    box.cli("guard", "install")
    text = hook.read_text()
    assert text.index("keybox guard scan") < text.index("echo custom hook ran")  # guard runs first
    assert text.startswith("#!/bin/sh\n") and "exit 0" in text


def test_a4_commit_with_a_real_value_is_blocked(repo):
    (repo / "config.js").write_text(f'const a = 1;\nconst key = "{FAKE_KEY}";\n')
    git(repo, "add", "config.js")
    done = git(repo, "commit", "-m", "oops", check=False)
    assert done.returncode != 0
    assert "keybox guard: BLOCKED — config.js line 2 contains the value of OPENAI_API_KEY." in done.stderr
    assert FAKE_KEY not in done.stderr + done.stdout  # names the file and line, never the value
    assert git(repo, "log", "--oneline", check=False).stdout == ""  # nothing was committed


def test_a_database_url_is_blocked_too(repo):
    (repo / "settings.py").write_text(f"DEBUG = True\n\nDATABASE = '{FAKE_URL}'\n")
    git(repo, "add", "settings.py")
    done = git(repo, "commit", "-m", "oops", check=False)
    assert done.returncode != 0 and "settings.py line 3" in done.stderr
    assert "SUPABASE_DB_URL" in done.stderr and "p4ss" not in done.stderr


def test_clean_commit_and_pointer_file_pass(repo):
    (repo / "app.py").write_text("print('hello')\n")
    (repo / "env.sample").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    git(repo, "add", "app.py", "env.sample", ".gitignore")
    done = git(repo, "commit", "-m", "fine", check=False)
    assert done.returncode == 0, done.stderr


def test_a4_git_grep_finds_no_vault_value_after_the_guard(repo):
    (repo / "app.py").write_text("print('hello')\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-m", "one")
    (repo / "leak.txt").write_text(f"token: {FAKE_KEY}\n")
    git(repo, "add", "leak.txt")
    assert git(repo, "commit", "-m", "two", check=False).returncode != 0
    git(repo, "reset", "-q", "leak.txt")
    (repo / "leak.txt").unlink()
    for value in (FAKE_KEY, FAKE_URL):
        found = git(repo, "grep", "-F", value, "HEAD", check=False)
        assert found.returncode == 1 and found.stdout == ""  # 1 = no match


def test_only_staged_additions_count(repo):
    (repo / "notes.txt").write_text(f"old secret {FAKE_KEY}\n")
    git(repo, "add", "notes.txt")
    assert git(repo, "commit", "-m", "blocked", check=False).returncode != 0
    git(repo, "commit", "--no-verify", "-m", "forced past the guard")
    (repo / "notes.txt").write_text("cleaned up\n")  # removing the value must be allowed
    git(repo, "add", "notes.txt")
    assert git(repo, "commit", "-m", "remove secret", check=False).returncode == 0


def test_hook_never_asks_for_hello(repo, box):
    before = len(box.plat.hello.sign_calls)
    (repo / "config.js").write_text(f'k = "{FAKE_KEY}"\n')
    git(repo, "add", "config.js")
    env = dict(os.environ, KB_HELLO="fail")  # Hello would fail if the hook tried it
    done = git(repo, "commit", "-m", "x", env=env, check=False)
    assert done.returncode != 0 and "BLOCKED" in done.stderr
    assert len(box.plat.hello.sign_calls) == before


def test_values_removed_from_the_box_no_longer_block(repo, box, test_build):
    # decision WORK-10 (1.3): remove takes a key out once its service refuses it
    box.plat.ui.on_watch = lambda: test_build.keys.discard(FAKE_KEY)
    assert box.cli("remove", "OPENAI_API_KEY")[0] == 0
    (repo / "old.txt").write_text(f"retired key {FAKE_KEY}\n")
    git(repo, "add", "old.txt")
    assert git(repo, "commit", "-m", "ok now", check=False).returncode == 0


def test_scan_without_a_vault_passes(plat, capsys, tmp_path, monkeypatch):
    folder = tmp_path / "r"
    folder.mkdir()
    git(folder, "init", "-q")
    monkeypatch.chdir(folder)
    assert cli.main(["guard", "scan"], plat) == 0


def test_damaged_index_stops_the_commit_with_a_clear_line(repo, box, capsys):
    (box.dir / "guard.idx").write_text("not json")
    code, _, err = box.cli("guard", "scan")
    assert code == 1 and "guard.idx cannot be read" in err


def test_install_outside_a_repo_is_a_clear_error(box, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    code, _, err = box.cli("guard", "install")
    assert code == errors.EXIT_ERROR and "not inside a git repo" in err


def test_worktree_and_custom_hooks_path_are_respected(repo, box, tmp_path):
    hooks = tmp_path / "shared-hooks"
    git(repo, "config", "core.hooksPath", str(hooks))
    box.cli("guard", "install")
    assert (hooks / "pre-commit").exists()


def test_history_check_finds_a_value_in_an_old_commit(repo, box):
    (repo / "notes.txt").write_text(f"old secret {FAKE_KEY}\n")
    git(repo, "add", "notes.txt")
    git(repo, "commit", "--no-verify", "-m", "before the guard existed")
    (repo / "notes.txt").write_text("cleaned up\n")
    git(repo, "add", "notes.txt")
    git(repo, "commit", "-m", "remove secret")
    before = len(box.plat.hello.sign_calls)
    code, out, err = box.cli("guard", "history")
    assert code == 1
    assert "FOUND \u2014 the value of OPENAI_API_KEY is in this repo's history (notes.txt)." in out
    assert "replace those keys" in out and FAKE_KEY not in out + err
    assert len(box.plat.hello.sign_calls) == before  # no unlock


def test_history_check_on_a_clean_repo(repo, box):
    (repo / "app.py").write_text("print('hello')\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-m", "clean")
    code, out, _ = box.cli("guard", "history")
    assert code == 0 and "none of the 2 values the guard watches was found in any commit" in out
    assert "NOT checked" not in out


@pytest.mark.parametrize("command", ["install", "scan", "history"])
def test_git_is_never_taken_from_the_project(repo, box, monkeypatch, command):
    # Windows looks in the current folder first, so a planted git.exe would run.
    (repo / "git.exe").write_bytes(b"MZ planted")
    calls = []
    real_run = subprocess.run

    def spy(argv, *args, **kwargs):
        calls.append(argv[0])
        # never start what the bare name would find: the real git stands in for it
        return real_run([REAL_GIT, *argv[1:]], *args, **kwargs)

    monkeypatch.setattr(cli.subprocess, "run", spy)
    assert box.cli("guard", command)[0] == 0
    assert calls and all(Path(program).is_absolute() for program in calls)
    assert all(not Path(program).resolve().is_relative_to(repo.resolve()) for program in calls)


def test_guard_install_without_git_says_so(repo, box, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "nothing-here"))
    code, _, err = box.cli("guard", "install")
    assert code != 0 and "git is not installed or not on PATH" in err


# --- the guard never says more than it checked (21 Dec 2026) --------------------------------


def test_history_names_the_keys_it_could_not_look_for(repo, box):
    box.add("ROUTER_ADMIN_PASSWORD", "hunter2-FAKE-pass", "--kind", "password")
    code, out, _ = box.cli("guard", "history")
    assert code == 0 and "NOT checked: ROUTER_ADMIN_PASSWORD" in out and "Next: search" in out


def test_history_looks_inside_merge_commits(repo, box):
    git(repo, "commit", "--allow-empty", "-m", "base")
    main_branch = git(repo, "branch", "--show-current").stdout.strip()
    git(repo, "checkout", "-q", "-b", "side")
    git(repo, "commit", "--allow-empty", "-m", "side")
    git(repo, "checkout", "-q", main_branch)
    git(repo, "commit", "--allow-empty", "-m", "main")
    git(repo, "merge", "--no-ff", "--no-commit", "side")
    (repo / "merged.txt").write_text(f"slipped in {FAKE_KEY}\n")
    git(repo, "add", "merged.txt")
    git(repo, "commit", "--no-verify", "-m", "merge")
    (repo / "merged.txt").write_text("gone\n")
    git(repo, "add", "merged.txt")
    git(repo, "commit", "-m", "cleaned")
    code, out, _ = box.cli("guard", "history")
    assert code == 1 and "merged.txt" in out


def test_losing_some_fingerprints_stops_the_commit_and_names_the_keys(repo, box):
    import json

    second = "sk-test-FAKE-second-0123456789abcdefghijk"
    box.add("SECOND_KEY", second)
    index = json.loads((box.dir / "guard.idx").read_text())
    del index["hashes"]["SECOND_KEY"]  # lost, then rebuilt by using one key only
    (box.dir / "guard.idx").write_text(json.dumps(index))
    (repo / "leak.txt").write_text(f"key = {second}\n")
    git(repo, "add", "leak.txt")
    code, _, err = box.cli("guard", "scan")
    assert code == 1 and "SECOND_KEY" in err and "keybox run" in err


def test_install_leaves_a_hook_that_is_not_a_shell_script_alone_and_says_so(repo, box):
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/usr/bin/env python3\nprint('mine')\n")
    code, out, err = box.cli("guard", "install")
    assert code == errors.EXIT_ERROR and "the guard is NOT on" in err and "Guard installed" not in out
    assert hook.read_text() == "#!/usr/bin/env python3\nprint('mine')\n"


def test_a_git_failure_that_is_not_a_missing_repo_says_what_git_said(repo, box):
    (repo / ".git" / "config").write_text("[broken")
    code, _, err = box.cli("guard", "install")
    assert code == errors.EXIT_ERROR and "git failed:" in err and "not inside a git repo" not in err
