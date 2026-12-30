"""The last three before public (EVAL-LAST-THREE.md): one receipt per promise."""

import importlib.metadata
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import FAKE_KEY
from test_cli_guard import git, repo  # noqa: F401  (a real repo with the real hook)
from test_cli_guard import pytestmark as needs_git

from keybox import setupflow
from keybox.core import aitools, pause
from keybox.platform.windows import choose_data_dir

ROOT = Path(__file__).resolve().parent.parent


# --- G: the git guard, when Key Box is pointed at another box (scan 92) --------------------


def notes(tmp_path):
    """The notes Key Box really makes: (another box, your normal box named again, LOCALAPPDATA changed)."""
    known = tmp_path / "known"
    return (choose_data_dir(str(tmp_path / "other"), None, known)[1],
            choose_data_dir(str(known / "KeyBox"), None, known)[1],
            choose_data_dir(None, str(tmp_path / "moved"), known)[1])


def staged(repo, text):  # noqa: F811
    (repo / "app.py").write_text(text)
    git(repo, "add", "app.py")


@needs_git
def test_g1_a_real_commit_with_another_box_stops_and_says_why(repo, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setenv("KB_NOTE", notes(tmp_path)[0])
    staged(repo, f"key = '{FAKE_KEY}'\n")
    done = git(repo, "commit", "-m", "x", check=False)
    assert done.returncode != 0
    assert str(tmp_path / "other") in done.stderr and "KEYBOX_HOME is set" in done.stderr
    assert "commit was stopped" in done.stderr and "Next: unset KEYBOX_HOME" in done.stderr
    assert FAKE_KEY not in done.stdout + done.stderr


# From here on `guard scan` is run directly: it is what the hook runs, and a real
# commit takes about ten seconds on Windows.


@needs_git
@pytest.mark.parametrize("command, stopped", [("scan", "commit was stopped"), ("history", "check was stopped")])
def test_g2_nothing_is_called_clean_after_checking_another_box(repo, box, tmp_path, command, stopped):  # noqa: F811
    staged(repo, "nothing secret\n")
    git(repo, "commit", "--no-verify", "-m", "x")
    box.plat.data_dir_note = notes(tmp_path)[0]
    code, out, err = box.cli("guard", command)
    assert code == 1 and "none of the" not in out
    assert "KEYBOX_HOME is set" in err and stopped in err and "Next: unset KEYBOX_HOME" in err


@needs_git
@pytest.mark.parametrize("which", [1, 2])
def test_g3_with_the_normal_box_nothing_changes(repo, box, tmp_path, which):  # noqa: F811
    box.plat.data_dir_note = notes(tmp_path)[which]
    assert bool(box.plat.data_dir_note) is (which == 2)
    staged(repo, "nothing secret\n")
    assert box.cli("guard", "scan")[0] == 0
    git(repo, "commit", "--no-verify", "-m", "x")
    assert box.cli("guard", "history")[0] == 0
    staged(repo, f"key = '{FAKE_KEY}'\n")
    code, _, err = box.cli("guard", "scan")
    assert code == 1 and "app.py line 1" in err


# --- B: the browser pause (scan 152) -------------------------------------------------------


def hooks_in(home):
    settings = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    return [hook for entry in settings["hooks"]["PreToolUse"] for hook in entry["hooks"]]


@pytest.mark.skipif(sys.platform != "win32", reason="runs the real keybox command, which is Windows only")
def test_b3_the_hook_as_written_works_with_no_git_bash(tmp_path):
    """Run as Claude Code runs it on a PC without Git Bash: with `args` the
    program itself, with no shell; without, PowerShell. Only exit code 2 blocks."""
    home, box = tmp_path / "my home", tmp_path / "my box"
    (home / ".claude").mkdir(parents=True)
    box.mkdir()
    aitools.connect(home, {"claude-code"}, tmp_path / "backup", setupflow.hook_command())
    (hook,) = hooks_in(home)
    line = ([hook["command"], *hook["args"]] if "args" in hook
            else ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", hook["command"]])

    def run():
        return subprocess.run(line, cwd=tmp_path, capture_output=True, text=True, timeout=60,
                              env={**os.environ, "KEYBOX_HOME": str(box)},
                              input=json.dumps({"tool_name": "mcp__claude-in-chrome__navigate"}))

    quiet = run()
    assert quiet.returncode == 0, quiet.stderr
    pause.start_key_change(pause.marker_path(box))
    blocked = run()
    assert blocked.returncode == 2 and "paused" in blocked.stderr


def test_b4_setup_twice_adds_one_hook_and_undo_leaves_yours(tmp_path):
    home, backup = tmp_path / "home", tmp_path / "backup"
    settings = home / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    # yours: one is a plain line, one runs your own script with the same Python as Key Box
    yours = [{"type": "command", "command": "mine"},
             {"type": "command", "command": sys.executable, "args": ["my-own-check.py"]}]
    settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": yours}]}}))
    aitools.connect(home, {"claude-code"}, backup, setupflow.hook_command())
    aitools.connect(home, {"claude-code"}, backup, setupflow.hook_command())
    assert hooks_in(home)[:2] == yours and len(hooks_in(home)) == 3
    data = json.loads(settings.read_text(encoding="utf-8"))
    data["model"] = "changed after setup"  # so undo can't just put the old file back
    settings.write_text(json.dumps(data))
    aitools.uninstall(backup, home)
    assert hooks_in(home) == yours


# --- V: what the installer brings in (scan 173) --------------------------------------------


def plain(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def test_v1_everything_the_installer_brings_in_has_a_fixed_version():
    from packaging.requirements import Requirement

    pins = dict(line.split("==") for line in (ROOT / "constraints.txt").read_text(encoding="utf-8").splitlines()
                if line and not line.startswith("#"))
    pins = {plain(name): version for name, version in pins.items()}
    block = (ROOT / "pyproject.toml").read_text(encoding="utf-8").split("dependencies = [")[1].split("]")[0]
    waiting = [(Requirement(text), "") for text in re.findall(r'"(.+?)",?\n', block)]
    seen = set()
    while waiting:
        need, extra = waiting.pop()
        if need.marker and not need.marker.evaluate({"extra": extra, "sys_platform": "linux"}):
            continue
        for part in need.extras or {""}:
            if (plain(need.name), part) in seen:
                continue
            seen.add((plain(need.name), part))
            waiting += [(Requirement(text), part) for text in importlib.metadata.requires(need.name) or []]
    names = {name for name, _ in seen}  # on Linux; on Windows it brings in nothing (test_docs.py)
    assert {"cryptography", "cffi", "pycparser"} <= names  # the walk goes deeper than the first list
    assert names <= set(pins), f"no fixed version: {sorted(names - set(pins))}"
