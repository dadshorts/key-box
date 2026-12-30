"""The 1.3 approval window for `keybox run`: one sentence, then Windows Hello.

What it says and when Hello may start is decided in `keybox.core.moment`;
this file only draws it. Colors and fonts come from `keybox.core.brand`
(tokens.json) by name: there is no color written in this file (BRAND-01).

* Everyday: the sentence and the key card. Hello opens by itself once no key
  has been pressed for 0.9 s. Enter does nothing here; Esc says no.
* The odd one: a 4 px `odd` bar, an `odd` card, every detail with full paths,
  and the folder's name to type. Hello waits for the right name.
"""

from __future__ import annotations

import sys
import time
from typing import Any, Callable

from keybox import errors
from keybox.core import brand
from keybox.core.moment import Answer, Moment, decide
from keybox.platform.base import ApprovalRequest, ApprovalResult, UnlockStep, call_unlock, printable
from keybox.platform.windows import dialogs

POLL_MS = 50
WIDTH_PX = 560  # content width at 100% scale
WIDE_PX = 960  # a small screen gets a wider window before Key Box gives up on showing it all
WINDOW_TITLE = "Key Box"

# Font job -> the family Tk actually drew with, for BRAND-06 ("no silent
# Arial"). Filled each time a window is built.
FONTS_USED: dict[str, str] = {}

FOOTER = {
    "everyday": "Windows Hello opens when you stop typing. Esc says no.",
    "typing": "Esc says no.",
    "typed": "Windows Hello opens when you stop typing.",
    "started": "Waiting for Windows Hello\u2026",
}


def color_mode() -> str:
    """"contrast_theme" when Windows high contrast is on, else Windows' app theme."""
    if sys.platform != "win32":
        return "light"
    try:
        import ctypes

        class HighContrast(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwFlags", ctypes.c_uint),
                        ("lpszDefaultScheme", ctypes.c_wchar_p)]

        info = HighContrast()
        info.cbSize = ctypes.sizeof(info)
        # SPI_GETHIGHCONTRAST = 0x42, HCF_HIGHCONTRASTON = 1
        if ctypes.windll.user32.SystemParametersInfoW(  # type: ignore[attr-defined]
            0x42, info.cbSize, ctypes.byref(info), 0
        ) and info.dwFlags & 1:
            return "contrast_theme"
    except Exception:
        pass
    try:
        import winreg

        path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return "light" if winreg.QueryValueEx(key, "AppsUseLightTheme")[0] else "dark"
    except Exception:
        return "light"


def idle_seconds() -> float | None:
    """Seconds since the last keypress (or mouse move) anywhere on this PC.

    Windows only (GetLastInputInfo). Elsewhere None, and the window counts
    only the keys pressed in itself.
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        class LastInput(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        info = LastInput()
        info.cbSize = ctypes.sizeof(info)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):  # type: ignore[attr-defined]
            return None
        now = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF  # type: ignore[attr-defined]
        return ((now - info.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return None


def _fonts(root: Any, scale: float) -> dict[str, Any]:
    import tkinter.font as tkfont

    installed = set(tkfont.families(root))
    family: dict[str, str] = {}
    for job in brand.FONT_JOBS:
        chosen = brand.choose_family(brand.font_candidates(job), installed)
        if chosen is None:  # not Windows: Tk's own default, named rather than guessed
            base = "TkFixedFont" if job.startswith("exact") else "TkDefaultFont"
            chosen = tkfont.nametofont(base, root=root).actual("family")
        family[job] = chosen

    def make(job: str, size: str) -> Any:
        return tkfont.Font(root=root, family=family[job], size=brand.px(size, scale))

    fonts = {
        "body": make("words", "text"),
        "small": make("words", "small"),
        "title": make("title", "big"),
        "mono": make("exact", "text"),
        "mono_small": make("exact", "small"),
        "card": make("exact_strong", "big"),
        "word": make("exact_strong", "big"),
    }
    FONTS_USED.clear()
    FONTS_USED.update({job: tkfont.Font(root=root, family=family[job]).actual("family")
                       for job in brand.FONT_JOBS})
    return fonts


def _round_rect(canvas: Any, x1: float, y1: float, x2: float, y2: float, r: float, **kw: Any) -> Any:
    points = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
              x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(points, smooth=True, **kw)


def _rows(parts: list[tuple[str, Any]], width: int) -> int:
    """Lines a word-wrapped run of (text, font) pieces takes at `width` pixels."""
    import re

    rows, line = 1, 0
    for text, font in parts:
        for token in re.findall(r"\S+\s*", text):
            word = font.measure(token.rstrip())
            if line and line + word > width:
                rows, line = rows + 1, 0
            rows += max(0, -(-word // max(width, 1)) - 1)  # a word wider than a line
            line += font.measure(token)
    return rows


def show(request: ApprovalRequest, unlock: UnlockStep | None, *, mode: str | None = None) -> ApprovalResult:
    """Show the window and wait for the answer. Any fault fails closed."""
    root = None
    try:
        moment = decide(request)
        for width in (WIDTH_PX, WIDE_PX):
            root = dialogs._new_root(WINDOW_TITLE)
            try:
                return _run(root, request, moment, unlock, mode or color_mode(), width)
            except errors.WindowTooTall:
                if width == WIDE_PX:
                    raise
    except errors.KeyboxError:
        raise
    except Exception as exc:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
        raise errors.window_failed() from exc


def guard_row(tk: Any, body: Any, line: str, declined: Callable[[], None], font: Any, fg: Any, bg: Any,
              width: int, scale: float, gap: int) -> Any:
    """The git guard's one-time line with "Don't add it here" next to it (SEC-09)."""
    row = tk.Frame(body, background=bg("command"))
    row.pack(fill="x", pady=(gap // 2, 0))
    tk.Label(row, text=printable(line), font=font, fg=fg("command"), bg=bg("command"), anchor="w",
             justify="left", wraplength=width - round(150 * scale)).pack(side="left", fill="x", expand=True)

    def click() -> None:
        declined()
        button.configure(text="Won't add it here", state="disabled")

    button = tk.Button(row, text="Don't add it here", command=click, font=font, relief="flat", cursor="hand2",
                       fg=fg("sentence_fact"), bg=bg("command"))
    button.pack(side="right")
    return button


def _run(root: Any, request: ApprovalRequest, moment: Moment, unlock: UnlockStep | None,
         mode: str, width_px: int = WIDTH_PX) -> ApprovalResult:
    tk = dialogs._tk()
    c = brand.colors(mode)
    scale = root.winfo_fpixels("1i") / 96.0
    fonts = _fonts(root, scale)
    paint = brand.paint(moment.kind)

    def fg(part: str) -> str:
        return c[paint[part][0]]

    def bg(part: str) -> str:
        return c[paint[part][1]]

    width = round(width_px * scale)
    pad = round(32 * scale)
    gap = round(16 * scale)
    result = ApprovalResult("denied")
    faults: list[BaseException] = []
    done = {"closed": False}
    root.configure(background=c["paper"])

    if moment.odd:  # the look-closely bar
        tk.Frame(root, height=max(1, round(4 * scale)), background=fg("bar")).pack(fill="x")

    body = tk.Frame(root, background=c["paper"], padx=pad, pady=round(24 * scale))
    body.pack(fill="both", expand=True)

    if moment.odd:
        tk.Label(body, text=moment.reasons[0], font=fonts["title"], fg=fg("heading"),
                 bg=bg("heading"), anchor="w", justify="left", wraplength=width).pack(fill="x")
        for reason in moment.reasons[1:]:
            tk.Label(body, text=reason, font=fonts["body"], fg=fg("note"), bg=bg("note"),
                     anchor="w", justify="left", wraplength=width).pack(fill="x")

    # the one sentence: who, which key, what runs, where
    face = {"plain": fonts["body"], "fact": fonts["body"], "exact": fonts["mono"]}
    sentence = tk.Text(
        body, wrap="word", borderwidth=0, highlightthickness=0, padx=0, pady=0,
        width=max(10, width // max(1, fonts["body"].measure("0"))), cursor="arrow",
        background=bg("sentence"), foreground=fg("sentence"), font=fonts["body"],
    )
    sentence.tag_configure("plain", foreground=fg("sentence"), font=fonts["body"])
    sentence.tag_configure("fact", foreground=fg("sentence_fact"), font=fonts["body"])
    sentence.tag_configure("exact", foreground=fg("sentence_fact"), font=fonts["mono"])
    for text, role in moment.parts:
        sentence.insert("end", text, (role,))
    sentence.configure(height=_rows([(t, face[r]) for t, r in moment.parts], width),
                       state="disabled")
    sentence.pack(fill="x", pady=(gap if moment.odd else 0, 0))

    # the key card: ink every day, odd when it's the odd one; the dot is the mark
    names = [printable(ask.name) for ask in request.keys] or ["(no keys)"]
    line_h = fonts["card"].metrics("linespace")
    inner = round(16 * scale)
    card_h = inner * 2 + line_h * len(names)
    card = tk.Canvas(body, width=width, height=card_h, background=c["paper"],
                     highlightthickness=0, borderwidth=0)
    contrast_theme = mode == "contrast_theme"  # the card gets a 2 px border there
    _round_rect(card, 1, 1, width - 1, card_h - 1, round(8 * scale), fill=fg("card"),
                outline=c["ink"] if contrast_theme else fg("card"),
                width=round(2 * scale) if contrast_theme else 1)
    dot = round(12 * scale)
    card.create_oval(inner, card_h / 2 - dot / 2, inner + dot, card_h / 2 + dot / 2,
                     fill=c["paper"], outline="")
    for index, name in enumerate(names):
        card.create_text(inner * 2 + dot, inner + line_h * index, text=name, anchor="nw",
                         font=fonts["card"], fill=fg("card_text"), tags=("key",))
    card.pack(fill="x", pady=(gap, 0))

    if moment.command_cut and not moment.odd:  # the full command always shows
        tk.Label(body, text=printable(request.command), font=fonts["mono_small"],
                 fg=fg("command"), bg=bg("command"), anchor="w", justify="left",
                 wraplength=width).pack(fill="x", pady=(gap // 2, 0))
    for line in moment.careful:  # new here: said plainly, with nothing to type
        tk.Label(body, text=printable(line), font=fonts["small"], fg=fg("command"),
                 bg=bg("command"), anchor="w", justify="left",
                 wraplength=width).pack(fill="x", pady=(gap // 2, 0))

    skip_guard = {"on": False}
    guard_button = None
    if request.guard_line:  # SEC-09: once per project, with "Don't add it here"
        def dont_add() -> None:
            skip_guard["on"] = True
            answer.key(time.monotonic())  # a click is a moment of attention: Hello waits

        guard_button = guard_row(tk, body, request.guard_line, dont_add, fonts["small"], fg, bg, width, scale, gap)

    entry = None
    message = tk.StringVar(root)
    if moment.odd:
        grid = tk.Frame(body, background=c["paper"])
        grid.pack(fill="x", pady=(gap, 0))
        rows = [("Program", request.program), ("Folder", request.folder),
                ("Command", request.command)]
        rows += [("Env file", path) for path in request.env_files]
        rows += [("Key", text) for text, _ in request.key_lines()]
        for row, (label, value) in enumerate(rows):
            tk.Label(grid, text=label, font=fonts["small"], fg=fg("label"), bg=bg("label"),
                     anchor="nw").grid(row=row, column=0, sticky="nw", padx=(0, gap))
            tk.Label(grid, text=printable(value), font=fonts["mono_small"], fg=fg("value"),
                     bg=bg("value"), anchor="w", justify="left",
                     wraplength=width - round(90 * scale)).grid(row=row, column=1, sticky="w")
        for note in request.notes:
            tk.Label(body, text=printable(note), font=fonts["small"], fg=fg("note"),
                     bg=bg("note"), anchor="w", justify="left", wraplength=width,
                     ).pack(fill="x", pady=(gap // 2, 0))

        tk.Label(body, text="To go on, type this folder's name:", font=fonts["body"],
                 fg=fg("ask"), bg=bg("ask"), anchor="w").pack(fill="x", pady=(gap, 0))
        tk.Label(body, text=moment.word, font=fonts["word"], fg=fg("word"), bg=bg("word"),
                 anchor="w").pack(fill="x")
        ring = max(1, round(2 * scale))
        entry = tk.Entry(
            body, font=fonts["mono"], foreground=fg("field"), background=bg("field"),
            insertbackground=fg("field"), relief="flat", highlightthickness=ring,
            highlightbackground=fg("field_edge"), highlightcolor=fg("field"),
            disabledforeground=fg("label"), disabledbackground=bg("field"),
        )
        entry.pack(fill="x", pady=(gap // 2, 0), ipady=round(4 * scale))
        tk.Label(body, textvariable=message, font=fonts["body"], fg=fg("mismatch"),
                 bg=bg("mismatch"), anchor="w", justify="left",
                 wraplength=width).pack(fill="x", pady=(gap // 2, 0))

    status = tk.StringVar(root, value=FOOTER["typing" if moment.odd else "everyday"])
    footer = tk.Frame(root, background=bg("footer"), padx=pad, pady=round(12 * scale))
    footer.pack(fill="x")
    tk.Label(footer, textvariable=status, font=fonts["small"], fg=fg("footer"),
             bg=bg("footer"), anchor="w").pack(fill="x")

    answer = Answer(moment, time.monotonic())

    def finish(decision: str, value: Any = None, error: Exception | None = None) -> None:
        if done["closed"]:
            return
        done["closed"] = True
        result.decision, result.value, result.error = decision, value, error
        result.skip_guard = skip_guard["on"]
        root.destroy()

    def fault(kind: Any, value: BaseException, trace: Any) -> None:
        faults.append(value)  # fail closed: nothing is released, one plain line follows
        done["closed"] = True
        try:
            root.destroy()
        except Exception:
            pass

    def say_no(_event: Any = None) -> None:
        answer.say_no()
        if answer.outcome:
            finish(answer.outcome)

    def on_key(_event: Any) -> None:
        answer.key(time.monotonic())

    def on_enter(_event: Any) -> str:
        assert entry is not None
        answer.enter(entry.get(), time.monotonic())
        message.set(answer.message)
        if answer.message:
            entry.delete(0, "end")
        elif answer.ready:
            entry.configure(state="disabled")
            status.set(FOOTER["typed"])
        return "break"

    def start_hello() -> None:
        status.set(FOOTER["started"])
        if entry is not None:
            entry.configure(state="disabled")
        root.attributes("-topmost", False)  # out of the Hello prompt's way
        if unlock is None:
            finish("allowed")
            return
        left = answer.seconds_left(time.monotonic())  # Hello gets the rest of the 100 s
        dialogs._run_behind(root, lambda hwnd: call_unlock(unlock, hwnd, left),
                            lambda value, error: finish("allowed", value, error))

    def poll() -> None:
        if done["closed"]:
            return
        now = time.monotonic()
        idle = idle_seconds()
        state = answer.tick(now, None if idle is None else now - idle)
        if state == "start":
            start_hello()
            return
        if state in ("denied", "timeout"):
            finish(state)
            return
        root.after(POLL_MS, poll)

    root.report_callback_exception = fault
    root.bind_all("<Key>", on_key, add="+")
    root.bind("<Escape>", say_no)
    root.protocol("WM_DELETE_WINDOW", say_no)  # closing it means no
    if entry is not None:
        entry.bind("<Return>", on_enter)
    # No Enter binding on the window itself: a stray Enter releases nothing.

    dialogs._must_fit(root)
    dialogs._show(root)
    dialogs.paint_title_bar(root, mode)
    if entry is not None:
        entry.focus_set()
    answer.shown_at = answer.last_key = time.monotonic()
    root.after(POLL_MS, poll)

    def fit() -> None:  # the estimate must never hide part of the sentence
        root.update_idletasks()
        if sentence.winfo_width() <= 1:  # not laid out yet
            return
        rows = sentence.count("1.0", "end", "displaylines")
        rows = rows[0] if isinstance(rows, tuple) else rows
        if rows and rows != int(sentence.cget("height")):
            sentence.configure(height=rows)

    fit()
    dialogs._hook("moment", root=root, answer=answer, moment=moment, entry=entry,
                  status=status, message=message, sentence=sentence, card=card,
                  fonts=fonts, finish=finish, guard_button=guard_button)
    root.mainloop()
    if faults:
        raise errors.window_failed()
    return result
