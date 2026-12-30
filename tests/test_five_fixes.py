"""The five small fixes (EVAL-FIVE-FIXES.md): one receipt per promise. Fake keys only."""

import json
import shutil
import subprocess
import sys

import pytest
from conftest import FAKE_KEY

from keybox import setupflow
from keybox.core import aitools, guard, migrate
from keybox.core.scrubber import Scrubber, StreamScrubber
from keybox.core.vault import Vault

ADDRESS = "postgres://sam:Fake+Pass/word&9<x>'q@db.example.test/shop"
SLASHED = "wJalrFAKE+K7MDENG/bPxRfiCYFAKEKEY0"
LINES = ("-----BEGIN FAKE KEY-----\nMIIFAKEaaaaaaaaaaaaaaaaaaaa\n"
         "MIIFAKEbbbbbbbbbbbbbbbbbbbb\n-----END FAKE KEY-----")
WEAK, STRONG = ("postgres://sam:hunter2@db.example.test/shop",
                "postgres://sam:q8Zr2LxV7nTe4WcYb9KpM3@db.example.test/shop")
windows = pytest.mark.skipif(sys.platform != "win32", reason="Key Box's window is drawn on Windows")


# --- H: hide the key however a program prints it -------------------------------------------

WAYS = {  # how each writes a JSON text: the signs it swaps, and for what
    "php": ("/", lambda sign: "\\/"),
    "go": ("<>&", lambda sign: f"\\u{ord(sign):04x}"),
    "powershell 5.1": ("<>&'", lambda sign: f"\\u{ord(sign):04x}"),
    ".net": ("<>&+'`", lambda sign: f"\\u{ord(sign):04X}"),
}


@pytest.mark.parametrize("value", [ADDRESS, SLASHED, FAKE_KEY])
@pytest.mark.parametrize("way", WAYS)
def test_h1_json_from_other_languages_is_masked(way, value):
    signs, swap = WAYS[way]
    printed = "".join(swap(c) if c in signs else c for c in value)
    assert Scrubber([value]).scrub_text(f'{{"key":"{printed}"}}') == '{"key":"****"}'


@windows
@pytest.mark.parametrize("value", [ADDRESS, SLASHED])
@pytest.mark.parametrize("program, script", [
    ("powershell", "ConvertTo-Json -Compress @{key=$env:FAKE}"),
    ("pwsh", "[System.Text.Json.JsonSerializer]::Serialize([string]$env:FAKE, [string], "
             "[System.Text.Json.JsonSerializerOptions]::new())"),
])
def test_h1_real_powershell_and_dotnet(program, script, value, monkeypatch):
    if not shutil.which(program):
        pytest.skip(f"{program} isn't on this PC")
    monkeypatch.setenv("FAKE", value)
    printed = subprocess.run([program, "-NoProfile", "-Command", script], capture_output=True, timeout=60).stdout
    assert json.loads(printed) in (value, {"key": value})  # it really printed the key
    assert printed != (value.encode())
    assert Scrubber([value]).scrub(printed).strip() in (b'"****"', b'{"key":"****"}')


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
def test_h2_every_line_of_a_long_key_is_masked_in_utf16(ending):
    printed = LINES.replace("\n", ending).encode("utf-16-le")
    stream = StreamScrubber(Scrubber([LINES]))
    out = b"".join(stream.feed(printed[i:i + 7]) for i in range(0, len(printed), 7)) + stream.flush()
    text = out.decode("utf-16-le")
    assert "FAKE" not in text and text.count("****") == 4


def test_h3_output_without_a_key_is_left_alone():
    plain = b'{"path":"a\\/b","q":"x\\u0026y\\u002B","t":"****"}\r\n' + "caf\u00e9 \u4f60".encode("utf-16-le")
    assert Scrubber([ADDRESS, SLASHED, LINES]).scrub(plain) == plain


# --- E: keep Claude out of every .env ------------------------------------------------------


def test_e3_setup_writes_the_rule_for_the_whole_pc_once_and_undo_takes_it_out(tmp_path):
    home, backup = tmp_path / "home", tmp_path / "backup"
    settings = home / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"permissions": {"deny": ["Read(./mine/**)"]}}')
    before = settings.read_bytes()
    for _ in range(2):
        aitools.connect(home, {"claude-code"}, backup, setupflow.hook_command())
    deny = json.loads(settings.read_text())["permissions"]["deny"]
    assert [rule for rule in deny if ".env" in rule] == ["Read(//**/.env)", "Read(//**/.env.*)"]
    aitools.uninstall(backup, home)
    assert settings.read_bytes() == before


# --- P: know a password when you see one ---------------------------------------------------


def watched(box, name):
    return name in json.loads(Vault(box.dir).paths.guard.read_text())["hashes"]


def add(box, name, value):
    box.plat.ui.secrets.append(value)
    code, out, err = box.cli("add", name)
    assert code == 0, out + err
    return Vault(box.dir).load_meta().entries[name].kind


@pytest.mark.parametrize("kind", ["other", "db_url", "api_key", "token"])
def test_p1_a_weak_database_password_is_never_fingerprinted(kind):
    assert not guard.indexable(kind, WEAK)


def test_p1_p2_adding_without_a_kind_leaves_no_fingerprint(box):
    add(box, "SHOP_DATABASE", WEAK)
    assert add(box, "ADMIN_PASSWORD", "MyDogSpotWasBornIn2019!") == "password"
    assert not watched(box, "SHOP_DATABASE") and not watched(box, "ADMIN_PASSWORD")


def test_p3_strong_ones_and_lookalike_names_are_still_watched(box):
    add(box, "SHOP_DATABASE", STRONG)
    assert add(box, "COMPASS_API_KEY", FAKE_KEY) != "password"
    assert watched(box, "SHOP_DATABASE") and watched(box, "COMPASS_API_KEY")
    names = {"SECURITY_CODE": "other", "MONGODB_URI": "db_url", "MONGOURI": "db_url", "DATABASE_URL": "db_url",
             "PGPASSWORD": "password", "DBPASS": "password", "MYSQL_PWD": "password", "SMTP_PASS": "password",
             "BYPASS_TOKEN": "token", "PASSPORT_SECRET": "api_key"}
    assert {name: migrate.guess_kind(name, "x" * 20) for name in names} == names


# --- C: clear every paste -------------------------------------------------------------------

FIRST, SECOND = "another-service-FAKE-0123456789abcdef", FAKE_KEY  # the first gets "that doesn't look right"


def paste_twice(monkeypatch, leave, removes=lambda value: True):
    """Two pastes in the real window; every clipboard call is a stand-in."""
    from keybox.core import services
    from keybox.core.keychange import ADD, KeyJob, Outcome
    from keybox.platform.base import ApprovalRequest, KeyAsk, KeyResult
    from keybox.platform.windows import approval, cliphistory, dialogs, keywindow

    pastes, taken, seen = [FIRST, SECOND], [], {}
    monkeypatch.setattr(keywindow, "read_clipboard", lambda root: pastes.pop(0))  # never the real one
    monkeypatch.setattr(keywindow, "clear_clipboard", lambda root: True)
    monkeypatch.setattr(keywindow, "clipboard_history", lambda: (True, False))
    monkeypatch.setattr(keywindow, "hide_from_capture", lambda root: True)
    monkeypatch.setattr(approval, "idle_seconds", lambda: None)
    monkeypatch.setattr(cliphistory, "remove_from_history", lambda value: taken.append(value) or removes(value))
    request = ApprovalRequest(agent="Claude Code", agent_detail="claude.exe (pid 1)",
                              keys=(KeyAsk("OPENAI_API_KEY", False),), command="keybox add OPENAI_API_KEY",
                              folder=r"C:\code\app", action="add OPENAI_API_KEY to the box")

    def hook(kind, parts):
        root = parts["root"]
        root.after(200, parts["paste"])
        root.after(400, parts["paste"])
        root.after(500, parts["go_on"])
        if leave:
            root.after(600, lambda: parts["finish"](KeyResult("denied")))
        root.after(2600, lambda: seen.__setitem__("line", parts["line"].get()))
        root.after(4500, lambda: parts["finish"](KeyResult("denied")))

    monkeypatch.setattr(dialogs, "_test_hook", hook, raising=False)
    keywindow.change_key(KeyJob(ADD, "OPENAI_API_KEY", services.get("openai"), request), lambda hwnd: b"fake",
                         lambda value, signed: Outcome(True, True, "Saved. It works."), mode="light")
    assert not pastes  # both really happened
    return taken, seen.get("line", "")


@windows
def test_c1_both_pastes_leave_the_history_after_a_save(monkeypatch):
    taken, line = paste_twice(monkeypatch, leave=False)
    assert sorted(taken) == [FIRST, SECOND] and "Saved" in line and "Windows+V" not in line


@windows
def test_c2_both_pastes_leave_the_history_when_you_leave(monkeypatch):
    assert sorted(paste_twice(monkeypatch, leave=True)[0]) == [FIRST, SECOND]


@windows
@pytest.mark.parametrize("stuck", [FIRST, SECOND])
def test_c3_one_that_could_not_be_cleared_is_said(monkeypatch, stuck):
    taken, line = paste_twice(monkeypatch, leave=False, removes=lambda value: value != stuck)
    assert sorted(taken) == [FIRST, SECOND] and "Windows+V" in line


# --- S: block screenshots of the typing window ----------------------------------------------


@windows
def test_s1_windows_leaves_the_typing_window_out_of_screenshots(monkeypatch):
    import ctypes

    from keybox.platform.windows import dialogs, keywindow

    seen = ctypes.c_uint(0)

    def hook(kind, parts):
        get = ctypes.windll.user32.GetWindowDisplayAffinity
        get.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        assert get(dialogs._hwnd(parts["root"]), ctypes.byref(seen))
        parts["root"].after(50, parts["cancel"])

    monkeypatch.setattr(dialogs, "_test_hook", hook, raising=False)
    dialogs.TkUI().ask_secret("Key Box", "Value for X", initial=FAKE_KEY)
    assert seen.value == keywindow.WDA_EXCLUDEFROMCAPTURE
