"""Fakes for the platform interfaces (wall W9).

These live in tests/ on purpose: the installed package contains no fake, no
test switch and no environment variable that could stand in for Windows Hello
or the approval window.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
from typing import Any

from keybox.core.agent import ProcInfo
from keybox.core import keychange, moment
from keybox.platform.base import (
    ApprovalRequest,
    ApprovalResult,
    HelloError,
    KeyResult,
    Platform,
    call_unlock,
)

KEEP = object()  # ask_secret answer meaning "press Save without changing the field"
WORDS = object()  # ask_secret answer: type back the six words just shown, rightly
WRONG_WORDS = object()  # ask_secret answer: type them back with the last word wrong
FAKE_HWND = 4242


class FakeHello:
    """Deterministic signer standing in for a TPM-held RSA key.

    Key material is kept in a file so separate test processes share one "TPM".
    """

    def __init__(self, store: Path, available: bool = True) -> None:
        self.store = store
        self.is_available = available
        self.fail_sign: str | None = None
        self.fail_enroll: str | None = None
        self.unrepeatable = False
        self.sign_calls: list[tuple[str, int | None]] = []
        self.enroll_calls: list[str] = []
        self.timeouts: list[float | None] = []  # how long each sign was allowed to wait

    def _keys(self) -> dict[str, str]:
        return json.loads(self.store.read_text()) if self.store.exists() else {}

    def available(self) -> bool:
        return self.is_available

    def enroll(self, credential: str, hwnd: int | None) -> None:
        self.enroll_calls.append(credential)
        if self.fail_enroll:
            raise HelloError(self.fail_enroll)
        keys = self._keys()
        keys[credential] = os.urandom(32).hex()
        self.store.parent.mkdir(parents=True, exist_ok=True)
        self.store.write_text(json.dumps(keys))

    def sign(self, credential: str, challenge: bytes, hwnd: int | None,
             timeout: float | None = None) -> bytes:
        self.sign_calls.append((credential, hwnd))
        self.timeouts.append(timeout)
        if self.fail_sign:
            raise HelloError(self.fail_sign)
        keys = self._keys()
        if credential not in keys:
            raise HelloError("this box's Hello key is gone")
        if self.unrepeatable:
            return os.urandom(256)
        seed = hmac.new(bytes.fromhex(keys[credential]), challenge, hashlib.sha256).digest()
        return hashlib.shake_256(seed).digest(256)  # same size as an RSA-2048 signature

    def forget(self) -> None:
        """Simulate a Windows reset: the Hello key no longer exists."""
        if self.store.exists():
            self.store.unlink()


class FakeUI:
    def __init__(self) -> None:
        self.answer = "allow"  # "allow" | "deny" | "timeout"
        self.tick_no_scrub = True
        self.tick_public = True
        self.secrets: list[Any] = []  # queued answers for ask_secret
        self.confirm_answer = True
        self.requests: list[ApprovalRequest] = []
        self.asked: list[dict[str, Any]] = []
        self.notices: list[tuple[str, list[str]]] = []
        self.confirms: list[str] = []
        self.offers: list[str] = []  # the button a notice offered ("" for none)
        self.take_offer = False  # click it
        self.dont_add_guard = False  # click "Don't add it here" when the git guard line shows
        # setup and start over
        self.shown_words: list[tuple[str, ...]] = []  # each time the six words were shown
        self.word_answers: list[str | None] = []  # "next", "own" or None (closed)
        self.words_default = "next"  # "own" where a test makes its box with PASSPHRASE
        self.tools_offered: list[list[tuple[str, str, bool]]] = []
        self.untick: set[str] = set()  # tools to untick before Enter
        self.close_tools = False  # close the tools window instead
        self.windows: list[str] = []
        self.seconds_left: float | None = None  # what the window hands Hello (None: not said)
        # 1.3 key windows (add, replace, remove, forget): `secrets` holds what is pasted
        self.jobs: list[Any] = []
        self.paste_lines: list[str] = []  # what the window said after each paste
        self.results: list[str] = []  # the lines the window showed at the end
        self.replace_instead = False  # click "Replace it instead?" when it is offered
        self.test_anyway = False  # press Enter after a wrong-shape paste (the key test decides)
        self.typed: str | None = None  # the name typed when one is asked (None: the right one)
        self.clipboard_cleared = 0
        self.on_watch: Any = None  # runs as the strip appears: the person deletes a key
        self.watch_link = True  # the person clicks the delete link
        self.watched: list[Any] = []

    def approve(self, request: ApprovalRequest, unlock: Any) -> ApprovalResult:
        self.requests.append(request)
        if self.answer != "allow":
            return ApprovalResult("timeout" if self.answer == "timeout" else "denied")
        if (request.no_scrub and not self.tick_no_scrub) or (request.public_names and not self.tick_public):
            return ApprovalResult("denied")  # Allow stays disabled until the box is ticked
        skip = bool(request.guard_line) and self.dont_add_guard
        if unlock is None:
            return ApprovalResult("allowed", skip_guard=skip)
        try:
            return ApprovalResult("allowed", value=call_unlock(unlock, FAKE_HWND, self.seconds_left),
                                  skip_guard=skip)
        except Exception as exc:
            return ApprovalResult("allowed", error=exc, skip_guard=skip)

    def change_key(self, job: Any, unlock: Any, after_yes: Any) -> KeyResult:
        self.jobs.append(job)
        self.requests.append(job.request)
        if self.answer != "allow":
            return KeyResult("timeout" if self.answer == "timeout" else "denied")
        if self.replace_instead and job.in_use:
            return KeyResult("switch")
        if job.word and self.typed is not None and not moment.matches(self.typed, job.word):
            return KeyResult("denied")  # the name never matched, then Esc
        if job.guard:
            job.guard.declined = self.dont_add_guard
        while True:
            value = None
            if job.needs_paste:
                if not self.secrets:
                    return KeyResult("timeout")  # walked away
                answer = self.secrets.pop(0)
                if answer is None:
                    return KeyResult("cancelled")
                self.asked.append({"title": f"Key Box \u2014 {job.kind} {job.name}",
                                   "prompt": job.sentence(), "initial": "", "confirm": False})
                pasted = keychange.check_paste(answer, job.service)
                self.paste_lines.append(pasted.line)
                if not pasted.ok and not (pasted.warn and self.test_anyway):
                    continue  # the window said why; paste again
                value = pasted.value
            try:
                signed = call_unlock(unlock, FAKE_HWND, self.seconds_left)
                outcome = after_yes(value, signed)
            except Exception as exc:
                return KeyResult("done", error=exc)
            self.results.append(outcome.line)
            if outcome.final or not job.needs_paste:
                if outcome.ok and job.needs_paste:
                    self.clipboard_cleared += 1
                return KeyResult("done", outcome)

    def watch(self, job: Any, watcher: Any, test_round: Any) -> str:
        self.watched.append(job)
        now = watcher.started
        if self.on_watch:
            self.on_watch()
        if self.watch_link:
            watcher.link_opened(now)
        while watcher.outcome is None:
            now = max(now, watcher.next_at())
            if watcher.give_up(now):
                break
            old, new = test_round()
            watcher.record(now, old, new)
        return watcher.outcome

    def show_result(self, job: Any, line: str) -> None:
        self.results.append(line)

    def with_window(self, title: str, message: str, work: Any) -> Any:
        self.windows.append(message)
        return work(FAKE_HWND)

    def ask_secret(
        self, title: str, prompt: str, *, initial: str = "", confirm: bool = False
    ) -> str | None:
        self.asked.append({"title": title, "prompt": prompt, "initial": initial, "confirm": confirm})
        if not self.secrets:
            raise AssertionError(f"unexpected secret window: {title}")
        answer = self.secrets.pop(0)
        if answer is WORDS or answer is WRONG_WORDS:
            words = list(self.shown_words[-1])
            if answer is WRONG_WORDS:
                words[-1] = "wrong"
            return " ".join(words)
        return initial if answer is KEEP else answer

    def show_words(self, words: tuple[str, ...]) -> str | None:
        self.shown_words.append(tuple(words))
        return self.word_answers.pop(0) if self.word_answers else self.words_default

    def choose_tools(self, tools: list[tuple[str, str, bool]]) -> set[str] | None:
        self.tools_offered.append(list(tools))
        if self.close_tools:
            return None
        return {tool for tool, _, found in tools if found and tool not in self.untick}

    def notify(self, title: str, lines: list[str], offer: str = "") -> bool:
        self.notices.append((title, list(lines)))
        self.offers.append(offer)
        return bool(offer) and self.take_offer

    def confirm(self, title: str, message: str) -> bool:
        self.confirms.append(message)
        return self.confirm_answer


# The owner at their own terminal: no agent anywhere above keybox.
PLAIN_CHAIN = [
    ProcInfo(900, "keybox.exe"),
    ProcInfo(800, "pwsh.exe"),
    ProcInfo(750, "WindowsTerminal.exe"),
    ProcInfo(600, "explorer.exe"),
]
# Claude Code running keybox through its shell tool.
CLAUDE_CHAIN = [
    ProcInfo(900, "keybox.exe"),
    ProcInfo(800, "pwsh.exe"),
    ProcInfo(700, "claude.exe", ("claude.exe",)),
    ProcInfo(600, "explorer.exe"),
]


class FakeProcesses:
    def __init__(self, chain: list[ProcInfo] | None = None) -> None:
        self.chain = list(PLAIN_CHAIN if chain is None else chain)

    def ancestors(self) -> list[ProcInfo]:
        return list(self.chain)


class FakeScheduler:
    def __init__(self) -> None:
        self.installs = 0
        self.fail = False

    def install(self) -> str:
        if self.fail:
            from keybox import errors

            raise errors.error("could not register the daily check.", "keybox check --install")
        self.installs += 1
        return "fake task registered."


def make_platform(root: Path) -> Platform:
    return Platform(
        data_dir=root / "KeyBox",
        hello=FakeHello(root / "fake-tpm.json"),
        ui=FakeUI(),
        processes=FakeProcesses(),
        scheduler=FakeScheduler(),
        home=root / "home",  # never the real home folder
        seal=lambda data: b"sealed:" + data[::-1],
        unseal=lambda data: data[len(b"sealed:"):][::-1],
    )
