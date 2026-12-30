"""The real Windows 11 implementations of the platform interfaces.

Importing this package is safe on any system: nothing Windows-only is imported
until one of the pieces is actually used.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from keybox import errors
from keybox.platform.base import OTHER_BOX, Platform
from keybox.platform.windows import dpapi
from keybox.platform.windows.dialogs import TkUI
from keybox.platform.windows.hello import WindowsHello
from keybox.platform.windows.proctree import Processes
from keybox.platform.windows.scheduler import SchtasksScheduler

ENV_HOME = "KEYBOX_HOME"  # for tests and throwaway boxes; flagged in the approval window


def known_local_appdata() -> Path | None:
    """The real Local AppData folder, asked from Windows (SHGetKnownFolderPath).

    The LOCALAPPDATA environment variable is only what the calling program
    says it is; an agent could set it to make Key Box use a box of its own.
    Returns None when Windows cannot be asked.
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD),
                        ("d", ctypes.c_ubyte * 8)]

        # FOLDERID_LocalAppData {F1B32785-6FBA-4FCF-9D55-7B8E7F157091}
        folder_id = GUID(0xF1B32785, 0x6FBA, 0x4FCF,
                         (ctypes.c_ubyte * 8)(0x9D, 0x55, 0x7B, 0x8E, 0x7F, 0x15, 0x70, 0x91))
        found = ctypes.c_wchar_p()
        shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
        ole32 = ctypes.windll.ole32  # type: ignore[attr-defined]
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        if shell32.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(found)) != 0:
            return None
        try:
            return Path(found.value) if found.value else None
        finally:
            ole32.CoTaskMemFree(ctypes.cast(found, ctypes.c_void_p))
    except Exception:
        return None


def choose_data_dir(
    override: str | None, env_local: str | None, known_local: Path | None
) -> tuple[Path, str]:
    """(folder for the box, red note for the approval window or "").

    The normal place is <Local AppData>\\KeyBox, where Local AppData is what
    Windows itself reports. Anything else gets a note, whether it came from
    KEYBOX_HOME or from a LOCALAPPDATA variable that does not match Windows.
    """
    def same(a: Path, b: Path) -> bool:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))

    normal = known_local / "KeyBox" if known_local else None
    if override:
        data_dir = Path(override)
        if normal is not None and same(data_dir, normal):
            return data_dir, ""
        return data_dir, f"{OTHER_BOX}: using {data_dir} (KEYBOX_HOME is set)."
    if normal is not None:
        # Windows' answer wins over the environment variable.
        if env_local and not same(Path(env_local) / "KeyBox", normal):
            return normal, (
                f"LOCALAPPDATA was changed in this terminal ({env_local}). "
                f"Key Box ignored it and is using your normal box: {normal}."
            )
        return normal, ""
    if not env_local:
        raise errors.error("%LOCALAPPDATA% is not set, so there is nowhere to keep the box.")
    return Path(env_local) / "KeyBox", ""


_MACHINE_ENV = r"SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Environment"


def login_environment() -> dict[str, str] | None:
    """What a fresh login would get: the machine and user variables from the
    registry (user wins; PATH is machine + user). None if it cannot be read."""
    if sys.platform != "win32":
        return None
    try:
        import winreg

        def read(root: int, path: str) -> dict[str, str]:
            found: dict[str, str] = {}
            with winreg.OpenKey(root, path) as key:
                for index in range(winreg.QueryInfoKey(key)[1]):
                    name, value, kind = winreg.EnumValue(key, index)
                    if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                        found[name.upper()] = (
                            winreg.ExpandEnvironmentStrings(value)
                            if kind == winreg.REG_EXPAND_SZ else str(value)
                        )
            return found

        def one(root: int, path: str, name: str) -> str:
            with winreg.OpenKey(root, path) as key:
                return winreg.ExpandEnvironmentStrings(str(winreg.QueryValueEx(key, name)[0]))

        machine = read(winreg.HKEY_LOCAL_MACHINE, _MACHINE_ENV)
        user = read(winreg.HKEY_CURRENT_USER, "Environment")
        # the home folders, as Windows set them when this person signed in
        try:
            home = read(winreg.HKEY_CURRENT_USER, "Volatile Environment")
        except OSError:  # a session without one: the rest is still worth comparing
            home = {}
        merged = {**home, **machine, **user}
        merged["SYSTEMROOT"] = merged["WINDIR"] = one(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "SystemRoot")
        merged["PROGRAMFILES"] = one(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion", "ProgramFilesDir")
        documents = one(winreg.HKEY_CURRENT_USER,
                        r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders", "Personal")
        merged["PSMODULEPATH"] = ";".join([  # PowerShell 7 and 5.1 add these themselves
            merged.get("PSMODULEPATH", ""), rf"{documents}\PowerShell\Modules",
            rf"{documents}\WindowsPowerShell\Modules",
            rf"{merged['SYSTEMROOT']}\System32\WindowsPowerShell\v1.0\Modules"])
        paths = [part for part in (machine.get("PATH", ""), user.get("PATH", "")) if part]
        if paths:
            merged["PATH"] = ";".join(paths)
        return merged
    except Exception:
        return None


def default_data_dir() -> Path:
    return choose_data_dir(None, os.environ.get("LOCALAPPDATA"), known_local_appdata())[0]


def WindowsPlatform() -> Platform:
    data_dir, note = choose_data_dir(
        os.environ.get(ENV_HOME), os.environ.get("LOCALAPPDATA"), known_local_appdata()
    )
    return Platform(
        data_dir=data_dir,
        hello=WindowsHello(),
        ui=TkUI(),
        processes=Processes(),
        scheduler=SchtasksScheduler(),
        data_dir_note=note,
        login_environment=login_environment,
        home=Path.home(),
        open_signin_options=open_signin_options,
        seal=dpapi.seal,
        unseal=dpapi.unseal,
    )


def open_signin_options() -> None:
    """Windows' own page for setting up a PIN or fingerprint (WORK-02)."""
    try:
        os.startfile("ms-settings:signinoptions")  # type: ignore[attr-defined]
    except OSError:
        pass
