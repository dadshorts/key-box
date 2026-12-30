"""Screenshots of the 1.3 add, replace and remove windows, light and dark.

Run by hand on Windows (not collected by pytest):

    .venv\\Scripts\\python tests\\screens_keychange.py

Fake data only. The clipboard is never read or cleared: a stand-in hands the
window a fake key. The unlock step is a stand-in that sleeps; Windows Hello
is never called. No browser opens. Each window closes itself within 5
seconds. Writes PNGs to build/screens/ and keychange-summary.json.

The real window asks Windows to leave it out of screenshots; for these
shots that request is skipped (and each shot records whether Windows would
have honoured it), except "add-cant-hide", which shows the note the window
gives when it can't be hidden.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from screens_approval import OUT, grab, write_png  # noqa: E402

from keybox.core import keychange, services  # noqa: E402
from keybox.core.keychange import ADD, FORGET, REMOVE, REPLACE, GuardAsk, KeyJob, Outcome  # noqa: E402
from keybox.platform.base import ApprovalRequest, KeyAsk, KeyResult  # noqa: E402
from keybox.platform.windows import dialogs, keywindow  # noqa: E402

CLOSE_BY_MS = 4500
FAKE_KEY = "sk-test-FAKE-0123456789abcdefghijklmnop"
OPENAI = services.get("openai")


def job(kind: str, **more) -> KeyJob:
    request = ApprovalRequest(agent="Claude Code", agent_detail="claude.exe (pid 1234)",
                              keys=(KeyAsk("OPENAI_API_KEY", False),), command="keybox add OPENAI_API_KEY",
                              folder=r"C:\code\corner-bookshop", action="add OPENAI_API_KEY to the box")
    return KeyJob(kind, "OPENAI_API_KEY", more.pop("service", OPENAI), request, **more)


STATES = {
    "add-waiting-for-paste": (job(ADD, project="corner-bookshop"), []),
    "add-first-in-a-git-project": (job(ADD, project="corner-bookshop", guard=GuardAsk(
        "Key Box adds its git guard to corner-bookshop. It only stops a commit that holds a key.")), []),
    "add-pasted": (job(ADD, project="corner-bookshop"), ["paste:" + FAKE_KEY]),
    "add-wrong-paste": (job(ADD, project="corner-bookshop"),
                        ["paste:sk-ant-api03-FAKE-aaaaaaaaaaaaaaaaaaaaaaaa"]),
    "add-saved": (job(ADD, project="corner-bookshop"), ["paste:" + FAKE_KEY, "done"]),
    "add-unknown-service": (job(ADD, service=None, project="corner-bookshop"), []),
    "add-cant-hide": (job(ADD, project="corner-bookshop"), ["cant-hide"]),
    "replace": (job(REPLACE, project="corner-bookshop", old_last4="4f2a"), []),
    "remove-in-use": (job(REMOVE, old_last4="4f2a", folders=(r"c:\code\corner-bookshop",),
                          in_use=(r"c:\code\corner-bookshop",), last_used="2026-12-17T10:00:00"), []),
    "forget": (job(FORGET, old_last4="4f2a"), ["type:OPENAI_KEY"]),
}


def shoot(name: str, keyjob: KeyJob, steps: list[str], mode: str) -> dict:
    shot: dict = {}
    started = time.monotonic()
    pasted = [s[6:] for s in steps if s.startswith("paste:")]
    keywindow.read_clipboard = lambda root: pasted[0] if pasted else None  # never the real clipboard
    keywindow.clear_clipboard = lambda root: None
    keywindow.open_link = lambda url: None
    honoured = {}
    real_hide = keywindow.hide_from_capture

    def hide(root):
        honoured["would_hide"] = False if "cant-hide" in steps else bool(real_hide(root))
        if honoured["would_hide"]:  # put it back so the shot can see the window
            import ctypes

            ctypes.windll.user32.SetWindowDisplayAffinity(ctypes.c_void_p(dialogs._hwnd(root)), 0)
        return "cant-hide" not in steps

    keywindow.hide_from_capture = hide

    def fake_unlock(hwnd):  # stands in for Windows Hello, which is never called
        time.sleep(0.3)
        return b"fake-signature"

    def after_yes(value, signed):
        return Outcome(True, True, "Saved. It works.")

    def hook(kind, parts):
        root, finish = parts["root"], parts["finish"]
        root.after(CLOSE_BY_MS, lambda: finish(KeyResult("denied")))  # the 5 s promise
        delay = 500
        if pasted:
            root.after(300, parts["paste"])
            delay = 700
            if "done" in steps:
                root.after(500, parts["go_on"])
        for step in steps:
            if step.startswith("type:"):
                def type_it(text=step[5:]):
                    parts["entry"].insert(0, text)
                    parts["entry"].event_generate("<Return>")
                root.after(300, type_it)
                delay = 700
            elif step == "done":
                delay = 2400  # pause, stand-in Hello, after_yes, the done line

        def capture():
            root.update()
            width, height, rgb = grab(dialogs._hwnd(root))
            path = OUT / f"keychange-{name}-{mode}.png"
            write_png(path, width, height, rgb)
            shot.update(file=path.name, size=[width, height], line=parts["line"].get(),
                        footer=parts["status"].get(), sentence=keyjob.sentence(), **honoured)
            root.after(100, lambda: finish(KeyResult("denied")))

        root.after(delay, capture)

    dialogs._test_hook = hook
    result = keywindow.change_key(keyjob, fake_unlock, after_yes, mode=mode)
    keywindow.hide_from_capture = real_hide
    shot["closed_after_s"] = round(time.monotonic() - started, 2)
    shot["decision"] = result.decision
    return shot


def shoot_strip(mode: str) -> dict:
    shot: dict = {}
    started = time.monotonic()
    keyjob = job(REPLACE, old_last4="4f2a")

    def hook(kind, parts):
        root = parts["root"]
        root.after(CLOSE_BY_MS, root.destroy)

        def capture():
            root.update()
            width, height, rgb = grab(dialogs._hwnd(root))
            path = OUT / f"keychange-watch-strip-{mode}.png"
            write_png(path, width, height, rgb)
            shot.update(file=path.name, size=[width, height], status=parts["status"].get())
            root.after(100, root.destroy)

        root.after(600, capture)

    dialogs._test_hook = hook
    watcher = keychange.Watcher(REPLACE, time.monotonic())
    keywindow.watch(keyjob, watcher, lambda: ("works", "works"), mode=mode)
    shot["closed_after_s"] = round(time.monotonic() - started, 2)
    shot["rounds"] = watcher.rounds
    return shot


def main() -> int:
    if sys.platform != "win32":
        print("Windows only.")
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    summary: dict = {"shots": {}}
    for mode in ("light", "dark"):
        for name, (keyjob, steps) in STATES.items():
            summary["shots"][f"{name}-{mode}"] = shoot(name, keyjob, steps, mode)
        summary["shots"][f"watch-strip-{mode}"] = shoot_strip(mode)
    (OUT / "keychange-summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
