"""The real tkinter windows, driven under a virtual display.

Skipped where there is no tkinter or no display. Run with:

    xvfb-run -a python -m pytest tests/test_dialogs.py

This checks what the windows contain and how Allow / Deny / Esc / close /
timeout behave. The 1.2.1 window (`classic_approve`) is still the one for
add, edit, remove, migrate and undo; `keybox run` gets the 1.3 moment, tested
at the end of this file. It cannot check Windows-only behaviour: staying on top of
other apps, taking focus, or where the Hello prompt lands.
"""

import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

tk = pytest.importorskip("tkinter")
if not os.environ.get("DISPLAY") and os.name != "nt":
    pytest.skip("no display", allow_module_level=True)

from keybox.platform import base  # noqa: E402
from keybox.core import brand  # noqa: E402
from keybox.platform.windows import approval, dialogs  # noqa: E402

REQUEST = base.ApprovalRequest(
    agent="Claude Code",
    agent_detail="claude.exe (pid 1234)",
    keys=(base.KeyAsk("OPENAI_API_KEY", False), base.KeyAsk("SUPABASE_DB_URL", True)),
    command="npm run build",
    program=r"C:\Program Files\nodejs\npm.cmd",
    folder=r"C:\code\travelapp",
)


# repair 12: the older windows take their colors from the brand tokens; the
# look-closely lines are `odd` (they were a red of their own)
ODD = brand.colors("light")["odd"]


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(dialogs, "ARM_DELAY_MS", 30)
    monkeypatch.setattr(approval, "color_mode", lambda: "light")
    yield
    dialogs._test_hook = None


@pytest.fixture
def topmost_calls(monkeypatch):
    """Record every request to be (or stop being) the topmost window.

    A bare virtual display has no window manager to honour the request, so the
    tests check that it is made; that it works is checked on Windows.
    """
    calls = []
    real = tk.Tk.attributes

    def spy(self, *args):
        if len(args) == 2 and args[0] == "-topmost":
            calls.append(bool(args[1]))
        return real(self, *args)

    monkeypatch.setattr(tk.Tk, "attributes", spy)
    return calls


def drive(script):
    """Install a hook that runs `script(kind, parts)` once the window is up."""
    seen = {}

    def hook(kind, parts):
        seen["kind"] = kind
        seen.update(parts)
        script(kind, parts)

    dialogs._test_hook = hook
    return seen


def widgets(root):
    found = []
    stack = [root]
    while stack:
        widget = stack.pop()
        found.append(widget)
        stack.extend(widget.winfo_children())
    return found


def texts(root):
    out = []
    for widget in widgets(root):
        if isinstance(widget, tk.Text):
            out.append((widget.get("1.0", "end").strip(), ""))
        elif isinstance(widget, (tk.Label, tk.Button, tk.Checkbutton)):
            out.append((str(widget.cget("text")), str(widget.cget("fg"))))
    return out


def test_window_shows_who_which_keys_what_command_and_where(topmost_calls):
    captured = {}

    def script(kind, parts):
        captured["texts"] = texts(parts["root"])
        captured["title"] = parts["root"].title()
        parts["root"].after(60, parts["deny"].invoke)

    drive(script)
    dialogs.TkUI().classic_approve(REQUEST, lambda hwnd: b"x")
    shown = dict(captured["texts"])
    assert "Claude Code wants 2 keys to run `npm run build` in travelapp." in shown
    assert any("claude.exe (pid 1234)" in t for t in shown)  # "looks like", with process and pid
    assert "Looks like" in shown
    assert "npm run build" in shown  # the full command line
    assert r"C:\Program Files\nodejs\npm.cmd" in shown and r"C:\code\travelapp" in shown
    assert shown["OPENAI_API_KEY"] != ODD  # routine key looks routine
    assert shown["SUPABASE_DB_URL   NEW for this folder"] == ODD  # unusual key stands out
    assert "Allow" in shown and "Deny" in shown
    assert topmost_calls == [True] and "Key Box" in captured["title"]  # always on top


def test_allow_runs_the_unlock_step_off_the_ui_thread_then_closes():
    calls = {}

    def unlock(hwnd):
        calls["thread"] = threading.current_thread().name
        calls["hwnd"] = hwnd
        return b"signature-bytes"

    def script(kind, parts):
        parts["root"].after(120, parts["allow"].invoke)

    drive(script)
    result = dialogs.TkUI().classic_approve(REQUEST, unlock)
    assert result.allowed and result.value == b"signature-bytes" and result.error is None
    assert calls["thread"] == "keybox-unlock" and calls["thread"] != threading.main_thread().name


def test_window_steps_back_while_hello_is_up(topmost_calls):
    observed = {}
    gate = threading.Event()

    def unlock(hwnd):
        gate.wait(5)
        return b"ok"

    def script(kind, parts):
        root = parts["root"]

        def look():
            observed["allow"] = str(parts["allow"].cget("state"))
            observed["deny"] = str(parts["deny"].cget("state"))
            observed["status"] = [t for t, _ in texts(root) if "Waiting for" in t]
            gate.set()

        root.after(120, parts["allow"].invoke)
        root.after(260, look)

    drive(script)
    result = dialogs.TkUI().classic_approve(REQUEST, unlock)
    assert result.allowed
    assert topmost_calls == [True, False]  # on top to be seen, then out of the Hello prompt's way
    assert observed["allow"] == "disabled" and observed["deny"] == "disabled"
    assert observed["status"] == ["Waiting for Windows Hello\u2026"]


def test_unlock_failure_comes_back_as_an_error():
    def unlock(hwnd):
        raise base.HelloError("cancelled")

    drive(lambda kind, parts: parts["root"].after(120, parts["allow"].invoke))
    result = dialogs.TkUI().classic_approve(REQUEST, unlock)
    assert result.allowed and isinstance(result.error, base.HelloError)


@pytest.mark.parametrize("how", ["button", "escape", "close"])
def test_deny_escape_and_closing_all_mean_deny(how):
    ran = []

    def script(kind, parts):
        root = parts["root"]
        action = {
            "button": parts["deny"].invoke,
            "escape": lambda: root.event_generate("<Escape>"),
            "close": lambda: root.tk.call(root.protocol("WM_DELETE_WINDOW")),
        }[how]
        root.after(120, action)

    drive(script)
    result = dialogs.TkUI().classic_approve(REQUEST, lambda hwnd: ran.append(1))
    assert result.decision == "denied" and not result.allowed and ran == []


def test_no_answer_times_out_as_deny(monkeypatch):
    monkeypatch.setattr(dialogs, "APPROVAL_TIMEOUT", 1)
    ran = []
    drive(lambda kind, parts: None)
    result = dialogs.TkUI().classic_approve(REQUEST, lambda hwnd: ran.append(1))
    assert result.decision == "timeout" and not result.allowed and ran == []


def test_allow_is_dead_for_a_moment_and_enter_never_approves(monkeypatch):
    monkeypatch.setattr(dialogs, "ARM_DELAY_MS", 400)
    observed = {}
    ran = []

    def script(kind, parts):
        root = parts["root"]
        observed["at_start"] = str(parts["allow"].cget("state"))
        parts["allow"].invoke()  # a click that lands as the window appears: ignored
        root.event_generate("<Return>")  # a stray Enter: ignored
        root.event_generate("<space>")
        root.after(200, lambda: observed.update(still=str(parts["allow"].cget("state"))))
        root.after(600, lambda: observed.update(armed=str(parts["allow"].cget("state"))))
        root.after(700, parts["deny"].invoke)

    drive(script)
    result = dialogs.TkUI().classic_approve(REQUEST, lambda hwnd: ran.append(1))
    assert observed == {"at_start": "disabled", "still": "disabled", "armed": "normal"}
    assert result.decision == "denied" and ran == []


def test_no_scrub_needs_the_box_ticked_before_allow_works():
    request = base.ApprovalRequest(**{**REQUEST.__dict__, "no_scrub": True})
    observed = {}

    def script(kind, parts):
        root = parts["root"]

        def before():
            observed["before"] = str(parts["allow"].cget("state"))
            observed["warning"] = [t for t, fg in texts(root) if "NOT be scrubbed" in t and fg == ODD]
            parts["understood"].set(True)
            parts["refresh"]()
            observed["after"] = str(parts["allow"].cget("state"))
            parts["allow"].invoke()

        root.after(150, before)

    drive(script)
    result = dialogs.TkUI().classic_approve(request, None)
    assert observed["before"] == "disabled" and observed["after"] == "normal"
    assert len(observed["warning"]) == 1 and result.allowed


def test_recovery_mode_allow_closes_without_an_unlock_step():
    request = base.ApprovalRequest(
        **{**REQUEST.__dict__, "unlock_with": "your recovery passphrase",
           "notes": ("Recovery mode. You will type your recovery passphrase.",)})
    captured = {}

    def script(kind, parts):
        captured["texts"] = texts(parts["root"])
        parts["root"].after(120, parts["allow"].invoke)

    drive(script)
    result = dialogs.TkUI().classic_approve(request, None)
    assert result.allowed and result.value is None
    assert ("Recovery mode. You will type your recovery passphrase.", ODD) in captured["texts"]


def test_long_command_is_flagged():
    request = base.ApprovalRequest(**{**REQUEST.__dict__, "command": "node build.js " + "--flag value " * 60})
    captured = {}

    def script(kind, parts):
        captured["texts"] = texts(parts["root"])
        parts["root"].after(60, parts["deny"].invoke)

    drive(script)
    dialogs.TkUI().classic_approve(request, None)
    assert any("Long command" in t and fg == ODD for t, fg in captured["texts"])
    assert any(t.count("--flag value") == 60 for t, _ in captured["texts"])  # nothing cut off


def test_status_window_runs_the_step_and_returns_or_raises():
    drive(lambda kind, parts: None)
    assert dialogs.TkUI().with_window("Key Box", "Add OPENAI_API_KEY to the box.", lambda hwnd: 41 + 1) == 42

    def failing(hwnd):
        raise base.HelloError("no answer in 60s")

    with pytest.raises(base.HelloError):
        dialogs.TkUI().with_window("Key Box", "Remove it.", failing)


def test_secret_window_is_masked_trims_and_allows_show():
    observed = {}

    def script(kind, parts):
        entry = parts["first"]
        observed["mask"] = entry.cget("show")
        observed["prefilled"] = entry.get()
        entry.delete(0, "end")
        entry.insert(0, "  sk-test-FAKE-pasted-value \r\n")
        parts["root"].after(50, parts["save"].invoke)

    drive(script)
    value = dialogs.TkUI().ask_secret("Key Box", "Value for X", initial="sk-test-FAKE-old")
    assert value == "sk-test-FAKE-pasted-value"  # whitespace and newlines trimmed
    assert observed == {"mask": "\u2022", "prefilled": "sk-test-FAKE-old"}


def test_secret_window_confirm_must_match_and_cancel_returns_none():
    observed = {}

    def mismatch_then_fix(kind, parts):
        parts["first"].insert(0, "a long test passphrase")
        parts["second"].insert(0, "a long test passphrasf")
        parts["save"].invoke()
        observed["problem"] = parts["problem"].get()
        parts["second"].delete(0, "end")
        parts["second"].insert(0, "a long test passphrase")
        parts["root"].after(50, parts["save"].invoke)

    drive(mismatch_then_fix)
    assert dialogs.TkUI().ask_secret("Key Box", "Passphrase", confirm=True) == "a long test passphrase"
    assert observed["problem"] == "The two entries do not match."

    drive(lambda kind, parts: parts["root"].after(50, parts["cancel"]))
    assert dialogs.TkUI().ask_secret("Key Box", "Value") is None


def test_notice_and_yes_no_windows():
    captured = {}

    def script(kind, parts):
        captured["texts"] = [t for t, _ in texts(parts["root"])]
        parts["root"].after(50, parts["ok"].invoke)

    drive(script)
    dialogs.TkUI().notify("Key Box: keys need attention", ["OPENAI_API_KEY expires in 13 days (2026-12-26)"])
    assert "OPENAI_API_KEY expires in 13 days (2026-12-26)" in captured["texts"]

    # WORK-14: the daily notice offers "Replace it now"; OK only closes
    drive(lambda kind, parts: parts["root"].after(50, parts["offer"].invoke))
    assert dialogs.TkUI().notify("Key Box: a key is due", ["x"], offer="Replace it now") is True
    drive(lambda kind, parts: parts["root"].after(50, parts["ok"].invoke))
    assert dialogs.TkUI().notify("Key Box: a key is due", ["x"], offer="Replace it now") is False
    drive(lambda kind, parts: (captured.__setitem__("offer", parts["offer"]), parts["root"].after(50, parts["ok"].invoke)))
    assert dialogs.TkUI().notify("Key Box", ["x"]) is False and captured["offer"] is None

    drive(lambda kind, parts: parts["root"].after(50, parts["yes"].invoke))
    assert dialogs.TkUI().confirm("Key Box", "Restore?") is True
    drive(lambda kind, parts: parts["root"].after(50, parts["no"].invoke))
    assert dialogs.TkUI().confirm("Key Box", "Restore?") is False
    drive(lambda kind, parts: parts["root"].after(50, lambda: parts["root"].event_generate("<Escape>")))
    assert dialogs.TkUI().confirm("Key Box", "Restore?") is False


# --- v1.1 (independent review) ------------------------------------------------


def test_l1_window_shows_the_env_file_and_where_each_key_goes():
    request = base.ApprovalRequest(
        agent="Claude Code", agent_detail="claude.exe (pid 1234)",
        keys=(base.KeyAsk("OPENAI_API_KEY", False, ("OPENAI_API_KEY",)),
              base.KeyAsk("SUPABASE_DB_URL", True, ("DATABASE_URL", "DIRECT_URL"))),
        command="npm run build", program=r"C:\Program Files\nodejs\npm.cmd",
        folder=r"C:\code\travelapp", env_files=(r"C:\Users\sam\Downloads\other.env",))
    captured = {}

    def script(kind, parts):
        captured["texts"] = texts(parts["root"])
        parts["root"].after(60, parts["deny"].invoke)

    drive(script)
    dialogs.TkUI().classic_approve(request, None)
    shown = dict(captured["texts"])
    assert "Env file" in shown and r"C:\Users\sam\Downloads\other.env" in shown
    assert shown["OPENAI_API_KEY  \u2192  OPENAI_API_KEY"] != ODD
    assert shown["SUPABASE_DB_URL  \u2192  DATABASE_URL, DIRECT_URL   NEW for this folder"] == ODD


def test_h1_window_for_a_box_changing_command_says_who_and_what():
    request = base.ApprovalRequest(
        agent="pwsh.exe", agent_detail="pwsh.exe (pid 800)", keys=(),
        command="keybox migrate --undo", folder=r"C:\Users\sam",
        action="put 2 original .env file(s) back, with their values in plain text",
        files=(r"C:\code\travel\.env", r"C:\code\helper\.env"),
        notes=("This writes secrets back into plain files.",))
    captured = {}
    ran = []

    def script(kind, parts):
        captured["texts"] = texts(parts["root"])
        parts["root"].after(60, lambda: parts["root"].event_generate("<Escape>"))

    drive(script)
    result = dialogs.TkUI().classic_approve(request, lambda hwnd: ran.append(1))
    shown = dict(captured["texts"])
    assert ("pwsh.exe wants to put 2 original .env file(s) back, with their values in plain text."
            in shown)
    assert shown["This writes secrets back into plain files."] == ODD
    assert "Files" in shown and "C:\\code\\travel\\.env\nC:\\code\\helper\\.env" in shown
    assert "keybox migrate --undo" in shown and "Keys" not in shown and "Program" not in shown
    assert result.decision == "denied" and ran == []  # Esc is deny here too; Hello never asked


def test_h1_window_for_repair_hello_says_the_passphrase_comes_next():
    request = base.ApprovalRequest(
        agent="pwsh.exe", agent_detail="pwsh.exe (pid 800)", keys=(),
        command="keybox init --repair-hello", folder=r"C:\Users\sam",
        unlock_with="your recovery passphrase", action="turn Windows Hello back on for this box")
    captured = {}

    def script(kind, parts):
        root = parts["root"]
        root.after(150, lambda: captured.update(texts=texts(root)))
        root.after(200, parts["allow"].invoke)

    drive(script)
    result = dialogs.TkUI().classic_approve(request, None)
    assert result.allowed and result.value is None
    assert any(t.startswith("Allow asks for your recovery passphrase.") for t, _ in captured["texts"])


def test_s9_public_build_name_needs_the_box_ticked_before_allow_works():
    """v1.2 (S9): the same second-tick pattern as --no-scrub."""
    request = base.ApprovalRequest(**{**REQUEST.__dict__, "public_names": ("NEXT_PUBLIC_OPENAI_KEY",),
                                      "notes": ("NEXT_PUBLIC_OPENAI_KEY: this name gets baked into a public website build. "
                                                "The value of OPENAI_API_KEY would be published.",)})
    observed = {}

    def script(kind, parts):
        root = parts["root"]

        def before():
            observed["before"] = str(parts["allow"].cget("state"))
            observed["red"] = [t for t, fg in texts(root) if "baked into a public website build" in t and fg == ODD]
            parts["understood"].set(True)
            parts["refresh"]()
            observed["after"] = str(parts["allow"].cget("state"))
            parts["allow"].invoke()

        root.after(1200, before)

    drive(script)
    result = dialogs.TkUI().classic_approve(request, None)
    assert observed["before"] == "disabled" and observed["after"] == "normal"
    assert len(observed["red"]) == 2  # the red note and the red tick box
    assert result.decision == "allowed"


# --- 1.3: the approval moment for `keybox run` (approval.py) ------------------

from keybox.platform.windows import approval  # noqa: E402
from keybox import errors  # noqa: E402

RUN = base.ApprovalRequest(
    agent="Claude Code", agent_detail="claude.exe (pid 1234)",
    keys=(base.KeyAsk("OPENAI_API_KEY", False, ("OPENAI_API_KEY",)),),
    command="npm start", program=r"C:\Program Files\nodejs\npm.cmd",
    folder=r"C:\code\corner-bookshop",
)
RUN_NEW = base.ApprovalRequest(**{**RUN.__dict__, "keys": (base.KeyAsk("OPENAI_API_KEY", True),)})


@pytest.fixture
def no_system_input(monkeypatch):
    """Count only keys pressed in the window, not whatever the PC's owner is doing.
    Every 1.3 window also closes itself within 5 s, even on a broken build."""
    monkeypatch.setattr(approval, "idle_seconds", lambda: None)
    real = dialogs._hook

    def hook(kind, **parts):
        if kind == "moment":
            parts["root"].after(4500, lambda: parts["finish"]("denied"))
        real(kind, **parts)

    monkeypatch.setattr(dialogs, "_hook", hook)


def test_run_request_gets_the_13_moment_and_hello_starts_after_the_pause(no_system_input, topmost_calls):
    seen = {}
    called = []

    def script(kind, parts):
        seen["kind"] = kind
        seen["sentence"] = parts["sentence"].get("1.0", "end").strip()
        seen["fonts"] = {parts["card"].itemcget(i, "font") for i in parts["card"].find_withtag("key")}
        seen["card_font"] = str(parts["fonts"]["card"])
        seen["card_family"] = parts["fonts"]["card"].actual("family")
        parts["root"].event_generate("<Return>")  # a stray Enter: nothing happens

    def unlock(hwnd):
        called.append(time_now())
        return b"fake"

    drive(script)
    started = time_now()
    result = dialogs.TkUI().approve(RUN, unlock)
    assert seen["kind"] == "moment" and result.allowed and result.value == b"fake"
    assert seen["sentence"] == "Claude Code wants OPENAI_API_KEY to run npm start in corner-bookshop."
    assert called and called[0] - started >= 0.9  # never before the pause (SPEC rule 3)
    assert topmost_calls == [True, False]  # on top, then out of the Hello prompt's way
    assert seen["fonts"] == {seen["card_font"]}  # key names in the exact_strong font
    assert seen["card_family"] == approval.FONTS_USED["exact_strong"]


def time_now():
    import time

    return time.monotonic()


def test_odd_mistype_says_so_and_releases_nothing_then_esc_is_denied(no_system_input):
    seen = {}
    called = []

    def script(kind, parts):
        root, entry = parts["root"], parts["entry"]

        def mistype():
            entry.insert(0, "corner-bookhsop")
            entry.event_generate("<Return>")
            seen["message"] = parts["message"].get()
            seen["entry"] = entry.get()
        root.after(50, mistype)
        root.after(1300, lambda: root.event_generate("<Escape>"))

    drive(script)
    result = dialogs.TkUI().approve(RUN_NEW, lambda hwnd: called.append(1))
    assert seen["message"] == "That doesn't match corner-bookshop. Type it again, or press Esc."
    assert seen["entry"] == "" and called == [] and result.decision == "denied"


def test_odd_right_name_then_pause_starts_hello(no_system_input):
    called = []

    def script(kind, parts):
        def type_it():
            parts["entry"].insert(0, "Corner-Bookshop")
            parts["entry"].event_generate("<Return>")
        parts["root"].after(50, type_it)

    drive(script)
    result = dialogs.TkUI().approve(RUN_NEW, lambda hwnd: called.append(1) or b"ok")
    assert result.allowed and called == [1]


def test_silence_times_out_and_close_is_a_no(no_system_input, monkeypatch):
    real = approval.Answer
    monkeypatch.setattr(approval, "Answer", lambda m, at: real(m, at, limit=0.5))
    drive(lambda kind, parts: None)
    assert dialogs.TkUI().approve(RUN_NEW, lambda hwnd: 1 / 0).decision == "timeout"
    drive(lambda kind, parts: parts["root"].after(
        50, lambda: parts["root"].tk.call(parts["root"].protocol("WM_DELETE_WINDOW"))))
    assert dialogs.TkUI().approve(RUN_NEW, lambda hwnd: 1 / 0).decision == "denied"


def test_a_fault_inside_the_window_fails_closed(no_system_input):
    called = []
    drive(lambda kind, parts: parts["root"].after(50, lambda: 1 / 0))
    with pytest.raises(errors.KeyboxError) as info:
        dialogs.TkUI().approve(RUN_NEW, lambda hwnd: called.append(1))
    assert info.value.line() == errors.window_failed().line() and called == []


def test_sec09_the_git_guard_line_and_dont_add_it_here_in_the_run_window(no_system_input):
    seen = {}
    request = base.ApprovalRequest(**{**RUN.__dict__, "guard_line": "Key Box adds its git guard to app."})

    def script(kind, parts):
        seen["texts"] = [t for t, _ in texts(parts["root"])]
        parts["guard_button"].invoke()
        seen["after"] = parts["guard_button"].cget("text")

    drive(script)
    result = dialogs.TkUI().approve(request, lambda hwnd: b"fake")
    assert "Key Box adds its git guard to app." in seen["texts"]
    assert seen["after"] == "Won't add it here"
    assert result.allowed and result.skip_guard

    drive(lambda kind, parts: seen.__setitem__("button", parts["guard_button"]))
    result = dialogs.TkUI().approve(RUN, lambda hwnd: b"fake")
    assert seen["button"] is None and not result.skip_guard  # no line, no button


# --- setup and start over: the six words and the AI tools (UX-01, UX-03) ----------------

SIX = ("harbor", "maple", "violet", "copper", "lantern", "meadow")


def closing(script):
    """The window closes itself within 5 s even if a check inside it fails."""
    def run(kind, parts):
        parts["root"].after(4500, parts["root"].destroy)
        script(kind, parts)
    return run


@pytest.mark.parametrize("press, expected", [("written", "next"), ("own", "own"), ("esc", None)])
def test_ux01_the_six_words_window(press, expected):
    def script(kind, parts):
        root = parts["root"]
        shown = [t for t, _ in texts(root)]
        assert all(word in shown for word in SIX)
        assert "Write these six words on paper." in shown
        if press == "esc":
            root.event_generate("<Escape>")
        else:
            parts[press].invoke()

    seen = drive(closing(script))
    assert dialogs.TkUI().show_words(SIX) == expected
    assert seen["kind"] == "show_words"


def test_ux03_found_tools_are_ticked_untick_one_then_enter():
    tools = [("claude-code", "Claude Code", True), ("codex", "Codex", True),
             ("antigravity", "Antigravity", False)]

    def script(kind, parts):
        root = parts["root"]
        assert set(parts["ticks"]) == {"claude-code", "codex"}  # found ones only, ticked
        assert all(var.get() for var in parts["ticks"].values())
        assert "Antigravity: not found on this PC" in [t for t, _ in texts(root)]
        parts["ticks"]["codex"].set(False)
        root.event_generate("<Return>")

    drive(closing(script))
    assert dialogs.TkUI().choose_tools(tools) == {"claude-code"}


def test_ux03_closing_the_tools_window_connects_nothing():
    drive(closing(lambda kind, parts: parts["root"].event_generate("<Escape>")))
    assert dialogs.TkUI().choose_tools([("claude-code", "Claude Code", True)]) is None


@pytest.mark.parametrize("failures, opens", [(0, True), (2, True), (3, False)])
def test_a_window_tk_could_not_open_is_tried_again_then_fails_closed(failures, opens):
    from types import SimpleNamespace

    calls = []

    class TclError(Exception):
        pass

    def tk():
        calls.append(1)
        if len(calls) <= failures:
            raise TclError("Can't find a usable tk.tcl")
        return "root"

    fake = SimpleNamespace(Tk=tk, TclError=TclError)
    if opens:
        assert dialogs._open_tk(fake) == "root" and len(calls) == failures + 1
    else:
        with pytest.raises(TclError):
            dialogs._open_tk(fake)


CLEANUP_ON_THE_WORKER = """
import gc
from keybox.platform.windows import dialogs

gc.disable()  # so that only the worker below runs it, the unlucky moment on purpose
def hook(kind, parts):
    if kind == "notify":
        parts["root"].after(20, parts["root"].destroy)
dialogs._test_hook = hook
ui = dialogs.TkUI()

def fails(hwnd):
    gc.collect()
    raise ValueError("no")

for _ in range(3):
    ui.notify("one", ["line"], offer="Replace it now")
    ui.with_window("two", "message", lambda hwnd: gc.collect())
    try:
        ui.with_window("three", "message", fails)
    except ValueError:
        pass
print("still here")
"""


def test_python_cleaning_up_during_windows_hello_does_not_end_the_program():
    """It did: a window closed earlier was freed on the thread waiting for Hello."""
    done = subprocess.run([sys.executable, "-c", CLEANUP_ON_THE_WORKER], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "PYTHONPATH": str(Path(dialogs.__file__).parents[3])})
    assert (done.returncode, done.stdout.strip()) == (0, "still here"), done.stderr
