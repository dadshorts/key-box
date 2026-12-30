"""Add, replace and remove a key in Key Box's own window: the decisions, apart from Tk.

JOURNEY-SPEC flows 2, 4 and 5 and SWAP-A-KEY. Like `moment.py`, nothing here
needs a display, so every rule is tested on any machine:

* the sentence: who asks, which key, what, and for which project
* the paste: its length and both ends, then the shape check, before any approval
* the clock: 300 s to make and paste a key, then 100 s to approve, Windows
  Hello included (EVALS section 9, gap 1); Esc or walking away is a no
* the old-key watch: after you delete a key at its service, Key Box tests it
  until the service refuses it; there is no Done button (UX-06)

The window shows the last four characters of a key, so you know which one to
delete. They are never in a line meant for the AI (SEC-05).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from keybox.core import moment
from keybox.core.services import Service
from keybox.platform.base import APPROVAL_TIMEOUT, ApprovalRequest, printable

PASTE_SECONDS = 300  # make the key at the service, copy it, paste it (gap 1, the owner 18 Dec)
APPROVE_SECONDS = APPROVAL_TIMEOUT  # from a good paste to the end of Hello
MIN_LENGTH = 8  # shorter than this is not a key anyone made
PEEK_LENGTH = 20  # a shorter paste shows only its length: its ends would give too much away
LOOK_CHOICE = "Does that match what you copied? Press Enter. If not, paste again."
SHAPE_CHOICE = "Paste again, or press Enter to test it anyway."

ADD, REPLACE, REMOVE, FORGET, FINISH, SETTING = "add", "replace", "remove", "forget", "finish", "setting"
# What to do with an old key Key Box can't settle by testing (your word, with Hello)
ERASE_OLD, GO_BACK = "erase old", "go back"
TOLD_OLD = "you told me it's deleted"  # what the record says then, never "proven dead"
CHECK = "check"  # a service Key Box doesn't know: your AI's one-address test (uk-k1 to uk-k5)
CHECKED = "checked by your AI's test"  # uk-k5: what the record says, never "proven"

HOST_LINE = "If an app online uses this key, update it there first."  # decision 7, hosts benched
CANT_CHECK = "Key Box can't check this one, because it doesn't know this service."
USE_IT_ONCE = "Use it once to see if it works."  # what Key Box can't check, it advises on (the owner, 21 Dec 2026)

# The old-key watch (rp-k8, rm-k4). Chosen in the build: a deleted key can keep
# working for a while (T4 is not run yet), so Key Box keeps trying, quickly at
# first. Before you click the delete link: every 30 s. After: every 5 s for a
# minute, then every 15 s. Replace waits 10 minutes, because your app run
# (stop 5) comes first; remove waits 5. Then it says "still works" and keeps
# its copy; trying again needs a new yes (SEC-03).
WATCH_SECONDS = {REPLACE: 600, FINISH: 600, REMOVE: 300}
SLOW, FAST, STEADY, FAST_FOR = 30.0, 5.0, 15.0, 60.0


def last4(value: str) -> str:
    return value[-4:] if len(value) >= 8 else ""


def ending(four: str) -> str:
    """"the one ending in 4f2a", or "the old one" when Key Box never knew."""
    return f"the one ending in {four}" if four else "the old one"


# --- what you pasted ------------------------------------------------------------


@dataclass(frozen=True)
class Pasted:
    value: str  # trimmed; never shown anywhere
    ok: bool  # long enough and the right shape: approval may start
    line: str  # what the window shows: the length, then the shape check
    warn: bool = False  # the wrong shape: paste again, or Enter tests it anyway


def check_paste(text: str | None, service: Service | None) -> Pasted:
    """The length and both ends, so you can see it's the key you copied, then
    the shape check (ad-k3, rp-k3). Spaces and line breaks around a paste are
    dropped; one left inside is said. A service Key Box doesn't know has no shape:
    passwords, PINs and connection strings go in as they are.

    The shape check warns and never blocks (decided in the build, 18 Dec 2026
    ET): the six shapes are unverified, so a key of a new shape must still get
    in. A wrong shape says so; you paste again, or press Enter and the key test
    decides. Nothing pasted, a space inside or under 8 characters is not one
    key at all, and still needs another paste."""
    value = (text or "").strip()
    if not value:
        return Pasted("", False, "Nothing to paste. Copy the key, then click here and paste.")
    size = f"Pasted {len(value)} characters."
    if len(value) >= PEEK_LENGTH:
        size = f"{printable(value[:4])} \u2026 {printable(value[-4:])}\n{size}"
    if service is None:
        if any(ch.isspace() for ch in value):
            size += " There's a space or line break inside it."
        return Pasted(value, True, size)
    if any(ch.isspace() for ch in value) or len(value) < MIN_LENGTH:
        return Pasted(value, False, f"{size} That isn't one key. Copy just the key and paste again.")
    if not service.looks_right(value):
        return Pasted(value, False, f"{size} That doesn't look like {_a(service.name)} key, which "
                                    f"starts with {service.starts}. {SHAPE_CHOICE}", warn=True)
    return Pasted(value, True, f"{size} It looks like {_a(service.name)} key.")


def _a(name: str) -> str:
    return ("an " if name[:1].upper() in "AEIOU" else "a ") + name


# --- the job ----------------------------------------------------------------------


@dataclass
class GuardAsk:
    """The git guard's one-time line (SEC-09), and whether "Don't add it here" was clicked."""

    line: str
    declined: bool = False


@dataclass(frozen=True)
class KeyJob:
    """Everything one key window needs. No value in it."""

    kind: str  # ADD, REPLACE, REMOVE, FORGET, FINISH, ERASE_OLD or GO_BACK (an old key from a replace)
    name: str
    service: Service | None
    request: ApprovalRequest  # who asks, what, where: also what the audit log keeps
    project: str = ""  # the project folder's name, when started from one
    old_last4: str = ""  # replace, remove: which key to delete. Set only after the yes (repair 3)
    saved: str = ""  # replace, remove: the day the key was saved, shown before the yes instead
    folders: tuple[str, ...] = ()  # remove: every folder the key was used in
    in_use: tuple[str, ...] = ()  # remove: folders whose .env still points at it
    last_used: str = ""
    notes: tuple[str, ...] = ()  # SETTING: the one line to ask
    typed: str = ""  # SETTING: the name to type before switching a protection off
    switch: str = ""  # SETTING: "on" or "off"
    applies: str = ""  # SETTING: where the setting applies
    old_kept: bool = False  # FORGET: an old key, not proven dead, goes with it
    unwatched: bool = False  # ADD: saved as a password, which the git guard never watches
    address: str = ""  # CHECK: the one address the key goes to, shown large
    guard: GuardAsk | None = None  # ADD: the first key in a git project

    @property
    def needs_paste(self) -> bool:
        return self.kind in (ADD, REPLACE)

    @property
    def word(self) -> str:
        """What you type before Hello: the key's name to forget a key that still
        works (decision 6), a setting's name to switch a protection off (amendment 5)."""
        return self.name if self.kind == FORGET else self.typed

    @property
    def link(self) -> str:
        """The one link: the service's key page, from the built-in list only."""
        return self.service.key_page if self.service else ""

    @property
    def service_name(self) -> str:
        return self.service.name if self.service else "its service"

    def sentence(self) -> str:
        """Who, which key, what and where, in 25 words or fewer (UX-13)."""
        who = printable(self.request.agent)
        name = printable(self.name)
        where = f" for {printable(self.project)}" if self.project else ""
        if self.kind == ADD:  # UX-13: with no project, the where is Key Box itself
            what = f"your {self.service.name} key" if self.service else "a key"
            text = f"{who} wants to add {what} as {name}{where or ' to Key Box'}."
        elif self.kind == REPLACE:
            text = f"{who} wants to replace {name}, {self._which()},{where or ' in Key Box'}."
        elif self.kind == REMOVE:
            text = f"{who} wants to remove {name}, {self._which()}, and kill it at {self.service_name}."
        elif self.kind == SETTING:  # repair 11: which setting, what, and where it applies
            text = f"{who} wants to switch {name} {self.switch or 'on'} for {printable(self.applies)}."
        elif self.kind == CHECK:
            text = f"{who} wants to test {name} by sending it once to the address below."
        elif self.kind == FINISH:
            text = (f"{who} wants to finish replacing {name}: prove the old key is dead "
                    f"at {self.service_name}.")  # UX-13: where
        elif self.kind == ERASE_OLD:
            text = f"{who} wants to erase the old {name} key from Key Box."
        elif self.kind == GO_BACK:
            text = f"{who} wants to put the old {name} key back in Key Box."
        else:
            text = f"{who} wants Key Box to forget {name} on this PC only."
        words = text.split()
        if len(words) > moment.MAX_WORDS:
            text = " ".join(words[: moment.MAX_WORDS - 1]) + "\u2026"
        return text

    def _which(self) -> str:
        """Before the yes: the key's name and date, never its last four (repair 3)."""
        which = f"your {self.service.name} key" if self.service else "this key"
        return f"{which} saved {self.saved}" if self.saved else which

    def steps(self) -> list[str]:
        """The lines under the sentence, in order. One thing to do each."""
        if self.kind in (ADD, REPLACE):
            lines = []
            if self.service:
                keep = " Leave the old one for now." if self.kind == REPLACE else ""
                lines.append(f"Open {self.service.name}, make a new key and copy it.{keep}")
            else:
                lines.append(CANT_CHECK)
                lines.append("Make the key at its service and copy it.")
            if self.unwatched:
                lines.append("It's being saved as a password, so the git guard won't stop a commit that holds it.")
            lines.append("Then click here and paste. Key Box shows its length and both ends.")
            return lines
        if self.kind == REMOVE:
            lines = [self.used_line()]
            if self.in_use:
                lines.append("Something still uses it. Replace it instead?")
            lines.append(HOST_LINE)
            if not self.service:
                lines.append(f"{CANT_CHECK} Go on only if you deleted it there.")
            return lines
        if self.kind == FINISH:
            return [HOST_LINE]
        if self.kind == ERASE_OLD:
            return [f"Key Box can't prove it's dead. Go on only if you deleted it at {self.service_name}."]
        if self.kind == GO_BACK:
            return [f"The new key goes out of Key Box, so delete it at {self.service_name} too."]
        if self.kind == SETTING:
            return [*self.notes[:1], *(["To go on, type its name:"] if self.typed else [])]
        if self.kind == CHECK:
            return [CANT_CHECK, "Your AI wrote a test. Key Box sends the key once, only to this "
                                "address, and your AI hears only \"worked\" or \"failed\"."]
        return [f"Forgetting {printable(self.name)} here doesn't stop it at {self.service_name}. "
                "Whoever has it can keep using it."
                + (" Its old key isn't proven dead either, and goes too." if self.old_kept else ""),
                "To go on, type its name:"]

    def used_line(self) -> str:
        if not self.folders:
            return "No project has used it yet."
        names = [moment.folder_name(f) for f in self.folders]
        shown = ", ".join(printable(n) for n in names[:3])
        if len(names) > 3:
            shown += f" and {len(names) - 3} more"
        when = f" Last used {self.last_used[:10]}." if self.last_used else ""
        return f"Used in {shown}.{when}"


@dataclass(frozen=True)
class Outcome:
    """What happened after the yes. `line` is for the person's window; `say`
    is for the AI and never holds a value or the last four characters."""

    final: bool  # False: refused or wrong, so paste again (a new yes each time)
    ok: bool
    line: str
    say: str = ""


# --- the clock and your answer -----------------------------------------------------


@dataclass
class KeyClock:
    """The window's clock and your answer, with no Tk in it (like moment.Answer).

    Paste phase: up to PASTE_SECONDS from the window opening. A paste that is
    long enough and the right shape waits in "look" for your Enter; anything
    else says why and waits for another paste. From a good paste,
    APPROVE_SECONDS for the look, the pause in your typing and then Windows Hello. `tick` says "start"
    exactly once, when Hello may open. Esc or closing the window is "denied";
    running out of time is "timeout". `again()` goes back to the paste phase
    after a refused key: a new key needs a new yes.
    """

    job: KeyJob
    shown_at: float
    quiet: float = moment.QUIET_SECONDS
    paste_limit: float = PASTE_SECONDS
    approve_limit: float = APPROVE_SECONDS
    phase: str = field(init=False)  # "paste", "shape", "look", "type", "choose", "approve", "started"
    outcome: str | None = field(init=False, default=None)
    pasted: Pasted | None = field(init=False, default=None)
    line: str = field(init=False, default="")
    phase_at: float = field(init=False)
    last_key: float = field(init=False)

    def __post_init__(self) -> None:
        self.phase_at = self.last_key = self.shown_at
        if self.job.needs_paste:
            self.phase = "paste"
        elif self.job.word:
            self.phase = "type"
        elif self.job.kind == REMOVE and self.job.in_use:
            self.phase = "choose"  # something uses it: Hello waits for "Remove it" or "Replace it instead"
        else:
            self.phase = "approve"

    def limit(self) -> float:
        return self.paste_limit if self.phase in ("paste", "shape") else self.approve_limit

    def seconds_left(self, now: float) -> float:
        return max(0.0, self.limit() - (now - self.phase_at))

    def key(self, at: float) -> None:
        self.last_key = max(self.last_key, at)

    def paste(self, text: str | None, at: float) -> Pasted | None:
        """A paste. Only until Enter; after that it is ignored."""
        self.key(at)
        if self.phase not in ("paste", "shape", "look") or self.outcome:
            return None
        self.pasted = check_paste(text, self.job.service)
        self.line = self.pasted.line
        if self.pasted.ok:
            self.phase, self.phase_at = "look", at
            self.line += f"\n{LOOK_CHOICE}"
        else:  # "shape": waits for another paste, or Enter to test it anyway
            self.phase = "shape" if self.pasted.warn else "paste"
        return self.pasted

    def go_on(self, at: float) -> bool:
        """Enter after a paste: it's the key you copied, or, after a wrong
        shape, the key test decides. True when that moved on to the yes."""
        self.key(at)
        if self.phase == "look" and not self.outcome and self.pasted is not None:
            self.phase, self.line = "approve", self.pasted.line
            return True
        if self.phase != "shape" or self.outcome or self.pasted is None:
            return False
        self.phase, self.phase_at, self.line = "approve", at, "Testing it anyway."
        return True

    def enter(self, typed: str, at: float) -> None:
        """Enter in the typing field (forget only). A stray Enter releases nothing."""
        self.key(at)
        if self.phase != "type" or self.outcome:
            return
        if moment.matches(typed, self.job.word):
            self.phase, self.phase_at, self.line = "approve", at, ""
        else:
            self.line = moment.mismatch_line(self.job.word)

    def choose(self, at: float) -> None:
        """"Remove it" was clicked: now the pause, then Hello."""
        if self.phase == "choose" and not self.outcome:
            self.phase, self.phase_at, self.last_key = "approve", at, at

    def say_no(self) -> None:
        if self.phase != "started" and self.outcome is None:
            self.outcome = "denied"

    def again(self, at: float, line: str) -> None:
        """The service refused the key (or it was wrong): paste another one."""
        self.phase, self.phase_at, self.last_key, self.pasted = "paste", at, at, None
        self.outcome, self.line = None, line

    def tick(self, now: float, input_at: float | None = None) -> str:
        """"wait", "start" (once), "started", "denied" or "timeout"."""
        if self.outcome:
            return self.outcome
        if self.phase == "started":
            return "started"
        if input_at is not None:
            self.key(input_at)
        if now - self.phase_at >= self.limit():
            self.outcome = "timeout"
            return self.outcome
        if self.phase == "approve" and now - self.last_key >= self.quiet:
            self.phase = "started"
            return "start"
        return "wait"


# --- the old-key watch -------------------------------------------------------------

DEAD, BACK, BOTH_DEAD, STILL_WORKS, UNSURE, UNREACHABLE = (
    "dead", "back on old", "both dead", "still works", "not sure", "unreachable")
SETTLED = "settled"  # closed another way while the watch ran: nothing left to do


@dataclass
class Watcher:
    """Tests a key until its service refuses it (rp-k8, rm-k4).

    Each round tests the old key; in a replace it also tests the new one
    while the old one still works, so deleting the new key by mistake is
    caught and you go back to the old one. Rounds follow the schedule above.
    """

    kind: str  # REPLACE, FINISH or REMOVE
    started: float
    limit: float = 0.0
    link_at: float | None = None
    last_round: float | None = None
    rounds: int = 0
    last_old: str = "not tested"  # the latest answer about the old key: all we may claim
    outcome: str | None = None

    def __post_init__(self) -> None:
        if not self.limit:
            self.limit = WATCH_SECONDS[self.kind]

    def link_opened(self, at: float) -> None:
        if self.link_at is None:
            self.link_at = at

    def gap(self, at: float) -> float:
        if self.link_at is None or at < self.link_at:
            return SLOW
        return FAST if at - self.link_at < FAST_FOR else STEADY

    def next_at(self) -> float:
        base = self.started if self.last_round is None else self.last_round
        due = base + self.gap(base)
        if self.link_at is not None and (self.last_round is None or self.last_round < self.link_at):
            due = min(due, self.link_at + FAST)
        return due

    def due(self, now: float) -> bool:
        return self.outcome is None and now >= self.next_at()

    def record(self, now: float, old: str, new: str | None = None) -> str | None:
        """One round's answers ("works", "dead", "not sure" or "not tested").
        Returns the outcome once there is one."""
        self.rounds += 1
        self.last_round = now
        self.last_old = old
        if old == "dead":
            self.outcome = BOTH_DEAD if new == "dead" else DEAD
        elif old in ("works", "not sure") and new == "dead":
            self.outcome = BACK
        return self.outcome

    def give_up(self, now: float) -> str | None:
        """Time's up with no proof. Says only what the last answer showed:
        "still works", "not sure" (the service wouldn't say) or "unreachable"."""
        if self.outcome is None and now - self.started >= self.limit:
            self.outcome = {"works": STILL_WORKS, "not sure": UNSURE}.get(self.last_old, UNREACHABLE)
        return self.outcome


def watch_lines(job: KeyJob, outcome: str, new_last4: str = "", when: date | None = None) -> Outcome:
    """The window's line and the AI's line for how the watch ended."""
    name, service = printable(job.name), job.service_name
    day = (when or date.today()).isoformat()
    old = ending(job.old_last4)
    if job.kind == REMOVE:
        if outcome == DEAD:
            return Outcome(True, True, f"{name} is dead, and gone from Key Box. {day}.",
                           f"{name} is dead at {service} and gone from Key Box ({day}).")
        if outcome == UNREACHABLE:
            return Outcome(True, False, f"Key Box got no clear answer from {service}, so it can't say if {name} is "
                                        "dead. It kept its copy. Ask again later.",
                           f"Key Box got no clear answer from {service} about {name} (offline or busy), so it "
                           "kept its copy. Next: ask again later.")
        if outcome == UNSURE:
            return Outcome(True, False, f"{service} won't say if {name} is dead, so Key Box kept its copy. Look at "
                                        f"{service}'s key page: if it's gone there, tell your AI to forget it.",
                           f"{service} answered, but won't say if {name} is dead, so Key Box kept its copy. "
                           f"Next: the person checks {name} is gone from {service}'s key page, then you run "
                           f"keybox remove {name} --forget.")
        return Outcome(True, False, f"{name} still works at {service}, so Key Box kept its copy. "
                                    "Delete it there, then ask again.",
                       f"{name} still works at {service}, so Key Box kept it. "
                       "Next: the person deletes it there, then asks you to remove it again.")
    if outcome == DEAD:
        return Outcome(True, True, f"The old key is dead. Key Box erased its copy. {day}.",
                       f"The old {name} key is proven dead ({day}). Key Box erased its copy.")
    if outcome == BACK:
        return Outcome(True, False,
                       f"The new key{' ending in ' + new_last4 if new_last4 else ''} was refused, so you're "
                       f"back on {old}. Restart your app.",
                       f"The new {name} key was refused, so {name} is back on the old key. "
                       f"Next: restart the app with keybox run, then make a new key and replace {name} again.")
    if outcome == BOTH_DEAD:
        return Outcome(True, False, f"Both keys are refused now. Make a new key and replace {name} again.",
                       f"Both the old and the new {name} keys are refused by {service}. "
                       f"Next: make a new key and replace {name} again.")
    if outcome == UNREACHABLE:
        return Outcome(True, False, f"Key Box got no clear answer from {service}, so it can't say if the old key is "
                                    "dead. It kept its copy and will remind you.",
                       f"Key Box got no clear answer from {service} about the old {name} key (offline or busy), so "
                       f"it kept it. Next: ask again later with keybox replace {name}.")
    if outcome == UNSURE:
        return Outcome(True, False, f"{service} won't say if the old key is dead, so Key Box kept its copy. Look at "
                                    f"{service}'s key page: if {old} is gone there, tell your AI you deleted it.",
                       f"{service} answered, but won't say if the old {name} key is dead, so Key Box kept it. "
                       f"Next: the person checks it's gone from {service}'s key page, then you run "
                       f"keybox replace {name} --old-deleted.")
    return Outcome(True, False,
                   f"The old key, {old}, still works. If you deleted a different key, that one is gone "
                   f"for good. Delete {old}, then ask again.",
                   f"The old {name} key still works, so Key Box kept it. Next: the person deletes it at "
                   f"{service}, then you run keybox replace {name} again to finish.")


def watch_line(job: KeyJob, watcher: Watcher) -> str:
    """The strip's one sentence while Key Box waits for the delete."""
    where = job.service_name
    if job.kind == REMOVE:
        return f"Delete {ending(job.old_last4)} at {where}. Key Box checks by itself."
    return f"When your app runs on the new key, delete {ending(job.old_last4)} at {where}."


NOT_CLEARED = ("Key Box couldn't clear the clipboard, so it may still hold the key. Copy any other text now, "
               "then press Windows+V and delete the key if it's listed.")


def clipboard_line(history_on: bool | None, cloud_on: bool | None, removed: bool | None = None,
                   cleared: bool = True) -> str:
    """What to say about copies Key Box can't clear itself (T6, SEC-08).

    `removed`: Key Box tried to delete the key from clipboard history: True
    when it did, False when it couldn't (then: clear it with Windows+V),
    None when it didn't try. `cleared`: False when the clipboard itself
    couldn't be emptied (another program held it)."""
    if not cleared:
        return NOT_CLEARED
    if history_on is False:
        return "Key Box cleared the clipboard."
    if removed:
        if cloud_on:
            return ("Key Box cleared the clipboard and took the key out of clipboard history on this PC. "
                    "Your other devices may still hold it: press Windows+V there and delete it.")
        return "Key Box cleared the clipboard and took the key out of clipboard history."
    if removed is False:
        devices = " and your other devices" if cloud_on else ""
        return ("Key Box cleared the clipboard, but couldn't take the key out of clipboard history"
                f"{devices}. Press Windows+V and delete it there.")
    if cloud_on:
        return ("Key Box cleared the clipboard. Windows clipboard history and your other devices may "
                "still hold the key: press Windows+V and delete it there.")
    if history_on or history_on is None:
        return ("Key Box cleared the clipboard. Windows clipboard history may still hold the key: "
                "press Windows+V and delete it there.")
    return "Key Box cleared the clipboard."

