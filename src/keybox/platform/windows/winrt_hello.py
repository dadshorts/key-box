"""Windows.Security.Credentials: the Windows Hello calls, through `winrt.py`.

Apart from the rest so the tests can keep this one module from ever loading.
"""

from __future__ import annotations

import ctypes
import enum
from ctypes import byref, c_int32, c_uint8, c_uint32, c_uint64, c_void_p

from keybox.platform.windows.winrt import Com, HString, Operation, factory

_MANAGER = "Windows.Security.Credentials.KeyCredentialManager"


class KeyCredentialStatus(enum.IntEnum):
    SUCCESS = 0
    UNKNOWN_ERROR = 1
    NOT_FOUND = 2
    USER_CANCELED = 3
    USER_PREFERS_PASSWORD = 4
    CREDENTIAL_ALREADY_EXISTS = 5
    SECURITY_DEVICE_LOCKED = 6
    ALGORITHM_NOT_SUPPORTED = 7


class KeyCredentialCreationOption(enum.IntEnum):
    REPLACE_EXISTING = 0
    FAIL_IF_EXISTS = 1


def _buffers() -> Com:
    return factory("Windows.Security.Cryptography.CryptographicBuffer",
                   "320b7e22-3cb0-4cdf-8663-1d28910065eb")


def _to_buffer(data: bytes) -> Com:
    return _buffers().get(9, c_uint32(len(data)), ctypes.create_string_buffer(data, len(data)))


def _to_bytes(buffer: Com) -> bytes:
    size, start = c_uint32(), c_void_p()
    _buffers().call(10, buffer, byref(size), byref(start))
    try:
        return ctypes.string_at(start, size.value)
    finally:
        free = ctypes.windll.ole32.CoTaskMemFree  # type: ignore[attr-defined]
        free.argtypes, free.restype = [c_void_p], None
        free(start)


class _SignResult:
    def __init__(self, result: Com) -> None:
        self.status = KeyCredentialStatus(result.number(7))
        self.result = _to_bytes(result.get(6)) if self.status == KeyCredentialStatus.SUCCESS else b""


class KeyCredential:
    def __init__(self, credential: Com) -> None:
        self._credential = credential

    def public_key(self) -> bytes:
        return _to_bytes(self._credential.get(7))

    def request_sign_async(self, data: bytes) -> Operation:
        return Operation(self._credential.get(9, _to_buffer(data)), _sign_result)

    def request_sign_for_window_async(self, hwnd: int, data: bytes) -> Operation:
        tied = self._credential.query("050deb3b-b19c-4635-9df6-5650d66c62b1")  # IKeyCredentialWithWindow
        return Operation(tied.get(6, c_uint64(hwnd), _to_buffer(data)), _sign_result)


def _sign_result(operation: Com) -> _SignResult:
    return _SignResult(operation.get(8))


class _OpenResult:
    def __init__(self, operation: Com) -> None:
        result = operation.get(8)
        self.status = KeyCredentialStatus(result.number(7))
        self.credential = (KeyCredential(result.get(6))
                           if self.status == KeyCredentialStatus.SUCCESS else None)


class KeyCredentialManager:
    @staticmethod
    def _statics() -> Com:
        return factory(_MANAGER, "6aac468b-0ef1-4ce0-8290-4106da6a63b5")

    @staticmethod
    def is_supported_async() -> Operation:
        return Operation(KeyCredentialManager._statics().get(6),
                         lambda op: bool(op.number(8, kind=c_uint8)))

    @staticmethod
    def open_async(name: str) -> Operation:
        return Operation(KeyCredentialManager._statics().get(9, HString(name)), _OpenResult)

    @staticmethod
    def request_create_async(name: str, option: int) -> Operation:
        return Operation(KeyCredentialManager._statics().get(8, HString(name), c_int32(option)), _OpenResult)

    @staticmethod
    def request_create_for_window_async(hwnd: int, name: str, option: int) -> Operation:
        tied = factory(_MANAGER, "30b1b9c9-61ef-43e8-88ac-cc433b38d1a6")
        return Operation(tied.get(6, c_uint64(hwnd), HString(name), c_int32(option)), _OpenResult)
