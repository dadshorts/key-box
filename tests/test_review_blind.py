"""The blind review (22 Dec): the seven findings fixed before going public."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import FAKE_KEY
from fakes import CLAUDE_CHAIN
from test_cli_guard import git, repo  # noqa: F401
from test_install_script import INSTALL, ROOT, UNINSTALL, code_lines, needs_pwsh, pwsh

from keybox.core import moment, online
from keybox.core import settings as settings_mod
from keybox.core.vault import Vault

PY = sys.executable
OTHER_KEY = FAKE_KEY[::-1]


@pytest.fixture
def shop(box, tmp_path, monkeypatch):
    """A project where OPENAI_API_KEY and this Python have met, so a run is an everyday one."""
    folder = tmp_path / "shop"
    folder.mkdir()
    monkeypatch.chdir(folder)
    Path(".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    box.add("OPENAI_API_KEY", FAKE_KEY)
    assert box.cli("run", "--", PY, "-c", "pass")[0] == 0
    return box


# --- F-02: the installer leaves your own python, pip and PATH alone -------------------

OLD_BIN = r"C:\Users\sam\AppData\Local\Programs\KeyBox\venv\Scripts"
NEW_BIN = r"C:\Users\sam\AppData\Local\Programs\KeyBox\bin"
# A stand-in for the registry key, so no test ever touches the real one.
FAKE_REGISTRY = """
function New-FakeKey($Text, $Kind) {
    $key = New-Object PSObject -Property @{ Text = $Text; Kind = $Kind; Writes = 0; Raw = $true }
    $key | Add-Member ScriptMethod GetValueNames { if ($null -eq $this.Text) { @() } else { @('PATH') } }
    $key | Add-Member ScriptMethod GetValueKind { param($n) $this.Kind }
    $key | Add-Member ScriptMethod GetValue { param($n, $default, $options)
        if ([string]$options -ne 'DoNotExpandEnvironmentNames') { $this.Raw = $false }
        if ($null -eq $this.Text) { $default } else { $this.Text } }
    $key | Add-Member ScriptMethod SetValue { param($n, $text, $kind) $this.Text = $text; $this.Kind = $kind; $this.Writes++ }
    return $key
}
function Show($key) { [ordered]@{ text = $key.Text; kind = [string]$key.Kind; writes = $key.Writes; raw = $key.Raw } | ConvertTo-Json -Compress }
"""


def on_fake_registry(script, text, kind, action):
    value = "$null" if text is None else f"'{text}'"
    done = pwsh(f"{FAKE_REGISTRY}; . '{script}'; $key = New-FakeKey {value} '{kind}'; $null = {action}; Show $key")
    assert done.returncode == 0 and done.stdout.strip(), done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


@needs_pwsh
@pytest.mark.parametrize("text,kind,after,writes", [
    (r"%USERPROFILE%\bin;C:\Tools", "ExpandString", NEW_BIN + r";%USERPROFILE%\bin;C:\Tools", 1),
    (rf"{OLD_BIN};C:\Tools", "String", NEW_BIN + r";C:\Tools", 1),  # an update takes the old entry out
    (rf"C:\Tools;{NEW_BIN}\;%X%", "ExpandString", rf"C:\Tools;{NEW_BIN}\;%X%", 0),  # nothing to do, nothing written
    (None, "", NEW_BIN, 1),
], ids=["fresh", "update", "again", "no PATH yet"])
def test_the_installer_adds_one_entry_and_keeps_the_rest_of_path_as_it_was(text, kind, after, writes):
    got = on_fake_registry(INSTALL, text, kind, f"Update-UserPath $key '{NEW_BIN}' '{OLD_BIN}'")
    assert got == {"text": after, "kind": kind or "ExpandString", "writes": writes, "raw": True}


@needs_pwsh
def test_the_uninstaller_takes_both_entries_out_and_keeps_the_rest_as_it_was():
    text = rf"{NEW_BIN};%USERPROFILE%\bin;{OLD_BIN};C:\Tools"
    got = on_fake_registry(UNINSTALL, text, "ExpandString", f"Remove-FromUserPath $key @('{NEW_BIN}', '{OLD_BIN}')")
    assert got == {"text": r"%USERPROFILE%\bin;C:\Tools", "kind": "ExpandString", "writes": 1, "raw": True}
    same = on_fake_registry(UNINSTALL, r"C:\Tools", "String", f"Remove-FromUserPath $key @('{NEW_BIN}', '{OLD_BIN}')")
    assert same == {"text": r"C:\Tools", "kind": "String", "writes": 0, "raw": True}


def test_the_folder_on_path_holds_only_the_keybox_command():
    code = "\n".join(code_lines(INSTALL))
    assert '$Bin = Join-Path $InstallRoot "bin"' in code and '$Shim = Join-Path $Bin "keybox.cmd"' in code
    assert set(re.findall(r"Join-Path \$Bin (\S+)\)?", code)) == {'"keybox.cmd"'}


@pytest.mark.skipif(sys.platform != "win32", reason="a .cmd file needs Windows")
@needs_pwsh
def test_the_command_starts_key_boxs_python_and_brings_no_python_of_its_own(tmp_path):
    program = tmp_path / "Key Box program"
    scripts, packages, on_path = program / "venv" / "Scripts", program / "venv" / "Lib" / "site-packages", program / "bin"
    for folder in (scripts, packages, on_path):
        folder.mkdir(parents=True)
    assert pwsh(f". '{INSTALL}'; [IO.File]::WriteAllText('{on_path / 'keybox.cmd'}', (Get-ShimText))").returncode == 0
    base = Path(sys.base_prefix) / "Lib" / "venv" / "scripts" / "nt" / "venvlauncher.exe"
    shutil.copy(base if base.exists() else sys.executable, scripts / "python.exe")
    (program / "venv" / "pyvenv.cfg").write_text(f"home = {sys.base_prefix}\n")
    (packages / "here.pth").write_text("\n".join([str(ROOT / "src"), *(p for p in sys.path if "site-packages" in p)]))
    env = {**os.environ, "PATH": f"{on_path};{os.environ['PATH']}"}
    done = subprocess.run("keybox --version", shell=True, capture_output=True, text=True, timeout=60, env=env)
    assert done.returncode == 0 and done.stdout.startswith("keybox 1."), done.stdout + done.stderr
    assert shutil.which("keybox", path=str(on_path)) and [f.name for f in on_path.iterdir()] == ["keybox.cmd"]


# --- F-03: a .env line can't quietly aim a key at a setting that loads code ------------


def test_a_key_aimed_at_a_code_loading_setting_is_said_in_the_window(shop):
    shop.cli("run", "--", PY, "-c", "pass")
    assert not moment.decide(shop.plat.ui.requests[-1]).odd  # the everyday line is everyday
    Path(".env").write_text("NODE_OPTIONS=keybox:OPENAI_API_KEY\n")
    assert shop.cli("run", "--", PY, "-c", "pass")[0] == 0
    asked = shop.plat.ui.requests[-1]
    assert any("NODE_OPTIONS" in line and "load other code" in line for line in moment.decide(asked).careful)


# --- F-04: restore never switches a protection off --------------------------------------


def settings_blob(box, name="vault.kbx"):
    return json.loads((box.dir / name).read_text()).get("settings")


def test_restore_keeps_the_settings_as_they_are_now(shop):
    assert shop.cli("setting", "pause-ai-browser", "off")[0] == 0
    assert shop.cli("setting", "pause-ai-browser", "on")[0] == 0
    now = settings_blob(shop)
    assert now != settings_blob(shop, "vault.kbx.bak")
    assert shop.cli("restore")[0] == 0
    assert settings_blob(shop) == now
    assert "settings" not in shop.plat.ui.confirms[-1]


def test_restore_over_a_damaged_box_leaves_the_protections_on(shop):
    assert shop.cli("setting", "pause-ai-browser", "off")[0] == 0
    shop.add("SECOND_API_KEY", OTHER_KEY)  # so the backup holds the "off"
    assert settings_blob(shop, "vault.kbx.bak")
    (shop.dir / "vault.kbx").write_text("garbage")
    assert shop.cli("restore")[0] == 0
    assert settings_blob(shop) is None
    Path(".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")  # `add` had put the second key's line in it
    assert shop.cli("run", "--", PY, "-c", "pass")[0] == 0  # and the box still works


# --- F-05: a key in a UTF-16 file, and git's diff.relative ------------------------------


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be"])
@pytest.mark.parametrize("text", ["OPENAI_API_KEY={}\r\nother=1\r\n", "first\r\n{}\r\n", "{}"])
def test_a_key_in_a_utf16_file_stops_the_commit(repo, box, encoding, text):  # noqa: F811
    (repo / "made-by-powershell.txt").write_bytes(text.format(FAKE_KEY).encode(encoding))
    git(repo, "add", "-A")
    code, _, err = box.cli("guard", "scan")
    assert code == 1 and "made-by-powershell.txt" in err and FAKE_KEY not in err


def test_a_utf16_file_without_a_key_goes_through(repo, box):  # noqa: F811
    (repo / "notes.txt").write_bytes("nothing to see here\r\n".encode("utf-16"))
    git(repo, "add", "-A")
    assert box.cli("guard", "scan")[0] == 0


@pytest.mark.parametrize("history", [False, True], ids=["scan", "history"])
def test_diff_relative_does_not_hide_files_outside_the_folder(repo, box, monkeypatch, history):  # noqa: F811
    git(repo, "config", "diff.relative", "true")
    (repo / "sub").mkdir()
    (repo / "root.txt").write_text(FAKE_KEY + "\n")
    (repo / f"{FAKE_KEY}.txt").write_text("x\n")
    git(repo, "add", "-A")
    if history:
        git(repo, "commit", "--no-verify", "-m", "x")
    monkeypatch.chdir(repo / "sub")
    code, out, err = box.cli("guard", "history" if history else "scan")
    assert code == 1 and "root.txt" in out + err and "a file with a key in its name" in out + err or "name of a file" in err


# --- F-07: a key inside a test address stays out of the log ----------------------------


@pytest.mark.parametrize("inside", ["another watched key", "the key being tested"])
def test_a_key_in_a_test_address_is_not_logged(box, monkeypatch, inside):
    password = "MySuperSecretPass123!"
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.add("SOME_PASSWORD", password, "--kind", "password")
    monkeypatch.setattr(online, "check_test", lambda *a, **k: None)
    monkeypatch.setattr(online, "check_unknown", lambda *a, **k: online.WORKED)
    value = FAKE_KEY if inside == "another watched key" else password
    code, _, err = box.cli("test", "SOME_PASSWORD", "--address", f"https://example.test/c?x={value}", "--header", "X-Key")
    assert code == 0, err
    log = (box.dir / "audit.log").read_text()
    assert value not in log and log.count("https://example.test/c?x=****") == 2


# --- F-15: a forgotten key's fingerprint goes from the backup too ----------------------


def test_a_forgotten_key_leaves_no_fingerprint_in_the_backup(box):
    box.add("SOME_API_KEY", FAKE_KEY)
    assert "SOME_API_KEY" in Vault(box.dir).load_guard()["hashes"]
    assert box.cli("remove", "SOME_API_KEY", "--forget")[0] == 0
    assert "SOME_API_KEY" not in (box.dir / "guard.idx.bak").read_text()


def test_a_removed_key_that_restore_can_bring_back_keeps_its_fingerprint(tmp_path, box):
    box.add("SOME_API_KEY", FAKE_KEY)
    vault = Vault(box.dir)
    vault.remove("SOME_API_KEY")
    vault.restore()
    assert "SOME_API_KEY" in vault.load_meta().entries and "SOME_API_KEY" in vault.load_guard()["hashes"]


# --- F-18: a second env file may override the first -------------------------------------


def test_a_second_env_file_may_give_the_same_name_another_key(shop, tmp_path):
    shop.add("SECOND_API_KEY", OTHER_KEY)
    for file, key in (("a.env", "OPENAI_API_KEY"), ("b.env", "SECOND_API_KEY")):
        (tmp_path / file).write_text(f"SHARED=keybox:{key}\n")
    show = "import os, hashlib; print(hashlib.sha256(os.environ['SHARED'].encode()).hexdigest())"
    code, out, err = shop.cli("run", "--env-file", str(tmp_path / "a.env"), "--env-file", str(tmp_path / "b.env"),
                              "--", PY, "-c", show)
    assert code == 0, err
    asked = shop.plat.ui.requests[-1]
    assert [ask.name for ask in asked.keys] == ["SECOND_API_KEY"]  # only the winner is asked for
