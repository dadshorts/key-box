"""Run fixes in 1.3 chunk 3 (EVALS section 10, "Decided in the build").

* Walking away ends at 100 s in total, Windows Hello included: the window
  hands Hello the time that is left, not a fresh 60 s.
* A no and silence get different exit codes, so the AI can tell them apart.
* The title bar follows the light or dark theme, not the Windows accent color.
"""

import sys

import pytest
from conftest import FAKE_KEY
from fakes import CLAUDE_CHAIN

from keybox import errors
from keybox.core import brand, moment
from keybox.platform import base
from keybox.platform.base import APPROVAL_TIMEOUT, HelloTimeout
from keybox.platform.windows import dialogs

PY = sys.executable


@pytest.fixture
def project(box, tmp_path, monkeypatch):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    folder = tmp_path / "corner-bookshop"
    folder.mkdir()
    (folder / ".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    monkeypatch.chdir(folder)
    box.plat.processes.chain = list(CLAUDE_CHAIN)
    return box


# --- a no and silence: two exit codes -----------------------------------------


def test_silence_has_its_own_exit_code():
    assert errors.no_answer().code == errors.EXIT_NO_ANSWER == 9
    assert errors.denied().code == errors.EXIT_DENIED == 2


def test_run_exits_2_for_a_no_and_9_for_silence(project):
    project.plat.ui.answer = "deny"
    said_no = project.cli("run", "--", PY, "-c", "pass")[0]
    project.plat.ui.answer = "timeout"
    silence = project.cli("run", "--", PY, "-c", "pass")[0]
    assert (said_no, silence) == (2, 9)


def test_silence_at_the_hello_prompt_exits_9_too(project):
    def silent(credential, challenge, hwnd, timeout=None):
        raise HelloTimeout("no answer")

    project.plat.hello.sign = silent
    assert project.cli("run", "--", PY, "-c", "pass")[0] == errors.EXIT_NO_ANSWER


# --- 100 s in total, Hello included ---------------------------------------------


def test_the_clock_knows_how_long_is_left():
    request = base.ApprovalRequest(
        agent="Claude Code", agent_detail="claude.exe", keys=(base.KeyAsk("OPENAI_API_KEY", False),),
        command="npm start", folder=r"C:\code\app")
    answer = moment.Answer(moment.decide(request), shown_at=1000.0)
    assert answer.seconds_left(1000.0) == APPROVAL_TIMEOUT == 100
    assert answer.seconds_left(1037.5) == pytest.approx(62.5)
    assert answer.seconds_left(1200.0) == 0


def test_run_hands_hello_the_time_that_is_left(project):
    project.plat.ui.seconds_left = 37.0  # the window says 63 s have gone already
    assert project.cli("run", "--", PY, "-c", "pass")[0] == 0
    assert project.plat.hello.timeouts[-1] == 37.0


def test_call_unlock_passes_the_time_only_to_a_step_that_takes_it():
    seen = []
    assert base.call_unlock(lambda hwnd: seen.append(hwnd) or "old", 7, 12.0) == "old"
    assert base.call_unlock(lambda hwnd, seconds_left=None: seen.append(seconds_left), 7, 12.0) is None
    assert seen == [7, 12.0]


def test_hello_waits_only_the_time_it_was_given():
    from keybox.platform.windows import hello
    from keybox.platform.windows.winrt import AsyncStatus

    class Never:
        waited: list = []
        cancelled = False

        def wait(self, seconds):
            self.waited.append(seconds)
            return AsyncStatus.STARTED

        def cancel(self):
            self.cancelled = True

    op = Never()
    with pytest.raises(HelloTimeout) as info:
        hello._wait(op, 37.0)
    assert op.waited == [37.0] and op.cancelled and "37" in str(info.value)


# --- the title bar follows the theme -------------------------------------------


def test_title_bar_takes_the_brand_paper_not_the_accent():
    light, dark = dialogs.title_bar("light"), dialogs.title_bar("dark")
    # the border too, not only the caption: the accent showed as a red edge in the 1.3 screenshots
    assert light == {"dark": False, "caption": dialogs.colorref(brand.colors("light")["paper"]),
                     "text": dialogs.colorref(brand.colors("light")["ink"]),
                     "border": dialogs.colorref(brand.colors("light")["edge"])}
    assert dark == {"dark": True, "caption": dialogs.colorref(brand.colors("dark")["paper"]),
                    "text": dialogs.colorref(brand.colors("dark")["ink"]),
                    "border": dialogs.colorref(brand.colors("dark")["edge"])}
    assert dialogs.colorref("#1a1c29") == 0x291C1A  # COLORREF is 0x00BBGGRR
    assert dialogs.title_bar("contrast_theme") is None  # high contrast: Windows decides


def test_the_run_window_paints_its_title_bar(monkeypatch):
    pytest.importorskip("tkinter")
    import os

    if not os.environ.get("DISPLAY") and os.name != "nt":
        pytest.skip("no display")
    from keybox.platform.windows import approval

    painted = []
    monkeypatch.setattr(dialogs, "paint_title_bar", lambda root, mode: painted.append(mode))
    monkeypatch.setattr(approval, "idle_seconds", lambda: None)
    dialogs._test_hook = lambda kind, parts: parts["root"].after(50, lambda: parts["finish"]("denied"))
    try:
        request = base.ApprovalRequest(
            agent="Claude Code", agent_detail="claude.exe", keys=(base.KeyAsk("OPENAI_API_KEY", False),),
            command="npm start", folder=r"C:\code\app")
        approval.show(request, None, mode="dark")
    finally:
        dialogs._test_hook = None
    assert painted == ["dark"]
