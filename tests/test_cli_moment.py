"""`keybox run` with the 1.3 approval moment, through the CLI with fakes.

WORK-07 (use, every path), WORK-16 and SEC-10 (fail closed), UX-12 (the typed
word stays rare), SEC-04 and gap 5 (a program in the working folder).
"""

import json
import sys
from pathlib import Path

import pytest
from conftest import FAKE_KEY
from fakes import CLAUDE_CHAIN

from keybox import errors
from keybox.core import moment
from keybox.core.vault import Vault
from keybox.platform.base import HelloTimeout
from keybox.platform.filelock import FileLock

PY = sys.executable
STOP = ("keybox: denied: you said no, so nothing was released. "
        "Next: stop, and don't run it again unless you're asked to.")
CHECK = ("keybox: no answer, so nothing was released. "
         "Next: check the person is at the PC, then ask once more.")


@pytest.fixture
def project(box, tmp_path, monkeypatch):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    folder = tmp_path / "corner-bookshop"
    folder.mkdir()
    (folder / ".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    monkeypatch.chdir(folder)
    box.plat.processes.chain = list(CLAUDE_CHAIN)
    box.plat.ui.requests.clear()
    return box


def last_moment(box):
    return moment.decide(box.plat.ui.requests[-1])


def last_event(box):
    return json.loads((box.dir / "audit.log").read_text().splitlines()[-1])


def test_work07_first_time_here_is_odd_then_everyday_after_a_yes(project):
    assert project.cli("run", "--", PY, "-c", "pass")[0] == 0
    first = last_moment(project)
    assert first.kind == moment.ODD and first.reasons == (moment.FIRST_TIME,)
    assert first.word == "corner-bookshop"
    assert project.cli("run", "--", PY, "-c", "pass")[0] == 0
    assert last_moment(project).kind == moment.EVERYDAY  # met before, nothing changed


def test_ux12_a_no_in_a_new_folder_keeps_it_new(project):
    project.plat.ui.answer = "deny"
    project.cli("run", "--", PY, "-c", "pass")
    project.plat.ui.answer = "allow"
    project.cli("run", "--", PY, "-c", "pass")
    assert last_moment(project).odd  # only a yes makes a folder known


def test_ux12_masking_off_is_odd_even_where_the_key_is_known(project):
    project.cli("run", "--", PY, "-c", "pass")
    project.cli("run", "--no-scrub", "--", PY, "-c", "pass")
    assert last_moment(project).reasons == (moment.MASKING_OFF,)


def test_gap5_a_program_in_the_working_folder_is_said_with_its_full_path(project):
    project.cli("run", "--", PY, "-c", "pass")  # the folder and key have met
    if sys.platform == "win32":
        tool, argv0 = Path.cwd() / "tool.cmd", ".\\tool.cmd"
        tool.write_text("@echo ran-tool\r\n")
    else:
        tool, argv0 = Path.cwd() / "tool.sh", "./tool.sh"
        tool.write_text("#!/bin/sh\necho ran-tool\n")
        tool.chmod(0o755)
    project.plat.ui.answer = "deny"  # look only; nothing needs to run
    project.cli("run", "--", argv0)
    request = project.plat.ui.requests[-1]
    assert request.program_inside and request.program == str(tool)
    found = last_moment(project)
    assert not found.odd and any(str(tool) in line for line in found.careful)


def test_work07_esc_tells_the_ai_to_stop_and_silence_to_check_you_are_there(project, tmp_path):
    marker = tmp_path / "ran.txt"
    command = ("run", "--", PY, "-c", f"open(r'{marker}', 'w').write('x')")
    signs = len(project.plat.hello.sign_calls)
    project.plat.ui.answer = "deny"
    code, out, said_no = project.cli(*command)
    assert code == errors.EXIT_DENIED and said_no.strip() == STOP
    project.plat.ui.answer = "timeout"
    code, out, silence = project.cli(*command)
    # Decided in the 1.3 build: silence has its own exit code
    assert code == errors.EXIT_NO_ANSWER and silence.strip() == CHECK
    assert said_no != silence and not marker.exists()
    assert len(project.plat.hello.sign_calls) == signs  # Hello never asked


def test_silence_at_the_hello_prompt_is_no_answer_too(project, tmp_path):
    marker = tmp_path / "ran.txt"

    def silent(credential, challenge, hwnd, timeout=None):
        raise HelloTimeout("no answer in 60s")

    project.plat.hello.sign = silent
    code, out, err = project.cli("run", "--", PY, "-c", f"open(r'{marker}', 'w').write('x')")
    # Decided in the 1.3 build: silence has its own exit code
    assert code == errors.EXIT_NO_ANSWER and err.strip() == CHECK
    assert not marker.exists() and out == ""
    assert last_event(project)["result"] == "failed"


def test_work16_a_broken_window_fails_closed_with_one_plain_line(project, tmp_path):
    marker = tmp_path / "ran.txt"

    def broken(request, unlock):
        raise errors.window_failed()

    project.plat.ui.approve = broken
    signs = len(project.plat.hello.sign_calls)
    code, out, err = project.cli("run", "--", PY, "-c", f"open(r'{marker}', 'w').write('x')")
    assert code == errors.EXIT_ERROR and out == ""
    assert err.strip() == (
        "keybox: the approval window stopped working, so nothing was released. "
        "Next: run the same command again. If it keeps happening, restart the PC.")
    assert len(err.strip().splitlines()) == 1 and not marker.exists()
    assert len(project.plat.hello.sign_calls) == signs  # Hello never asked
    assert last_event(project)["result"] == "failed"


def test_sec10_the_window_is_only_ever_shown_under_the_one_window_lock(project):
    seen = {}
    real = project.plat.ui.approve

    lock = Vault(project.dir).paths.approve_lock

    def approve(request, unlock):
        second = FileLock(lock, timeout=0.1, busy=errors.busy_window)
        try:
            second.acquire()
        except errors.KeyboxError as exc:
            seen["second"] = exc.code
        else:
            second.release()
            seen["second"] = "opened"
        return real(request, unlock)

    project.plat.ui.approve = approve
    assert project.cli("run", "--", PY, "-c", "pass")[0] == 0
    assert seen["second"] == errors.EXIT_BUSY  # a second request waits; it never stacks


@pytest.mark.parametrize("where", ["_new_root", "decide"])
def test_work16_any_fault_in_the_window_code_becomes_the_plain_line(monkeypatch, where):
    from keybox.platform.base import ApprovalRequest, KeyAsk
    from keybox.platform.windows import approval, dialogs

    def boom(*args, **kwargs):
        raise RuntimeError("Tcl went away")

    monkeypatch.setattr(dialogs if where == "_new_root" else approval, where, boom)
    ran = []
    request = ApprovalRequest(agent="Claude Code", agent_detail="claude.exe (pid 1)",
                              keys=(KeyAsk("OPENAI_API_KEY", False),), command="npm start",
                              folder="C:\\code\\demo")
    with pytest.raises(errors.KeyboxError) as info:
        approval.show(request, lambda hwnd: ran.append(hwnd))
    assert info.value.line() == errors.window_failed().line() and ran == []
