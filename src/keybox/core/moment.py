"""What the `keybox run` approval window says and when it lets Hello start.

The decisions live here, apart from Tk, so they are tested without a display
(SPEC "The three moments", "Rules that keep it safe"):

* which moment: everyday, or the odd one (look closely, type the folder name).
  Typing is kept for the three cases on the process map (EVALS UX-12). Anything
  else that is new gets a plain line in the everyday window, and no extra step
* the one sentence: who, which key, what runs, where
* the typing pause: Windows Hello starts only after 0.9 s with no keypress
* silence: 100 s with no answer means no
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from keybox.platform.base import APPROVAL_TIMEOUT, ApprovalRequest, printable

QUIET_SECONDS = 0.9  # Hello waits this long after the last keypress (SPEC rule 3)
MAX_WORDS = 25  # per approval sentence (EVALS UX-13, proposed)
COMMAND_CHARS = 60  # the command inside the sentence; the window shows all of it too
BANNED_WORDS = ("exit code", "traceback", "exception", "vault", "pointer", "hook", "TPM")

EVERYDAY = "everyday"
ODD = "odd"

# Why a request is the odd one, in the order they are shown.
FIRST_TIME = "First time in this folder"
PROGRAM_HERE = "The program is a file in this folder"
MASKING_OFF = "Output won't be masked"
PUBLIC_BUILD = "This key would go into a public build"


def folder_name(folder: str) -> str:
    """The last part of a folder path: what the person types in the odd moment."""
    return re.split(r"[\\/]", folder.rstrip("\\/"))[-1] or folder


def mismatch_line(word: str) -> str:
    return f"That doesn't match {word}. Type it again, or press Esc."


def matches(typed: str, word: str) -> bool:
    """Is this the folder name? Spaces around it and letter case don't matter."""
    def norm(text: str) -> str:
        return unicodedata.normalize("NFC", text.strip()).casefold()

    return bool(word) and norm(typed) == norm(word)


def _keys_text(names: list[str]) -> list[str]:
    if len(names) <= 3:
        if len(names) == 1:
            return [names[0]]
        return [", ".join(names[:-1]), " and ", names[-1]]
    more = len(names) - 2
    return [", ".join(names[:2]), f" and {more} more keys"]


def _cut_words(text: str, keep: int) -> tuple[str, bool]:
    words = text.split()
    if len(words) <= keep:
        return text, False
    return " ".join(words[:max(1, keep)]) + "\u2026", True


def _cut_chars(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    head = text[: limit - 1]
    if " " in head:
        head = head[: head.rindex(" ")]
    return head + "\u2026", True


def sentence_parts(
    agent: str, keys: list[str], command: str, folder: str
) -> tuple[list[tuple[str, str]], bool]:
    """The sentence as (text, role) pieces, and whether the command was cut.

    Roles: "plain" (glue words), "fact" (who), "exact" (key names, command,
    folder: set in Cascadia Mono). At most MAX_WORDS words. A long command
    is cut here; the window then shows the whole command under the sentence.
    """
    agent_text = printable(agent)
    folder_text = printable(folder_name(folder))
    command_text, cut = _cut_chars(printable(command), COMMAND_CHARS)
    key_parts = _keys_text([printable(name) for name in keys])

    def count(*texts: str) -> int:
        return sum(len(text.split()) for text in texts)

    fixed = count("wants to run in") + count(*key_parts)
    budget = MAX_WORDS - fixed  # at least 15: there is always room for one word each
    # shrink the command first, then the folder, then the agent; each keeps a word
    command_text, more_cut = _cut_words(command_text, budget - count(agent_text, folder_text))
    cut = cut or more_cut
    folder_text, _ = _cut_words(folder_text, budget - count(agent_text, command_text))
    agent_text, _ = _cut_words(agent_text, budget - count(command_text, folder_text))

    parts: list[tuple[str, str]] = [(agent_text, "fact"), (" wants ", "plain")]
    for index, text in enumerate(key_parts):
        parts.append((text, "plain" if index % 2 else "exact"))
    parts += [
        (" to run ", "plain"), (command_text, "exact"),
        (" in ", "plain"), (folder_text, "exact"), (".", "plain"),
    ]
    return parts, cut


def word_count(sentence: str) -> int:
    return len(sentence.split())


@dataclass(frozen=True)
class Moment:
    kind: str  # EVERYDAY or ODD
    parts: tuple[tuple[str, str], ...]
    command_cut: bool  # the sentence holds only the start of the command
    reasons: tuple[str, ...] = ()  # why it is the odd one, most important first
    word: str = ""  # the folder name to type (odd only)
    careful: tuple[str, ...] = ()  # what is new, in plain lines (everyday only): nothing to type

    @property
    def sentence(self) -> str:
        return "".join(text for text, _ in self.parts)

    @property
    def odd(self) -> bool:
        return self.kind == ODD


def decide(request: ApprovalRequest) -> Moment:
    """The odd one, where the folder's name is typed: a key's first time in this
    folder, masking off, or a public build name (EVALS UX-12). Everything else is
    one sentence and Windows Hello, with a plain line for anything new.
    """
    reasons = []
    if any(ask.new_here for ask in request.keys):
        reasons.append(FIRST_TIME)
    if request.no_scrub:
        reasons.append(MASKING_OFF)
    if request.public_names:
        reasons.append(PUBLIC_BUILD)
    if request.program_inside and reasons:
        reasons.append(PROGRAM_HERE)
    parts, cut = sentence_parts(
        request.agent, [ask.name for ask in request.keys], request.command, request.folder
    )
    if not reasons:
        careful = request.notes
        if request.program_new and not request.program_inside:  # inside: a note names it already
            careful = (f"First time this program runs here: {request.program}", *careful)
        return Moment(EVERYDAY, tuple(parts), cut, careful=careful)
    return Moment(ODD, tuple(parts), cut, tuple(reasons), printable(folder_name(request.folder)))


@dataclass
class Answer:
    """The window's clock and the person's answer, with no Tk in it.

    `tick` is called often with the current time. It says "start" exactly
    once, when Windows Hello may open: the moment is ready (everyday, or the
    folder name was typed) and there has been no keypress for QUIET_SECONDS.
    Before that, Esc or closing the window is "denied", and APPROVAL_TIMEOUT
    seconds with no answer is "timeout". Once Hello is open, Windows owns the
    answer; this clock stops.
    """

    moment: Moment
    shown_at: float
    quiet: float = QUIET_SECONDS
    limit: float = APPROVAL_TIMEOUT
    ready: bool = field(init=False)
    started: bool = field(init=False, default=False)
    outcome: str | None = field(init=False, default=None)  # "denied" | "timeout"
    message: str = field(init=False, default="")
    last_key: float = field(init=False)

    def __post_init__(self) -> None:
        self.ready = not self.moment.odd
        # the window appearing counts as a keypress: Hello never opens with it
        self.last_key = self.shown_at

    def seconds_left(self, now: float) -> float:
        """What is left of the walk-away limit. Windows Hello gets this, not a
        fresh minute, so walking away ends at 100 s with Hello included."""
        return max(0.0, self.limit - (now - self.shown_at))

    def key(self, at: float) -> None:
        """Any keypress, in this window or (where Windows tells us) anywhere."""
        self.last_key = max(self.last_key, at)

    def enter(self, typed: str, at: float) -> None:
        """Enter in the typing field. A stray Enter releases nothing."""
        self.key(at)
        if self.ready or self.started or self.outcome:
            return
        if matches(typed, self.moment.word):
            self.ready, self.message = True, ""
        else:
            self.message = mismatch_line(self.moment.word)

    def say_no(self) -> None:
        """Esc or closing the window."""
        if not self.started and self.outcome is None:
            self.outcome = "denied"

    def tick(self, now: float, input_at: float | None = None) -> str:
        """"wait", "start" (once), "started", "denied" or "timeout"."""
        if self.outcome:
            return self.outcome
        if self.started:
            return "started"
        if input_at is not None:
            self.key(input_at)
        if now - self.shown_at >= self.limit:
            self.outcome = "timeout"
            return self.outcome
        if self.ready and now - self.last_key >= self.quiet:
            self.started = True
            return "start"
        return "wait"
