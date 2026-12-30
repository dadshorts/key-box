"""OS file lock for every read-modify-write (SPEC 3.1, lost-update guard).

Windows uses `msvcrt.locking`; POSIX (the Linux test container) uses
`fcntl.flock`. Both are non-blocking attempts in a retry loop, so a stuck
writer turns into exit code 7 ("vault is busy") instead of a hang.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from types import TracebackType
from typing import Callable

from keybox import errors

DEFAULT_TIMEOUT = 10.0
_POLL = 0.05


class FileLock:
    def __init__(
        self,
        path: Path,
        timeout: float = DEFAULT_TIMEOUT,
        busy: Callable[[], errors.KeyboxError] = errors.busy,
    ) -> None:
        self.path = path
        self.timeout = timeout
        self._busy = busy  # the error to raise when the lock cannot be had in time
        self._fd: int | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        deadline = time.monotonic() + self.timeout
        try:
            while True:
                if _try_lock(fd):
                    self._fd = fd
                    return
                if time.monotonic() >= deadline:
                    raise self._busy()
                time.sleep(_POLL)
        except BaseException:
            if self._fd is None:
                os.close(fd)
            raise

    def release(self) -> None:
        if self._fd is None:
            return
        try:
            _unlock(self._fd)
        finally:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> "FileLock":
        self.acquire()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()


if sys.platform == "win32":
    import msvcrt

    def _try_lock(fd: int) -> bool:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)
