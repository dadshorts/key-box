"""scripts/acceptance_windows.ps1, rehearsed with PowerShell on this machine.

The script is what the owner runs first, so its own logic is tested here: it is run
start to finish against the stand-in keybox (fake Hello, fake windows) and must
report six passes, and it must report a FAIL when keybox misbehaves.

Skipped where PowerShell (pwsh) or git is missing. It cannot prove the script
works under Windows PowerShell 5.1; it is written to 5.1 syntax and that is
checked only by the pattern test below.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "acceptance_windows.ps1"
LAUNCHER = ROOT / "tests" / "kb_fake_cli.py"


def test_script_is_plain_ascii_with_windows_line_endings():
    raw = SCRIPT.read_bytes()
    raw.decode("ascii")  # Windows PowerShell 5.1 misreads UTF-8 without a BOM
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")


def test_script_avoids_powershell_7_only_syntax():
    code = "\n".join(
        line for line in SCRIPT.read_text("ascii").splitlines() if not line.lstrip().startswith("#")
    )
    code = re.sub(r'"[^"\n]*"|\'[^\'\n]*\'', '""', code)  # ignore text inside quotes
    for token in ("&&", "||", "??", "?.", "?["):
        assert token not in code, token
    assert not re.search(r"\?\s*[^\s]+\s*:", code)  # no ternary operator


def test_script_never_touches_real_keys_or_networks():
    text = SCRIPT.read_text("ascii")
    assert "sk-test-FAKE-" in text and "KEYBOX_ACCEPT_TEST_KEY" in text
    for forbidden in ("Invoke-WebRequest", "Invoke-RestMethod", "curl ", "git push", "keybox edit OPENAI"):
        assert forbidden not in text


needs_pwsh = pytest.mark.skipif(
    shutil.which("pwsh") is None or shutil.which("git") is None, reason="needs pwsh and git"
)


def rehearse(tmp_path, **extra_env):
    wrapper = tmp_path / "hook-python"
    wrapper.write_text(f'#!/bin/sh\n[ "$2" = "-c" ] && exit 0\nshift; shift; shift\nexec "{sys.executable}" "{LAUNCHER}" "$@"\n')
    wrapper.chmod(0o755)
    env = dict(os.environ, KB_ROOT=str(tmp_path), KB_HOOK_PYTHON=str(wrapper), NO_COLOR="1", **extra_env)
    env.pop("KEYBOX_HOME", None)
    init = subprocess.run(
        [sys.executable, str(LAUNCHER), "init"],
        env=dict(env, KB_SECRETS="correct horse battery staple FAKE"), capture_output=True, text=True)
    assert init.returncode == 0, init.stderr
    command = (
        f"& '{SCRIPT}' -Rehearsal -Python '{sys.executable}' "
        f"-KeyboxCommand @('{sys.executable}', '{LAUNCHER}'); exit $LASTEXITCODE"
    )
    done = subprocess.run(["pwsh", "-NoLogo", "-NoProfile", "-Command", command],
                          env=env, cwd=tmp_path, capture_output=True, text=True, timeout=300)
    output = re.sub(r"\x1b\[[0-9;]*m", "", done.stdout + done.stderr)
    summary = dict(re.findall(r"^\s+(A[1-6])\s+(PASS|FAIL|TODO)\b", output.split("Result")[-1], re.M))
    return done.returncode, summary, output, env


@needs_pwsh
def test_rehearsal_reports_six_passes_and_cleans_up(tmp_path):
    code, summary, output, env = rehearse(tmp_path)
    assert summary == {f"A{n}": "PASS" for n in range(1, 7)}, output[-3000:]
    assert code == 0 and "ALL SIX PASS" in output
    assert "Extra checks: all ok." in output and output.count("     ok    X") == 4  # v1.2 extras
    assert "sk-test-FAKE-" not in output  # the script never shows the test value either
    listed = subprocess.run([sys.executable, str(LAUNCHER), "list"], env=env, capture_output=True, text=True)
    assert "The box is empty" in listed.stdout  # throwaway key removed
    assert not (tmp_path / "KeyBox" / "migrate-backup").exists()


@needs_pwsh
def test_rehearsal_fails_a4_when_output_masking_is_broken(tmp_path):
    code, summary, output, _ = rehearse(tmp_path, KB_SABOTAGE="noscrub")
    assert summary["A4"] == "FAIL", output[-3000:]
    assert code >= 1 and "ALL SIX PASS" not in output
    assert summary["A1"] == "PASS" and summary["A5"] == "PASS"


@needs_pwsh
def test_a5_judges_the_message_and_reports_an_unexpected_exit_code(tmp_path):
    """v1.2: on the first real run A5's Hello case failed with a correct line and
    no way to tell why. A wrong exit number is now shown and noted, not failed."""
    code, summary, output, _ = rehearse(tmp_path, KB_SABOTAGE="exitcode")
    assert summary["A5"] == "PASS", output[-3000:]
    assert "saw: exit code 1, 1 line(s) of error text  <-- expected exit code 5" in output
    assert "exit code(s) were not the expected number" in output
    assert output.count("saw: exit code") == 5 and "saw: exit code 2, 1 line(s)" in output


@needs_pwsh
def test_a5_still_fails_on_a_second_line_and_shows_every_line(tmp_path):
    code, summary, output, _ = rehearse(tmp_path, KB_SABOTAGE="twolines")
    assert summary["A5"] == "FAIL", output[-3000:]
    assert "saw: exit code 5, 2 line(s) of error text" in output
    assert "| Exception ignored in: something at shutdown" in output
