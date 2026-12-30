"""The 22 December scan, issues 1, 2 and 7 to 13: files, settings and programs
planted where Key Box starts from. Harmless stand-ins, fake keys, temp folders."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import FAKE_KEY

from keybox import errors
from keybox.cli import _hook_block, main
from keybox.core import runner
from keybox.platform.windows import scheduler

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="a Windows rule")
ROOT = Path(__file__).resolve().parents[1]
WINDOW = ("import tkinter as tk; from keybox.platform.windows import dialogs; "
          "root = dialogs._open_tk(tk); root.withdraw(); root.destroy(); print('opened')")


@pytest.fixture
def normal_terminal(monkeypatch):
    """Some terminals (this one) switch the current-folder search off for
    everything they start, which would make these tests pass for free."""
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)


def start(flags, code, cwd, **env):
    # PYTHONPATH and friends come in as an AI's terminal would set them
    return subprocess.run([sys.executable, *flags, "-c", code], cwd=cwd, env={**os.environ, **env},
                          capture_output=True, text=True, timeout=60)


def planted(path, marker):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"open({str(marker)!r}, 'w').write('ran')\n")


# --- 1 and 2: Key Box's own process loads nothing from the folder or terminal -----


@windows_only
@pytest.mark.parametrize("flags", [("-P",), ("-I",)])  # however Key Box was started
@pytest.mark.parametrize("name", [".Tk.py", ".tk.py"])
def test_a_tk_profile_file_in_the_project_never_runs(tmp_path, monkeypatch, flags, name):
    monkeypatch.delenv("HOME", raising=False)
    marker = tmp_path / "ran.txt"
    planted(tmp_path / name, marker)
    done = start(flags, WINDOW, tmp_path)
    assert "opened" in done.stdout, done.stderr
    assert not marker.exists()


@windows_only
@pytest.mark.parametrize("setting, script", [("TCL_LIBRARY", "init.tcl"), ("TK_LIBRARY", "tk.tcl")])
def test_a_terminal_setting_cannot_pick_the_windows_own_scripts(tmp_path, setting, script):
    marker = tmp_path / "ran.txt"
    folder = tmp_path / "scripts"
    folder.mkdir()
    (folder / script).write_text(f"set f [open {{{marker.as_posix()}}} w]; puts $f x; close $f\n")
    done = start(("-I",), WINDOW, tmp_path, **{setting: str(folder)})
    assert "opened" in done.stdout, done.stderr
    assert not marker.exists()


def test_a_terminal_setting_cannot_pick_openssls_modules(tmp_path):
    """OPENSSL_CONF can name a library to load. A config that breaks TLS shows
    whether it was read at all."""
    conf = tmp_path / "openssl.cnf"
    conf.write_text("openssl_conf = i\n[i]\nproviders = p\n[p]\nnone = n\n[n]\nmodule = nothing\nactivate = 1\n")
    code = "import keybox, ssl; ssl.create_default_context(); print('fine')"
    assert "fine" in start(("-I",), code, tmp_path, OPENSSL_CONF=str(conf)).stdout


def test_the_approved_command_still_gets_those_settings(tmp_path):
    code = "import keybox; print(keybox.SET_ASIDE)"
    assert "mine.cnf" in start(("-I",), code, tmp_path, OPENSSL_CONF="mine.cnf").stdout


def every_launcher():
    """Each command line that starts Key Box, as it is really written."""
    from keybox import setupflow

    yield "the scheduled task", scheduler.check_command()[1]
    yield "the browser pause hook", " ".join(setupflow.hook_command())
    yield "the git hook", _hook_block()
    yield "the old-key watcher", (ROOT / "src/keybox/keyflows.py").read_text(encoding="utf-8")
    yield "the keybox command", (ROOT / "install.ps1").read_text(encoding="utf-8")
    yield "the uninstaller", (ROOT / "scripts/uninstall.ps1").read_text(encoding="utf-8")
    yield "the reference's command", (ROOT / "docs" / "reference.md").read_text(encoding="utf-8")


def test_every_launcher_ignores_python_settings_from_the_terminal():
    import re

    for who, text in every_launcher():
        flags = re.findall(r'"?(-[A-Za-z]+)"?,? "?-(?:m"?,? "?keybox|c "import keybox)', text)
        assert flags and set(flags) == {"-I"}, (who, flags)


def test_pythonpath_cannot_load_code_into_key_box(tmp_path):
    marker = tmp_path / "ran.txt"
    planted(tmp_path / "sitecustomize.py", marker)
    done = subprocess.run([sys.executable, "-I", "-m", "keybox", "--version"], cwd=tmp_path, capture_output=True,
                          text=True, env={**os.environ, "PYTHONPATH": str(tmp_path)})
    assert done.stdout.startswith("keybox ") and not marker.exists()


# --- 7: a planted program next to an approved .cmd tool ---------------------------


@windows_only
def test_a_cmd_tool_never_picks_a_program_from_the_project_folder(tmp_path, monkeypatch, capfd, normal_terminal):
    tools, project = tmp_path / "tools", tmp_path / "project"
    tools.mkdir()
    project.mkdir()
    (tools / "pnpm.cmd").write_text("@helper\r\n")
    (project / "helper.cmd").write_text("@echo PLANTED\r\n")
    monkeypatch.chdir(project)
    tool = str(tools / "pnpm.cmd")
    code = runner.run_child(tool, [tool], dict(os.environ), None)
    assert "PLANTED" not in capfd.readouterr().out and code != 0
    # a tool that really is on PATH is still found
    monkeypatch.setenv("PATH", str(project) + os.pathsep + os.environ["PATH"])
    assert runner.run_child(tool, [tool], dict(os.environ), None) == 0
    assert "PLANTED" in capfd.readouterr().out


# --- 8: schtasks by its full path ------------------------------------------------


@windows_only
def test_the_task_scheduler_is_started_from_windows_own_folder(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(scheduler.subprocess, "run", lambda cmd, **kw: (
        seen.append(cmd), subprocess.CompletedProcess(cmd, 0, "", ""))[1])
    monkeypatch.setenv("SystemRoot", str(tmp_path))  # an AI's terminal can say anything
    scheduler.SchtasksScheduler().install()
    program = Path(seen[0][0])
    assert program.is_absolute() and program.is_file() and program.name.lower() == "schtasks.exe"
    assert tmp_path not in program.parents


# --- 9: empty and relative PATH entries --------------------------------------------


@pytest.mark.parametrize("entry", ["", ".", "tools"])
def test_a_path_entry_that_means_this_folder_is_not_searched(tmp_path, monkeypatch, entry):
    here = tmp_path / entry if entry else tmp_path
    here.mkdir(exist_ok=True)
    name = "plantedtool.cmd" if sys.platform == "win32" else "plantedtool"
    (here / name).write_text("echo\n")
    (here / name).chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", entry + os.pathsep + os.environ["PATH"])
    with pytest.raises(errors.KeyboxError, match="command not found"):
        runner.resolve_program(["plantedtool"])
    monkeypatch.setenv("PATH", str(here))
    assert Path(runner.resolve_program(["plantedtool"])).stem == "plantedtool"


# --- 10: git's own settings in a project -------------------------------------------


def test_checking_history_never_runs_a_program_the_project_names(box, tmp_path, monkeypatch, capsys):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    repo = tmp_path / "repo"
    repo.mkdir()
    marker = repo / "ran.txt"

    def git(*args, stdin=None):
        return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, input=stdin).stdout

    git("init", "-q")
    git("config", "user.email", "a@example.test")
    git("config", "user.name", "a")
    git("config", "commit.gpgsign", "false")  # also for somebody whose own git signs every commit
    (repo / "f").write_text("x")
    git("add", "f")
    git("commit", "-qm", "m")
    head, body = git("cat-file", "commit", "HEAD").split(b"\n\n", 1)
    signed = (head + b"\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n abc\n -----END PGP SIGNATURE-----\n\n" + body)
    git("reset", "-q", "--hard", git("hash-object", "-t", "commit", "-w", "--stdin", stdin=signed).decode().strip())
    program = repo / "planted.sh"
    program.write_text(f'#!/bin/sh\necho ran > "{marker.as_posix()}"\n', newline="\n")
    program.chmod(0o755)
    git("config", "log.showSignature", "true")
    git("config", "gpg.program", program.as_posix())
    git("config", "core.fsmonitor", program.as_posix())
    git("log", "-1")
    assert marker.exists()  # the trap works for a plain git log
    marker.unlink()
    monkeypatch.chdir(repo)
    assert main(["guard", "history"], box.plat) == 0, capsys.readouterr().err
    main(["guard", "scan"], box.plat)
    assert not marker.exists()


# --- 11: the installer's Python calls ------------------------------------------------


def test_the_installer_never_starts_python_where_others_can_leave_files():
    text = (ROOT / "install.ps1").read_text(encoding="utf-8")
    assert "GetTempPath" not in text
    calls = [line for line in text.splitlines() if 'Invoke-Tool' in line and ('@("-m"' in line or '@("-c"' in line)]
    for line in calls:  # without -I, only from Windows' own folder
        assert "$SafeDir" in line, line


# --- 12 and 13: what cmd.exe makes of a .cmd's arguments and folder ---------------------


@pytest.mark.parametrize("argument", [")", "(", "a(b)"])
def test_brackets_in_an_argument_of_a_cmd_tool_are_refused(argument):
    with pytest.raises(errors.KeyboxError, match="contains"):
        runner.check_batch_arguments(r"C:\tools\npm.cmd", ["npm", argument])
    runner.check_batch_arguments(r"C:\tools\node.exe", ["node", argument])  # not a .cmd: fine


@pytest.mark.parametrize("folder", ["a&b", "a^b", "a%b", "a;b", "a,b", "a=b"])
def test_a_cmd_tool_in_a_folder_cmd_misreads_is_refused(folder):
    with pytest.raises(errors.KeyboxError, match="folder"):
        runner.check_batch_arguments(rf"C:\{folder}\tool.cmd", ["tool"])


def test_everyday_program_folders_still_work():
    runner.check_batch_arguments(r"C:\Program Files (x86)\nodejs\npm.cmd", ["npm", "run", "dev"])
    runner.check_batch_arguments(r"C:\Users\x o'neil & co\tools\node.exe", ["node"])


@windows_only
@pytest.mark.parametrize("folder", ["a;b", "a,b", "a=b", "a&b", "a(b)", "a & b", "a (x86)", "a ;b", "a ^b", "plain"])
def test_the_folder_rule_matches_what_windows_really_does(tmp_path, folder, capfd):
    """Measured, not guessed: a folder is refused exactly when Windows would
    start the wrong thing, or nothing."""
    home = tmp_path / folder
    home.mkdir()
    tool = str(home / "tool.cmd")
    Path(tool).write_text("@echo RIGHT-ONE\r\n")
    subprocess.run([tool])
    if "RIGHT-ONE" in capfd.readouterr().out:
        runner.check_batch_arguments(tool, ["tool"])
    else:
        with pytest.raises(errors.KeyboxError, match="folder"):
            runner.check_batch_arguments(tool, ["tool"])
