"""The Windows pieces, as far as Linux can check them (wall W9).

What is checked here: the modules import cleanly without Windows, the Hello
code makes the right calls in the right order (against a stand-in
`winrt_hello` with the same names), the scheduled task XML, and the process
tree. What is NOT checked here: a real Hello prompt, real focus behaviour,
real schtasks. Those are in scripts/acceptance_windows.ps1.
"""

import enum
import importlib
import os
import re
import subprocess
import sys
import types
import xml.dom.minidom

import pytest

from keybox import errors
from keybox.platform import base, get_platform
from keybox.platform.windows import hello as hello_mod
from keybox.platform.windows import scheduler
from keybox.platform.windows import winrt as calls
from keybox.platform.windows.proctree import Processes


def test_windows_modules_import_without_the_hello_calls():
    import keybox.platform.windows as win
    import keybox.platform.windows.dialogs  # noqa: F401

    assert callable(win.WindowsPlatform)
    assert "keybox.platform.windows.winrt_hello" not in sys.modules


def test_no_unsigned_windows_runtime_library_is_needed():
    """Smart App Control refused pywinrt's `_winrt.pyd` and took Windows Hello with it."""
    import keybox

    root = os.path.dirname(keybox.__file__)
    for folder, _, files in os.walk(root):
        for name in files:
            if name.endswith(".py"):
                text = open(os.path.join(folder, name), encoding="utf-8").read()
                assert not re.search(r"^\s*(from|import) winrt\b", text, re.M), name


@pytest.mark.skipif(sys.platform == "win32", reason="Linux-only check")
def test_get_platform_off_windows_is_a_clear_error():
    with pytest.raises(errors.KeyboxError) as info:
        get_platform()
    assert "Windows 11 only" in info.value.message


def test_no_fake_or_test_switch_ships_in_the_package():
    """No env var, flag or module in src/ can stand in for Hello or the approval window."""
    import keybox

    root = os.path.dirname(keybox.__file__)
    for folder, _, files in os.walk(root):
        for name in files:
            if name.endswith(".py"):
                text = open(os.path.join(folder, name), encoding="utf-8").read()
                assert "FakeHello" not in text and "FakeUI" not in text, name
                assert "KB_ANSWER" not in text and "KEYBOX_FAKE" not in text, name


def test_data_dir_is_localappdata_keybox(monkeypatch):
    import keybox.platform.windows as win

    monkeypatch.setenv("LOCALAPPDATA", "/fake/AppData/Local")
    monkeypatch.delenv("KEYBOX_HOME", raising=False)
    plat = win.WindowsPlatform()
    if sys.platform == "win32":  # Windows' own answer wins over the changed variable, and the window says so
        assert plat.data_dir == win.known_local_appdata() / "KeyBox"
        assert "LOCALAPPDATA was changed" in plat.data_dir_note
    else:
        assert str(plat.data_dir) == "/fake/AppData/Local/KeyBox"
        assert plat.data_dir_note == ""
    monkeypatch.setenv("KEYBOX_HOME", "/tmp/throwaway")
    plat = win.WindowsPlatform()
    assert "Not your normal box" in plat.data_dir_note and "KEYBOX_HOME" in plat.data_dir_note


# --- Windows Hello against stand-in calls ----------------------------------


class Status(enum.IntEnum):
    SUCCESS = 0
    UNKNOWN_ERROR = 1
    NOT_FOUND = 2
    USER_CANCELED = 3


class Op:
    def __init__(self, result, finishes=True, error=None):
        self.result, self.finishes, self.error, self.cancelled = result, finishes, error, False

    def wait(self, timeout):
        assert timeout == hello_mod.HELLO_TIMEOUT
        return calls.AsyncStatus.COMPLETED if self.finishes else calls.AsyncStatus.STARTED

    def get(self):
        if self.error:
            raise self.error
        return self.result

    def cancel(self):
        self.cancelled = True


class Result:
    def __init__(self, status, payload=b"", credential=None):
        self.status, self.result, self.credential = status, memoryview(payload), credential


class Credential:
    def __init__(self, world):
        self.world = world

    def request_sign_for_window_async(self, window, data):
        self.world.calls.append(("sign_for_window", window, bytes(data)))
        if self.world.window_call_raises is not None:
            raise self.world.window_call_raises
        return self.world.next_op(b"SIG:" + bytes(data))

    def request_sign_async(self, data):
        self.world.calls.append(("sign", bytes(data)))
        return self.world.next_op(b"SIG:" + bytes(data))


class World:
    def __init__(self):
        self.calls = []
        self.has_window_api = True  # what Windows answers when asked (ApiInformation)
        self.window_call_raises = None  # make the HWND-taking calls raise this
        self.wait_raises = None  # make the operation fail after it has started
        self.sign_status = Status.SUCCESS
        self.open_status = Status.SUCCESS
        self.create_status = Status.SUCCESS
        self.finishes = True
        self.last_op = None
        self.threads = []

    def next_op(self, payload):
        self.last_op = Op(Result(self.sign_status, payload), self.finishes, self.wait_raises)
        return self.last_op


@pytest.fixture
def winrt(monkeypatch):
    world = World()
    import threading

    class Manager:
        @staticmethod
        def is_supported_async():
            world.threads.append(threading.current_thread().name)
            return Op(True)

        @staticmethod
        def open_async(name):
            world.calls.append(("open", name))
            world.threads.append(threading.current_thread().name)
            return Op(Result(world.open_status, credential=Credential(world)))

        @staticmethod
        def request_create_for_window_async(window, name, option):
            world.calls.append(("create_for_window", window, name, option))
            if world.window_call_raises is not None:
                raise world.window_call_raises
            return Op(Result(world.create_status), world.finishes, world.wait_raises)

        @staticmethod
        def request_create_async(name, option):
            world.calls.append(("create", name, option))
            return Op(Result(world.create_status), world.finishes, world.wait_raises)

    class ApiInformation:
        @staticmethod
        def is_method_present(type_name, method_name):
            world.calls.append(("is_method_present", type_name, method_name))
            return world.has_window_api

    class Option(enum.IntEnum):
        REPLACE_EXISTING = 0
        FAIL_IF_EXISTS = 1

    def module(name, **attrs):
        mod = types.ModuleType(name)
        mod.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, mod)
        return mod

    module("keybox.platform.windows.winrt_hello", KeyCredentialManager=Manager,
           KeyCredentialStatus=Status, KeyCredentialCreationOption=Option)
    monkeypatch.setattr(calls, "ApiInformation", ApiInformation)
    return world


def test_no_test_can_reach_the_real_windows_hello():
    # Loading the module asks Windows nothing; the test is that it can't be loaded.
    with pytest.raises(ImportError):
        importlib.import_module("keybox.platform.windows.winrt_hello")


def test_hello_available(winrt):
    assert hello_mod.WindowsHello().available() is True
    assert winrt.threads == ["keybox-hello"]  # WinRT is never called on the UI thread


def test_hello_unavailable_when_the_calls_cannot_load():
    assert hello_mod.WindowsHello().available() is False  # ImportError inside -> False


def prompts(world):
    """The calls that put a Hello prompt on screen."""
    return [c[0] for c in world.calls if c[0] in ("sign", "sign_for_window", "create", "create_for_window")]


def test_sign_ties_the_prompt_to_our_window(winrt):
    signature = hello_mod.WindowsHello().sign("keybox-abc", b"challenge-bytes", 0x1234)
    assert signature == b"SIG:challenge-bytes" and isinstance(signature, bytes)
    assert ("open", "keybox-abc") in winrt.calls
    assert ("sign_for_window", 0x1234, b"challenge-bytes") in winrt.calls
    assert prompts(winrt) == ["sign_for_window"]


def test_windows_is_asked_which_calls_exist_instead_of_trying_and_retrying(winrt):
    """A build without the HWND calls gets the classic call, and only that one."""
    winrt.has_window_api = False
    assert hello_mod.WindowsHello().sign("keybox-abc", b"c", 0x1234) == b"SIG:c"
    assert prompts(winrt) == ["sign"]
    asked = [c for c in winrt.calls if c[0] == "is_method_present"]
    assert ("is_method_present", "Windows.Security.Credentials.KeyCredential", "RequestSignForWindowAsync") in asked


def test_sign_without_a_window_handle_uses_the_classic_call(winrt):
    hello_mod.WindowsHello().sign("keybox-abc", b"c", None)
    assert prompts(winrt) == ["sign"]


def test_same_challenge_gives_the_same_signature(winrt):
    h = hello_mod.WindowsHello()
    assert h.sign("keybox-abc", b"fixed", 1) == h.sign("keybox-abc", b"fixed", 1)


@pytest.mark.parametrize(
    "field, status, words",
    [
        ("sign_status", Status.USER_CANCELED, "cancelled"),
        ("open_status", Status.NOT_FOUND, "not set up"),
        ("sign_status", Status.UNKNOWN_ERROR, "unknown error"),
    ],
)
def test_sign_statuses_become_hello_errors(winrt, field, status, words):
    setattr(winrt, field, status)
    with pytest.raises(base.HelloError) as info:
        hello_mod.WindowsHello().sign("keybox-abc", b"c", 7)
    assert words in str(info.value)
    assert len(prompts(winrt)) <= 1  # a refusal is final: never a second prompt


def test_sign_times_out_after_60_seconds_and_cancels(winrt):
    winrt.finishes = False
    with pytest.raises(base.HelloError) as info:
        hello_mod.WindowsHello().sign("keybox-abc", b"c", 7)
    assert "60s" in str(info.value) and winrt.last_op.cancelled
    assert prompts(winrt) == ["sign_for_window"]  # no second prompt


@pytest.mark.parametrize(
    "error",
    [
        OSError(-2147467262, "No such interface supported"),
        OSError(-2147023673, "The operation was canceled by the user"),
        RuntimeError("something odd"),
        ValueError("bad value"),
        AttributeError("no such method"),
        TypeError("bad arguments"),
    ],
)
def test_h3_an_error_from_the_window_call_never_leads_to_a_second_prompt(winrt, error):
    """Review H3: no fallback on a general error. v1.0 retried on any Exception."""
    winrt.window_call_raises = error
    with pytest.raises(base.HelloError):
        hello_mod.WindowsHello().sign("keybox-abc", b"c", 0x1234)
    assert prompts(winrt) == ["sign_for_window"]
    winrt.calls.clear()
    with pytest.raises(base.HelloError):
        hello_mod.WindowsHello().enroll("keybox-abc", 0x1234)
    assert prompts(winrt) == ["create_for_window"]


@pytest.mark.parametrize("error", [OSError(-2147023673, "cancelled late"), RuntimeError("odd")])
def test_h3_a_failure_after_the_prompt_started_is_final(winrt, error):
    winrt.wait_raises = error
    with pytest.raises(base.HelloError):
        hello_mod.WindowsHello().sign("keybox-abc", b"c", 0x1234)
    assert prompts(winrt) == ["sign_for_window"]


def test_enroll_creates_or_replaces_the_key_for_our_window(winrt):
    hello_mod.WindowsHello().enroll("keybox-abc", 0x1234)
    assert ("create_for_window", 0x1234, "keybox-abc", 0) in winrt.calls
    assert prompts(winrt) == ["create_for_window"]


def test_enroll_on_an_older_build_and_failure(winrt):
    winrt.has_window_api = False
    hello_mod.WindowsHello().enroll("keybox-abc", 0x1234)
    assert prompts(winrt) == ["create"]
    winrt.create_status = Status.NOT_FOUND
    with pytest.raises(base.HelloError):
        hello_mod.WindowsHello().enroll("keybox-abc", None)


def test_detection_failure_means_the_classic_call_not_a_guess(winrt, monkeypatch):
    def broken(type_name, method_name):
        raise OSError(-2147467259, "Unspecified error")

    monkeypatch.setattr(calls.ApiInformation,
                        "is_method_present", staticmethod(broken))
    assert hello_mod.WindowsHello().sign("keybox-abc", b"c", 0x1234) == b"SIG:c"
    assert prompts(winrt) == ["sign"]


def test_winrt_exceptions_become_hello_errors(winrt, monkeypatch):
    def broken(name):
        raise OSError(-2147023728, "Element not found")

    monkeypatch.setattr(sys.modules["keybox.platform.windows.winrt_hello"].KeyCredentialManager,
                        "open_async", staticmethod(broken))
    with pytest.raises(base.HelloError) as info:
        hello_mod.WindowsHello().sign("keybox-abc", b"c", None)
    assert "OSError" in str(info.value)


def test_sign_when_the_calls_cannot_load_is_a_hello_error():
    with pytest.raises(base.HelloError):
        hello_mod.WindowsHello().sign("keybox-abc", b"c", None)


@pytest.mark.skipif(sys.platform != "win32", reason="asks the real Windows")
def test_the_ctypes_calls_reach_windows():
    """No prompt and no key: only the plumbing Hello uses, against the real Windows."""
    present = calls.ApiInformation.is_method_present
    assert present("Windows.Security.Credentials.KeyCredentialManager", "OpenAsync")
    assert not present("Windows.Security.Credentials.KeyCredentialManager", "NoSuchCall")
    assert str(calls.HString("héllo \U0001f511")) == "héllo \U0001f511"
    with pytest.raises(OSError):
        calls.factory("Windows.No.Such.Class", "997439fe-f681-4a11-b416-c13a47e8ba36")


# --- scheduler ---------------------------------------------------------------


def test_task_xml_has_daily_and_logon_triggers_and_sane_settings():
    text = scheduler.task_xml(r"C:\Program Files\Python312\pythonw.exe", "-I -m keybox check", r"MYPC\sam & co")
    doc = xml.dom.minidom.parseString(text.replace('encoding="UTF-16"', ""))

    def one(tag):
        nodes = doc.getElementsByTagName(tag)
        assert len(nodes) == 1, tag
        return nodes[0].firstChild.data if nodes[0].firstChild else ""

    assert len(doc.getElementsByTagName("CalendarTrigger")) == 1  # daily
    assert len(doc.getElementsByTagName("LogonTrigger")) == 1  # at login
    assert one("DaysInterval") == "1" and one("StartBoundary").endswith("T09:00:00")
    assert one("StartWhenAvailable") == "true"  # catches up after the PC was off
    assert one("DisallowStartIfOnBatteries") == "false" and one("StopIfGoingOnBatteries") == "false"
    assert one("LogonType") == "InteractiveToken" and one("RunLevel") == "LeastPrivilege"  # no admin
    assert one("Command") == r"C:\Program Files\Python312\pythonw.exe"
    assert one("Arguments") == "-I -m keybox check"
    assert [n.firstChild.data for n in doc.getElementsByTagName("UserId")] == [r"MYPC\sam & co"] * 2


def test_install_calls_schtasks_with_a_utf16_xml_file(monkeypatch):
    seen = {}

    def fake_run(cmd, capture_output, text):
        if "/Create" not in cmd:
            return subprocess.CompletedProcess(cmd, 1, "", "")  # no check under the old name
        seen["cmd"] = cmd
        seen["xml"] = open(cmd[cmd.index("/XML") + 1], "rb").read()
        return subprocess.CompletedProcess(cmd, 0, "SUCCESS", "")

    monkeypatch.setattr(scheduler.subprocess, "run", fake_run)
    monkeypatch.setenv("USERDOMAIN", "MYPC")
    monkeypatch.setenv("USERNAME", "sam")
    summary = scheduler.SchtasksScheduler().install()
    assert seen["cmd"][1:4] == ["/Create", "/TN", "KeyBox Check (sam)"] and seen["cmd"][-1] == "/F"
    assert seen["xml"].startswith((b"\xff\xfe", b"\xfe\xff"))
    assert "MYPC\\sam" in seen["xml"].decode("utf-16")
    assert not os.path.exists(seen["cmd"][seen["cmd"].index("/XML") + 1])  # temp file removed
    assert "every day at 09:00 and at login" in summary


@pytest.mark.parametrize("mine", [True, False])
def test_the_check_under_the_old_shared_name_goes_only_when_it_is_yours(monkeypatch, mine):
    ran = []
    program = scheduler.check_command()[0] if mine else r"C:\Users\sam\Programs\KeyBox\venv\Scripts\pythonw.exe"

    def fake_run(cmd, capture_output, text):
        ran.append(cmd[1:4])
        return subprocess.CompletedProcess(cmd, 0, scheduler.task_xml(program, "-I -m keybox check", "MYPC\\ana"), "")

    monkeypatch.setattr(scheduler.subprocess, "run", fake_run)
    monkeypatch.setenv("USERNAME", "sam")
    scheduler.SchtasksScheduler().install()
    assert ran[0] == ["/Create", "/TN", "KeyBox Check (sam)"]
    assert (["/Delete", "/TN", "KeyBox Check"] in ran) is mine


def test_install_failure_is_a_one_line_error_with_a_next_step(monkeypatch):
    monkeypatch.setattr(
        scheduler.subprocess, "run",
        lambda cmd, capture_output, text: subprocess.CompletedProcess(cmd, 1, "", "ERROR: Access is denied.\n"))
    with pytest.raises(errors.KeyboxError) as info:
        scheduler.SchtasksScheduler().install()
    assert "Access is denied" in info.value.message and "keybox check --install" in info.value.next_step


def test_check_command_prefers_windowless_python(tmp_path, monkeypatch):
    (tmp_path / "python.exe").write_text("")
    monkeypatch.setattr(scheduler.sys, "executable", str(tmp_path / "python.exe"))
    assert scheduler.check_command() == (str(tmp_path / "python.exe"), "-I -m keybox check")
    (tmp_path / "pythonw.exe").write_text("")
    assert scheduler.check_command() == (str(tmp_path / "pythonw.exe"), "-I -m keybox check")  # L3


# --- process tree -------------------------------------------------------------


def test_real_process_tree_lists_parents_nearest_first():
    chain = Processes().ancestors()
    assert chain and chain[0].pid == os.getppid()
    assert all(isinstance(p.name, str) and p.name for p in chain)
