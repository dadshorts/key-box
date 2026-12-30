"""Windows' own encryption for one signed-in person (DPAPI, CryptProtectData).

Used for the copies of the AI tools' settings that setup keeps, which can hold
keys. Setup and `--undo` have no box key at hand, and undo has to work with the
box gone. It keeps the copies unreadable off this PC and to other accounts; a
program already running as this person can ask Windows to open them.
"""

from __future__ import annotations

import ctypes

_NO_WINDOW = 0x1  # CRYPTPROTECT_UI_FORBIDDEN


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _call(name: str, data: bytes) -> bytes:
    function = getattr(ctypes.WinDLL("crypt32", use_last_error=True), name)
    function.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_Blob)]
    function.restype = ctypes.c_int
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes = [ctypes.c_void_p]
    held = ctypes.create_string_buffer(data, len(data) + 1)
    given, got = _Blob(len(data), ctypes.addressof(held)), _Blob()
    if not function(ctypes.byref(given), None, None, None, None, _NO_WINDOW, ctypes.byref(got)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(got.data, got.size)
    finally:
        free(got.data)


def seal(data: bytes) -> bytes:
    return _call("CryptProtectData", data)


def unseal(data: bytes) -> bytes:
    """Raises OSError when Windows won't open it: another person, another PC, or damaged."""
    return _call("CryptUnprotectData", data)
