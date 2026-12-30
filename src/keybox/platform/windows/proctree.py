"""Parent process tree: Windows' own calls on Windows, psutil elsewhere.

psutil's library is unsigned. If Smart App Control refused it, Key Box would see
no parents at all, and the rule that keeps AI agents out of the owner's commands
would go quiet without a word.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import byref, c_uint32, c_uint64, c_void_p
from typing import Any

from keybox.core.agent import ProcInfo

_MAX_DEPTH = 32


class Processes:
    def ancestors(self) -> list[ProcInfo]:
        """Parents, nearest first. Stops quietly at the first one it cannot find."""
        return _from_windows() if sys.platform == "win32" else _from_psutil()


# --- Windows ----------------------------------------------------------------

_SNAPSHOT_PROCESSES = 0x2  # TH32CS_SNAPPROCESS
_LIMITED = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION: also given for programs run as administrator
_COMMAND_LINE = 60  # ProcessCommandLineInformation
_NO_HANDLE = c_void_p(-1).value


class _Entry(ctypes.Structure):  # PROCESSENTRY32W
    _fields_ = [("dwSize", c_uint32), ("cntUsage", c_uint32), ("pid", c_uint32), ("heap", c_void_p),
                ("module", c_uint32), ("threads", c_uint32), ("parent", c_uint32),
                ("priority", ctypes.c_int32), ("flags", c_uint32), ("name", ctypes.c_wchar * 260)]


class _Text(ctypes.Structure):  # UNICODE_STRING; its text follows it in the same buffer
    _fields_ = [("size", ctypes.c_uint16), ("room", ctypes.c_uint16), ("start", c_void_p)]


def _dll(name: str, **calls: tuple[Any, ...]) -> Any:
    dll = ctypes.WinDLL(name, winmode=0x800)  # type: ignore[attr-defined]  # System32 only
    for call, (restype, *argtypes) in calls.items():
        getattr(dll, call).restype, getattr(dll, call).argtypes = restype, argtypes
    return dll


def _from_windows() -> list[ProcInfo]:
    kernel = _dll(
        "kernel32.dll",
        CreateToolhelp32Snapshot=(c_void_p, c_uint32, c_uint32),
        Process32FirstW=(c_uint32, c_void_p, c_void_p),
        Process32NextW=(c_uint32, c_void_p, c_void_p),
        OpenProcess=(c_void_p, c_uint32, c_uint32, c_uint32),
        GetProcessTimes=(c_uint32, c_void_p, c_void_p, c_void_p, c_void_p, c_void_p),
        CloseHandle=(c_uint32, c_void_p),
        GetCurrentProcessId=(c_uint32,),
        LocalFree=(c_void_p, c_void_p),
    )
    snapshot = kernel.CreateToolhelp32Snapshot(_SNAPSHOT_PROCESSES, 0)
    if snapshot in (None, _NO_HANDLE):
        return []
    running: dict[int, tuple[int, str]] = {}
    try:
        entry = _Entry(dwSize=ctypes.sizeof(_Entry))
        more = kernel.Process32FirstW(snapshot, byref(entry))
        while more:
            running[entry.pid] = (entry.parent, entry.name)
            more = kernel.Process32NextW(snapshot, byref(entry))
    finally:
        kernel.CloseHandle(snapshot)

    chain: list[ProcInfo] = []
    pid = kernel.GetCurrentProcessId()
    started, _ = _look(kernel, pid)
    seen = {pid}
    while pid in running and len(chain) < _MAX_DEPTH:
        pid = running[pid][0]
        if pid in seen or pid not in running or pid == 0:
            break
        seen.add(pid)
        born, cmdline = _look(kernel, pid)
        if born and started and born > started:
            break  # the parent is gone and its number went to a newer program
        started = born or started
        chain.append(ProcInfo(pid, running[pid][1], cmdline))
    return chain


def _look(kernel: Any, pid: int) -> tuple[int, tuple[str, ...]]:
    """(when it started, its command line), as far as Windows tells: (0, ()) if not at all."""
    handle = kernel.OpenProcess(_LIMITED, 0, pid)
    if not handle:
        return 0, ()
    try:
        born, unused = c_uint64(), c_uint64()
        if not kernel.GetProcessTimes(handle, byref(born), byref(unused), byref(unused), byref(unused)):
            born.value = 0
        return born.value, _command_line(kernel, handle)
    finally:
        kernel.CloseHandle(handle)


def _command_line(kernel: Any, handle: int) -> tuple[str, ...]:
    query = _dll("ntdll.dll", NtQueryInformationProcess=(
        c_uint32, c_void_p, c_uint32, c_void_p, c_uint32, c_void_p)).NtQueryInformationProcess
    needed = c_uint32()
    query(handle, _COMMAND_LINE, None, 0, byref(needed))
    if needed.value < ctypes.sizeof(_Text):
        return ()
    buffer = ctypes.create_string_buffer(needed.value)
    if query(handle, _COMMAND_LINE, buffer, needed.value, byref(needed)) != 0:
        return ()
    text = _Text.from_buffer(buffer)
    line = ctypes.string_at(text.start, text.size).decode("utf-16-le", "replace") if text.size else ""
    if not line.strip():
        return ()
    split = _dll("shell32.dll", CommandLineToArgvW=(c_void_p, ctypes.c_wchar_p, c_void_p)).CommandLineToArgvW
    count = ctypes.c_int32()
    parts = split(line, byref(count))
    if not parts:
        return (line,)
    try:
        return tuple((ctypes.c_wchar_p * count.value).from_address(parts))
    finally:
        kernel.LocalFree(parts)


# --- everywhere else --------------------------------------------------------


def _from_psutil() -> list[ProcInfo]:
    try:
        import psutil
    except ImportError:
        return []
    chain: list[ProcInfo] = []
    seen: set[int] = set()
    try:
        proc = psutil.Process().parent()
        while proc is not None and proc.pid not in seen and len(chain) < _MAX_DEPTH:
            seen.add(proc.pid)
            name = proc.name()
            try:
                cmdline = tuple(proc.cmdline())
            except psutil.Error:  # no access to that process's command line
                cmdline = ()
            chain.append(ProcInfo(proc.pid, name, cmdline))
            proc = proc.parent()
    except psutil.Error:
        pass  # keep what was found so far
    return chain
