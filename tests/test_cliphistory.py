"""SEC-08: after saving, the pasted key comes out of Windows clipboard history,
or the window says plainly to clear it with Windows+V. A fake Clipboard stands
in for Windows.ApplicationModel.DataTransfer.Clipboard: no real clipboard is
ever read (BUILD-PLAN)."""

from conftest import FAKE_KEY

from keybox.core import keychange
from keybox.platform.windows import cliphistory


class Op:
    def __init__(self, answer, done=True):
        self.answer, self.done, self.cancelled = answer, done, False

    def wait(self, timeout):
        return 1 if self.done else 0  # AsyncStatus: 1 Completed, 0 Started

    def get(self):
        return self.answer

    def cancel(self):
        self.cancelled = True


class Content:
    def __init__(self, text):
        self.text = text

    def contains(self, fmt):
        return self.text is not None and fmt == "Text"

    def get_text_async(self):
        return Op(self.text)


class Item:
    def __init__(self, text):
        self.content = Content(text)


class Result:
    def __init__(self, items, status=0):
        self.items, self.status = items, status


class FakeClipboard:
    def __init__(self, texts, status=0, deletes=True, answers=True):
        self.items = [Item(t) for t in texts]
        self.status, self.deletes, self.answers = status, deletes, answers
        self.deleted = []

    def get_history_items_async(self):
        return Op(Result(list(self.items), self.status), done=self.answers)

    def delete_item_from_history(self, item):
        if self.deletes:
            self.deleted.append(item.content.text)
            self.items.remove(item)
        return self.deletes


def test_sec08_only_the_pasted_key_is_taken_out_of_history():
    board = FakeClipboard(["hello", FAKE_KEY, None, FAKE_KEY + "\r\n", "sk-test-FAKE-other"])
    assert cliphistory.remove_from_history(FAKE_KEY, board) is True
    assert board.deleted == [FAKE_KEY, FAKE_KEY + "\r\n"]
    assert [i.content.text for i in board.items] == ["hello", None, "sk-test-FAKE-other"]


def test_sec08_anything_but_a_clean_removal_is_false():
    assert cliphistory.remove_from_history(FAKE_KEY, FakeClipboard(["hello"])) is False  # not found
    assert cliphistory.remove_from_history(FAKE_KEY, FakeClipboard([FAKE_KEY], deletes=False)) is False
    assert cliphistory.remove_from_history(FAKE_KEY, FakeClipboard([FAKE_KEY], status=1)) is False  # denied
    assert cliphistory.remove_from_history(FAKE_KEY, FakeClipboard([FAKE_KEY], answers=False)) is False
    assert cliphistory.remove_from_history("", FakeClipboard([""])) is False

    class Broken:
        def get_history_items_async(self):
            raise OSError("access denied")

    assert cliphistory.remove_from_history(FAKE_KEY, Broken()) is False


def test_sec08_without_windows_clipboard_calls_it_is_false_not_an_error():
    import sys

    if sys.platform != "win32":  # no combase.dll here
        assert cliphistory.remove_from_history(FAKE_KEY) is False


def test_sec08_the_window_says_plainly_what_it_did_and_what_is_left():
    assert keychange.clipboard_line(True, False, True) == (
        "Key Box cleared the clipboard and took the key out of clipboard history.")
    cloud = keychange.clipboard_line(True, True, True)
    assert "other devices may still hold it" in cloud and "Windows+V" in cloud
    failed = keychange.clipboard_line(True, False, False)
    assert failed == ("Key Box cleared the clipboard, but couldn't take the key out of clipboard history. "
                      "Press Windows+V and delete it there.")
    assert "other devices" in keychange.clipboard_line(None, True, False)
    assert keychange.clipboard_line(False, False, None) == "Key Box cleared the clipboard."
    assert "Windows+V" in keychange.clipboard_line(None, None, None)  # can't tell: say it


# --- the real Tk window, with the clipboard and Hello stood in for ---------------------------

import sys  # noqa: E402

import pytest  # noqa: E402


@pytest.mark.skipif(sys.platform != "win32", reason="Key Box's window is drawn on Windows")
@pytest.mark.parametrize("taken_out, says", [
    (True, "took the key out of clipboard history"),
    (False, "Press Windows+V and delete it there."),
])
def test_sec08_the_window_takes_the_saved_key_out_of_history(monkeypatch, taken_out, says):
    from keybox.core import services
    from keybox.core.keychange import ADD, KeyJob, Outcome
    from keybox.platform.base import ApprovalRequest, KeyAsk, KeyResult
    from keybox.platform.windows import approval, dialogs, keywindow

    asked = []
    monkeypatch.setattr(keywindow, "read_clipboard", lambda root: FAKE_KEY)  # never the real one
    monkeypatch.setattr(keywindow, "clear_clipboard", lambda root: True)
    monkeypatch.setattr(keywindow, "clipboard_history", lambda: (True, False))
    monkeypatch.setattr(keywindow, "hide_from_capture", lambda root: True)
    monkeypatch.setattr(approval, "idle_seconds", lambda: None)
    monkeypatch.setattr(cliphistory, "remove_from_history",
                        lambda value: asked.append(value) or taken_out)
    request = ApprovalRequest(agent="Claude Code", agent_detail="claude.exe (pid 1)",
                              keys=(KeyAsk("OPENAI_API_KEY", False),), command="keybox add OPENAI_API_KEY",
                              folder=r"C:\code\app", action="add OPENAI_API_KEY to the box")
    job = KeyJob(ADD, "OPENAI_API_KEY", services.get("openai"), request)
    seen = {}

    def hook(kind, parts):
        root = parts["root"]
        root.after(4500, lambda: parts["finish"](KeyResult("denied")))  # closes itself within 5 s
        root.after(200, parts["paste"])
        root.after(300, parts["go_on"])
        root.after(2300, lambda: seen.__setitem__("line", parts["line"].get()))

    monkeypatch.setattr(dialogs, "_test_hook", hook, raising=False)
    result = keywindow.change_key(job, lambda hwnd: b"fake-signature",
                                  lambda value, signed: Outcome(True, True, "Saved. It works."), mode="light")
    assert asked == [FAKE_KEY]  # the saved key, and only after it was saved
    assert result.decision in ("done", "denied")
    assert says in seen["line"]


@pytest.mark.skipif(sys.platform != "win32", reason="Key Box's window is drawn on Windows")
@pytest.mark.parametrize("exit_by", ["esc", "timeout", "hello cancelled", "refused key", "same key"])
def test_repair4_every_exit_after_a_paste_clears_the_clipboard_and_its_history(monkeypatch, exit_by):
    from keybox.core import services
    from keybox.core.keychange import ADD, KeyJob, Outcome
    from keybox.platform.base import ApprovalRequest, HelloError, KeyAsk, KeyResult
    from keybox.platform.windows import approval, dialogs, keywindow

    cleared, taken = [], []
    monkeypatch.setattr(keywindow, "read_clipboard", lambda root: FAKE_KEY)  # never the real one
    monkeypatch.setattr(keywindow, "clear_clipboard", lambda root: cleared.append(1) or True)
    monkeypatch.setattr(keywindow, "clipboard_history", lambda: (True, False))
    monkeypatch.setattr(keywindow, "hide_from_capture", lambda root: True)
    monkeypatch.setattr(approval, "idle_seconds", lambda: None)
    monkeypatch.setattr(cliphistory, "remove_from_history", lambda value: taken.append(value) or True)
    request = ApprovalRequest(agent="Claude Code", agent_detail="claude.exe (pid 1)",
                              keys=(KeyAsk("OPENAI_API_KEY", False),), command="keybox add OPENAI_API_KEY",
                              folder=r"C:\code\app", action="add OPENAI_API_KEY to the box")
    job = KeyJob(ADD, "OPENAI_API_KEY", services.get("openai"), request)
    early = {"esc": "denied", "timeout": "timeout"}.get(exit_by)

    def hook(kind, parts):
        root = parts["root"]
        root.after(200, parts["paste"])
        root.after(300, parts["go_on"])
        if early:  # before Hello starts (it waits 0.9 s after the last key)
            root.after(400, lambda: parts["finish"](KeyResult(early)))
        root.after(4000, lambda: parts["finish"](KeyResult("denied")))

    def unlock(hwnd):
        if exit_by == "hello cancelled":
            raise HelloError("cancelled")
        return b"fake-signature"

    def after_yes(value, signed):
        line = "That's the key Key Box already has." if exit_by == "same key" else "OpenAI refused this key."
        return Outcome(False, False, line)

    monkeypatch.setattr(dialogs, "_test_hook", hook, raising=False)
    keywindow.change_key(job, unlock, after_yes, mode="light")
    assert cleared and taken and set(taken) == {FAKE_KEY}


# --- "cleared" is said only when it was (the owner, 21 Dec: never claim what we can't prove) -----


def test_a_clipboard_that_would_not_clear_is_said_with_what_to_do():
    for on, cloud, removed in [(False, False, None), (True, True, True), (True, False, False)]:
        said = keychange.clipboard_line(on, cloud, removed, False)
        assert "couldn't clear the clipboard" in said and "Copy any other text" in said and "Windows+V" in said


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows clipboard")
@pytest.mark.parametrize("opens, empties, cleared", [(1, 1, True), (0, 1, False), (1, 0, False)])
def test_clear_clipboard_says_whether_windows_let_it(monkeypatch, opens, empties, cleared):
    import ctypes
    from types import SimpleNamespace

    from keybox.platform.windows import keywindow

    fake = SimpleNamespace(OpenClipboard=lambda _h: opens, EmptyClipboard=lambda: empties,
                           CloseClipboard=lambda: 1)  # never the real clipboard
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=fake))
    assert keywindow.clear_clipboard(SimpleNamespace(clipboard_clear=lambda: None)) is cleared


@pytest.mark.skipif(sys.platform != "win32", reason="Key Box's window is drawn on Windows")
def test_leaving_the_window_with_the_key_still_on_the_clipboard_is_said(monkeypatch):
    from keybox.core import services
    from keybox.core.keychange import ADD, KeyJob, Outcome
    from keybox.platform.base import ApprovalRequest, KeyAsk
    from keybox.platform.windows import approval, dialogs, keywindow

    shown = []
    monkeypatch.setattr(keywindow, "read_clipboard", lambda root: FAKE_KEY)  # never the real one
    monkeypatch.setattr(keywindow, "clear_clipboard", lambda root: False)
    monkeypatch.setattr(keywindow, "clipboard_history", lambda: (False, False))
    monkeypatch.setattr(keywindow, "hide_from_capture", lambda root: True)
    monkeypatch.setattr(keywindow, "show_result", lambda job, line, *, mode=None: shown.append(line))
    monkeypatch.setattr(approval, "idle_seconds", lambda: None)
    request = ApprovalRequest(agent="Claude Code", agent_detail="claude.exe (pid 1)",
                              keys=(KeyAsk("OPENAI_API_KEY", False),), command="keybox add OPENAI_API_KEY",
                              folder=r"C:\\code\\app", action="add OPENAI_API_KEY to the box")

    def hook(kind, parts):
        root = parts["root"]
        root.after(100, parts["paste"])
        root.after(300, lambda: root.event_generate("<Escape>"))
        root.after(4500, root.destroy)

    monkeypatch.setattr(dialogs, "_test_hook", hook, raising=False)
    result = keywindow.change_key(KeyJob(ADD, "OPENAI_API_KEY", services.get("openai"), request),
                                  lambda hwnd: b"fake", lambda value, signed: Outcome(True, True, "x"), mode="light")
    assert result.decision == "denied" and shown == [keychange.NOT_CLEARED]
