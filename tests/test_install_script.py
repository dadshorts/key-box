"""install.ps1 / scripts/uninstall.ps1 (v1.2), as far as they can be checked off Windows.

The scripts are written for Windows PowerShell 5.1. Here they are parsed and
rehearsed with PowerShell 7 on Linux: the venv, the pip install, finding and
removing an old copy, running twice, and never touching the vault. The two
Windows-only steps (writing the user PATH, the scheduled task) cannot run
here; the PATH text logic is tested on its own.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import venv
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INSTALL = ROOT / "install.ps1"
UNINSTALL = ROOT / "scripts" / "uninstall.ps1"
WRAPPER = ROOT / "install.cmd"
ACCEPTANCE = ROOT / "scripts" / "acceptance_windows.ps1"

needs_pwsh = pytest.mark.skipif(shutil.which("pwsh") is None, reason="needs pwsh")
off_windows = pytest.mark.skipif(sys.platform == "win32", reason="rehearsal is for Linux; never run against a real PC")


def pwsh(command, **kwargs):
    return subprocess.run(["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
                          capture_output=True, text=True, timeout=600, **kwargs)


def run_script(script, *args, env=None, cwd=None):
    done = subprocess.run(["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(script), *args],
                          capture_output=True, text=True, timeout=600, env=env, cwd=cwd)
    return done.returncode, re.sub(r"\x1b\[[0-9;]*m", "", done.stdout + done.stderr)


def code_lines(path):
    """The script without its comments (so a comment may explain what is NOT done)."""
    text = re.sub(r"<#.*?#>", "", path.read_text(encoding="ascii"), flags=re.S)
    return [line for line in text.splitlines() if not line.strip().startswith("#")]


# --- the files themselves -------------------------------------------------------


@pytest.mark.parametrize("path", [INSTALL, UNINSTALL, WRAPPER, ACCEPTANCE], ids=lambda p: p.name)
def test_windows_scripts_are_plain_ascii_with_windows_line_ends(path):
    raw = path.read_bytes()
    assert raw.isascii()  # Windows PowerShell 5.1 misreads UTF-8 without a BOM
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")


@needs_pwsh
@pytest.mark.parametrize("path", [INSTALL, UNINSTALL, ACCEPTANCE], ids=lambda p: p.name)
def test_powershell_parses_the_script_without_errors(path):
    done = pwsh("$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile("
                f"'{path}',[ref]$t,[ref]$e); $e.Count; $e | ForEach-Object {{ $_.ToString() }}")
    assert done.stdout.strip() == "0", done.stdout


@pytest.mark.parametrize("path", [INSTALL, UNINSTALL], ids=lambda p: p.name)
def test_scripts_avoid_what_windows_powershell_5_1_does_not_have(path):
    code = "\n".join(code_lines(path))
    for newer in ("??", "?.", "&&", "||", "$IsWindows", "$IsLinux", "-AsHashtable", "ForEach-Object -Parallel",
                  "Join-String", "$PSStyle"):
        assert newer not in code, newer
    assert not re.search(r"\?\s*[^:\s]+\s*:", code)  # no ternary


def test_installer_changes_only_the_user_path_and_never_with_setx():
    code = "\n".join(code_lines(INSTALL))
    assert "setx" not in code.lower()
    # PATH itself is written in one place, raw (test_review_blind.py runs it on a stand-in key)
    assert re.findall(r"\.SetValue\([^\n]*", code) == ['.SetValue("Path", $new, $kind)']
    assert re.findall(r"OpenSubKey\([^\n]*?\)", code) == ['OpenSubKey("Environment", $true)']
    assert re.findall(r"SetEnvironmentVariable\(([^\n]*)\)", code) == ['"KEYBOX_PATH_CHANGED", $null, "User"']
    assert '"Machine"' not in code and "HKLM" not in code and "LocalMachine" not in code


def test_installer_never_writes_to_or_deletes_from_the_vault_folder():
    code = "\n".join(code_lines(INSTALL))
    for verb in ("Remove-Item", "Set-Content", "Out-File", "Add-Content", "Move-Item", "Copy-Item", "New-Item"):
        assert verb not in code, verb
    assert code.count("$VaultDir") >= 3
    for line in code.splitlines():  # the vault folder is only looked at and named
        if "$VaultDir" in line:
            assert any(word in line for word in ("Test-Path", "Say", "Join-Path", "$VaultDir = ", "IsNullOrEmpty", "-ne \"\"")), line


def test_uninstaller_removes_only_the_program_folder_and_says_the_vault_stays():
    code = "\n".join(code_lines(UNINSTALL))
    assert re.findall(r"Remove-Item[^\n]*", code) == ["Remove-Item -LiteralPath $InstallRoot -Recurse -Force"]
    assert "It does NOT remove your keys" in code and "Your keys were NOT removed" in code
    assert "Test-LooksLikeVault $InstallRoot" in code
    assert "setx" not in code.lower() and '"Machine"' not in code


def test_double_click_wrapper_runs_the_installer_and_catches_running_from_the_zip():
    text = WRAPPER.read_text(encoding="ascii")
    assert 'if not exist "%~dp0install.ps1"' in text and "Extract All" in text
    assert 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"' in text


# --- PATH text logic ------------------------------------------------------------


@needs_pwsh
def test_path_entry_is_added_once_at_the_front_and_never_twice():
    bin_dir = r"C:\Users\sam\AppData\Local\Programs\KeyBox\venv\Scripts"
    old = r"C:\Users\sam\AppData\Roaming\Python\Python313\Scripts;C:\Tools"
    cases = {
        "fresh": old,
        "empty": "",
        "present": old + ";" + bin_dir,
        "present_other_case_and_slash": old + ";" + bin_dir.upper() + "\\",
        "present_quoted": '"' + bin_dir + '";' + old,
    }
    script = f". '{INSTALL}'; $r = @{{}}; "
    for name, current in cases.items():
        script += f"$r['{name}'] = (Add-PathEntry '{current}' '{bin_dir}'); "
    script += "$r | ConvertTo-Json"
    got = json.loads(pwsh(script).stdout)
    assert got["fresh"] == bin_dir + ";" + old  # in front, so it wins over the old pip copy
    assert got["empty"] == bin_dir
    for name in ("present", "present_other_case_and_slash", "present_quoted"):
        assert got[name] == cases[name], name  # untouched: no duplicate entry
    again = pwsh(f". '{INSTALL}'; Add-PathEntry (Add-PathEntry '{old}' '{bin_dir}') '{bin_dir}'").stdout.strip()
    assert again == got["fresh"]


@needs_pwsh
def test_uninstall_takes_out_only_its_own_path_entry():
    bin_dir = r"C:\Users\sam\AppData\Local\Programs\KeyBox\venv\Scripts"
    current = rf"C:\A;{bin_dir}\;C:\B;{bin_dir.lower()}"
    done = pwsh(f". '{UNINSTALL}'; Remove-PathEntry '{current}' '{bin_dir}'; Remove-PathEntry 'C:\\A;C:\\B' '{bin_dir}'")
    assert done.stdout.split() == [r"C:\A;C:\B", r"C:\A;C:\B"]


@needs_pwsh
def test_python_version_gate():
    done = pwsh(f". '{INSTALL}'; (Test-PythonNewEnough '3.11'), (Test-PythonNewEnough '3.12'), "
                "(Test-PythonNewEnough '3.13'), (Test-PythonNewEnough '4.0') -join ','")
    assert done.stdout.strip() == "False,True,True,True"


@needs_pwsh
def test_a_python_key_box_cannot_use_is_named_not_tried():
    """The Store's Python keeps what it writes in AppData in a folder of its own, and
    the parts Key Box needs have no 32-bit build: both ended in a dead end before."""
    ask = "Get-PythonProblem @{{Version='{}'; Store=${}; Bits32=${}}}"
    done = pwsh(f". '{INSTALL}'; " + "; ".join(
        f"'[' + ({ask.format(*case)}) + ']'"
        for case in (("3.13", "false", "false"), ("3.13", "true", "false"), ("3.13", "false", "true"),
                     ("3.11", "false", "false"))))
    fine, store, bits, old = done.stdout.strip().splitlines()
    assert fine == "[]" and "Microsoft Store" in store and "32-bit" in bits and "3.11 is too old" in old


@needs_pwsh
@off_windows
def test_a_python_in_a_folder_with_an_accent_and_a_space_is_found(tmp_path):
    folder = tmp_path / "Zo\u00eb Stranger"
    venv.create(folder, with_pip=False)
    script = tmp_path / "ask.ps1"
    script.write_text(f". '{INSTALL}'\n$i = Get-PythonInfo '{folder}/bin/python' @()\nTest-Path $i.Exe\n$i.Store\n$i.Bits32\n",
                      encoding="utf-8-sig")
    done = subprocess.run(["pwsh", "-NoProfile", "-File", str(script)], capture_output=True, text=True)
    assert done.stdout.split() == ["True", "False", "False"], done.stdout + done.stderr


@needs_pwsh
@off_windows
def test_the_install_managers_own_progress_does_not_hide_the_python(tmp_path):
    """python.org's `py` prints what it downloads before the first Python answers."""
    chatty = tmp_path / "py"
    chatty.write_text(f'#!/bin/sh\necho "Installing Python 3.13."\necho "[####]"\nexec "{sys.executable}" "$@"\n')
    chatty.chmod(0o755)
    done = pwsh(f". '{INSTALL}'; $i = Get-PythonInfo '{chatty}' @(); Test-Path $i.Exe; $i.Version")
    assert done.stdout.split() == ["True", "%d.%d" % sys.version_info[:2]], done.stdout + done.stderr


# --- rehearsals -----------------------------------------------------------------


def tree_digest(folder):
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def fake_vault(folder):
    folder.mkdir(parents=True)
    (folder / "meta.json").write_text('{"version": 1, "vault_id": "FAKE", "entries": {}}')
    (folder / "vault.kbx").write_text('{"FAKE": "not a real vault"}')
    (folder / "guard.idx").write_text('{"salt": "", "hashes": {}}')
    (folder / "audit.log").write_text("")
    return folder


def old_python_with_keybox_1_1(folder):
    """A Python that has an old pip-installed keybox, like the owner's `pip install --user`."""
    venv.create(folder, with_pip=True)
    python = folder / "bin" / "python"
    site = Path(subprocess.run([str(python), "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"],
                               capture_output=True, text=True, check=True).stdout.strip())
    (site / "keybox").mkdir()
    (site / "keybox" / "__init__.py").write_text('__version__ = "1.1.0"\n')
    info = site / "keybox-1.1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: keybox\nVersion: 1.1.0\n")
    (info / "INSTALLER").write_text("pip\n")
    (info / "RECORD").write_text("keybox/__init__.py,,\nkeybox-1.1.0.dist-info/METADATA,,\n"
                                 "keybox-1.1.0.dist-info/INSTALLER,,\nkeybox-1.1.0.dist-info/RECORD,,\n")
    return python, site


@needs_pwsh
@off_windows
def test_installer_stops_with_a_next_step_when_run_from_inside_the_zip(tmp_path):
    shutil.copy(INSTALL, tmp_path / "install.ps1")  # the script alone, as Explorer extracts it
    code, output = run_script(tmp_path / "install.ps1", "-InstallRoot", str(tmp_path / "prog"))
    assert code == 1 and "STOPPED:" in output and "Extract All" in output
    assert not (tmp_path / "prog").exists()


@needs_pwsh
@off_windows
def test_uninstaller_refuses_a_folder_that_holds_a_vault(tmp_path):
    vault = fake_vault(tmp_path / "KeyBox")
    before = tree_digest(vault)
    code, output = run_script(UNINSTALL, "-Yes", "-InstallRoot", str(vault))
    assert code == 1 and "never deletes a vault" in output
    assert tree_digest(vault) == before


@needs_pwsh
@off_windows
@pytest.mark.skipif(os.environ.get("KEYBOX_SKIP_NETWORK_TESTS") == "1", reason="needs pip downloads")
def test_install_upgrade_and_uninstall_rehearsal_never_touches_the_vault(tmp_path):
    # the source tree is copied, as if unzipped, so pip's build files stay out of the repo
    source = tmp_path / "keybox"
    shutil.copytree(ROOT, source, ignore=shutil.ignore_patterns(
        "__pycache__", ".pytest_cache", "*.egg-info", "build", ".git", ".mypy_cache"))
    program = tmp_path / "Programs" / "KeyBox"
    vault = fake_vault(tmp_path / "KeyBox")
    before = tree_digest(vault)
    old_python, old_site = old_python_with_keybox_1_1(tmp_path / "oldpy")
    env = dict(os.environ, KEYBOX_HOME=str(vault))

    # 1. first run: fresh install, old copy found and kept
    code, first = run_script(source / "install.ps1", "-InstallRoot", str(program),
                             "-Python", str(old_python), "-KeepOld", env=env, cwd=tmp_path)
    if code != 0 and re.search(r"connection|network|proxy|timed out|No matching distribution", first, re.I):
        pytest.skip("pip could not download packages here")
    assert code == 0, first
    steps = re.findall(r"^Step (\d): ", first, re.M)
    assert steps == ["1", "2", "3", "4", "5", "6"]
    version = (source / "pyproject.toml").read_text().split('version = "')[1].split('"')[0]
    assert f"Installed: keybox {version}" in first and f"DONE. Key Box {version} is installed." in first
    keybox = program / "venv" / "bin" / "keybox"
    assert subprocess.run([str(keybox), "--version"], capture_output=True, text=True).stdout.strip() == f"keybox {version}"
    # the private venv got the exact, tested versions from constraints.txt
    frozen = subprocess.run([str(program / "venv" / "bin" / "python"), "-m", "pip", "freeze"],
                            capture_output=True, text=True).stdout
    assert "cryptography==51.0.1" in frozen and "psutil==7.2.2" in frozen
    # the old copy: found, explained, kept, with the exact command to remove it later
    assert "Found Key Box 1.1.0 in:" in first and "Why remove it" in first and "Kept." in first
    assert f'& "{old_python}" -m pip uninstall keybox' in first
    assert (old_site / "keybox" / "__init__.py").exists()
    # the vault: named, not touched; this is Linux, so the two re-point steps fail
    # and each prints its exact one-line fix
    assert f"Your keys were not touched: {vault}" in first
    assert "Daily check NOT updated" in first and "keybox check --install" in first
    assert 'cd "<that repo>"; keybox guard install' in first
    assert first.rstrip().endswith("keybox list")  # the very next command is the last line
    assert tree_digest(vault) == before

    # 2. second run: it is also the upgrader, and now removes the old copy
    code, second = run_script(source / "install.ps1", "-InstallRoot", str(program),
                              "-Python", str(old_python), "-RemoveOld", env=env, cwd=tmp_path)
    assert code == 0, second
    assert "Already there, keeping it" in second and f"Installed: keybox {version}" in second
    assert "Removed the old copy." in second and not (old_site / "keybox").exists()
    assert tree_digest(vault) == before

    # 3. third run: nothing old is left
    code, third = run_script(source / "install.ps1", "-InstallRoot", str(program),
                             "-Python", str(old_python), env=env, cwd=tmp_path)
    assert code == 0 and "None found." in third

    # 4. a broken venv is rebuilt, not trusted
    (program / "venv" / "bin" / "python").unlink()
    code, fourth = run_script(source / "install.ps1", "-InstallRoot", str(program),
                              "-Python", str(old_python), env=env, cwd=tmp_path)
    assert code == 0 and "Created:" in fourth, fourth

    # 5. uninstall: the program goes, the vault stays, and it says so
    # (its Python can't run Key Box on Linux, so the settings step is the "already gone" one;
    # test_repair8 covers a refused one)
    (program / "venv" / "bin" / "python").unlink()
    code, removed = run_script(source / "scripts" / "uninstall.ps1", "-Yes", "-InstallRoot", str(program), env=env)
    assert code == 0, removed
    assert not program.exists()
    assert "Your keys were NOT removed" in removed and "It does NOT remove your keys" in removed
    assert tree_digest(vault) == before
    code, again = run_script(source / "scripts" / "uninstall.ps1", "-Yes", "-InstallRoot", str(program), env=env)
    assert code == 0 and "It was already gone." in again


# --- v1.2.1: Smart App Control blocks pip's keybox.exe; `keybox` is a .cmd -------


@needs_pwsh
def test_v121_the_keybox_command_is_a_one_line_cmd_that_starts_its_own_python():
    done = pwsh(f". '{INSTALL}'; (Get-ShimText).TrimEnd(); (Get-ShimText).EndsWith(\"`r`n\")")
    assert done.stdout.split("\n")[:2] == ['@"%~dp0..\\venv\\Scripts\\python.exe" -I -m keybox %*', "True"]
    # %~dp0 = the shim's own folder: not LOCALAPPDATA or any variable a program could change.
    # -I = nothing in the current project, or in PYTHONPATH, can be loaded instead.


GIT_BASH = Path(os.environ.get("ProgramFiles", "")) / "Git" / "bin" / "bash.exe"


@pytest.mark.skipif(sys.platform != "win32" or not GIT_BASH.is_file(), reason="needs Git Bash on Windows")
@needs_pwsh
def test_the_installed_command_starts_from_git_bash_as_keybox_cmd(tmp_path):
    # a small private Python folder like the one the installer makes; -I means
    # it can't be told where Key Box is through the environment
    scripts, packages, on_path = (tmp_path / "venv" / "Scripts", tmp_path / "venv" / "Lib" / "site-packages",
                                  tmp_path / "bin")
    for folder in (scripts, packages, on_path):
        folder.mkdir(parents=True)
    made = pwsh(f". '{INSTALL}'; [System.IO.File]::WriteAllText('{on_path / 'keybox.cmd'}', (Get-ShimText))")
    assert made.returncode == 0, made.stderr
    shutil.copy(sys.executable, scripts / "python.exe")
    (tmp_path / "venv" / "pyvenv.cfg").write_text(f"home = {sys.base_prefix}\n")
    (packages / "here.pth").write_text("\n".join([str(ROOT / "src"), *(p for p in sys.path if "site-packages" in p)]))
    # without the keybox.exe that `pip install -e .` (the README's way to run these tests) puts on PATH
    others = [p for p in os.environ["PATH"].split(";") if p and not (Path(p) / "keybox.exe").exists()]
    env = {**os.environ, "PATH": ";".join([str(on_path), *others])}

    def bash(line):
        return subprocess.run([str(GIT_BASH), "-c", line], capture_output=True, text=True, timeout=60, env=env)

    done = bash("command -v keybox.cmd; keybox.cmd --version")
    assert done.returncode == 0 and "keybox 1." in done.stdout, done.stdout + done.stderr
    assert bash("command -v keybox.exe").returncode != 0  # nothing else could have answered


def test_v121_installer_writes_the_shim_parks_the_exe_and_tests_the_shim():
    code = "\n".join(code_lines(INSTALL))
    assert "[System.IO.File]::WriteAllText($Shim, (Get-ShimText)" in code
    assert '[System.IO.File]::Move($KeyboxExe, $parked)' in code and '$KeyboxExe + ".blocked"' in code
    assert "if ($OnWindows) { $Launcher = $Shim }" in code
    assert "$version = Invoke-Tool $Launcher @(\"--version\")" in code
    assert "Invoke-Tool $KeyboxExe" not in code  # the unsigned launcher is never started
    # the shim is written before the self-test runs
    assert code.index("WriteAllText($Shim") < code.index("Invoke-Tool $Launcher")


def test_v121_task_and_hooks_are_set_up_through_python_not_through_a_launcher():
    code = "\n".join(code_lines(INSTALL))
    assert '$KeyboxArgs = @("-I", "-m", "keybox")' in code
    assert 'Invoke-Tool $VenvPython ($KeyboxArgs + @("check", "--install"))' in code
    assert 'Invoke-Tool $VenvPython ($KeyboxArgs + @("guard", "refresh"))' in code


def test_v121_scheduled_task_and_git_hook_call_python_m_keybox_never_keybox_exe(monkeypatch):
    from keybox import cli
    from keybox.platform.windows import scheduler

    python = r"C:\Users\sam\AppData\Local\Programs\KeyBox\venv\Scripts\python.exe"
    monkeypatch.setattr(scheduler.sys, "executable", python)
    monkeypatch.setattr(cli.sys, "executable", python)
    program, arguments = scheduler.check_command()
    assert program.lower().endswith(("python.exe", "pythonw.exe")) and arguments == "-I -m keybox check"
    xml = scheduler.task_xml(program, arguments, "PC\\sam")
    hook = cli._hook_block()
    assert '"$KEYBOX_PY" -I -m keybox guard scan' in hook and "python.exe" in hook
    for text in (xml, hook):
        assert "keybox.exe" not in text.lower() and "keybox.cmd" not in text.lower()


@needs_pwsh
def test_v121_a_blocked_file_gets_a_plain_line_naming_smart_app_control_and_the_fix():
    message = 'Exception calling "Start" with "1" argument(s): "An Application Control policy has blocked this file"'
    done = pwsh(f". '{INSTALL}'; Explain-Block '{message}'; Explain-Block 'pip: no network'")
    assert "Windows Smart App Control blocked a file" in done.stdout
    assert done.stdout.count("Get-ChildItem -Recurse | Unblock-File") == 1  # only for the blocked case
    code = "\n".join(code_lines(INSTALL))
    assert code.count("Explain-Block (") >= 4  # venv, pip, shim and self-test failures all explain it
    assert "Unblock-File -ErrorAction SilentlyContinue" in code  # and it unblocks its own folder first


def test_v121_reference_says_what_cmd_does_to_odd_characters():
    reference = (ROOT / "docs" / "reference.md").read_text(encoding="utf-8")
    assert "`keybox` is a `.cmd` file" in reference and "%NAME%" in reference
    assert '-I -m keybox run -- <command>' in reference
    assert "An Application Control policy has blocked this file" in reference


# --- repair 8: the uninstaller stops if the AI tools' settings can't be put back -----------------


@needs_pwsh
@pytest.mark.skipif(sys.platform != "win32", reason="the stand-ins below are Windows programs")
def test_repair8_a_failed_or_refused_setup_undo_stops_and_keeps_the_program(tmp_path):
    # Stand-ins, so nothing real is touched: Key Box's python.exe is a copy of
    # where.exe, which fails on these arguments (as a refused or failed
    # `setup --undo` would), and schtasks.exe on PATH is one too, so the real
    # "KeyBox Check" task can never be deleted even if the script went on.
    where = Path(os.environ["SystemRoot"]) / "System32" / "where.exe"
    program = tmp_path / "Programs" / "KeyBox"
    (program / "venv" / "Scripts").mkdir(parents=True)
    shutil.copyfile(where, program / "venv" / "Scripts" / "python.exe")
    fakes = tmp_path / "fakes"
    fakes.mkdir()
    shutil.copyfile(where, fakes / "schtasks.exe")
    env = dict(os.environ, PATH=str(fakes), LOCALAPPDATA=str(tmp_path / "AppData"))
    code, output = run_script(UNINSTALL, "-Yes", "-InstallRoot", str(program), env=env)
    assert code == 1, output
    assert "STOPPED:" in output and "keybox setup --undo" in output
    assert "Step 2" not in output and "Step 4" not in output
    assert (program / "venv" / "Scripts" / "python.exe").exists()  # the program was not deleted


def test_repair10_the_installer_and_the_no_box_message_point_to_keybox_setup():
    from keybox import errors

    code = "\n".join(code_lines(INSTALL))
    assert "keybox init" not in code and "'keybox setup' sets up the daily check" in code
    assert errors.no_vault().next_step == "keybox setup"
