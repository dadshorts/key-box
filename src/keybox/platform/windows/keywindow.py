"""Key Box's own window for adding, replacing and removing a key (JOURNEY flows 2, 4, 5).

What it says and when Hello may start is decided in `keybox.core.keychange`
(KeyClock, Watcher); this file only draws it, with `keybox.core.brand`
tokens like the run window (approval.py). Topmost, so your browser can't
cover it.

* The paste: Ctrl+V anywhere in the window. The key is read from the
  clipboard straight into memory and never into a widget: the window shows
  only its length and both ends, then the shape check. No Done button; it
  waits 300 s. Enter says it is the key you copied; until then, paste again.
* Then the pause in your typing, then Windows Hello (the rest of 100 s).
* After the yes, the work runs behind the window and its one line shows.
  The clipboard is cleared and the window says plainly what it couldn't clear.
* The window asks Windows to leave it out of screenshots and screen sharing;
  where that fails it says so.
* The strip: one line while Key Box waits for a key to be deleted.
"""

from __future__ import annotations

import os
import sys
import time
from typing import Any, Callable

from keybox import errors
from keybox.core import brand, keychange
from keybox.core.keychange import FORGET, KeyClock, KeyJob, Outcome
from keybox.platform.base import KeyResult, UnlockStep, call_unlock, printable
from keybox.platform.windows import approval, cliphistory, dialogs

POLL_MS = 50
WIDTH_PX = 560
SHOW_DONE_MS = 2500  # the last line stays this long, then the window closes itself
WINDOW_TITLE = "Key Box"
WDA_EXCLUDEFROMCAPTURE = 0x11
CLIPBOARD_TRIES = 5  # another program may hold the clipboard for a moment

FOOTER = {
    "paste": "Waiting for your paste ({left}). Esc says no.",
    "shape": "Paste again, or Enter tests it anyway ({left}). Esc says no.",
    "look": "Waiting for your Enter ({left}). Esc says no.",
    "type": "Esc says no.",
    "choose": "Choose one. Esc says no.",
    "approve": "Windows Hello opens when you stop typing. Esc says no.",
    "started": "Waiting for Windows Hello\u2026",
    "working": "Working\u2026",
}


# --- small Windows helpers (best effort; each says when it couldn't) -------------


def hide_from_capture(root: Any) -> bool:
    """Ask Windows to leave this window out of screenshots, recordings and
    screen sharing (SetWindowDisplayAffinity). False when it can't."""
    hwnd = dialogs._hwnd(root)
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        return bool(user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))
    except Exception:
        return False


def read_clipboard(root: Any) -> str | None:
    try:
        return str(root.clipboard_get())
    except Exception:
        return None


def clear_clipboard(root: Any) -> bool:
    """Empty the clipboard (Tk's own copy and Windows'). False when Windows
    didn't let it: another program held the clipboard."""
    try:
        root.clipboard_clear()
    except Exception:
        pass
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        for _ in range(CLIPBOARD_TRIES):
            if user32.OpenClipboard(None):
                try:
                    return bool(user32.EmptyClipboard())
                finally:
                    user32.CloseClipboard()
            time.sleep(0.05)
    except Exception:
        pass
    return False


def clipboard_history() -> tuple[bool | None, bool | None]:
    """(history on, cloud clipboard on), None where Windows doesn't say."""
    if sys.platform != "win32":
        return None, None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Clipboard") as key:
            def read(name: str) -> bool | None:
                try:
                    return bool(winreg.QueryValueEx(key, name)[0])
                except OSError:
                    return None

            return read("EnableClipboardHistory"), read("EnableCloudClipboard")
    except OSError:
        return None, None


def open_link(url: str) -> None:
    """The service's page from the built-in list, in your default browser."""
    if not url.startswith("https://"):
        return  # only the built-in list's https pages ever get here
    try:
        os.startfile(url)  # type: ignore[attr-defined]
    except Exception:
        import webbrowser

        webbrowser.open(url)


# --- the window -------------------------------------------------------------------


class _Frame:
    """The shared look: paper, the sentence, the key card, a footer."""

    def __init__(self, root: Any, job: KeyJob, mode: str) -> None:
        self.tk = dialogs._tk()
        self.root = root
        self.mode = mode
        self.c = brand.colors(mode)
        self.scale = root.winfo_fpixels("1i") / 96.0
        self.fonts = approval._fonts(root, self.scale)
        self.paint = brand.paint("odd" if job.kind == FORGET or job.word else "everyday")
        self.width = round(WIDTH_PX * self.scale)
        self.pad = round(32 * self.scale)
        self.gap = round(16 * self.scale)
        root.configure(background=self.c["paper"])

    def fg(self, part: str) -> str:
        return self.c[self.paint[part][0]]

    def bg(self, part: str) -> str:
        return self.c[self.paint[part][1]]

    def label(self, parent: Any, text: str = "", part: str = "sentence", font: str = "body",
              var: Any = None, **pack: Any) -> Any:
        widget = self.tk.Label(parent, text=text, textvariable=var, font=self.fonts[font],
                               fg=self.fg(part), bg=self.bg(part), anchor="w", justify="left",
                               wraplength=self.width)
        widget.pack(fill="x", **pack)
        return widget

    def card(self, parent: Any, name: str) -> Any:
        line_h = self.fonts["card"].metrics("linespace")
        inner = round(16 * self.scale)
        height = inner * 2 + line_h
        card = self.tk.Canvas(parent, width=self.width, height=height, background=self.c["paper"],
                              highlightthickness=0, borderwidth=0)
        contrast = self.mode == "contrast_theme"
        approval._round_rect(card, 1, 1, self.width - 1, height - 1, round(8 * self.scale),
                             fill=self.fg("card"), outline=self.c["ink"] if contrast else self.fg("card"),
                             width=round(2 * self.scale) if contrast else 1)
        dot = round(12 * self.scale)
        card.create_oval(inner, height / 2 - dot / 2, inner + dot, height / 2 + dot / 2,
                         fill=self.c["paper"], outline="")
        card.create_text(inner * 2 + dot, inner, text=printable(name), anchor="nw",
                         font=self.fonts["card"], fill=self.fg("card_text"))
        card.pack(fill="x", pady=(self.gap, 0))
        return card

    def button(self, parent: Any, text: str, command: Callable[[], None]) -> Any:
        # Windows draws a "solid" outline in black, which dark mode hides, so the outline is a frame.
        outline = self.tk.Frame(parent, background=self.c["edge"], padx=1, pady=1)
        outline.pack(anchor="w", pady=(self.gap // 2, 0))
        widget = self.tk.Button(outline, text=text, command=command, font=self.fonts["body"],
                                fg=self.c["ink"], bg=self.c["paper"], activeforeground=self.c["paper"],
                                activebackground=self.c["ink"], relief="flat", borderwidth=0,
                                padx=round(12 * self.scale), pady=round(4 * self.scale), cursor="hand2")
        widget.pack()
        return widget


def change_key(job: KeyJob, unlock: UnlockStep, after_yes: Callable[[str | None, Any], Outcome],
               *, mode: str | None = None) -> KeyResult:
    """Show the window and wait. Any fault fails closed: nothing is saved."""
    root = None
    try:
        root = dialogs._new_root(WINDOW_TITLE)
        return _run(root, job, unlock, after_yes, mode or approval.color_mode())
    except errors.KeyboxError:
        raise
    except Exception as exc:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
        raise errors.window_failed() from exc


def _run(root: Any, job: KeyJob, unlock: UnlockStep, after_yes: Callable[[str | None, Any], Outcome],
         mode: str) -> KeyResult:
    ui = _Frame(root, job, mode)
    tk = ui.tk
    result = KeyResult("denied")
    faults: list[BaseException] = []
    done = {"closed": False}

    if "bar" in ui.paint:  # look closely: a name to type
        tk.Frame(root, height=max(1, round(4 * ui.scale)), background=ui.fg("bar")).pack(fill="x")
    body = tk.Frame(root, background=ui.c["paper"], padx=ui.pad, pady=round(24 * ui.scale))
    body.pack(fill="both", expand=True)
    for note in job.request.notes:  # not your normal box: said first
        ui.label(body, printable(note), "sentence_fact", pady=(0, ui.gap // 2))
    ui.label(body, job.sentence())
    ui.card(body, job.name)
    for step in job.steps():
        ui.label(body, step, "command", "small", pady=(ui.gap // 2, 0))
    if job.address:  # uk-k3: the one address the key goes to, in large type
        ui.label(body, printable(job.address), "sentence_fact", "word", pady=(ui.gap // 2, 0))
    guard_button = None
    if job.guard:  # SEC-09: once per project, with "Don't add it here"
        def dont_add() -> None:
            job.guard.declined = True
            clock.key(time.monotonic())

        guard_button = approval.guard_row(tk, body, job.guard.line, dont_add, ui.fonts["small"], ui.fg, ui.bg,
                                          ui.width, ui.scale, ui.gap)
    if job.link and job.kind in (keychange.ADD, keychange.REPLACE, keychange.REMOVE):
        ui.button(body, f"Open {job.service_name}", lambda: (open_link(job.link), _keep_on_top(root)))
    switch = remove = None
    if job.kind == keychange.REMOVE and job.in_use:  # one click either way; Hello waits for it
        remove = ui.button(body, "Remove it", lambda: (clock.choose(time.monotonic()),
                                                       remove.configure(state="disabled")))
        switch = ui.button(body, "Replace it instead", lambda: finish(KeyResult("switch")))

    entry = None
    if job.word:
        ui.label(body, printable(job.word), "word", "word", pady=(ui.gap // 2, 0))
        ring = max(1, round(2 * ui.scale))
        entry = tk.Entry(body, font=ui.fonts["mono"], foreground=ui.fg("field"),
                         background=ui.bg("field"), insertbackground=ui.fg("field"), relief="flat",
                         highlightthickness=ring, highlightbackground=ui.fg("field_edge"),
                         highlightcolor=ui.fg("field"), disabledforeground=ui.fg("label"),
                         disabledbackground=ui.bg("field"))
        entry.pack(fill="x", pady=(ui.gap // 2, 0), ipady=round(4 * ui.scale))

    line = tk.StringVar(root)
    ui.label(body, var=line, part="sentence_fact", pady=(ui.gap, 0))

    status = tk.StringVar(root)
    footer = tk.Frame(root, background=ui.bg("footer"), padx=ui.pad, pady=round(12 * ui.scale))
    footer.pack(fill="x")
    tk.Label(footer, textvariable=status, font=ui.fonts["small"], fg=ui.fg("footer"),
             bg=ui.bg("footer"), anchor="w").pack(fill="x")

    clock = KeyClock(job, shown_at=time.monotonic())
    held: dict[str, Any] = {}
    history: dict[str, bool | None] = {}  # did the key come out of clipboard history?
    left = {"line": ""}  # what the person must still clear, when the window ended early
    pasted: list[str] = []  # every paste, until the clipboard and its history are cleared

    def out_of_history() -> bool:
        return all([cliphistory.remove_from_history(text) for text in pasted])

    def wipe() -> str:
        """Repair 4: whatever the exit (Esc, timeout, a cancelled Hello, a
        refused or same key), a pasted key leaves the clipboard and its history.
        Returns what the person must still clear themself, or ""."""
        if not pasted:
            return ""
        cleared = clear_clipboard(root)
        on, cloud = clipboard_history()
        removed = None if on is False else out_of_history()
        pasted.clear()
        if cleared and (on is False or (removed and not cloud)):
            return ""
        return keychange.clipboard_line(on, cloud, removed, cleared)

    def finish(value: KeyResult) -> None:
        nonlocal result
        if done["closed"]:
            return
        done["closed"] = True
        result = value
        held.clear()
        left["line"] = wipe()
        root.destroy()

    def fault(kind: Any, value: BaseException, trace: Any) -> None:
        faults.append(value)
        done["closed"] = True
        held.clear()
        try:
            left["line"] = wipe()
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass

    def say_no(_event: Any = None) -> None:
        clock.say_no()
        if clock.outcome:
            finish(KeyResult(clock.outcome))

    def on_key(_event: Any) -> None:
        clock.key(time.monotonic())

    def on_paste(_event: Any = None) -> str:
        text = read_clipboard(root)
        got = clock.paste(text, time.monotonic())
        if got is not None and text and text not in pasted:
            pasted.append(text)
        text = None
        if got is not None:
            line.set(clock.line)
            held["value"] = got.value if got.ok or got.warn else None
        return "break"

    def on_return(_event: Any = None) -> str:
        """Enter after a paste: that's the key, or test a wrong shape anyway."""
        if clock.go_on(time.monotonic()):
            line.set(clock.line)
        return "break"

    def on_enter(_event: Any) -> str:
        assert entry is not None
        clock.enter(entry.get(), time.monotonic())
        line.set(clock.line)
        if clock.line:
            entry.delete(0, "end")
        elif clock.phase == "approve":
            entry.configure(state="disabled")
        return "break"

    def start_hello() -> None:
        status.set(FOOTER["started"])
        if switch is not None:
            switch.configure(state="disabled")
        root.attributes("-topmost", False)  # out of the Hello prompt's way
        left = clock.seconds_left(time.monotonic())
        dialogs._run_behind(root, lambda hwnd: call_unlock(unlock, hwnd, left), after_hello)

    def after_hello(signed: Any, error: Exception | None) -> None:
        if error is not None:
            finish(KeyResult("done", error=error))
            return
        status.set(FOOTER["working"])
        value = held.pop("value", None)

        def work(hwnd: Any) -> Outcome:
            outcome = after_yes(value, signed)
            if job.needs_paste and outcome.ok and outcome.final:  # SEC-08: saved, so out of history
                history["removed"] = None if clipboard_history()[0] is False else out_of_history()
            return outcome

        dialogs._run_behind(root, work, after_work)

    def after_work(outcome: Outcome | None, error: Exception | None) -> None:
        root.attributes("-topmost", True)
        if error is not None:
            finish(KeyResult("done", error=error))
            return
        assert outcome is not None
        if not outcome.final:  # refused, or the same key: paste again, and a new yes
            still = wipe()
            clock.again(time.monotonic(), outcome.line)
            line.set(f"{outcome.line}\n{still}" if still else outcome.line)
            root.after(POLL_MS, poll)
            return
        shown = outcome.line
        if job.needs_paste and outcome.ok:
            pasted.clear()  # taken out of history behind the window, just above
            cleared = clear_clipboard(root)
            shown += "\n" + keychange.clipboard_line(*clipboard_history(), history.get("removed"), cleared)
        line.set(shown)
        status.set("")
        root.after(SHOW_DONE_MS, lambda: finish(KeyResult("done", outcome)))

    def poll() -> None:
        if done["closed"]:
            return
        now = time.monotonic()
        idle = approval.idle_seconds()
        state = clock.tick(now, None if idle is None else now - idle)
        if state == "start":
            start_hello()
            return
        if state in ("denied", "timeout"):
            finish(KeyResult(state))
            return
        if clock.phase in ("paste", "shape", "look"):
            left = int(clock.seconds_left(now))
            status.set(FOOTER[clock.phase].format(left=f"{left // 60}:{left % 60:02d}"))
        else:
            status.set(FOOTER.get(clock.phase, ""))
        root.after(POLL_MS, poll)

    root.report_callback_exception = fault
    root.bind_all("<Key>", on_key, add="+")
    root.bind("<Escape>", say_no)
    root.bind("<Control-v>", on_paste)
    root.bind("<Control-V>", on_paste)
    root.bind("<Shift-Insert>", on_paste)
    root.bind("<<Paste>>", on_paste)
    if job.needs_paste:
        root.bind("<Return>", on_return)
    root.protocol("WM_DELETE_WINDOW", say_no)
    if entry is not None:
        entry.bind("<Return>", on_enter)
        entry.bind("<<Paste>>", lambda _e: "break")  # a name is typed, not pasted

    dialogs._must_fit(root)
    dialogs._show(root)
    dialogs.paint_title_bar(root, mode)
    hidden = hide_from_capture(root)  # needs the shown window's handle
    if not hidden:
        ui.label(body, "Windows can't keep this window out of screenshots here.", "command", "small",
                 pady=(ui.gap // 2, 0))
    if entry is not None:
        entry.focus_set()
    clock.shown_at = clock.phase_at = clock.last_key = time.monotonic()
    root.after(POLL_MS, poll)
    dialogs._hook("keychange", root=root, clock=clock, job=job, line=line, status=status,
                  entry=entry, paste=on_paste, go_on=on_return, finish=finish, hidden=hidden,
                  guard_button=guard_button)
    root.mainloop()
    held.clear()
    if left["line"]:
        show_result(job, left["line"], mode=mode)
    if faults:
        raise errors.window_failed()
    return result


def _keep_on_top(root: Any) -> None:
    """The browser opens in front; Key Box's window stays above it."""
    try:
        root.after(300, lambda: (root.attributes("-topmost", True), root.lift()))
    except Exception:
        pass


# --- the strip while Key Box waits for the delete ----------------------------------


def watch(job: KeyJob, watcher: keychange.Watcher, test_round: Callable[[], tuple[str, str | None]],
          *, mode: str | None = None) -> str:
    root = None
    try:
        root = dialogs._new_root(WINDOW_TITLE)
        return _watch(root, job, watcher, test_round, mode or approval.color_mode())
    except Exception:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
        return watcher.give_up(float("inf")) or keychange.UNREACHABLE


def _watch(root: Any, job: KeyJob, watcher: keychange.Watcher,
           test_round: Callable[[], tuple[str, str | None]], mode: str) -> str:
    ui = _Frame(root, job, mode)
    body = ui.tk.Frame(root, background=ui.c["paper"], padx=ui.pad, pady=round(16 * ui.scale))
    body.pack(fill="both", expand=True)
    ui.label(body, keychange.watch_line(job, watcher))
    if job.kind != keychange.REMOVE:
        ui.label(body, keychange.HOST_LINE, "command", "small", pady=(ui.gap // 2, 0))

    def opened() -> None:
        watcher.link_opened(time.monotonic())
        open_link(job.link)
        _keep_on_top(root)

    if job.link:
        ui.button(body, f"Open {job.service_name} to delete it", opened)
    status = ui.tk.StringVar(root, value="Key Box checks by itself.")
    ui.label(body, var=status, part="command", font="small", pady=(ui.gap // 2, 0))
    busy = {"on": False}

    def tested(answers: Any, error: Exception | None) -> None:
        busy["on"] = False
        old, new = answers if answers else ("not tested", None)
        watcher.record(time.monotonic(), old, new)
        status.set(f"Checked {watcher.rounds} time{'s' if watcher.rounds != 1 else ''}.")
        root.after(POLL_MS, poll)

    def poll() -> None:
        now = time.monotonic()
        if watcher.outcome or watcher.give_up(now):
            root.destroy()
            return
        if not busy["on"] and watcher.due(now):
            busy["on"] = True
            dialogs._run_behind(root, lambda hwnd: test_round(), tested)
            return
        root.after(POLL_MS * 4, poll)

    root.protocol("WM_DELETE_WINDOW", lambda: None)  # it ends by itself, at the time limit
    watcher.started = time.monotonic()
    dialogs._show(root)
    dialogs.paint_title_bar(root, mode)
    root.after(POLL_MS, poll)
    dialogs._hook("watch", root=root, watcher=watcher, status=status, opened=opened)
    root.mainloop()
    return watcher.outcome or keychange.UNREACHABLE


def show_result(job: KeyJob, line: str, *, mode: str | None = None) -> None:
    """The last line, for a moment; it closes itself."""
    try:
        root = dialogs._new_root(WINDOW_TITLE)
        ui = _Frame(root, job, mode or approval.color_mode())
        body = ui.tk.Frame(root, background=ui.c["paper"], padx=ui.pad, pady=round(24 * ui.scale))
        body.pack(fill="both", expand=True)
        ui.label(body, line)
        root.bind("<Escape>", lambda _e: root.destroy())
        dialogs._show(root)
        dialogs.paint_title_bar(root, ui.mode)
        root.after(SHOW_DONE_MS * 2, root.destroy)
        dialogs._hook("result", root=root)
        root.mainloop()
    except Exception:
        pass  # the CLI says the same thing in words
