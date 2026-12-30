"""The small interfaces between Key Box and the operating system.

`keybox.platform.windows` implements them for real. The test suite implements
them with fakes, which is how every CLI flow runs under pytest on Linux.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

from keybox.core.agent import ProcInfo

APPROVAL_TIMEOUT = 100  # seconds with no answer = no (1.3 SPEC rule 1; was 60)
HEADLINE_COMMAND_MAX = 60  # characters of the command shown in the top line


def printable(text: str) -> str:
    """Make invisible or direction-flipping characters visible.

    The approval window must show exactly what will run, so control and format
    characters (newlines, zero-width spaces, right-to-left overrides) are
    spelled out instead of drawn.
    """
    out = []
    for ch in text:
        if unicodedata.category(ch)[0] == "C" or ch in "\u2028\u2029":
            code = ord(ch)
            out.append(f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}")
        else:
            out.append(ch)
    return "".join(out)


class HelloError(Exception):
    """Windows Hello failed, was cancelled, timed out or is not set up."""


class HelloTimeout(HelloError):
    """No one answered the Windows Hello prompt: silence, not a no."""


@dataclass(frozen=True)
class KeyAsk:
    name: str
    new_here: bool  # this folder (or this env file's folder) has never used this key
    env_vars: tuple[str, ...] = ()  # the environment variables that will receive it


@dataclass(frozen=True)
class ApprovalRequest:
    """Everything the one approval window shows.

    Two shapes share it. A `keybox run` request leaves `action` empty: the top
    line reads "X wants N keys to run `cmd` in folder". Every other command
    that opens the box (add, edit, remove, migrate, undo, repair) sets `action`
    to plain words, and the top line reads "X wants to <action>".
    """

    agent: str  # "Claude Code", or a process name
    agent_detail: str  # "claude.exe (pid 1234)"
    keys: tuple[KeyAsk, ...]
    command: str  # the full command line
    folder: str  # working folder, full path
    program: str = ""  # the file that will actually run (for `run`)
    no_scrub: bool = False
    unlock_with: str = "Windows Hello"  # or "your recovery passphrase"
    notes: tuple[str, ...] = ()  # unusual conditions, shown in red
    action: str = ""  # what a box-changing command wants to do, in plain words
    env_files: tuple[str, ...] = ()  # the files the pointers were read from
    files: tuple[str, ...] = ()  # files the action will write
    public_names: tuple[str, ...] = ()  # env names a front-end build would publish
    program_inside: bool = False  # the program is a file inside the working folder
    program_new: bool = False  # a key here has never been used with this program in this folder
    guard_line: str = ""  # the git guard's one-time line, shown with "Don't add it here" (SEC-09)

    def must_tick(self) -> str:
        """Text of the box that has to be ticked before Allow works ("" = no box)."""
        parts = []
        if self.public_names:
            names = ", ".join(printable(name) for name in self.public_names)
            parts.append(
                f"{names}: this name gets baked into a public website build. Tick to confirm "
                "you really want to give it a secret."
            )
        if self.no_scrub:
            parts.append(
                "Output will NOT be scrubbed. Tick to confirm you understand a key "
                "could show up on screen or in a chat."
            )
        return "\n".join(parts)

    def headline_parts(self) -> list[tuple[str, bool]]:
        """The top line as (text, bold) pieces. Readable in two seconds, so a
        long command is cut short here; the window shows all of it below."""
        if self.action:
            return [
                (printable(self.agent), True),
                (" wants to ", False),
                (printable(self.action), True),
                (".", False),
            ]
        count = len(self.keys)
        folder = re.split(r"[\\/]", self.folder.rstrip("\\/"))[-1] or self.folder
        command = printable(self.command)
        if len(command) > HEADLINE_COMMAND_MAX:
            command = command[: HEADLINE_COMMAND_MAX - 1] + "\u2026"
        return [
            (printable(self.agent), True),
            (" wants ", False),
            (f"{count} key{'s' if count != 1 else ''}", True),
            (" to run ", False),
            (f"`{command}`", False),
            (" in ", False),
            (printable(folder), True),
            (".", False),
        ]

    def headline(self) -> str:
        return "".join(text for text, _ in self.headline_parts())

    def who(self) -> str:
        """The "looks like" line: the guess plus the process it came from."""
        agent, detail = printable(self.agent), printable(self.agent_detail)
        return detail if detail.startswith(agent) else f"{agent}  \u2014  {detail}"

    def allow_hint(self) -> str:
        verb = "starts" if self.unlock_with == "Windows Hello" else "asks for"
        return f"Allow {verb} {self.unlock_with}."

    def key_lines(self) -> list[tuple[str, bool]]:
        """One line per key: its name, where its value goes, and whether it is new here."""
        lines = []
        for ask in self.keys:
            text = ask.name
            if ask.env_vars:
                text += "  \u2192  " + ", ".join(printable(v) for v in ask.env_vars)
            if ask.new_here:
                text += "   NEW for this folder"
            lines.append((text, ask.new_here))
        return lines


@dataclass
class ApprovalResult:
    decision: str  # "allowed" | "denied" (you said no) | "timeout" (no one answered)
    value: Any = None  # what the unlock step returned
    error: Exception | None = None  # what the unlock step raised
    skip_guard: bool = False  # "Don't add it here" was clicked

    @property
    def allowed(self) -> bool:
        return self.decision == "allowed"


# Runs after Allow, off the UI thread, with the approval window's handle so the
# Hello prompt can be tied to it. A step may also take `seconds_left`: what is
# left of the window's 100 s, so walking away ends at 100 s with Hello included.
UnlockStep = Callable[..., Any]


def call_unlock(unlock: UnlockStep, hwnd: int | None, seconds_left: float | None) -> Any:
    """Run an unlock step, handing it the time left when it asks for it."""
    import inspect

    try:
        takes_time = "seconds_left" in inspect.signature(unlock).parameters
    except (TypeError, ValueError):
        takes_time = False
    if takes_time:
        return unlock(hwnd, seconds_left=seconds_left)
    return unlock(hwnd)


@dataclass
class KeyResult:
    """How a key window (add, replace, remove, forget) ended.

    decision: "done" (the yes was given and the work after it ran), "denied"
    (Esc or closing it), "timeout" (walked away), "cancelled" (an empty
    paste window closed) or "switch" ("Replace it instead?" was clicked).
    """

    decision: str
    outcome: Any = None  # keychange.Outcome from the step after the yes
    error: Exception | None = None  # what Hello or that step raised


class Hello(Protocol):
    def available(self) -> bool: ...

    def enroll(self, credential: str, hwnd: int | None) -> None:
        """Create (or replace) the named Hello key. Raises HelloError."""

    def sign(self, credential: str, challenge: bytes, hwnd: int | None,
             timeout: float | None = None) -> bytes:
        """Ask for the Hello gesture and sign. Same input, same output. Raises HelloError,
        or HelloTimeout after `timeout` seconds (None: the platform's own limit)."""


class UI(Protocol):
    def approve(self, request: ApprovalRequest, unlock: UnlockStep | None) -> ApprovalResult:
        """Show the approval window. With `unlock`, Allow runs it before closing."""

    def with_window(self, title: str, message: str, work: UnlockStep) -> Any:
        """Show a small status window and run `work` (a Hello step) behind it."""

    def ask_secret(
        self, title: str, prompt: str, *, initial: str = "", confirm: bool = False
    ) -> str | None:
        """Masked entry window. Returns the trimmed text, or None if cancelled."""

    def change_key(self, job: Any, unlock: UnlockStep, after_yes: Callable[[str | None, Any], Any]) -> KeyResult:
        """Key Box's own window for adding, replacing or removing a key
        (keychange.KeyJob). After the paste and the yes it runs
        `after_yes(pasted value or None, what unlock returned)` behind the
        window and shows the keychange.Outcome it returns."""

    def watch(self, job: Any, watcher: Any, test_round: Callable[[], tuple[str, str | None]]) -> str:
        """The one-line strip while Key Box waits for a key to be deleted at its
        service: runs `test_round()` whenever `watcher` says it is due, until
        it has an outcome. Returns that outcome."""

    def show_result(self, job: Any, line: str) -> None:
        """Say how a key change ended, in Key Box's window, for a moment."""

    def notify(self, title: str, lines: list[str], offer: str = "") -> bool:
        """A notice that stays until closed. With `offer`, a button with that
        text; True when it was clicked."""

    def confirm(self, title: str, message: str) -> bool: ...

    def show_words(self, words: tuple[str, ...]) -> str | None:
        """Setup and start over: the six recovery words, large, to write on
        paper. "next" (written down), "own" (Use my own phrase), or None
        (closed). The words are shown, never logged or copied."""

    def choose_tools(self, tools: list[tuple[str, str, bool]]) -> set[str] | None:
        """Setup: each AI tool (id, label, found). Found ones are listed ticked;
        untick to leave one alone, Enter to go on. The ticked ids, or None
        (closed: leave every tool alone)."""


class Processes(Protocol):
    def ancestors(self) -> list[ProcInfo]:
        """Parent processes, nearest first."""


class Scheduler(Protocol):
    def install(self) -> str:
        """Register the daily + at-login `keybox check`. Returns a one-line summary."""


OTHER_BOX = "Not your normal box"  # how data_dir_note starts when KEYBOX_HOME points at another box


@dataclass
class Platform:
    data_dir: Path
    hello: Hello
    ui: UI
    processes: Processes
    scheduler: Scheduler
    data_dir_note: str = ""  # set when the box is not in its normal place
    # The environment a fresh login gets (name -> value), or None when it cannot
    # be read. Used to show what the calling terminal has set or changed.
    login_environment: Callable[[], Mapping[str, str] | None] = lambda: None
    # The person's home folder, where the AI tools keep their settings (setup).
    # None: unknown, so setup connects no tool.
    home: Path | None = None
    # Encrypts the copies setup keeps of the AI tools' settings, and opens them
    # again (OSError when it can't): on Windows, for this person on this PC only.
    seal: Callable[[bytes], bytes] = lambda data: data
    unseal: Callable[[bytes], bytes] = lambda data: data
    # Opens Windows' sign-in options, where a PIN is set up (WORK-02).
    open_signin_options: Callable[[], None] = lambda: None
