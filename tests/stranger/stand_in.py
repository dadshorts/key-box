"""The person at the PC, played by a script. TEST ONLY: never part of an install.

`walk.py` copies this file into an installed Key Box's private Python as
`sitecustomize.py`. Every window, the vault, the clipboard, Task Scheduler and
git stay real. Two things are played:

* Windows Hello. A test machine has no PIN or fingerprint, so `Hands` signs with
  a random secret of its own. What this can't show: that the real prompt opens.
* The person. Real key presses and mouse clicks go through Windows (SendInput),
  not into the program, so a window that never gets the focus is noticed.

What to do next comes from `plan.json` in the folder named in `stranger.txt`;
what was seen goes to `seen.jsonl`. It holds no key and no recovery word.
"""

import ctypes
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).with_name("stranger.txt")
ESC, ENTER, TAB, CTRL, V = 0x1B, 0x0D, 0x09, 0x11, 0x56


def _install() -> None:
    from keybox.platform.base import HelloError
    from keybox.platform.windows import dialogs, hello

    work = Path(HERE.read_text(encoding="utf-8").strip())
    words: list[str] = []

    def see(**what: object) -> None:
        with (work / "seen.jsonl").open("a", encoding="utf-8") as out:
            out.write(json.dumps(what) + "\n")

    def plan(kind: str) -> str:
        """The next answer for this kind of window: "yes" unless the plan says otherwise."""
        path = work / "plan.json"
        steps = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        answer = steps[kind].pop(0) if steps.get(kind) else "yes"
        path.write_text(json.dumps(steps), encoding="utf-8")
        return answer

    class StandInHello:
        def available(self) -> bool:
            return True

        def enroll(self, credential: str, hwnd: "int | None") -> None:
            (work / f"hello-{hashlib.sha256(credential.encode()).hexdigest()[:16]}").write_bytes(secrets.token_bytes(32))
            see(kind="hello", did="create", tied=bool(hwnd))

        def sign(self, credential: str, challenge: bytes, hwnd: "int | None", timeout: "float | None" = None) -> bytes:
            answer = plan("hello")
            see(kind="hello", did="sign", answer=answer, tied=bool(hwnd))
            time.sleep(0.3)
            if answer != "yes":
                raise HelloError("cancelled")
            held = work / f"hello-{hashlib.sha256(credential.encode()).hexdigest()[:16]}"
            if not held.exists():
                raise HelloError("Windows Hello is not set up, or this box's Hello key is gone")
            secret = held.read_bytes()
            return b"".join(hmac.digest(secret, bytes([n]) + challenge, "sha256") for n in range(8))

    import keybox.platform.windows as windows

    windows.WindowsHello = hello.WindowsHello = StandInHello

    user32 = ctypes.WinDLL("user32", use_last_error=True)

    class KEY(ctypes.Structure):
        _fields_ = [("vk", ctypes.c_ushort), ("scan", ctypes.c_ushort), ("flags", ctypes.c_ulong),
                    ("time", ctypes.c_ulong), ("extra", ctypes.c_void_p)]

    class MOUSE(ctypes.Structure):
        _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("data", ctypes.c_ulong),
                    ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("extra", ctypes.c_void_p)]

    class BOTH(ctypes.Union):
        _fields_ = [("key", KEY), ("mouse", MOUSE)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong), ("u", BOTH)]

    user32.SendInput.argtypes = [ctypes.c_uint, ctypes.c_void_p, ctypes.c_int]
    user32.GetForegroundWindow.restype = ctypes.c_void_p

    def send(item: INPUT) -> None:
        if user32.SendInput(1, ctypes.byref(item), ctypes.sizeof(INPUT)) != 1:
            see(kind="input refused", error=ctypes.get_last_error())
        time.sleep(0.01)

    def key(vk: int = 0, char: str = "", up: bool = False) -> None:
        item = INPUT(type=1)
        item.u.key = KEY(vk, ord(char) if char else 0, (4 if char else 0) | (2 if up else 0), 0, None)
        send(item)

    def press(*keys: int) -> None:
        for vk in keys:
            key(vk)
        for vk in reversed(keys):
            key(vk, up=True)

    def write(text: str) -> None:
        for char in text:
            key(char=char)
            key(char=char, up=True)

    def click(spot: "tuple[int, int]") -> None:
        user32.SetCursorPos(*spot)
        for flag in (2, 4):  # left button down, up
            item = INPUT(type=0)
            item.u.mouse = MOUSE(0, 0, 0, flag, 0, None)
            send(item)

    def middle(widget: object) -> "tuple[int, int]":
        return (widget.winfo_rootx() + widget.winfo_width() // 2, widget.winfo_rooty() + widget.winfo_height() // 2)

    shown = getattr(dialogs.TkUI, "show_words", None)  # 1.2.1, which the update test starts from, has none

    def show_words(self: object, picked: "tuple[str, ...]") -> "str | None":
        words[:] = picked  # "writing them on paper"
        # only a fingerprint leaves this process, so walk.py can look for them on the disk
        (work / "words.sha256").write_text(hashlib.sha256(" ".join(picked).encode()).hexdigest())
        return shown(self, picked)

    if shown:
        dialogs.TkUI.show_words = show_words

    def hook(kind: str, parts: dict) -> None:
        if kind in ("with_window", "result", "watch"):
            see(kind=kind)
            return
        root = parts["root"]

        # Read everything from the window here, on its own thread: a Tk object that is
        # let go on another thread breaks Tk.
        def act() -> None:
            hwnd = dialogs._hwnd(root)
            before = user32.GetForegroundWindow()
            front, other = before == hwnd, ctypes.create_unicode_buffer(200)
            if not front:
                user32.GetWindowTextW(ctypes.c_void_p(before), other, 200)
            says, odd, word = "", None, ""
            if kind == "moment":
                says, odd, word = parts["moment"].sentence, bool(parts["moment"].odd), parts["moment"].word
            elif kind == "keychange":
                job = parts["job"]
                says, word = job.sentence(), job.word
                if answer != "esc" and job.kind == "remove" and job.in_use:
                    parts["clock"].choose(time.monotonic())  # the "Remove it" button
            see(kind=kind, title=root.title(), answer="typed" if text else answer, has_focus=front, in_front=other.value, says=says, odd=odd,
                hidden=parts.get("hidden"))
            typed, spot, keys = "", None, []
            if answer == "esc":
                keys = [(ESC,)]
            elif kind in ("approve", "confirm"):
                spot = middle(parts["allow" if kind == "approve" else "yes"])
            elif kind == "notify":  # may open behind another window, where keys don't reach it
                spot = middle(parts["ok"])
            elif kind == "ask_secret":  # `keybox edit` shows the value already there
                typed, keys = text or ("" if parts["first"].get() else " ".join(words)), [(ENTER,)]
                if parts["second"] is not None:  # "Type it again"
                    keys = [(TAB,), typed, (ENTER,)]
            elif parts.get("entry") is not None:
                typed, keys = word, [(ENTER,)]
            elif kind == "keychange":
                keys = [(CTRL, V), (ENTER,)] if parts["job"].needs_paste else []
            elif kind != "moment":
                keys = [(ENTER,)]  # the words, the AI tools
            if answer == "yes, then esc":
                keys += [(), (ESC,)]
            if not front and not spot:  # a person clicks the window before typing
                spot = (root.winfo_rootx() + 6, root.winfo_rooty() + 6)
            threading.Thread(target=hands, args=(typed, spot, keys, 0 if front else hwnd), daemon=True).start()

        answer = plan(kind)
        text = answer.removeprefix("type: ") if answer.startswith("type: ") else ""
        # Windows Hello opens 0.9 s after the last key press, so a no comes sooner
        root.after(300 if answer == "esc" else 1000, act)

    def hands(typed: str, spot: "tuple[int, int] | None", keys: "list[tuple[int, ...] | str]",
              behind: int) -> None:
        if behind and user32.GetForegroundWindow() != behind:
            press(ESC)  # goes to the window in front, such as Windows' Search
            time.sleep(1)
        if spot:
            click(spot)
            time.sleep(0.3)
            if behind:
                see(kind="clicked", has_focus_now=user32.GetForegroundWindow() == behind)
        if typed:
            write(typed)
            time.sleep(0.5)
        for chord in keys:
            if isinstance(chord, str):
                write(chord)
            else:
                press(*chord)
            time.sleep(0.5 if chord else 12)  # an empty one: wait for a service's answer

    dialogs._test_hook = hook


if HERE.exists() and os.name == "nt" and "pip" not in " ".join(sys.orig_argv):
    try:
        import keybox.platform.windows  # noqa: F401
    except ImportError:
        pass  # Key Box isn't installed in this Python (yet)
    else:
        _install()
