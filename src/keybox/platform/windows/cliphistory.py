"""Take the pasted key out of Windows clipboard history (SEC-08, T6).

The key was copied at the service's page, so Windows clipboard history (and,
with cloud clipboard on, your other devices) may keep a copy after Key Box
empties the clipboard. After a key is saved, Key Box looks through the
history once, through Windows.ApplicationModel.DataTransfer.Clipboard, and
deletes every text entry that is exactly that key. Nothing is read or kept
beyond the comparison, which is done in constant time.

Any failure (history off or unreadable, access denied, a call that doesn't
exist on this Windows, no copy found) answers False, and the window then says
plainly to clear it with Windows+V. **Unverified on a real clipboard:** it was
never run against the owner's clipboard history (BUILD-PLAN: no real data).
"""

from __future__ import annotations

import hmac
from typing import Any

TEXT = "Text"  # StandardDataFormats.Text
SUCCESS = 0  # ClipboardHistoryItemsResultStatus.Success
STARTED = 0  # AsyncStatus.Started
WAIT_SECONDS = 5.0


def _wait(operation: Any, timeout: float) -> Any:
    """The operation's answer, or None if Windows didn't answer in time."""
    status = operation.wait(timeout)
    if int(status) == STARTED:
        try:
            operation.cancel()
        except Exception:
            pass
        return None
    return operation.get()


def _same(text: str, value: str) -> bool:
    return any(
        hmac.compare_digest(candidate.encode("utf-8", "surrogatepass"), value.encode("utf-8", "surrogatepass"))
        for candidate in (text, text.strip())
    )


def remove_from_history(value: str, clipboard: Any = None, timeout: float = WAIT_SECONDS) -> bool:
    """True only when the key was found in clipboard history and every copy
    of it was deleted. `clipboard` is winrt.py's Clipboard class (tests pass
    their own)."""
    if not value:
        return False
    try:
        if clipboard is None:
            from keybox.platform.windows.winrt import Clipboard

            clipboard = Clipboard
        result = _wait(clipboard.get_history_items_async(), timeout)
        if result is None or int(result.status) != SUCCESS:
            return False
        found = removed = 0
        for item in list(result.items):
            try:
                content = item.content
                text = _wait(content.get_text_async(), timeout) if content.contains(TEXT) else None
            except Exception:
                continue  # an entry that isn't text, or can't be read: not the key
            if isinstance(text, str) and _same(text, value):
                found += 1
                if clipboard.delete_item_from_history(item):
                    removed += 1
            text = None
        return found > 0 and removed == found
    except Exception:
        return False
