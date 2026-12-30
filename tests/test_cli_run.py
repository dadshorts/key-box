"""`keybox run`: resolve pointers -> approval window -> Hello -> inject -> scrub."""

import json
import os
import sys

import pytest
from conftest import FAKE_KEY, FAKE_URL, PASSPHRASE
from fakes import CLAUDE_CHAIN, PLAIN_CHAIN

from keybox import errors
from keybox.core.agent import ProcInfo
from keybox.core.vault import Vault, normalize_folder

PY = sys.executable
PRINT_KEY = "import os; print('key=' + os.environ['OPENAI_API_KEY'])"
HELLO_NEXT = "Next: try again. If Hello is broken for good, run `keybox init --repair-hello` yourself."


@pytest.fixture
def project(box, tmp_path, monkeypatch):
    """A project folder with a pointer .env, and two keys in the box."""
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.add("SUPABASE_DB_URL", FAKE_URL)
    folder = tmp_path / "travelapp"
    folder.mkdir()
    (folder / ".env").write_text(
        "OPENAI_API_KEY=keybox:OPENAI_API_KEY\n"
        "DATABASE_URL=keybox:SUPABASE_DB_URL\n"
        "HELPER_IN_DEVICE=2\n"
    )
    monkeypatch.chdir(folder)
    box.plat.processes.chain = list(CLAUDE_CHAIN)  # from here on, an agent is asking
    box.plat.ui.requests.clear()  # forget the windows that `keybox add` showed
    return box


def events(box):
    return [json.loads(line) for line in (box.dir / "audit.log").read_text().splitlines()]


def test_run_injects_keys_into_the_child_only(project):
    code, out, err = project.cli(
        "run", "--no-scrub", "--", PY, "-c",
        "import os; print(os.environ['OPENAI_API_KEY'] == %r, os.environ['DATABASE_URL'] == %r)"
        % (FAKE_KEY, FAKE_URL),
    )
    assert code == 0, err
    assert "OPENAI_API_KEY" not in os.environ and "DATABASE_URL" not in os.environ


def test_run_passes_the_true_values(project):
    code = project.cli(
        "run", "--no-scrub", "--", PY, "-c",
        "import os, sys; sys.exit(0 if (os.environ['OPENAI_API_KEY'], os.environ['DATABASE_URL']) == (%r, %r) else 7)"
        % (FAKE_KEY, FAKE_URL),
    )[0]
    assert code == 0


def test_a3_one_window_names_agent_keys_and_command(project):
    code, _, _ = project.cli("run", "--", PY, "-c", "print(123456)")
    assert code == 0
    assert len(project.plat.ui.requests) == 1  # one window per run, never one per key
    request = project.plat.ui.requests[0]
    assert request.agent == "Claude Code" and "claude.exe (pid 700)" in request.agent_detail
    assert [k.name for k in request.keys] == ["OPENAI_API_KEY", "SUPABASE_DB_URL"]
    assert "print(123456)" in request.command and os.path.basename(PY) in request.command
    assert request.program == PY
    assert request.folder == os.getcwd()
    headline = request.headline()
    assert headline.startswith("Claude Code wants 2 keys to run `")
    assert headline.endswith("` in travelapp.")
    assert request.unlock_with == "Windows Hello" and request.notes == ()
    assert project.plat.hello.sign_calls[-1][1] == 4242  # Hello was tied to the window handle


def test_a3_deny_stops_the_command(project, tmp_path):
    marker = tmp_path / "ran.txt"
    project.plat.ui.answer = "deny"
    code, out, err = project.cli("run", "--", PY, "-c", f"open(r'{marker}', 'w').write('x')")
    assert code == errors.EXIT_DENIED
    # 1.3 SPEC rule 2 (decided by the owner, 17 Dec 2026 ET): after a no, the AI is told to stop
    assert err.strip() == (
        "keybox: denied: you said no, so nothing was released. Next: stop, and don't run it again unless you're asked to."
    )
    assert not marker.exists() and out == ""
    assert events(project)[-1]["result"] == "denied"


def test_no_answer_means_no_with_its_own_message(project):
    # 1.3 SPEC rules 1 and 2: 100 s of silence (was 60) is not a no; the AI checks you're there
    project.plat.ui.answer = "timeout"
    code, out, err = project.cli("run", "--", PY, "-c", "print(1)")
    # Decided in the 1.3 build: silence has its own exit code too
    assert code == errors.EXIT_NO_ANSWER and out == ""
    assert err.strip() == (
        "keybox: no answer, so nothing was released. "
        "Next: check the person is at the PC, then ask once more."
    )


def test_a4_command_that_prints_its_secret_shows_stars(project):
    code, out, err = project.cli("run", "--", PY, "-c", PRINT_KEY)
    assert code == 0 and out == f"key=****{os.linesep}"
    assert FAKE_KEY not in out + err


def test_new_for_this_folder_then_routine(project):
    project.cli("run", "--", PY, "-c", "pass")
    first = project.plat.ui.requests[-1]
    assert all(k.new_here for k in first.keys)  # never used here before: flagged
    project.cli("run", "--", PY, "-c", "pass")
    second = project.plat.ui.requests[-1]
    assert not any(k.new_here for k in second.keys)  # allowing added the folder
    entry = Vault(project.dir).load_meta().entries["OPENAI_API_KEY"]
    assert entry.folders == [normalize_folder(os.getcwd())] and entry.last_used


def test_denied_run_does_not_add_the_folder(project):
    project.plat.ui.answer = "deny"
    project.cli("run", "--", PY, "-c", "pass")
    assert Vault(project.dir).load_meta().entries["OPENAI_API_KEY"].folders == []


def test_a_key_is_new_again_in_another_folder(project, tmp_path, monkeypatch):
    project.cli("run", "--", PY, "-c", "pass")
    other = tmp_path / "other-project"
    other.mkdir()
    (other / ".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    monkeypatch.chdir(other)
    project.cli("run", "--", PY, "-c", "pass")
    request = project.plat.ui.requests[-1]
    assert [k.new_here for k in request.keys] == [True]
    assert "1 key to run" in request.headline()


def test_only_the_requested_keys_are_decrypted(project, tmp_path, monkeypatch):
    other = tmp_path / "one-key"
    other.mkdir()
    (other / ".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    monkeypatch.chdir(other)
    seen = []
    real = Vault.decrypt

    def spy(self, data_key, names):
        seen.append(list(names))
        return real(self, data_key, names)

    monkeypatch.setattr(Vault, "decrypt", spy)
    code, _, _ = project.cli(
        "run", "--no-scrub", "--", PY, "-c", "import os, sys; sys.exit('DATABASE_URL' in os.environ)")
    assert code == 0 and seen == [["OPENAI_API_KEY"]]


def test_exit_code_passes_through(project):
    assert project.cli("run", "--", PY, "-c", "import sys; sys.exit(42)")[0] == 42


def test_unknown_key_is_exit_3_before_any_window(project):
    with open(".env", "a") as handle:
        handle.write("STRIPE_KEY=keybox:STRIPE_SECRET_KEY\n")
    code, _, err = project.cli("run", "--", PY, "-c", "pass")
    assert code == errors.EXIT_UNKNOWN_KEY
    assert err.strip() == "keybox: unknown key STRIPE_SECRET_KEY. Next: keybox add STRIPE_SECRET_KEY"
    assert project.plat.ui.requests == []


def test_hello_failure_is_exit_5_and_logged_as_failed(project, tmp_path):
    marker = tmp_path / "ran.txt"
    project.plat.hello.fail_sign = "cancelled"
    code, _, err = project.cli("run", "--", PY, "-c", f"open(r'{marker}', 'w')")
    assert code == errors.EXIT_UNLOCK_FAILED
    assert err.strip() == (
        "keybox: Windows Hello failed or was cancelled (cancelled). " + HELLO_NEXT
    )
    assert not marker.exists() and events(project)[-1]["result"] == "failed"


def test_hello_key_lost_points_to_repair(project):
    project.plat.hello.forget()
    code, _, err = project.cli("run", "--", PY, "-c", "pass")
    assert code == errors.EXIT_UNLOCK_FAILED and "keybox init --repair-hello" in err
    assert "--recovery" not in err


def test_m5_run_has_no_recovery_flag_and_never_asks_for_the_passphrase(project, tmp_path):
    """Review M5: an agent cannot make the owner type their recovery passphrase."""
    marker = tmp_path / "ran.txt"
    project.plat.hello.fail_sign = "camera broken"
    project.plat.ui.secrets.append(PASSPHRASE)  # would be used if a passphrase window opened
    windows_before = len(project.plat.ui.asked)
    code, out, err = project.cli("run", "--recovery", "--", PY, "-c", f"open(r'{marker}', 'w')")
    assert code == errors.EXIT_ERROR and "unrecognized arguments: --recovery" in err
    assert len(project.plat.ui.asked) == windows_before and project.plat.ui.secrets == [PASSPHRASE]
    assert not marker.exists() and project.plat.ui.requests == []


def test_m5_a_box_with_hello_off_refuses_instead_of_asking_for_the_passphrase(project):
    """No passphrase fallback mode: only `init --repair-hello` can bring the box back."""
    import json

    path = project.dir / "vault.kbx"
    raw = json.loads(path.read_text())
    raw["wraps"]["hello"] = None  # as if something stripped the Hello wrap from the file
    path.write_text(json.dumps(raw))
    project.plat.ui.secrets.append(PASSPHRASE)
    code, out, err = project.cli("run", "--", PY, "-c", PRINT_KEY)
    assert code == errors.EXIT_UNLOCK_FAILED and out == ""
    assert err.strip() == (
        "keybox: Windows Hello is off for this box, so it cannot be opened. "
        "Next: run `keybox init --repair-hello` yourself, in your own terminal."
    )
    assert project.plat.ui.requests == [] and project.plat.ui.secrets == [PASSPHRASE]
    assert "Windows Hello is off" in project.cli("list")[1]
    for argv in (["add", "NEW_API_KEY"], ["remove", "OPENAI_API_KEY"]):
        assert project.cli(*argv)[0] == errors.EXIT_UNLOCK_FAILED


def test_no_scrub_needs_the_second_confirmation(project):
    project.plat.ui.tick_no_scrub = False
    code, out, _ = project.cli("run", "--no-scrub", "--", PY, "-c", PRINT_KEY)
    assert code == errors.EXIT_DENIED and FAKE_KEY not in out
    assert project.plat.ui.requests[-1].no_scrub is True


def test_audit_line_for_an_allowed_run_has_no_values(project):
    project.cli("run", "--", PY, "-c", PRINT_KEY)
    event = events(project)[-1]
    assert event["result"] == "allowed" and event["agent"] == "Claude Code"
    assert event["keys"] == ["OPENAI_API_KEY", "SUPABASE_DB_URL"]
    assert event["folder"] == os.getcwd() and "print" in event["command"]
    log = (project.dir / "audit.log").read_text()
    assert FAKE_KEY not in log and FAKE_URL not in log and "p4ss" not in log


def test_unknown_agent_shows_the_parent_process_name(project):
    project.plat.processes.chain = [ProcInfo(1, "keybox.exe"), ProcInfo(2, "WindowsTerminal.exe")]
    project.cli("run", "--", PY, "-c", "pass")
    assert project.plat.ui.requests[-1].agent == "WindowsTerminal.exe"


def test_env_file_option_and_missing_file(project, tmp_path):
    custom = tmp_path / "custom.env"
    custom.write_text("MY_KEY=keybox:OPENAI_API_KEY\n")
    code, out, _ = project.cli(
        "run", "--env-file", str(custom), "--", PY, "-c", "import os; print(os.environ['MY_KEY'])")
    assert code == 0 and out == f"****{os.linesep}"
    code, _, err = project.cli("run", "--env-file", str(tmp_path / "nope.env"), "--", PY, "-c", "pass")
    assert code == errors.EXIT_ERROR and "no env file" in err


def test_nothing_to_unlock_is_said_out_loud(project):
    open(".env", "w").write("HELPER_IN_DEVICE=2\n")
    code, _, err = project.cli("run", "--", PY, "-c", "pass")
    assert code == errors.EXIT_ERROR and "nothing to unlock" in err
    assert project.plat.ui.requests == []


def test_command_not_found_before_any_window(project):
    code, _, err = project.cli("run", "--", "no-such-program-xyz", "--flag")
    assert code == errors.EXIT_ERROR and "command not found: no-such-program-xyz" in err
    assert project.plat.ui.requests == []


def test_missing_double_dash_and_missing_command(project):
    assert project.cli("run", PY, "-c", "pass")[0] == errors.EXIT_ERROR
    code, _, err = project.cli("run", "--")
    assert code == errors.EXIT_ERROR and "no command given" in err


def test_child_flags_are_not_eaten_by_keybox(project):
    code, out, _ = project.cli(
        "run", "--", PY, "-c", "import sys; print(sys.argv[1:])", "--recovery", "--no-scrub", "--env-file", "x")
    assert code == 0 and out.strip() == "['--recovery', '--no-scrub', '--env-file', 'x']"
    assert project.plat.ui.requests[-1].no_scrub is False


def test_non_default_box_location_is_flagged_in_the_window(project):
    project.plat.data_dir_note = "Not your normal box: using X (KEYBOX_HOME is set)."
    project.cli("run", "--", PY, "-c", "pass")
    assert "Not your normal box" in project.plat.ui.requests[-1].notes[0]


def test_hidden_characters_in_a_command_are_made_visible(project):
    from keybox.platform.base import printable

    project.cli("run", "--", PY, "-c", "pass", "safe\u202egnp.exe", "two\nlines")
    request = project.plat.ui.requests[-1]
    assert "\u202e" in request.command  # the request carries the real command ...
    shown = printable(request.command)  # ... and the window draws it with nothing hidden
    assert "\u202e" not in shown and "\\u202e" in shown
    assert "\n" not in shown and "\\u000a" in shown
    assert "\u202e" not in request.headline() and "\n" not in request.headline()


def test_top_line_stays_short_for_a_long_command(project):
    project.cli("run", "--", PY, "-c", "pass", *["--flag", "value"] * 40)
    request = project.plat.ui.requests[-1]
    assert len(request.headline()) < 140 and "\u2026`" in request.headline()
    assert request.command.count("--flag value") == 40  # the full command is still in the request


def test_who_line_and_allow_hint(project):
    project.cli("run", "--", PY, "-c", "pass")
    request = project.plat.ui.requests[-1]
    assert request.who() == "Claude Code  \u2014  claude.exe (pid 700)"
    assert request.allow_hint() == "Allow starts Windows Hello."
    project.plat.processes.chain = list(PLAIN_CHAIN)
    project.cli("run", "--", PY, "-c", "pass")
    assert project.plat.ui.requests[-1].who() == "pwsh.exe (pid 800)"


def test_a_box_value_typed_on_the_command_line_never_reaches_the_audit_log(project):
    code, _, _ = project.cli("run", "--", PY, "-c", "pass", "--token", FAKE_KEY)
    assert code == 0
    event = events(project)[-1]
    assert event["result"] == "allowed" and "--token" in event["command"] and "****" in event["command"]
    assert FAKE_KEY not in (project.dir / "audit.log").read_text()
