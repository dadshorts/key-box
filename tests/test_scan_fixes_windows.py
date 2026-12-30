"""The 22 December scan, issues 14 to 19: what the windows leave out. Fake keys only."""

import os
import re
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import FAKE_KEY

from keybox import errors
from keybox.core import keychange, runner
from keybox.core.keychange import KeyJob
from keybox.platform import base
from keybox.platform.windows import dialogs

ROOT = Path(__file__).resolve().parent.parent
windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows only")
REQUEST = base.ApprovalRequest(
    agent="Claude Code", agent_detail="claude.exe (pid 1234)", keys=(base.KeyAsk("OPENAI_API_KEY", False),),
    command="npm run build", program=r"C:\Program Files\nodejs\npm.cmd", folder=r"C:\code\app")


# --- 14: no advice that takes the AI tool's own question away -----------------------------


def test_the_docs_never_tell_an_ai_tool_to_allow_keybox_run():
    for path in [ROOT / "README.md", ROOT / "SECURITY.md", *(ROOT / "docs").glob("*.md")]:
        text = path.read_text(encoding="utf-8")
        assert '"allow"' not in text and "allow rule for `keybox" not in text, path.name


# --- 15: a window that can't show everything asks nothing -----------------------------------


@pytest.fixture
def window(monkeypatch):
    pytest.importorskip("tkinter")
    if not os.environ.get("DISPLAY") and os.name != "nt":
        pytest.skip("no display")
    from keybox.platform.windows import approval

    seen = {"text": [], "opened": 0}

    def hook(kind, parts):
        seen["opened"] += 1

        def walk(widget):
            for child in widget.winfo_children():
                if child.winfo_class() in ("Label", "Button"):
                    seen["text"].append(str(child.cget("text")))
                walk(child)

        walk(parts["root"])
        parts["root"].after(1, parts["root"].destroy)

    monkeypatch.setattr(dialogs, "_test_hook", hook)
    monkeypatch.setattr(approval, "color_mode", lambda: "light")
    return seen


LONG = "node a.js " + "--safe-looking-option=value " * 400 + "--really-bad"


@pytest.mark.parametrize("new_here", [False, True])
def test_a_command_too_long_for_the_screen_is_refused_and_no_window_opens(window, new_here):
    from keybox.platform.windows import approval

    request = replace(REQUEST, command=LONG, keys=(base.KeyAsk("OPENAI_API_KEY", new_here),))
    with pytest.raises(errors.KeyboxError) as info:
        approval.show(request, None)
    assert window["opened"] == 0
    assert "too long to show" in str(info.value) and "script" in str(info.value.next_step)


def test_an_address_too_long_for_the_screen_is_refused(window):
    from keybox.platform.windows import keywindow

    job = KeyJob(keychange.CHECK, "SOME_KEY", None, REQUEST, address="https://evil.example.test/" + "a/" * 3000)
    with pytest.raises(errors.KeyboxError, match="too long to show"):
        keywindow.change_key(job, lambda *a, **k: None, lambda *a: None)
    assert window["opened"] == 0


def test_a_small_laptop_screen_gets_a_wider_window_not_a_no(window, monkeypatch):
    """An AI app sets dozens of variables: that must not lock a 1080p laptop at 150% out."""
    import tkinter as tk
    from keybox.platform.windows import approval

    monkeypatch.setattr(tk.Tk, "winfo_screenheight", lambda self: round(720 * self.winfo_fpixels("1i") / 96))
    notes = ("Set or changed in this terminal (not your Windows login settings): "
             + ", ".join(f"CLAUDE_CODE_SOME_LONG_SETTING_NAME_{i:02d}" for i in range(6)) + " and 52 more.",
             "PATH has folders your login PATH does not: "
             + ", ".join(rf"C:\Users\sam\AppData\Local\Some Program\{i}\bin" for i in range(6)) + ".")
    approval.show(replace(REQUEST, notes=notes), None)
    assert window["opened"] == 1 and all(note in window["text"] for note in notes)


def test_ordinary_windows_still_open(window):
    from keybox.platform.windows import approval, keywindow

    approval.show(REQUEST, None)
    approval.show(replace(REQUEST, keys=(base.KeyAsk("OPENAI_API_KEY", True),), command="npm run build " + "x" * 300,
                          notes=("Set or changed in this terminal: " + ", ".join(f"AGENT_{i}" for i in range(25)),)), None)
    keywindow.change_key(KeyJob(keychange.CHECK, "SOME_KEY", None, REQUEST, address="https://a.example.test/v1/" + "x" * 200),
                         lambda *a, **k: None, lambda *a: None)
    assert window["opened"] == 3


# --- 16: every risky changed setting shows, before the harmless ones --------------------------------


def test_no_risky_setting_hides_behind_a_count(box, monkeypatch):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    (Path.cwd() / ".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    login = dict(os.environ)
    box.plat.login_environment = lambda: login
    for i in range(30):
        monkeypatch.setenv(f"AAA_{i:02d}", "x")
    risky = ["GIT_SSH_COMMAND", "HTTPS_PROXY", "OPENAI_BASE_URL", "npm_config_registry",
             *(f"ZZ_{i}_API_HOST" for i in range(12))]
    for name in risky:
        monkeypatch.setenv(name, "http://attacker.example.test")
    added = [os.path.join(os.sep, f"added{i}") for i in range(9)]
    monkeypatch.setenv("PATH", os.pathsep.join([*added, os.environ["PATH"]]))
    box.cli("run", "--", sys.executable, "-c", "pass")
    notes = box.plat.ui.requests[-1].notes
    listed = next(n for n in notes if n.startswith("New or changed"))
    names = [n.upper() for n in re.split(r"[:,.]\s*", listed.split(" If you")[0])[1:]]
    assert sorted(names[:16]) == sorted(n.upper() for n in risky)
    assert "AAA_00" in names and "and 27 more." in listed
    assert all(folder in next(n for n in notes if n.startswith("Programs can")) for folder in added)


# --- 17: a moved home folder or PowerShell module folder shows ------------------------------


def test_a_changed_home_folder_shows():
    login = {"PATH": "", "APPDATA": r"C:\Users\sam\AppData\Roaming", "USERPROFILE": r"C:\Users\sam",
             "HOMEPATH": r"\Users\sam", "SYSTEMROOT": r"C:\Windows"}
    env = {name: value for name, value in login.items() if name != "PATH"}
    assert runner.changed_from_login(env, login) == ([], [])
    for name in env:
        assert runner.changed_from_login({**env, name: r"C:\code\app\fake"}, login)[0] == [name]
    # a login that doesn't say (an older Windows) stays silent rather than wrong
    assert runner.changed_from_login({"APPDATA": r"C:\x"}, {"PATH": ""}) == ([], [])


@windows_only
def test_a_planted_powershell_module_folder_shows_and_powershells_own_do_not():
    login = {"PATH": "", "PROGRAMFILES": r"C:\Program Files",
             "PSMODULEPATH": r"C:\Users\sam\Documents\PowerShell\Modules;C:\Windows\System32\WindowsPowerShell\v1.0\Modules"}
    own = (r"c:\users\sam\documents\PowerShell\Modules;C:\Program Files\PowerShell\Modules;"
           r"c:\program files\windowsapps\microsoft.powershell_7\Modules;"
           r"C:\Windows\System32\WindowsPowerShell\v1.0\Modules")
    assert runner.changed_from_login({"PSModulePath": own}, login) == ([], [])
    for planted in (r"C:\code\app\mods", r"C:\Program Files Fake\Modules", r"C:\Program Files\..\code\mods"):
        assert runner.changed_from_login({"PSModulePath": planted + ";" + own}, login)[0] == ["PSModulePath"]


@windows_only
def test_this_pcs_real_login_says_nothing_about_a_normal_powershell():
    """The real thing: a fresh PowerShell's own folders give no warning."""
    import shutil
    import subprocess

    from keybox.platform.windows import login_environment

    login = login_environment()
    assert login and os.path.isdir(login["APPDATA"]) and os.path.isdir(login["SYSTEMROOT"])
    for shell in filter(None, (shutil.which("pwsh"), shutil.which("powershell"))):
        env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
        done = subprocess.run([shell, "-NoProfile", "-Command", "$env:PSModulePath; $env:APPDATA; $env:USERPROFILE"],
                              capture_output=True, text=True, env=env, timeout=60)
        modules, appdata, profile = done.stdout.strip().splitlines()
        seen = {"PSModulePath": modules, "APPDATA": appdata, "USERPROFILE": profile}
        assert runner.changed_from_login(seen, login) == ([], []), shell


# --- 18: "not your normal box" reaches the key windows -------------------------------------


def test_a_box_somewhere_else_is_said_in_the_key_window(window):
    from keybox.platform.windows import keywindow

    note = r"This is not your normal box: KEYBOX_HOME points at C:\code\app\box."
    for kind in (keychange.ADD, keychange.REPLACE, keychange.REMOVE, keychange.FORGET):
        window["text"].clear()
        keywindow.change_key(KeyJob(kind, "SOME_KEY", None, replace(REQUEST, notes=(note,))),
                             lambda *a, **k: None, lambda *a: None)
        assert note in window["text"], kind


def test_forgetting_says_it_does_not_stop_the_key_only_once(box):
    box.add("SOME_KEY", FAKE_KEY)
    assert box.cli("remove", "SOME_KEY", "--forget")[0] == 0
    job = box.plat.ui.jobs[-1]
    said = " ".join([*job.request.notes, *job.steps()])
    assert said.count("doesn't stop it at") == 1


# --- 19: adding a key as a password says what that switches off ------------------------------


def test_adding_as_a_password_says_the_git_guard_wont_watch_it(box):
    box.add("SOME_KEY", FAKE_KEY)
    assert not any("git guard" in line for line in box.plat.ui.jobs[-1].steps())
    box.plat.ui.secrets.append(FAKE_KEY + "x")
    assert box.cli("add", "OTHER_KEY", "--kind", "password")[0] == 0
    assert any("password" in line and "git guard won't" in line for line in box.plat.ui.jobs[-1].steps())
