"""What the independent Linux review of 1.3.0 found, and one the release checks found.

F1  the git guard let a commit through when meta.json couldn't be read and
    guard.idx was empty, missing or partly lost (S2, S8)
F3  the older window (edit, migrate, undo) gave Windows Hello 60 s of its own
    instead of what is left of the 100 s (S8)
BRAND-03  a button's outline was black, so dark mode hid it (1.24:1)
"""

import json
import os
import subprocess
import sys

import pytest
from conftest import FAKE_KEY

from keybox.core import brand
from keybox.platform import base

OTHER_KEY = "sk-test-FAKE-other-55555555555555555"


@pytest.fixture
def repo(box, tmp_path, monkeypatch):
    box.add("SHOP_API_KEY", FAKE_KEY)
    box.add("OTHER_API_KEY", OTHER_KEY)
    folder = tmp_path / "repo"
    folder.mkdir()
    monkeypatch.chdir(folder)
    subprocess.run(["git", "init", "-q"], check=True)
    (folder / "leak.txt").write_text(f"key = {FAKE_KEY}\n")
    subprocess.run(["git", "add", "leak.txt"], check=True)
    return box


@pytest.mark.parametrize("meta", ["damaged", "missing"])
@pytest.mark.parametrize("index", ["intact", "empty", "missing", "lost this key"])
def test_f1_an_unreadable_key_list_always_stops_the_commit(repo, meta, index):
    if meta == "damaged":
        (repo.dir / "meta.json").write_text("{not json")
    else:
        (repo.dir / "meta.json").unlink()
    path = repo.dir / "guard.idx"
    data = json.loads(path.read_text())
    if index == "missing":
        path.unlink()
    elif index == "empty":
        path.write_text(json.dumps({**data, "hashes": {}}))
    elif index == "lost this key":
        path.write_text(json.dumps({**data, "hashes": {
            name: value for name, value in data["hashes"].items() if name != "SHOP_API_KEY"}}))
    code, _, said = repo.cli("guard", "scan")
    assert code == 1
    assert "commit was stopped" in said and "keybox restore" in said and FAKE_KEY not in said


def test_f1_a_lost_fingerprint_stops_the_commit_and_names_the_key(repo):
    path = repo.dir / "guard.idx"
    data = json.loads(path.read_text())
    del data["hashes"]["OTHER_API_KEY"]
    path.write_text(json.dumps(data))
    code, _, said = repo.cli("guard", "scan")
    assert code == 1 and "lost the fingerprint of OTHER_API_KEY" in said


def _screen():
    pytest.importorskip("tkinter")
    if not os.environ.get("DISPLAY") and os.name != "nt":
        pytest.skip("no display")


def test_f3_the_older_window_hands_hello_only_what_is_left(monkeypatch):
    _screen()
    from keybox.platform.windows import dialogs

    monkeypatch.setattr(dialogs, "ARM_DELAY_MS", 30)
    monkeypatch.setattr(dialogs, "APPROVAL_TIMEOUT", 7)
    monkeypatch.setattr(dialogs, "_test_hook",
                        lambda kind, parts: parts["root"].after(1500, parts["allow"].invoke))
    request = base.ApprovalRequest(agent="you", agent_detail="", keys=(base.KeyAsk("OPENAI_API_KEY", False),),
                                   command="keybox edit OPENAI_API_KEY", folder=r"C:\code\app", action="edit it")
    given = []

    def unlock(hwnd, seconds_left=None):
        given.append(seconds_left)
        return b"fake-signature"

    assert dialogs.TkUI().classic_approve(request, unlock).allowed
    assert given[0] is not None and 0 < given[0] <= 6


@pytest.mark.skipif(sys.platform != "win32", reason="Key Box's window is drawn on Windows")
@pytest.mark.parametrize("mode", ["light", "dark"])
def test_brand03_a_buttons_outline_can_be_seen(monkeypatch, mode):
    from keybox.core import services
    from keybox.core.keychange import ADD, KeyJob
    from keybox.platform.windows import approval, dialogs, keywindow

    monkeypatch.setattr(keywindow, "hide_from_capture", lambda root: True)
    monkeypatch.setattr(approval, "idle_seconds", lambda: None)
    request = base.ApprovalRequest(agent="Claude Code", agent_detail="claude.exe (pid 1)",
                                   keys=(base.KeyAsk("OPENAI_API_KEY", False),), command="keybox add OPENAI_API_KEY",
                                   folder=r"C:\code\app", action="add OPENAI_API_KEY to the box")
    found = []

    def buttons(widget):
        for child in widget.winfo_children():
            if child.winfo_class() == "Button":
                found.append((child.cget("relief"), child.master.cget("background")))
            buttons(child)

    def hook(kind, parts):
        buttons(parts["root"])
        parts["root"].after(50, lambda: parts["finish"](base.KeyResult("denied")))

    monkeypatch.setattr(dialogs, "_test_hook", hook)
    keywindow.change_key(KeyJob(ADD, "OPENAI_API_KEY", services.get("openai"), request),
                         lambda hwnd: b"", lambda value, signed: None, mode=mode)
    # Windows draws a "solid" outline in black whatever the theme; ours is a frame in the `edge` color
    assert found and all(f == ("flat", brand.colors(mode)["edge"]) for f in found)
