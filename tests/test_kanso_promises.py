"""Three sentences in SECURITY.md, checked word for word (S4, S5, S7)."""

import json
import sys

import pytest
from conftest import FAKE_KEY
from fakes import CLAUDE_CHAIN, PLAIN_CHAIN

from keybox.core import aitools, audit, moment
from keybox.core.agent import ProcInfo

PY = sys.executable
GIT = "git"


@pytest.fixture
def shop(box, tmp_path, monkeypatch):
    """A project that has used its key once, with Python, and been approved."""
    folder = tmp_path / "shop"
    folder.mkdir()
    monkeypatch.chdir(folder)
    (folder / ".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    box.add("OPENAI_API_KEY", FAKE_KEY)
    assert box.cli("run", "--", PY, "-c", "pass")[0] == 0
    return box


def last_moment(box):
    return moment.decide(box.plat.ui.requests[-1])


# S4: a program new to this folder is said once, in the simple window, with nothing to type


def test_s4_control_the_same_program_again_is_everyday(shop):
    assert shop.cli("run", "--", PY, "-c", "pass")[0] == 0
    assert not last_moment(shop).odd


def said(box):
    found = last_moment(box)
    assert not found.odd  # never typed
    return any("First time this program runs here" in line for line in found.careful)


def test_s4_a_program_new_to_this_folder_is_said_with_its_path(shop):
    assert shop.cli("run", "--", GIT, "--version")[0] == 0
    assert said(shop) and shop.plat.ui.requests[-1].program in " ".join(last_moment(shop).careful)


def test_s4_once_approved_it_is_not_said_again_and_a_no_is_not_remembered(shop):
    shop.plat.ui.answer = "deny"
    shop.cli("run", "--", GIT, "--version")
    shop.plat.ui.answer = "allow"
    for new in (True, False):
        assert shop.cli("run", "--", GIT, "--version")[0] == 0
        assert said(shop) is new


def test_s4_a_key_added_from_a_project_has_one_everyday_first_run(box, tmp_path, monkeypatch):
    folder = tmp_path / "shop"
    folder.mkdir()
    (folder / ".env").write_text("")
    monkeypatch.chdir(folder)
    box.add("OPENAI_API_KEY", FAKE_KEY)
    for command, new in (([PY, "-c", "pass"], False), ([GIT, "--version"], True)):
        assert box.cli("run", "--", *command)[0] == 0
        assert said(box) is new


def test_s4_a_box_from_before_says_it_once_per_program(shop):
    path = shop.dir / "meta.json"
    old = json.loads(path.read_text(encoding="utf-8"))
    del old["entries"]["OPENAI_API_KEY"]["programs"]
    path.write_text(json.dumps(old), encoding="utf-8")
    for new in (True, False):
        assert shop.cli("run", "--", PY, "-c", "pass")[0] == 0
        assert said(shop) is new


# S5: owner-only commands "are refused when an agent is found anywhere in the parent processes"


def chain(name):
    return [ProcInfo(900, "keybox.exe"), ProcInfo(800, "pwsh.exe"), ProcInfo(700, name, (name,)), ProcInfo(600, "explorer.exe")]


def test_s5_control_the_owner_is_not_refused_and_claude_is(shop):
    shop.plat.processes.chain = list(PLAIN_CHAIN)
    assert "is for you only" not in shop.cli("setup", "--undo")[2]
    shop.plat.processes.chain = list(CLAUDE_CHAIN)
    assert "is for you only" in shop.cli("setup", "--undo")[2]


@pytest.mark.parametrize("tool", aitools.TOOLS)
def test_s5_every_ai_tool_setup_connects_is_refused(shop, tool):
    shop.plat.processes.chain = chain({"claude-code": "claude.exe"}.get(tool, f"{tool}.exe"))
    code, _, err = shop.cli("setup", "--undo")
    assert code != 0 and "is for you only" in err


# S7: "Every use is logged"; S8: "Fail closed"


@pytest.mark.parametrize("log_works", [True, False])
def test_s7_no_log_line_means_no_key(shop, tmp_path, log_works):
    ran = tmp_path / "ran.txt"
    log = shop.dir / "audit.log"
    if not log_works:
        log.unlink()
        log.mkdir()  # stands in for any reason the log can't be written: full disk, read-only, locked
    windows = len(shop.plat.ui.requests)
    code, _, err = shop.cli("run", "--", PY, "-c", f"import os; open({str(ran)!r}, 'w').write(str('OPENAI_API_KEY' in os.environ))")
    if log_works:
        assert code == 0 and ran.read_text() == "True"
    else:
        assert not ran.exists(), f"the command ran with the key: {ran.read_text()}; exit {code}; said: {err.strip()}"
        assert code == 1 and "audit log" in err and "Next:" in err
        assert len(shop.plat.ui.requests) == windows  # nobody was asked to approve in vain


def test_s7_a_log_that_fails_after_the_yes_still_means_no_key(shop, tmp_path, monkeypatch):
    ran = tmp_path / "ran.txt"

    def full(*args, **event):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(audit, "append", full)
    code, _, err = shop.cli("run", "--", PY, "-c", f"open({str(ran)!r}, 'w')")
    assert code == 1 and "No space left" in err and not ran.exists()


def test_s7_the_key_windows_need_the_log_too(shop):
    (shop.dir / "audit.log").unlink()
    (shop.dir / "audit.log").mkdir()
    windows = len(shop.plat.ui.requests)
    for command in (["add", "OTHER_API_KEY"], ["remove", "OPENAI_API_KEY"], ["edit", "OPENAI_API_KEY"]):
        shop.plat.processes.chain = list(PLAIN_CHAIN)
        assert shop.cli(*command)[0] == 1
    assert len(shop.plat.ui.requests) == windows
