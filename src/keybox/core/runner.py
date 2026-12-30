"""Run the approved command with secrets in its environment only (SPEC 3.6)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from typing import BinaryIO, Mapping

from keybox import errors
from keybox.core.scrubber import Scrubber, StreamScrubber


_NO_CWD_SEARCH = "NoDefaultCurrentDirectoryInExePath"


def resolve_program(argv: list[str]) -> str:
    """Absolute path of the program that will run (honours PATHEXT on Windows).

    A bare name such as `npm` is looked up on PATH only. Windows would look in
    the current folder first, so anything able to write a file there could
    plant an `npm.cmd` to be run with the keys. Setting
    NoDefaultCurrentDirectoryInExePath for the lookup switches that off. A
    program in the working folder still runs when it is asked for by path
    (`.\\tool.exe`), and the approval window then says so in red.
    """
    before = os.environ.get(_NO_CWD_SEARCH)
    os.environ[_NO_CWD_SEARCH] = "1"
    try:
        # an empty or relative PATH entry means the current folder all over again
        found = shutil.which(argv[0], path=os.pathsep.join(
            part for part in os.environ.get("PATH", "").split(os.pathsep) if os.path.isabs(part.strip('"'))))
    finally:
        if before is None:
            os.environ.pop(_NO_CWD_SEARCH, None)
        else:
            os.environ[_NO_CWD_SEARCH] = before
    if found is None:
        raise errors.error(
            f"command not found: {argv[0]}.", "check the spelling and that it is on PATH."
        )
    return os.path.abspath(found)


def is_inside(program: str, folder: str) -> bool:
    """Is the program file inside `folder` (at any depth)?"""
    def norm(path: str) -> str:
        return os.path.normcase(os.path.realpath(path))

    try:
        return os.path.commonpath([norm(program), norm(folder)]) == norm(folder)
    except ValueError:  # different drives
        return False


# Variables that make a program load extra code as it starts. Whoever set them
# in the calling shell would get that code run with the keys, so they never
# reach the approved command. Names are matched without regard to case.
_LOADER_NAMES = frozenset({
    "NODE_OPTIONS", "NODE_PATH",
    "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS",
    "DOTNET_STARTUP_HOOKS",
    "RUBYOPT", "RUBYLIB", "PERL5OPT", "PERL5LIB",
    "BASH_ENV", "ENV",
    "LD_PRELOAD", "LD_AUDIT", "DYLD_INSERT_LIBRARIES",
})
_LOADER_PREFIXES = ("PYTHON", "COR_", "CORECLR_")
# PYTHON* settings that only change how text is written; they cannot load code.
_LOADER_HARMLESS = frozenset({
    "PYTHONUTF8", "PYTHONIOENCODING", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE",
})


def loads_code(name: str) -> bool:
    upper = name.upper()
    if upper in _LOADER_HARMLESS:
        return False
    return upper in _LOADER_NAMES or upper.startswith(_LOADER_PREFIXES)


# Set by Windows, the shell or the terminal for every session; never worth a warning.
_SESSION_NAMES = frozenset(name.upper() for name in (
    "ALLUSERSPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PUBLIC", "USERPROFILE",
    "HOMEDRIVE", "HOMEPATH", "USERNAME", "USERDOMAIN", "USERDOMAIN_ROAMINGPROFILE", "USERDNSDOMAIN",
    "COMPUTERNAME", "LOGONSERVER", "SESSIONNAME", "CLIENTNAME", "SystemRoot", "SystemDrive", "windir",
    "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "CommonProgramFiles",
    "CommonProgramFiles(x86)", "CommonProgramW6432", "OneDrive", "OneDriveConsumer",
    "OneDriveCommercial", "PROMPT", "PSModulePath", "PSExecutionPolicyPreference", "TERM",
    "TERM_PROGRAM", "TERM_PROGRAM_VERSION", "COLORTERM", "WT_SESSION", "WT_PROFILE_ID",
    "ConEmuPID", "NoDefaultCurrentDirectoryInExePath", "FPS_BROWSER_APP_PROFILE_STRING",
    "FPS_BROWSER_USER_PROFILE_STRING", "__COMPAT_LAYER", "__PSLockDownPolicy",
    "TEMP", "TMP", "PATHEXT",
))


# Left alone every day, but worth a line when they are not what login set:
# programs read their settings (and some run code) from these folders.
_LOGIN_FOLDERS = frozenset(("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "SYSTEMROOT", "WINDIR"))

_REDIRECTS = re.compile(r"PROXY|(URL|URI|HOST|ENDPOINT|SERVER|REGISTRY|COMMAND|BASE|ADDR|ADDRESS|DOMAIN"
                        r"|CONFIG|BUNDLE|EDITOR|PAGER|BROWSER|SHELL)$|_(CONFIG|CERT|CA)_|^(GIT_|NPM_CONFIG_|SSH_|COMSPEC$|HOME$)"
                        r"|^PSMODULEPATH$", re.IGNORECASE)


def can_redirect(name: str) -> bool:
    """Could this setting send a key somewhere else, or pick another program? Shown first."""
    return bool(_REDIRECTS.search(name)) or name.upper() in _LOGIN_FOLDERS


_LOGIN_IN_ADDRESS = re.compile(r"//[^/\\?#\s]*@")


def mark(name: str, value: str, box: str) -> str:
    """How an approved setting is remembered (Meta.seen): by its name, and when
    it could send a key elsewhere, by a fingerprint of its value too. An AI app's
    session numbers change every day, so for the rest the name is enough. A login
    inside an address is left out: a password could be guessed from a fingerprint."""
    name = name.upper()
    if not can_redirect(name) and "://" not in value:
        return name
    plain = _LOGIN_IN_ADDRESS.sub("//", value)
    return f"{name}={hashlib.sha256(json.dumps([box, name, plain]).encode()).hexdigest()[:32]}"


def changed_from_login(
    env: Mapping[str, str], login: Mapping[str, str] | None
) -> tuple[list[str], list[str]]:
    """(names set or changed since login, folders added to PATH), or two empty
    lists when the login environment is not known.

    Compared without regard to case, as Windows does. Names that Windows or the
    terminal set for every session are left out.
    """
    if login is None:
        return [], []
    base = {name.upper(): value for name, value in login.items()}

    def differs(name: str, value: str) -> bool:
        if name == "PSMODULEPATH":  # PowerShell adds its own folders: only an unknown one counts
            mine = os.path.normcase(base.get("PROGRAMFILES", "")) + os.sep
            return "PROGRAMFILES" in base and any(
                not os.path.normcase(os.path.normpath(part)).startswith(mine) for part in new_folders(name, value))
        if name in _LOGIN_FOLDERS:
            return name in base and os.path.normcase(base[name]) != os.path.normcase(value)
        return name not in _SESSION_NAMES and name != "PATH" and base.get(name) != value

    def folders(text: str) -> list[str]:
        return [part.strip().strip('"').rstrip("\\/") for part in text.split(os.pathsep) if part.strip()]

    def new_folders(name: str, value: str) -> list[str]:
        known = {os.path.normcase(part) for part in folders(base.get(name, ""))}
        return [part for part in folders(value) if os.path.normcase(part) not in known]

    changed = sorted(name for name, value in env.items()
                     if not name.startswith("=") and differs(name.upper(), value))
    path = next((value for name, value in env.items() if name.upper() == "PATH"), "")
    return changed, list(dict.fromkeys(new_folders("PATH", path)))


def clean_environment(env: Mapping[str, str]) -> tuple[dict[str, str], list[str]]:
    """(the environment for the approved command, names that were taken out)."""
    removed = sorted(name for name in env if loads_code(name))
    return {name: value for name, value in env.items() if not loads_code(name)}, removed


_BATCH_SUFFIXES = (".cmd", ".bat")
_BATCH_UNSAFE = '%&|<>^"()\r\n'
_BATCH_PATH_UNSAFE = "&^;,=()"  # in the tool's own path, where no space makes Windows quote it


def check_batch_arguments(program: str, argv: list[str]) -> None:
    """Refuse arguments that cmd.exe could turn into something else.

    Windows starts a .cmd or .bat file through cmd.exe, which reads the
    arguments again with its own rules. Characters such as & | % ^ " can then
    run a second command that the approval window never showed (the "BatBadBut"
    problem, CVE-2024-24576). There is no fully safe way to quote them, so a
    command like that is refused before anyone is asked to approve it.
    """
    # Also judged by the file the path really leads to: Windows treats
    # "tool.cmd." or "tool.cmd " as tool.cmd, and a link can point at one.
    real = os.path.realpath(program)
    if not any(path.lower().rstrip(". ").endswith(_BATCH_SUFFIXES) for path in (program, real)):
        return
    if "%" in program or (" " not in program and any(ch in _BATCH_PATH_UNSAFE for ch in program)):
        raise errors.error(
            f"{argv[0]} is a .cmd/.bat file in a folder whose name cmd.exe could read as something else.",
            "move the tool to a folder with a plain name (letters, digits, dashes).",
        )
    for position, arg in enumerate(argv[1:], start=1):
        bad = sorted({ch for ch in arg if ch in _BATCH_UNSAFE})
        if bad:
            shown = " ".join("newline" if ch in "\r\n" else ch for ch in bad)
            raise errors.error(
                f"{argv[0]} is a .cmd/.bat file and argument {position} contains {shown}, "
                "which cmd.exe could run as something else.",
                "put the command in a script file and run that instead.",
            )


def _sink(stream: object) -> BinaryIO | None:
    return getattr(stream, "buffer", None)


def _pump(source: BinaryIO, target: object, scrubber: Scrubber) -> None:
    stream = StreamScrubber(scrubber)
    raw_out = _sink(target)

    def emit(data: bytes) -> None:
        if not data or target is None:
            return
        try:
            if raw_out is not None:
                raw_out.write(data)
                raw_out.flush()
            else:
                target.write(data.decode("utf-8", "replace"))  # type: ignore[attr-defined]
                target.flush()  # type: ignore[attr-defined]
        except (OSError, ValueError):
            pass  # our own output was closed; keep draining so the child is not blocked

    while True:
        chunk = source.read(65536)  # unbuffered pipe: returns what is there
        if not chunk:
            break
        emit(stream.feed(chunk))
    emit(stream.flush())


def run_child(
    program: str,
    argv: list[str],
    env: Mapping[str, str],
    scrub_values: list[str] | None,
) -> int:
    """Run and wait. `scrub_values=None` means --no-scrub: output is not touched.

    Secrets reach the child only through `env`. They are never written to disk,
    never put on a command line and never exported into the calling shell.
    """
    check_batch_arguments(program, argv)
    command = [program, *argv[1:]]
    # A .cmd tool that starts `node` must not pick one up from the project
    # folder: this is Windows' own switch for that, handed on to everything below.
    env = {name: value for name, value in env.items() if name.upper() != _NO_CWD_SEARCH.upper()}
    env[_NO_CWD_SEARCH] = "1"
    try:
        if scrub_values is None:
            proc = subprocess.Popen(command, env=env)
            threads: list[threading.Thread] = []
        else:
            proc = subprocess.Popen(
                command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0
            )
            scrubber = Scrubber(scrub_values)
            threads = [
                threading.Thread(target=_pump, args=(proc.stdout, sys.stdout, scrubber)),
                threading.Thread(target=_pump, args=(proc.stderr, sys.stderr, scrubber)),
            ]
            for thread in threads:
                thread.start()
    except OSError as exc:
        raise errors.error(f"could not start {argv[0]} ({exc.strerror or exc}).") from exc

    while True:
        try:
            code = proc.wait()
            break
        except KeyboardInterrupt:
            continue  # Ctrl+C goes to the child too; wait for it to finish
    for thread in threads:
        thread.join()
    return code if code >= 0 else 128 - code
