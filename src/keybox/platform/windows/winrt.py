"""The few Windows Runtime calls Key Box needs, through ctypes.

Windows Smart App Control can refuse an unsigned library from one day to the
next, and pywinrt's `_winrt.pyd` is unsigned: when it was refused, Windows
Hello, and with it the box, was gone (29 Dec 2026). ctypes comes with Python
and is signed, so nothing here can be refused that Python itself isn't.

Method positions and interface ids below were read from Windows' own metadata
(C:\\Windows\\System32\\WinMetadata), Windows 11 26H2. They are fixed: Windows
never changes a published interface, it adds a new one. Positions 0-5 of
every interface belong to IUnknown and IInspectable.

Names follow pywinrt, so the callers read the same. A failed call is an
`OSError`. Windows Hello itself is in `winrt_hello.py`.
"""

from __future__ import annotations

import ctypes
import enum
import functools
import time
import uuid
from ctypes import byref, c_int32, c_uint8, c_uint32, c_void_p
from typing import Any, Callable

POLL_SECONDS = 0.05


class AsyncStatus(enum.IntEnum):
    STARTED = 0
    COMPLETED = 1
    CANCELED = 2
    ERROR = 3


def _check(hresult: int) -> None:
    if hresult < 0:
        raise ctypes.WinError(hresult)  # type: ignore[attr-defined]


@functools.cache
def _combase() -> Any:
    dll = ctypes.WinDLL("combase.dll", winmode=0x800)  # type: ignore[attr-defined]  # System32 only
    for name, *argtypes in (
        ("CoIncrementMTAUsage", c_void_p),
        ("RoGetActivationFactory", c_void_p, c_void_p, c_void_p),
        ("WindowsCreateString", ctypes.c_wchar_p, c_uint32, c_void_p),
    ):
        getattr(dll, name).argtypes, getattr(dll, name).restype = argtypes, c_int32
    dll.WindowsDeleteString.argtypes = [c_void_p]
    dll.WindowsGetStringRawBuffer.argtypes = [c_void_p, c_void_p]
    dll.WindowsGetStringRawBuffer.restype = c_void_p
    # Every thread that never chose a COM apartment is now in the multithreaded one.
    _check(dll.CoIncrementMTAUsage(byref(c_void_p())))
    return dll


class HString:
    """A Windows Runtime string, freed with this object."""

    def __init__(self, text: str | None = None) -> None:
        self.handle = c_void_p()
        if text:
            units = len(text.encode("utf-16-le")) // 2
            _check(_combase().WindowsCreateString(text, units, byref(self.handle)))

    def __str__(self) -> str:
        length = c_uint32()
        start = _combase().WindowsGetStringRawBuffer(self.handle, byref(length))
        return ctypes.string_at(start, length.value * 2).decode("utf-16-le", "surrogatepass")

    def __del__(self) -> None:
        if self.handle:
            _combase().WindowsDeleteString(self.handle)


class Com:
    """One owned interface pointer, released with this object."""

    def __init__(self, pointer: c_void_p) -> None:
        if not pointer:
            raise OSError("Windows returned nothing")
        self.pointer = pointer

    def _raw(self, position: int, *args: Any) -> int:
        table = ctypes.cast(self.pointer, ctypes.POINTER(ctypes.POINTER(c_void_p))).contents
        types = [type(a) if isinstance(a, ctypes._SimpleCData) else c_void_p for a in args]
        prototype = ctypes.WINFUNCTYPE(c_int32, c_void_p, *types)  # type: ignore[attr-defined]
        return int(prototype(table[position])(self.pointer, *args))

    def call(self, position: int, *args: Any) -> None:
        """Call a method. An argument is a ctypes value, or an HString or Com:
        pass those whole, never their inner pointer, so they live until the
        call is over."""
        _check(self._raw(position, *[a.handle if isinstance(a, HString)
                                     else a.pointer if isinstance(a, Com) else a for a in args]))

    def get(self, position: int, *args: Any) -> "Com":
        """Call a method whose last argument hands back an interface."""
        out = c_void_p()
        self.call(position, *args, byref(out))
        return Com(out)

    def number(self, position: int, *args: Any, kind: Any = c_int32) -> int:
        out = kind()
        self.call(position, *args, byref(out))
        return int(out.value)

    def text(self, position: int) -> str:
        out = HString()
        self.call(position, byref(out.handle))
        return str(out)

    def query(self, interface: str) -> "Com":
        return self.get(0, _guid(interface))

    def __del__(self) -> None:
        self._raw(2)


def _guid(text: str) -> Any:
    return ctypes.create_string_buffer(uuid.UUID(text).bytes_le, 16)


def factory(class_name: str, interface: str) -> Com:
    out, name = c_void_p(), HString(class_name)
    _check(_combase().RoGetActivationFactory(name.handle, _guid(interface), byref(out)))
    return Com(out)


class Operation:
    """An IAsyncOperation<T>. `read` turns the finished operation into its result."""

    def __init__(self, operation: Com, read: Callable[[Com], Any]) -> None:
        self._operation, self._read = operation, read
        self._info = operation.query("00000036-0000-0000-c000-000000000046")  # IAsyncInfo

    def wait(self, seconds: float) -> AsyncStatus:
        end = time.monotonic() + seconds
        while (status := AsyncStatus(self._info.number(7))) == AsyncStatus.STARTED:
            if time.monotonic() >= end:
                break
            time.sleep(POLL_SECONDS)
        return status

    def get(self) -> Any:
        status = self.wait(float("inf"))
        if status == AsyncStatus.CANCELED:
            raise OSError("Windows canceled the operation")
        if status == AsyncStatus.ERROR:
            _check(self._info.number(8))
        return self._read(self._operation)

    def cancel(self) -> None:
        self._info.call(9)


class ApiInformation:
    @staticmethod
    def is_method_present(type_name: str, method_name: str) -> bool:
        statics = factory("Windows.Foundation.Metadata.ApiInformation",
                          "997439fe-f681-4a11-b416-c13a47e8ba36")
        return bool(statics.number(7, HString(type_name), HString(method_name), kind=c_uint8))


# --- clipboard history -------------------------------------------------------


class _Content:
    def __init__(self, view: Com) -> None:
        self._view = view

    def contains(self, fmt: str) -> bool:
        return bool(self._view.number(10, HString(fmt), kind=c_uint8))

    def get_text_async(self) -> Operation:
        return Operation(self._view.get(12), lambda op: op.text(8))


class _HistoryItem:
    def __init__(self, item: Com) -> None:
        self.com = item

    @property
    def content(self) -> _Content:
        return _Content(self.com.get(8))


class _HistoryResult:
    def __init__(self, result: Com) -> None:
        self.status = result.number(6)
        self.items = []
        if self.status == 0:
            items = result.get(7)  # IVectorView: 6 GetAt, 7 get_Size
            self.items = [_HistoryItem(items.get(6, c_uint32(i)))
                          for i in range(items.number(7, kind=c_uint32))]


class Clipboard:
    @staticmethod
    def _statics() -> Com:
        return factory("Windows.ApplicationModel.DataTransfer.Clipboard",
                       "d2ac1b6a-d29f-554b-b303-f0452345fe02")

    @staticmethod
    def get_history_items_async() -> Operation:
        return Operation(Clipboard._statics().get(6), lambda op: _HistoryResult(op.get(8)))

    @staticmethod
    def delete_item_from_history(item: _HistoryItem) -> bool:
        return bool(Clipboard._statics().number(8, item.com, kind=c_uint8))
