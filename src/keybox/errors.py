"""Every failure is one line plus "do this next" (SPEC 3.10)."""

from __future__ import annotations

EXIT_ERROR = 1  # anything not in the catalog below
EXIT_DENIED = 2
EXIT_UNKNOWN_KEY = 3
EXIT_NO_VAULT = 4
EXIT_UNLOCK_FAILED = 5
EXIT_BAD_NAME = 6
EXIT_BUSY = 7
EXIT_DAMAGED = 8
EXIT_NO_ANSWER = 9  # silence, not a no: the AI checks you're there (1.3, decided in the build)


class KeyboxError(Exception):
    """A failure with an exit code, a one-line message and a next step."""

    def __init__(self, code: int, message: str, next_step: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_step = next_step

    def line(self) -> str:
        text = f"keybox: {self.message}"
        if self.next_step:
            text += f" Next: {self.next_step}"
        return text


def error(message: str, next_step: str = "") -> KeyboxError:
    return KeyboxError(EXIT_ERROR, message, next_step)


def denied() -> KeyboxError:
    """Esc, or closing the window: the person said no (1.3 SPEC rule 2)."""
    return KeyboxError(
        EXIT_DENIED,
        "denied: you said no, so nothing was released.",
        "stop, and don't run it again unless you're asked to.",
    )


def no_answer() -> KeyboxError:
    """Silence is not a no: the agent checks the person is there (1.3 SPEC rule 2)."""
    return KeyboxError(
        EXIT_NO_ANSWER,
        "no answer, so nothing was released.",
        "check the person is at the PC, then ask once more.",
    )


def window_failed() -> KeyboxError:
    return KeyboxError(
        EXIT_ERROR,
        "the approval window stopped working, so nothing was released.",
        "run the same command again. If it keeps happening, restart the PC.",
    )


class WindowTooTall(KeyboxError):
    """The screen can't show the whole question, so it isn't asked."""


def window_too_tall() -> WindowTooTall:
    return WindowTooTall(
        EXIT_ERROR,
        "this is too long to show in full on this screen, so Key Box didn't ask and nothing was released.",
        "put a long command in a script file and run that, use a shorter address, or start from a fresh terminal "
        "if many settings changed.",
    )


def unknown_key(name: str, next_step: str = "") -> KeyboxError:
    return KeyboxError(EXIT_UNKNOWN_KEY, f"unknown key {name}.", next_step or f"keybox add {name}")


def no_vault() -> KeyboxError:
    return KeyboxError(EXIT_NO_VAULT, "no vault yet.", "keybox setup")  # repair 10


def hello_failed(detail: str = "") -> KeyboxError:
    message = "Windows Hello failed or was cancelled."
    if detail:
        message = f"Windows Hello failed or was cancelled ({detail})."
    return KeyboxError(
        EXIT_UNLOCK_FAILED,
        message,
        "try again. If Hello is broken for good, run `keybox init --repair-hello` yourself.",
    )


def hello_off() -> KeyboxError:
    return KeyboxError(
        EXIT_UNLOCK_FAILED,
        "Windows Hello is off for this box, so it cannot be opened.",
        "run `keybox init --repair-hello` yourself, in your own terminal.",
    )


def not_for_agents(agent: str, what: str) -> KeyboxError:
    return KeyboxError(
        EXIT_ERROR,
        f"`{what}` is for you only, and this looks like it was started by {agent}.",
        "run it yourself in a plain PowerShell window.",
    )


def busy_window() -> KeyboxError:
    return KeyboxError(
        EXIT_BUSY,
        "another Key Box window is still waiting for an answer.",
        "answer that window, then try again.",
    )


def recovery_failed() -> KeyboxError:
    return KeyboxError(
        EXIT_UNLOCK_FAILED,
        "recovery passphrase was wrong or cancelled.",
        "try again; check for typos and Caps Lock.",
    )


def bad_name(name: str, suggestion: str | None) -> KeyboxError:
    next_step = (
        f"try {suggestion}"
        if suggestion
        else "use CAPS_WITH_UNDERSCORES, at least two parts, like OPENAI_API_KEY."
    )
    return KeyboxError(EXIT_BAD_NAME, f'bad name "{name}".', next_step)


def busy() -> KeyboxError:
    return KeyboxError(
        EXIT_BUSY,
        "vault is busy (another keybox is writing).",
        "retry in a few seconds.",
    )


def damaged(detail: str = "") -> KeyboxError:
    message = "vault file damaged."
    if detail:
        message = f"vault file damaged ({detail})."
    return KeyboxError(EXIT_DAMAGED, message, "keybox restore (from .bak)")


def address_refused(address: object, reason: str) -> KeyboxError:
    return KeyboxError(
        EXIT_ERROR,
        f"won't send a key to {ascii(address)}: {reason}.",
        "ask your AI for the service's own https address, then approve that.",
    )


def address_is_local(address: object) -> KeyboxError:
    return KeyboxError(
        EXIT_ERROR,
        f"won't send a key to {ascii(address)}: it's on this PC or your network, "
        "and Key Box can't tell which program would get it.",
        "use the key once to see if it works.",
    )


def test_refused(reason: str) -> KeyboxError:
    return KeyboxError(
        EXIT_ERROR,
        f"won't run this key test: {reason}.",
        "ask your AI to write it as one address plus where the key goes.",
    )
