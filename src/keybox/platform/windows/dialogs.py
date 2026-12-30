"""The windows the owner sees, in tkinter (bundled with Python on Windows).

* approval window   one per `keybox run`; the heart of the product (SPEC 3.5)
* status window     small "waiting for Windows Hello" window for add/edit/remove
* secret window     masked entry for a value or the recovery passphrase
* notice window     the expiry pop-up
* yes/no window     confirmations an agent must not be able to answer for the owner

Only two things here are Windows-specific and both are guarded: turning on
DPI awareness and reading the window handle (HWND) that the Hello prompt is
tied to. The rest is plain Tk, which is how the windows get a smoke test on
Linux under a virtual display.
"""

from __future__ import annotations

import functools
import gc
import math
import sys
import threading
import time
import traceback
from typing import Any, Callable

from keybox import errors
from keybox.platform.base import (
    APPROVAL_TIMEOUT,
    ApprovalRequest,
    ApprovalResult,
    UnlockStep,
    call_unlock,
    printable,
)

ARM_DELAY_MS = 700  # Allow ignores clicks this long after the window appears

# Tests set this to drive a window: called as hook(kind, parts) once it is up.
_test_hook: Callable[[str, dict[str, Any]], None] | None = None

_dpi_done = False


def _tk() -> Any:
    try:
        import tkinter
    except ImportError:
        raise errors.error(
            "this Python has no tkinter, so Key Box cannot show its windows.",
            "re-run the Python installer and tick 'tcl/tk and IDLE'.",
        ) from None
    return tkinter


def _fonts() -> dict[str, tuple[Any, ...]]:
    face = "Segoe UI" if sys.platform == "win32" else "TkDefaultFont"
    mono = "Consolas" if sys.platform == "win32" else "TkFixedFont"
    return {
        "body": (face, 11),
        "bold": (face, 11, "bold"),
        "head": (face, 13),
        "head_bold": (face, 13, "bold"),
        "small": (face, 9),
        "mono": (mono, 10),
    }


def _open_tk(tk: Any) -> Any:
    """Tk now and then can't read its own script files when a process opens a
    second window (seen in the tests, cause unknown). Trying again works; the
    last failure is raised, so the window still fails closed.

    Tk would also run a `.Tk.py` file it finds in the current folder. Not here:
    this process holds the keys, and the folder is somebody's project."""
    tk.Tk.readprofile = lambda *_: None
    for left in (2, 1, 0):
        try:
            return tk.Tk()
        except tk.TclError:
            if not left:
                raise
            time.sleep(0.1)


def _new_root(title: str) -> Any:
    global _dpi_done
    tk = _tk()
    if sys.platform == "win32" and not _dpi_done:
        _dpi_done = True
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
        except Exception:
            pass
    root = _open_tk(tk)
    root.withdraw()
    root.title(title)
    root.resizable(False, False)
    return root


def _branded_root(title: str) -> tuple[Any, dict[str, str]]:
    """A new window painted from the brand tokens only (BRAND-01, repair 12):
    paper and ink everywhere, `soft` for quiet lines, `odd` for look-closely
    lines. Returns the window and its colors."""
    from keybox.core import brand
    from keybox.platform.windows import approval

    root = _new_root(title)
    c = brand.colors(approval.color_mode())
    for pattern, token in (
        ("*Background", "paper"), ("*Foreground", "ink"), ("*activeBackground", "wash"),
        ("*activeForeground", "ink"), ("*disabledForeground", "soft"), ("*selectColor", "paper"),
        ("*insertBackground", "ink"), ("*highlightBackground", "paper"), ("*highlightColor", "ink"),
        ("*selectBackground", "ink"), ("*selectForeground", "paper"), ("*troughColor", "wash"),
    ):
        root.option_add(pattern, c[token])
    root.configure(background=c["paper"])
    return root, c


def _must_fit(root: Any) -> None:
    """Never ask about something the person can't see all of: what runs off the
    bottom of the screen could be the part that matters. Nothing is shown yet."""
    root.update_idletasks()
    title_bar_px = round(root.winfo_fpixels("1i") / 3)
    if root.winfo_reqheight() + title_bar_px > root.winfo_screenheight():
        root.destroy()
        raise errors.window_too_tall()


def _show(root: Any) -> None:
    """Centre the window, put it above everything and take focus."""
    root.update_idletasks()
    width, height = root.winfo_reqwidth(), root.winfo_reqheight()
    x = max(0, (root.winfo_screenwidth() - width) // 2)
    y = max(0, (root.winfo_screenheight() - height) // 3)
    root.geometry(f"+{x}+{y}")
    root.deiconify()
    root.attributes("-topmost", True)
    root.lift()
    try:
        root.focus_force()
    except Exception:
        pass


def _hwnd(root: Any) -> int | None:
    """Top-level window handle, for tying the Hello prompt to this window."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.GetAncestor.restype = ctypes.c_void_p
        user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        return user32.GetAncestor(root.winfo_id(), 2) or None  # 2 = GA_ROOT
    except Exception:
        return None


def colorref(color: str) -> int:
    """A #rrggbb color as Windows' COLORREF (0x00BBGGRR)."""
    value = color.lstrip("#")
    red, green, blue = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return blue << 16 | green << 8 | red


def title_bar(mode: str) -> dict[str, Any] | None:
    """The title bar's look for a color mode: the brand's paper and ink, dark or
    light like the window, never the Windows accent color. None in high
    contrast, where Windows' own colors must win."""
    if mode == "contrast_theme":
        return None
    from keybox.core import brand

    c = brand.colors(mode)
    return {"dark": mode == "dark", "caption": colorref(c["paper"]), "text": colorref(c["ink"]),
            "border": colorref(c["edge"])}


def paint_title_bar(root: Any, mode: str) -> None:
    """Ask Windows 11 to draw the title bar in the window's own colors.
    Best effort: older Windows ignores the caption color and nothing breaks."""
    look = title_bar(mode)
    hwnd = _hwnd(root)
    if look is None or hwnd is None:
        return
    try:
        import ctypes

        dwm = ctypes.windll.dwmapi  # type: ignore[attr-defined]
        for attribute, value in ((20, int(look["dark"])),  # DWMWA_USE_IMMERSIVE_DARK_MODE
                                 (35, look["caption"]),  # DWMWA_CAPTION_COLOR
                                 (36, look["text"]),  # DWMWA_TEXT_COLOR
                                 (34, look["border"])):  # DWMWA_BORDER_COLOR
            data = ctypes.c_uint(value)
            dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), ctypes.c_uint(attribute),
                                      ctypes.byref(data), ctypes.sizeof(data))
    except Exception:
        pass


def _cleaned_up(show: Callable[..., Any]) -> Callable[..., Any]:
    """Free a closed window at once, on the thread that made it.

    A closed Tk window stays in memory until Python's own cleanup finds it. That
    cleanup runs on whichever thread happens to need memory, and when it was the
    one waiting for Windows Hello, Tcl ended the whole program on the spot
    ("async handler deleted by the wrong thread")."""

    @functools.wraps(show)
    def shown(*args: Any, **kwargs: Any) -> Any:
        try:
            return show(*args, **kwargs)
        except BaseException as exc:
            seen: BaseException | None = exc
            while seen is not None:  # an error remembers the window it came from
                traceback.clear_frames(seen.__traceback__)
                seen = seen.__cause__ or seen.__context__
            raise
        finally:
            gc.collect()

    return shown


def _run_behind(root: Any, work: UnlockStep, done: Callable[[Any, Exception | None], None]) -> None:
    """Run `work(hwnd)` on a worker thread while this window keeps pumping messages."""
    hwnd = _hwnd(root)
    box: dict[str, Any] = {}

    def body() -> None:
        try:
            box["value"] = work(hwnd)
        except Exception as exc:
            box["error"] = exc

    gc.collect()  # here, not on the new thread: see _cleaned_up
    thread = threading.Thread(target=body, name="keybox-unlock", daemon=True)
    thread.start()

    def poll() -> None:
        if thread.is_alive():
            root.after(50, poll)
        else:
            done(box.get("value"), box.get("error"))

    root.after(50, poll)


def _rows(root: Any, parts: list[tuple[str, bool]], fonts: dict[str, Any], width: int) -> int:
    """How many rows the top line needs in a text box `width` characters wide."""
    import tkinter.font as tkfont

    plain = tkfont.Font(root=root, font=fonts["head"])
    bold = tkfont.Font(root=root, font=fonts["head_bold"])
    needed = sum((bold if is_bold else plain).measure(text) for text, is_bold in parts)
    per_row = width * plain.measure("0") * 0.9  # leave room for word wrapping
    return max(1, math.ceil(needed / per_row))


def _hook(kind: str, **parts: Any) -> None:
    if _test_hook is not None:
        _test_hook(kind, parts)


class TkUI:
    # -- the approval window ------------------------------------------------

    @_cleaned_up
    def approve(self, request: ApprovalRequest, unlock: UnlockStep | None) -> ApprovalResult:
        if not request.action:  # `keybox run`: the 1.3 moment (approval.py)
            from keybox.platform.windows import approval

            return approval.show(request, unlock)
        return self.classic_approve(request, unlock)

    def classic_approve(self, request: ApprovalRequest, unlock: UnlockStep | None) -> ApprovalResult:
        """The 1.2.1 window, still used by edit, migrate and migrate --undo."""
        tk = _tk()
        fonts = _fonts()
        root, c = _branded_root("Key Box — allow this?")
        result = ApprovalResult("denied")
        state = {"left": APPROVAL_TIMEOUT, "waiting": False, "armed": False}

        frame = tk.Frame(root, padx=18, pady=14)
        frame.pack(fill="both", expand=True)

        # Top line, plain English: who wants how many keys to run what, where.
        head = tk.Text(
            frame, width=58, height=1, wrap="word", borderwidth=0, highlightthickness=0,
            font=fonts["head"], background=root.cget("background"), cursor="arrow",
        )
        head.tag_configure("b", font=fonts["head_bold"])
        for text, bold in request.headline_parts():
            head.insert("end", text, ("b",) if bold else ())
        head.configure(height=_rows(root, request.headline_parts(), fonts, 58), state="disabled")
        head.pack(anchor="w", fill="x")

        for note in request.notes:
            tk.Label(
                frame, text=note, fg=c["odd"], font=fonts["bold"], wraplength=600, justify="left"
            ).pack(anchor="w", pady=(8, 0))

        grid = tk.Frame(frame)
        grid.pack(anchor="w", fill="x", pady=(12, 0))
        row = 0

        def label(text: str) -> None:
            tk.Label(grid, text=text, fg=c["soft"], font=fonts["body"]).grid(
                row=row, column=0, sticky="nw", padx=(0, 12), pady=2
            )

        label("Looks like")
        tk.Label(
            grid, font=fonts["body"], justify="left", wraplength=480,
            text=request.who(),
        ).grid(row=row, column=1, sticky="w", pady=2)
        row += 1

        def value_row(name: str, values: tuple[str, ...]) -> None:
            nonlocal row
            label(name)
            tk.Label(
                grid, text="\n".join(printable(value) for value in values),
                font=fonts["small"], wraplength=480, justify="left",
            ).grid(row=row, column=1, sticky="w", pady=2)
            row += 1

        if request.keys:
            label("Keys")
            keys = tk.Frame(grid)
            keys.grid(row=row, column=1, sticky="w", pady=2)
            for text, new_here in request.key_lines():
                if new_here:  # the unusual stands out; routine looks routine
                    tk.Label(keys, text=text, fg=c["odd"], font=fonts["bold"]).pack(anchor="w")
                else:
                    tk.Label(keys, text=text, font=fonts["body"]).pack(anchor="w")
            row += 1

        if request.env_files:  # where the list of keys came from
            value_row("Env file", request.env_files)

        label("Command")
        command = printable(request.command)
        lines = max(1, math.ceil(len(command) / 60))
        command_box = tk.Text(
            grid, width=60, height=min(lines, 6), wrap="char", font=fonts["mono"],
            borderwidth=1, relief="solid", padx=4, pady=3,
        )
        command_box.insert("1.0", command)
        command_box.configure(state="disabled")
        command_box.grid(row=row, column=1, sticky="w", pady=2)
        row += 1
        if lines > 6:
            tk.Label(
                grid, text="Long command: scroll the box to read all of it.",
                fg=c["odd"], font=fonts["small"],
            ).grid(row=row, column=1, sticky="w")
            row += 1

        if request.program:
            value_row("Program", (request.program,))
        if request.files:  # what a box-changing command will write
            value_row("Files", request.files)
        value_row("Folder", (request.folder,))

        # the second confirmation (--no-scrub, or a secret under a public-build name)
        understood = tk.BooleanVar(root, value=not request.must_tick())
        if request.must_tick():
            tk.Checkbutton(
                frame, variable=understood, fg=c["odd"], font=fonts["bold"], justify="left",
                wraplength=600, command=lambda: refresh(), text=request.must_tick(),
            ).pack(anchor="w", pady=(12, 0))

        status = tk.StringVar(root)
        tk.Label(frame, textvariable=status, fg=c["soft"], font=fonts["small"]).pack(
            anchor="w", pady=(12, 0)
        )

        buttons = tk.Frame(frame)
        buttons.pack(anchor="e", pady=(10, 0))
        deny_button = tk.Button(buttons, text="Deny", width=10, font=fonts["body"])
        deny_button.pack(side="right", padx=(8, 0))
        allow_button = tk.Button(
            buttons, text="Allow", width=14, font=fonts["bold"], state="disabled"
        )
        allow_button.pack(side="right")

        def refresh() -> None:
            ready = state["armed"] and not state["waiting"] and understood.get()
            allow_button.configure(state="normal" if ready else "disabled")

        def finish(decision: str, value: Any = None, error: Exception | None = None) -> None:
            result.decision, result.value, result.error = decision, value, error
            root.destroy()

        def deny(decision: str = "denied") -> None:
            if not state["waiting"]:
                finish(decision)

        def allow() -> None:
            if state["waiting"] or not state["armed"] or not understood.get():
                return
            if unlock is None:
                finish("allowed")
                return
            state["waiting"] = True
            deny_button.configure(state="disabled")
            refresh()
            status.set(f"Waiting for {request.unlock_with}…")
            # Step back so the Hello prompt is not stuck underneath this window.
            root.attributes("-topmost", False)
            left = float(state["left"])  # Hello gets the rest of the 100 s, as in the 1.3 windows
            _run_behind(root, lambda hwnd: call_unlock(unlock, hwnd, left),
                        lambda value, error: finish("allowed", value, error))

        def tick() -> None:
            if state["waiting"]:
                return
            if state["left"] <= 0:
                deny("timeout")
                return
            status.set(f"{request.allow_hint()} No answer in {state['left']}s means deny.")
            state["left"] -= 1
            root.after(1000, tick)

        def arm() -> None:
            state["armed"] = True
            refresh()

        allow_button.configure(command=allow)
        deny_button.configure(command=deny)
        root.protocol("WM_DELETE_WINDOW", deny)  # closing the window means deny
        root.bind("<Escape>", lambda _event: deny())  # so does Esc
        # No Enter binding on purpose: a window that pops up while the owner is typing
        # must not be approved by a stray keystroke.

        _show(root)
        tick()
        root.after(ARM_DELAY_MS, arm)
        _hook("approve", root=root, allow=allow_button, deny=deny_button,
              understood=understood, refresh=refresh, state=state)
        root.mainloop()
        return result

    # -- small status window around a Hello step ---------------------------

    @_cleaned_up
    def with_window(self, title: str, message: str, work: UnlockStep) -> Any:
        tk = _tk()
        fonts = _fonts()
        root, c = _branded_root(title)
        outcome: dict[str, Any] = {}

        frame = tk.Frame(root, padx=22, pady=18)
        frame.pack()
        tk.Label(frame, text=message, font=fonts["head"], wraplength=440, justify="left").pack(
            anchor="w"
        )
        tk.Label(
            frame, text="Waiting for Windows Hello…", fg=c["soft"], font=fonts["body"]
        ).pack(anchor="w", pady=(10, 0))
        tk.Label(
            frame, text="To stop, press Cancel on the Windows Hello prompt.",
            fg=c["soft"], font=fonts["small"],
        ).pack(anchor="w", pady=(4, 0))

        def done(value: Any, error: Exception | None) -> None:
            outcome["value"], outcome["error"] = value, error
            root.destroy()

        def start() -> None:
            root.attributes("-topmost", False)
            _run_behind(root, work, done)

        root.protocol("WM_DELETE_WINDOW", lambda: None)  # the Hello prompt has the Cancel
        _show(root)
        root.after(200, start)
        _hook("with_window", root=root)
        root.mainloop()
        if outcome.get("error") is not None:
            raise outcome["error"]
        return outcome.get("value")

    # -- masked entry --------------------------------------------------------

    @_cleaned_up
    def ask_secret(
        self, title: str, prompt: str, *, initial: str = "", confirm: bool = False
    ) -> str | None:
        tk = _tk()
        fonts = _fonts()
        root, c = _branded_root(title)
        answer: dict[str, str | None] = {"value": None}

        frame = tk.Frame(root, padx=18, pady=14)
        frame.pack()
        tk.Label(frame, text=prompt, font=fonts["body"], wraplength=460, justify="left").pack(
            anchor="w"
        )
        first = tk.Entry(frame, show="•", width=52, font=fonts["mono"])
        first.insert(0, initial)
        first.pack(anchor="w", pady=(8, 0))
        second = None
        if confirm:
            tk.Label(frame, text="Type it again", font=fonts["body"]).pack(
                anchor="w", pady=(8, 0)
            )
            second = tk.Entry(frame, show="•", width=52, font=fonts["mono"])
            second.pack(anchor="w", pady=(4, 0))

        shown = tk.BooleanVar(root, value=False)

        def toggle() -> None:
            mask = "" if shown.get() else "•"
            first.configure(show=mask)
            if second is not None:
                second.configure(show=mask)

        tk.Checkbutton(
            frame, text="Show", variable=shown, command=toggle, font=fonts["small"]
        ).pack(anchor="w", pady=(6, 0))
        problem = tk.StringVar(root)
        tk.Label(frame, textvariable=problem, fg=c["odd"], font=fonts["small"]).pack(anchor="w")

        def save() -> None:
            # leading and trailing whitespace and newlines are trimmed (SPEC 3.4)
            value = first.get().strip()
            if second is not None and value != second.get().strip():
                problem.set("The two entries do not match.")
                return
            answer["value"] = value
            root.destroy()

        def cancel() -> None:
            root.destroy()

        buttons = tk.Frame(frame)
        buttons.pack(anchor="e", pady=(8, 0))
        tk.Button(buttons, text="Cancel", width=10, command=cancel, font=fonts["body"]).pack(
            side="right", padx=(8, 0)
        )
        save_button = tk.Button(
            buttons, text="Save", width=10, command=save, font=fonts["bold"]
        )
        save_button.pack(side="right")
        root.bind("<Return>", lambda _event: save())
        root.bind("<Escape>", lambda _event: cancel())
        root.protocol("WM_DELETE_WINDOW", cancel)

        _show(root)
        from keybox.platform.windows import keywindow

        keywindow.hide_from_capture(root)  # best effort: "Show" puts the key on the screen
        first.focus_set()
        _hook("ask_secret", root=root, first=first, second=second, save=save_button,
              cancel=cancel, problem=problem)
        root.mainloop()
        return answer["value"]

    # -- setup and start over: the six words, the AI tools ------------------

    @_cleaned_up
    def show_words(self, words: tuple[str, ...]) -> str | None:
        tk = _tk()
        fonts = _fonts()
        root, c = _branded_root("Key Box \u2014 your recovery words")
        answer: dict[str, str | None] = {"value": None}
        frame = tk.Frame(root, padx=22, pady=18)
        frame.pack()
        tk.Label(frame, text="Write these six words on paper.", font=fonts["head_bold"]).pack(anchor="w")
        tk.Label(frame, text="Keep the paper somewhere safe. They get you back in if Windows Hello "
                             "ever breaks.", font=fonts["body"], wraplength=460,
                 justify="left").pack(anchor="w", pady=(4, 10))
        grid = tk.Frame(frame)
        grid.pack(anchor="w")
        big = (fonts["mono"][0], 16, "bold")
        for index, word in enumerate(words):
            tk.Label(grid, text=f"{index + 1}.", font=fonts["body"], fg=c["soft"]).grid(
                row=index % 3, column=(index // 3) * 2, sticky="e", padx=(0 if index < 3 else 24, 6))
            tk.Label(grid, text=printable(word), font=big).grid(
                row=index % 3, column=(index // 3) * 2 + 1, sticky="w", pady=2)

        def choose(value: str | None) -> None:
            answer["value"] = value
            root.destroy()

        buttons = tk.Frame(frame)
        buttons.pack(fill="x", pady=(14, 0))
        own = tk.Button(buttons, text="Use my own phrase", relief="flat", cursor="hand2", fg=c["ink"],
                        font=fonts["small"], command=lambda: choose("own"))
        own.pack(side="left")
        written = tk.Button(buttons, text="I wrote them down", command=lambda: choose("next"),
                            font=fonts["bold"])
        written.pack(side="right")
        root.bind("<Return>", lambda _event: choose("next"))
        root.bind("<Escape>", lambda _event: choose(None))
        root.protocol("WM_DELETE_WINDOW", lambda: choose(None))
        _show(root)
        from keybox.platform.windows import keywindow

        keywindow.hide_from_capture(root)  # best effort: the words stay out of screenshots
        _hook("show_words", root=root, written=written, own=own)
        root.mainloop()
        return answer["value"]

    @_cleaned_up
    def choose_tools(self, tools: list[tuple[str, str, bool]]) -> set[str] | None:
        tk = _tk()
        fonts = _fonts()
        root, c = _branded_root("Key Box \u2014 connect your AI tools")
        answer: dict[str, set[str] | None] = {"value": None}
        frame = tk.Frame(root, padx=22, pady=18)
        frame.pack()
        tk.Label(frame, text="Connect your AI tools", font=fonts["head_bold"]).pack(anchor="w")
        tk.Label(frame, text="Key Box tells each ticked tool to ask it for keys and to keep out of "
                             "your .env files. It keeps a copy of each settings file first. "
                             "Untick a tool to leave it alone.", font=fonts["body"], wraplength=460,
                 justify="left").pack(anchor="w", pady=(4, 10))
        ticks: dict[str, Any] = {}
        for tool, label, found in tools:
            if found:
                ticks[tool] = tk.BooleanVar(root, value=True)
                tk.Checkbutton(frame, text=label, variable=ticks[tool], font=fonts["body"]).pack(anchor="w")
            else:
                tk.Label(frame, text=f"{label}: not found on this PC", font=fonts["body"],
                         fg=c["soft"]).pack(anchor="w", padx=(22, 0))

        def go() -> None:
            answer["value"] = {tool for tool, var in ticks.items() if var.get()}
            root.destroy()

        go_button = tk.Button(frame, text="Connect", width=12, command=go, font=fonts["bold"])
        go_button.pack(anchor="e", pady=(14, 0))
        tk.Label(frame, text="Press Enter to go on.", fg=c["soft"], font=fonts["small"]).pack(anchor="e")
        root.bind("<Return>", lambda _event: go())
        root.bind("<Escape>", lambda _event: root.destroy())
        root.protocol("WM_DELETE_WINDOW", root.destroy)
        _show(root)
        _hook("choose_tools", root=root, ticks=ticks, go=go_button)
        root.mainloop()
        return answer["value"]

    # -- the 1.3 key windows: add, replace, remove (keywindow.py) -----------

    @_cleaned_up
    def change_key(self, job: Any, unlock: UnlockStep, after_yes: Callable[[Any, Any], Any]) -> Any:
        from keybox.platform.windows import keywindow

        return keywindow.change_key(job, unlock, after_yes)

    @_cleaned_up
    def watch(self, job: Any, watcher: Any, test_round: Callable[[], Any]) -> str:
        from keybox.platform.windows import keywindow

        return keywindow.watch(job, watcher, test_round)

    @_cleaned_up
    def show_result(self, job: Any, line: str) -> None:
        from keybox.platform.windows import keywindow

        keywindow.show_result(job, line)

    # -- notice and yes/no ---------------------------------------------------

    @_cleaned_up
    def notify(self, title: str, lines: list[str], offer: str = "") -> bool:
        """A notice. With `offer`, one more button (WORK-14: "Replace it
        now"); True when it was clicked. OK, Enter and Esc only close."""
        tk = _tk()
        fonts = _fonts()
        root, c = _branded_root(title)
        chosen = {"yes": False}
        frame = tk.Frame(root, padx=18, pady=14)
        frame.pack()
        tk.Label(frame, text=title, font=fonts["head_bold"]).pack(anchor="w")
        for line in lines:
            tk.Label(
                frame, text=printable(line), font=fonts["body"], wraplength=560, justify="left"
            ).pack(anchor="w", pady=(6, 0))
        buttons = tk.Frame(frame)
        buttons.pack(anchor="e", pady=(12, 0))
        ok = tk.Button(buttons, text="OK", width=10, command=root.destroy, font=fonts["bold"])
        ok.pack(side="right")
        act = None
        if offer:
            def take() -> None:
                chosen["yes"] = True
                root.destroy()

            act = tk.Button(buttons, text=printable(offer), command=take, font=fonts["body"])
            act.pack(side="right", padx=(0, 8))
        root.bind("<Return>", lambda _event: root.destroy())
        root.bind("<Escape>", lambda _event: root.destroy())
        _show(root)
        _hook("notify", root=root, ok=ok, offer=act)
        root.mainloop()
        return chosen["yes"]

    @_cleaned_up
    def confirm(self, title: str, message: str) -> bool:
        tk = _tk()
        fonts = _fonts()
        root, c = _branded_root(title)
        answer = {"yes": False}
        frame = tk.Frame(root, padx=18, pady=14)
        frame.pack()
        tk.Label(
            frame, text=printable(message), font=fonts["body"], wraplength=520, justify="left"
        ).pack(anchor="w")

        def yes() -> None:
            answer["yes"] = True
            root.destroy()

        buttons = tk.Frame(frame)
        buttons.pack(anchor="e", pady=(12, 0))
        no_button = tk.Button(
            buttons, text="No", width=10, command=root.destroy, font=fonts["bold"]
        )
        no_button.pack(side="right", padx=(8, 0))
        yes_button = tk.Button(buttons, text="Yes", width=10, command=yes, font=fonts["body"])
        yes_button.pack(side="right")
        root.bind("<Escape>", lambda _event: root.destroy())
        _show(root)
        _hook("confirm", root=root, yes=yes_button, no=no_button)
        root.mainloop()
        return answer["yes"]
