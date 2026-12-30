"""Daily + at-login `keybox check`, registered with `schtasks` (SPEC 5).

The task is described in XML because plain `schtasks /SC` flags cannot say
"run as soon as possible after a missed start" or "also run on battery", and
a logon trigger made from XML for the current user needs no admin rights.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

from keybox import errors

OLD_TASK_NAME = "KeyBox Check"  # before 29 Dec 2026: one name for the whole PC
DAILY_AT = "09:00:00"


def check_command() -> tuple[str, str]:
    """(program, arguments) for the task: windowless Python running `keybox check`."""
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    # -I: never load code from the folder or the settings the task happens to start with
    return str(windowless if windowless.exists() else python), "-I -m keybox check"


def _schtasks() -> str:
    """Its full path, asked from Windows: by name alone, one in the current
    folder would be started instead."""
    if sys.platform != "win32":
        return "schtasks"
    import ctypes

    folder = ctypes.create_unicode_buffer(260)
    ctypes.windll.kernel32.GetSystemDirectoryW(folder, len(folder))
    return os.path.join(folder.value, "schtasks.exe")


def current_user() -> str:
    domain, user = os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", "")
    return f"{domain}\\{user}" if domain and user else user


def task_name() -> str:
    """Task Scheduler has one list for the whole PC, so each Windows user's
    check carries their name. A shared name shut the second user out."""
    return f"KeyBox Check ({os.environ.get('USERNAME', '')})"


def remove_old_task(program: str) -> None:
    """Take out this user's check under the old shared name, so nobody is
    warned twice. One that starts another program is somebody else's: left alone."""
    try:
        found = subprocess.run([_schtasks(), "/Query", "/TN", OLD_TASK_NAME, "/XML"], capture_output=True, text=True)
        if found.returncode == 0 and f"<Command>{escape(program)}</Command>".lower() in found.stdout.lower():
            subprocess.run([_schtasks(), "/Delete", "/TN", OLD_TASK_NAME, "/F"], capture_output=True, text=True)
    except OSError:
        pass


def task_xml(program: str, arguments: str, user: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Key Box: warns 14, 7 and 1 days before a key expires or needs replacing.</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-01-01T{DAILY_AT}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{escape(user)}</UserId>
      <Delay>PT1M</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(program)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


class SchtasksScheduler:
    def install(self) -> str:
        program, arguments = check_command()
        xml = task_xml(program, arguments, current_user())
        handle, name = tempfile.mkstemp(suffix=".xml", prefix="keybox-task-")
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(xml.encode("utf-16"))
            done = subprocess.run(
                [_schtasks(), "/Create", "/TN", task_name(), "/XML", name, "/F"],
                capture_output=True,
                text=True,
            )
        except OSError as exc:
            raise errors.error(f"could not run schtasks ({exc.strerror or exc}).") from exc
        finally:
            try:
                os.unlink(name)
            except OSError:
                pass
        if done.returncode != 0:
            detail = (done.stderr or done.stdout).strip().splitlines()
            raise errors.error(
                "could not register the daily check with Task Scheduler"
                + (f" ({detail[-1]})." if detail else "."),
                "run `keybox check --install` from a normal PowerShell window.",
            )
        remove_old_task(program)
        return f'scheduled task "{task_name()}" runs every day at {DAILY_AT[:5]} and at login.'
