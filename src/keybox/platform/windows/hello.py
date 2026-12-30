"""Windows Hello, through our own `winrt_hello.py` (no unsigned library).

What happens:

* `enroll` creates a per-vault `KeyCredential` (RSA key, held by Windows and
  the TPM, released for use only after a Hello gesture).
* `sign` asks Windows to sign the vault's fixed challenge with that key. The
  signature is RSA PKCS#1 v1.5, so the same challenge always gives the same
  bytes, and those bytes are what the wrapping key is derived from. This is
  the pattern KeePassXC uses for Windows Hello quick unlock.

Two things are done about the well-known "Hello prompt opens behind the
window" problem in desktop apps:

1. The prompt is tied to our own window with the HWND-taking calls
   (`RequestSignForWindowAsync` / `RequestCreateForWindowAsync`, Windows 11
   build 26100 and later). A Win32 window's WindowId value is its HWND.
2. On a build without those calls we use the classic calls and, like
   KeePassXC and Chromium, keep pulling the system's "Credential Dialog Xaml
   Host" window to the front while we wait.

ONE PROMPT, NEVER TWO. Which pair of calls to use is decided up front by
asking Windows (`ApiInformation.IsMethodPresent`), not by trying one and
retrying with the other. Exactly one signing operation is started per
request, and once it has started nothing is retried: a second Hello prompt
would teach the owner that two prompts in a row are normal, and an unexpected Hello
prompt is exactly what an attacker needs them to approve.

Waiting on a UI (single-threaded apartment) thread would freeze our window,
and tkinter makes the main thread one. So every WinRT call
here runs on a short-lived worker thread.

Nothing in this module can be exercised on Linux; it imports cleanly there
because all `winrt_hello` imports happen inside the functions.
"""

from __future__ import annotations

import sys
import threading
from typing import Any, Callable, TypeVar

from keybox.platform.base import HelloError, HelloTimeout

HELLO_TIMEOUT = 60.0  # seconds to wait for the gesture when no time is handed in
_PROMPT_WINDOW_CLASS = "Credential Dialog Xaml Host"

T = TypeVar("T")


def _on_worker(fn: Callable[[], T]) -> T:
    """Run `fn` on a fresh thread (multithreaded apartment) and return its result."""
    box: dict[str, Any] = {}

    def body() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # handed back to the caller's thread
            box["error"] = exc

    thread = threading.Thread(target=body, name="keybox-hello", daemon=True)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box["value"]


class _Foregrounder:
    """While active, keep bringing the Hello prompt to the front."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="keybox-hello-focus", daemon=True)

    def __enter__(self) -> "_Foregrounder":
        if sys.platform == "win32":
            self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()

    def _run(self) -> None:
        import ctypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        interval = 0.1
        while not self._stop.wait(interval):
            try:
                prompt = user32.FindWindowW(_PROMPT_WINDOW_CLASS, None)
                if prompt:
                    if user32.GetForegroundWindow() != prompt:
                        user32.SetForegroundWindow(prompt)
                    interval = 0.5
            except Exception:
                return


def _status_text(status: Any) -> str:
    name = getattr(status, "name", str(status))
    return {
        "USER_CANCELED": "cancelled",
        "NOT_FOUND": "Windows Hello is not set up, or this box's Hello key is gone",
        "USER_PREFERS_PASSWORD": "you chose password instead of Hello",
        "SECURITY_DEVICE_LOCKED": "the security device is locked; try again in a while",
        "UNKNOWN_ERROR": "unknown error",
    }.get(name, name.lower())


def _wait(operation: Any, timeout: float | None = None) -> Any:
    """Wait for a WinRT async operation with a timeout, prompt pulled to front.

    `timeout` is what is left of the approval window's 100 s, so walking away
    ends at 100 s in total, Hello included (1.3). None means HELLO_TIMEOUT.
    """
    from keybox.platform.windows.winrt import AsyncStatus

    seconds = HELLO_TIMEOUT if timeout is None else max(1.0, float(timeout))
    with _Foregrounder():
        status = operation.wait(seconds)
        if status == AsyncStatus.STARTED:
            try:
                operation.cancel()
            except Exception:
                pass
            raise HelloTimeout(f"no answer in {seconds:.0f}s")
        return operation.get()


def _has_window_calls() -> bool:
    """Does this Windows build have the HWND-taking Hello calls?

    Windows is asked directly. Any doubt means "no", which selects the classic
    calls: still one prompt, just without the tie to our window.
    """
    try:
        from keybox.platform.windows.winrt import ApiInformation

        return bool(
            ApiInformation.is_method_present(
                "Windows.Security.Credentials.KeyCredential", "RequestSignForWindowAsync"
            )
            and ApiInformation.is_method_present(
                "Windows.Security.Credentials.KeyCredentialManager", "RequestCreateForWindowAsync"
            )
        )
    except Exception:
        return False


class WindowsHello:
    def available(self) -> bool:
        def check() -> bool:
            try:
                from keybox.platform.windows.winrt_hello import KeyCredentialManager

                return bool(KeyCredentialManager.is_supported_async().get())
            except Exception:
                return False

        return _on_worker(check)

    def enroll(self, credential: str, hwnd: int | None) -> None:
        def work() -> None:
            from keybox.platform.windows.winrt_hello import (
                KeyCredentialCreationOption,
                KeyCredentialManager,
                KeyCredentialStatus,
            )

            option = KeyCredentialCreationOption.REPLACE_EXISTING
            if hwnd and _has_window_calls():
                operation = KeyCredentialManager.request_create_for_window_async(hwnd, credential, option)
            else:
                operation = KeyCredentialManager.request_create_async(credential, option)
            result = _wait(operation)  # one operation, one prompt; its outcome is final
            if result.status != KeyCredentialStatus.SUCCESS:
                raise HelloError(_status_text(result.status))

        self._guarded(work)

    def sign(self, credential: str, challenge: bytes, hwnd: int | None,
             timeout: float | None = None) -> bytes:
        def work() -> bytes:
            from keybox.platform.windows.winrt_hello import (
                KeyCredentialManager,
                KeyCredentialStatus,
            )

            opened = KeyCredentialManager.open_async(credential).get()
            if opened.status != KeyCredentialStatus.SUCCESS:
                raise HelloError(_status_text(opened.status))
            key = opened.credential
            if hwnd and _has_window_calls():
                operation = key.request_sign_for_window_async(hwnd, challenge)
            else:
                operation = key.request_sign_async(challenge)
            result = _wait(operation, timeout)  # one operation, one prompt; its outcome is final
            if result.status != KeyCredentialStatus.SUCCESS:
                raise HelloError(_status_text(result.status))
            signature = bytes(result.result)
            if not signature:
                raise HelloError("empty signature")
            return signature

        return self._guarded(work)

    @staticmethod
    def _guarded(work: Callable[[], T]) -> T:
        try:
            return _on_worker(work)
        except HelloError:
            raise
        except Exception as exc:  # OSError from WinRT, RuntimeError from apartments, ...
            raise HelloError(f"{type(exc).__name__}: {exc}") from exc
