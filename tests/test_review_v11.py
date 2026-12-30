"""Regression tests for the independent review of v1.0 (fixed in v1.1).

One section per finding, named after it (test_h1_..., test_m3_..., test_l2_...).
Every finding has tests here that fail when run against the v1.0 code; that
was checked by running this file against an installed v1.0. The tests for H3
(one Hello prompt, never two) live with the other Hello tests in
test_platform_windows.py, and the tests for M5 (no recovery flag, no
passphrase mode) live in test_cli_box.py and test_cli_run.py.
"""

import base64
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from conftest import FAKE_KEY, FAKE_URL, PASSPHRASE
from fakes import CLAUDE_CHAIN, KEEP, PLAIN_CHAIN

from keybox import cli, errors
from keybox.core import crypto, guard, runner
from keybox.core.scrubber import MASK, Scrubber
from keybox.core.vault import Vault, normalize_folder
from keybox.platform.filelock import FileLock

PY = sys.executable
LAUNCHER = str(Path(__file__).with_name("kb_fake_cli.py"))
ROOT = Path(__file__).resolve().parent.parent


def events(box):
    return [json.loads(line) for line in (box.dir / "audit.log").read_text().split("\n") if line]


@pytest.fixture
def project(box, tmp_path, monkeypatch):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.add("SUPABASE_DB_URL", FAKE_URL)
    folder = tmp_path / "travelapp"
    folder.mkdir()
    (folder / ".env").write_text(
        "OPENAI_API_KEY=keybox:OPENAI_API_KEY\nDATABASE_URL=keybox:SUPABASE_DB_URL\n")
    monkeypatch.chdir(folder)
    box.plat.ui.requests.clear()
    return box


def migrated(box, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env").write_text(f"STRIPE_SECRET_KEY={FAKE_KEY}-stripe\n")
    assert box.cli("migrate", str(repo / ".env"), "--yes")[0] == 0
    return repo


# ============================================================================
# H1  owner-only commands go through the approval window, and some refuse agents
# ============================================================================


def test_h1_add_shows_who_what_and_which_key_before_hello(box):
    box.plat.ui.secrets.append(FAKE_KEY)
    assert box.cli("add", "OPENAI_API_KEY")[0] == 0
    request = box.plat.ui.requests[-1]
    assert request.headline() == "pwsh.exe wants to add OPENAI_API_KEY to the box."
    assert request.who() == "pwsh.exe (pid 800)"
    assert [k.name for k in request.keys] == ["OPENAI_API_KEY"]
    assert request.command.endswith("add OPENAI_API_KEY") and request.command.startswith("keybox ")
    assert box.plat.hello.sign_calls[-1][1] == 4242  # Hello ran from inside that window


@pytest.mark.parametrize("answer", ["deny", "timeout"])
@pytest.mark.parametrize(
    "command",
    [["add", "NEW_API_KEY"], ["edit", "OPENAI_API_KEY"], ["remove", "OPENAI_API_KEY"]],
)
def test_h1_deny_or_no_answer_stops_before_hello(box, command, answer):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    before = (box.dir / "vault.kbx").read_bytes(), (box.dir / "meta.json").read_bytes()
    signs = len(box.plat.hello.sign_calls)
    windows = len(box.plat.ui.asked)
    box.plat.ui.answer = answer
    code, out, err = box.cli(*command)
    # 1.3 SPEC rule 2: silence has its own line ("no answer"), a no stays "denied"
    expected = "keybox: denied" if answer == "deny" else "keybox: no answer"
    # Decided in the 1.3 build: a no and silence get different exit codes
    assert code == (errors.EXIT_DENIED if answer == "deny" else errors.EXIT_NO_ANSWER)
    assert err.startswith(expected)
    assert len(box.plat.hello.sign_calls) == signs  # Windows Hello was never asked
    assert len(box.plat.ui.asked) == windows  # no value window either
    assert ((box.dir / "vault.kbx").read_bytes(), (box.dir / "meta.json").read_bytes()) == before
    last = events(box)[-1]
    assert last["result"] == "denied" and last["action"] == command[0]


def test_h1_migrate_asks_first_and_deny_changes_nothing(box, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    original = f"STRIPE_SECRET_KEY={FAKE_KEY}\nPLAIN_SETTING=2\n"
    (repo / ".env").write_text(original)
    box.plat.ui.answer = "deny"
    signs = len(box.plat.hello.sign_calls)
    code, _, _ = box.cli("migrate", str(repo / ".env"), "--yes")
    assert code == errors.EXIT_DENIED
    request = box.plat.ui.requests[-1]
    assert request.action == "move 1 value(s) from .env files into the box"
    assert [k.name for k in request.keys] == ["STRIPE_SECRET_KEY"]
    assert request.files == (str((repo / ".env").resolve()),)
    assert (repo / ".env").read_text() == original and len(box.plat.hello.sign_calls) == signs
    assert Vault(box.dir).load_meta().entries == {}


@pytest.mark.parametrize("which", ["undo", "edit", "repair"])
def test_h1_an_agent_is_refused_the_commands_that_expose_values(box, tmp_path, which):
    """`migrate --undo` after one Hello would hand an agent plaintext .env files."""
    box.add("OPENAI_API_KEY", FAKE_KEY)
    repo = migrated(box, tmp_path)
    pointers_only = (repo / ".env").read_text()
    argv = {
        "undo": ["migrate", "--undo"],
        "edit": ["edit", "OPENAI_API_KEY"],
        "repair": ["init", "--repair-hello"],
    }[which]
    box.plat.processes.chain = list(CLAUDE_CHAIN)
    box.plat.ui.requests.clear()
    box.plat.ui.secrets += [PASSPHRASE, KEEP]  # would be consumed if any window opened
    signs, windows = len(box.plat.hello.sign_calls), len(box.plat.ui.asked)
    code, out, err = box.cli(*argv)
    assert code == errors.EXIT_ERROR
    assert "is for you only" in err and "Claude Code" in err and err.count("\n") == 1
    assert box.plat.ui.requests == []  # not even a window: an agent may not ask
    assert len(box.plat.hello.sign_calls) == signs and len(box.plat.ui.asked) == windows
    assert (repo / ".env").read_text() == pointers_only and FAKE_KEY not in out + err


def test_h1_the_same_commands_work_for_owner_and_undo_says_what_it_will_write(box, tmp_path):
    repo = migrated(box, tmp_path)
    box.plat.ui.requests.clear()
    box.plat.ui.answer = "deny"
    assert box.cli("migrate", "--undo")[0] == errors.EXIT_DENIED
    assert "keybox:" in (repo / ".env").read_text()  # denied: still pointers
    request = box.plat.ui.requests[-1]
    assert request.headline() == (
        "pwsh.exe wants to put 1 original .env file(s) back, with their values in plain text.")
    assert request.files == (str((repo / ".env").resolve()),)
    assert "This writes secrets back into plain files." in request.notes

    box.plat.ui.answer = "allow"
    assert box.cli("migrate", "--undo")[0] == 0
    assert (repo / ".env").read_text() == f"STRIPE_SECRET_KEY={FAKE_KEY}-stripe\n"


def test_h1_repair_hello_asks_in_the_window_before_the_passphrase(box):
    box.plat.hello.forget()
    box.plat.ui.requests.clear()
    box.plat.ui.answer = "deny"
    box.plat.ui.secrets.append(PASSPHRASE)
    windows = len(box.plat.ui.asked)
    assert box.cli("init", "--repair-hello")[0] == errors.EXIT_DENIED
    assert len(box.plat.ui.asked) == windows  # denied: the passphrase window never opened
    request = box.plat.ui.requests[-1]
    assert request.action == "turn Windows Hello back on for this box"
    assert request.allow_hint() == "Allow asks for your recovery passphrase."
    box.plat.ui.answer = "allow"
    assert box.cli("init", "--repair-hello")[0] == 0


def test_h1_add_and_remove_by_an_agent_are_asked_not_refused_and_name_the_agent(box):
    box.plat.processes.chain = list(CLAUDE_CHAIN)
    box.plat.ui.secrets.append(FAKE_KEY)
    assert box.cli("add", "OPENAI_API_KEY")[0] == 0
    assert box.plat.ui.requests[-1].headline() == "Claude Code wants to add OPENAI_API_KEY to the box."
    assert events(box)[-1]["agent"] == "Claude Code"


# ============================================================================
# H2  Only one approval window can exist at a time
# ============================================================================


def test_h2_a_second_request_cannot_open_a_window_while_one_is_open(project, monkeypatch):
    monkeypatch.setattr(cli, "APPROVAL_WAIT", 0.3)
    first_window = FileLock(project.dir / "approve.lock")  # another keybox's window is open
    first_window.acquire()
    try:
        code, out, err = project.cli("run", "--", PY, "-c", "print('ran')")
    finally:
        first_window.release()
    assert code == errors.EXIT_BUSY and out == ""
    assert err.strip() == (
        "keybox: another Key Box window is still waiting for an answer. "
        "Next: answer that window, then try again.")
    assert project.plat.ui.requests == []  # the second window never appeared
    assert project.cli("run", "--", PY, "-c", "print('ran')")[1] == f"ran{os.linesep}"  # free again afterwards


def test_h2_the_lock_is_held_for_exactly_as_long_as_the_window_is_open(project):
    seen = {}
    real = project.plat.ui.approve

    def spying(request, unlock):
        probe = FileLock(project.dir / "approve.lock", timeout=0.05)
        try:
            probe.acquire()
            probe.release()
            seen["free_while_open"] = True
        except errors.KeyboxError:
            seen["free_while_open"] = False
        return real(request, unlock)

    project.plat.ui.approve = spying
    assert project.cli("run", "--", PY, "-c", "pass")[0] == 0
    assert seen == {"free_while_open": False}
    with FileLock(project.dir / "approve.lock", timeout=0.05):
        pass  # released once the window closed


def test_h2_box_changing_commands_take_the_same_lock(box, monkeypatch):
    monkeypatch.setattr(cli, "APPROVAL_WAIT", 0.2)
    with FileLock(box.dir / "approve.lock"):
        assert box.cli("add", "OPENAI_API_KEY")[0] == errors.EXIT_BUSY
        assert box.cli("init", "--repair-hello")[0] == errors.EXIT_BUSY


def test_h2_value_passphrase_and_yes_no_windows_are_under_the_same_lock(box, monkeypatch):
    """An approval window must not be able to open on top of a window the owner is typing in."""
    held = []

    def is_held():
        probe = FileLock(box.dir / "approve.lock", timeout=0.05)
        try:
            probe.acquire()
        except errors.KeyboxError:
            return True
        probe.release()
        return False

    real_window, real_confirm = box.plat.ui.change_key, box.plat.ui.confirm
    # decision 1.3 (JOURNEY flow 2): add pastes into Key Box's key window, still under the one lock
    box.plat.ui.change_key = lambda *a, **k: (held.append(("key window", is_held())), real_window(*a, **k))[1]
    box.plat.ui.confirm = lambda *a, **k: (held.append(("confirm", is_held())), real_confirm(*a, **k))[1]
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.add("SECOND_API_KEY", "sk-test-FAKE-second-0000000")
    assert box.cli("restore")[0] == 0
    assert held == [("key window", True), ("key window", True), ("confirm", True)]

    monkeypatch.setattr(cli, "APPROVAL_WAIT", 0.2)
    with FileLock(box.dir / "approve.lock"):
        assert box.cli("restore")[0] == errors.EXIT_BUSY
        assert box.cli("migrate", "--cleanup")[0] in (0, errors.EXIT_BUSY)  # nothing to clean: no window


def test_h2_windows_from_separate_processes_never_overlap(tmp_path):
    """Six keybox processes at once, each window open for a while: strictly one at a time."""
    env = dict(os.environ, KB_ROOT=str(tmp_path), KB_AGENT="none")
    done = subprocess.run([PY, LAUNCHER, "init"], env=dict(env, KB_SECRETS=PASSPHRASE),
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    added = subprocess.run([PY, LAUNCHER, "add", "OPENAI_API_KEY"], env=dict(env, KB_SECRETS=FAKE_KEY),
                           capture_output=True, text=True)
    assert added.returncode == 0, added.stderr
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / ".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    (tmp_path / "windows.log").unlink(missing_ok=True)

    results = []

    def one():
        results.append(subprocess.run(
            [PY, LAUNCHER, "run", "--", PY, "-c", "pass"], cwd=proj,
            env=dict(env, KB_SLOW="0.25"), capture_output=True, text=True).returncode)

    threads = [threading.Thread(target=one) for _ in range(6)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert results == [0] * 6
    spans = sorted(tuple(map(float, line.split())) for line in (tmp_path / "windows.log").read_text().splitlines())
    assert len(spans) == 6
    for (_, closed), (opened, _) in zip(spans, spans[1:]):
        assert opened >= closed  # the next window opened only after the one before it closed


# ============================================================================
# M1  Odd line-break characters must not throw off the diff scan
# ============================================================================

ODD_BREAKS = ["\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"]


@pytest.mark.parametrize("char", ODD_BREAKS)
def test_m1_a_line_with_an_odd_break_character_does_not_hide_the_next_line(char):
    index = guard.new_index()
    guard.set_value(index, "OPENAI_API_KEY", FAKE_KEY)
    diff = (
        "+++ b/notes.txt\n"
        "@@ -0,0 +1,3 @@\n"
        f"+one{char}two{char}three\n"  # str.splitlines() would count this as three lines
        "+harmless\n"
        f"+token = {FAKE_KEY}\n"
    )
    assert guard.scan_diff(index, diff) == [guard.Finding("notes.txt", 3, "OPENAI_API_KEY")]


@pytest.mark.parametrize("char", ODD_BREAKS)
def test_m1_a_key_right_after_an_odd_break_is_found(char):
    index = guard.new_index()
    guard.set_value(index, "OPENAI_API_KEY", FAKE_KEY)
    diff = f"+++ b/a.txt\n@@ -0,0 +1 @@\n+prefix{char}{FAKE_KEY}{char}suffix\n"
    assert guard.scan_diff(index, diff) == [guard.Finding("a.txt", 1, "OPENAI_API_KEY")]


needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def git(repo, *args, check=True, env=None):
    done = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, env=env)
    assert not check or done.returncode == 0, done.stderr
    return done


@pytest.fixture
def repo(box, tmp_path, monkeypatch):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    folder = tmp_path / "repo"
    folder.mkdir()
    git(folder, "init", "-q")
    git(folder, "config", "user.email", "t@example.test")
    git(folder, "config", "user.name", "T")
    monkeypatch.chdir(folder)
    wrapper = tmp_path / "hook-python"
    wrapper.write_text(
        f'#!/bin/sh\necho "$@" > "{tmp_path}/hook-args.txt"\n[ "$2" = "-c" ] && exit 0\nshift; shift; shift\n'
        f'KB_ROOT="{tmp_path}" KB_AGENT=none exec "{PY}" "{LAUNCHER}" "$@"\n')
    wrapper.chmod(0o755)
    monkeypatch.setattr(cli.sys, "executable", str(wrapper))
    assert box.cli("guard", "install")[0] == 0
    return folder


@needs_git
def test_m1_real_commit_and_history_with_form_feeds_and_line_separators(repo, box):
    text = "page one\x0cpage two\u2028still the first line\nsecond line\nkey: " + FAKE_KEY + "\n"
    (repo / "notes.txt").write_text(text, encoding="utf-8")
    git(repo, "add", "notes.txt")
    blocked = git(repo, "commit", "-m", "x", check=False)
    assert blocked.returncode != 0 and "notes.txt line 3" in blocked.stderr
    git(repo, "commit", "--no-verify", "-q", "-m", "forced")
    code, out, _ = box.cli("guard", "history")
    assert code == 1 and "OPENAI_API_KEY" in out and "notes.txt" in out


# ============================================================================
# M2  Backslash separates tokens
# ============================================================================


def test_m2_a_key_after_a_backslash_is_found():
    index = guard.new_index()
    guard.set_value(index, "OPENAI_API_KEY", FAKE_KEY)
    salt, by_hash = crypto.b64d(index["salt"]), {h: n for n, h in index["hashes"].items()}
    for line in (
        rf"path = C:\Users\sam\{FAKE_KEY}",
        rf'json = "{{\"key\":\"{FAKE_KEY}\"}}"',
        rf"echo \{FAKE_KEY}\ ",
        rf"regex = \b{FAKE_KEY}\b".replace(r"\b", "\\"),
    ):
        assert guard.find_in_line(salt, by_hash, line) == "OPENAI_API_KEY", line
    assert "\\" not in "".join(m.group(0) for m in guard._TOKEN.finditer(r"a\b\\c"))


def test_m2_a_value_that_contains_backslashes_still_matches_whole():
    value = r"DOMAIN\svc-FAKE\p4ss\word"
    index = guard.new_index()
    guard.set_value(index, "SERVICE_LOGIN", value)
    salt, by_hash = crypto.b64d(index["salt"]), {h: n for n, h in index["hashes"].items()}
    assert guard.find_in_line(salt, by_hash, f'login = "{value}"') == "SERVICE_LOGIN"


# ============================================================================
# M3  base64 at any offset (Basic auth headers)
# ============================================================================


@pytest.mark.parametrize("encode", [base64.b64encode, base64.urlsafe_b64encode])
@pytest.mark.parametrize("user", ["", "a", "ab", "abc", "sam", "admin", "service-account"])
@pytest.mark.parametrize("tail", ["", "!", "!!", "/x?y"])
def test_m3_secret_inside_base64_is_masked_wherever_it_sits(encode, user, tail):
    secret = "p4ss~FAKE?w0rd>>and/more"  # gives + / (or - _) in base64
    token = encode(f"{user}:{secret}{tail}".encode()).decode()
    out = Scrubber([secret]).scrub(f"Authorization: Basic {token}\n".encode()).decode()
    assert MASK.decode() in out and token not in out
    visible = out.split("Basic ")[1].strip().replace("****", "")
    # what is left is only the part that encodes the user name and the tail
    assert len(visible) <= (len(user) + 1 + len(tail)) * 4 // 3 + 4


def test_m3_v10_only_caught_offset_zero():
    secret = "sk-test-FAKE-0123456789abcdef"
    one_in = base64.b64encode(b"x" + secret.encode())
    two_in = base64.b64encode(b"xy" + secret.encode())
    assert base64.b64encode(secret.encode()) not in one_in  # the offset-0 form is simply not there
    scrubber = Scrubber([secret])
    assert MASK in scrubber.scrub(one_in) and MASK in scrubber.scrub(two_in)


def test_m3_no_short_cores_and_nothing_else_is_touched():
    from keybox.core.scrubber import variants

    assert all(len(form) >= 8 for form in variants("12345678"))
    text = b"QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo= plain words and 0123456789\n"
    assert Scrubber(["sk-test-FAKE-0123456789abcdef"]).scrub(text) == text


def test_m3_basic_auth_header_from_a_real_child_is_masked(project):
    code, out, err = project.cli(
        "run", "--", PY, "-c",
        "import os, base64; k=os.environ['OPENAI_API_KEY'];"
        "print('Authorization: Basic ' + base64.b64encode(('sam:' + k).encode()).decode())")
    assert code == 0 and "****" in out
    assert base64.b64encode(("sam:" + FAKE_KEY).encode()).decode() not in out
    leftover = out.split("Basic ")[1].strip().replace("****", "")
    assert len(leftover) <= 10  # "sam:" plus one shared character at each edge and the padding


# ============================================================================
# M4  Passwords are never fingerprinted
# ============================================================================


def hashes(box):
    return json.loads((box.dir / "guard.idx").read_text())["hashes"]


def test_m4_a_password_is_not_indexed_and_add_says_so(box):
    box.plat.ui.secrets.append("hunter2-FAKE-pass")
    code, out, err = box.cli("add", "ROUTER_ADMIN_PASSWORD", "--kind", "password")
    assert code == 0
    assert "a password is not covered by the git guard" in err and "hunter2" not in err
    assert "ROUTER_ADMIN_PASSWORD" not in hashes(box)
    box.add("OPENAI_API_KEY", FAKE_KEY, "--kind", "api_key")
    assert set(hashes(box)) == {"OPENAI_API_KEY"}  # other kinds are still indexed


def test_m4_changing_kind_adds_or_removes_the_fingerprint(box):
    box.add("ROUTER_ADMIN_LOGIN", "hunter2-FAKE-pass", "--kind", "other")
    assert "ROUTER_ADMIN_LOGIN" in hashes(box)
    box.plat.ui.secrets.append(KEEP)
    code, _, err = box.cli("edit", "ROUTER_ADMIN_LOGIN", "--kind", "password")
    assert code == 0 and "not covered by the git guard" in err
    assert "ROUTER_ADMIN_LOGIN" not in hashes(box)
    assert "ROUTER_ADMIN_LOGIN" not in json.loads((box.dir / "guard.idx").read_text())["hashes"]
    box.plat.ui.secrets.append(KEEP)
    box.cli("edit", "ROUTER_ADMIN_LOGIN", "--kind", "token")
    assert "ROUTER_ADMIN_LOGIN" in hashes(box)


def test_m4_using_a_password_does_not_bring_its_fingerprint_back(box, tmp_path, monkeypatch):
    box.plat.ui.secrets.append("hunter2-FAKE-pass")
    box.cli("add", "ROUTER_ADMIN_PASSWORD", "--kind", "password")
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / ".env").write_text("PW=keybox:ROUTER_ADMIN_PASSWORD\n")
    monkeypatch.chdir(tmp_path / "p")
    (box.dir / "guard.idx").unlink()  # even when the index is rebuilt from scratch
    code, out, _ = box.cli("run", "--", PY, "-c", "import os; print(os.environ['PW'])")
    assert code == 0 and out == f"****{os.linesep}"  # output masking still applies
    assert hashes(box) == {}


def test_m4_migrated_passwords_are_not_indexed_and_migrate_says_so(box, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env").write_text(f"DB_PASSWORD=hunter2-FAKE-pass\nOPENAI_API_KEY={FAKE_KEY}\n")
    code, out, err = box.cli("migrate", str(repo / ".env"), "--yes")
    assert code == 0 and set(hashes(box)) == {"OPENAI_API_KEY"}
    assert "DB_PASSWORD" in out and "not covered by the git guard" in out


def test_m4_an_old_index_loses_password_fingerprints_at_the_next_save(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.plat.ui.secrets.append("hunter2-FAKE-pass")
    box.cli("add", "ROUTER_ADMIN_PASSWORD", "--kind", "password")
    index = json.loads((box.dir / "guard.idx").read_text())
    index["hashes"]["ROUTER_ADMIN_PASSWORD"] = "0" * 64  # as a v1.0 box would have had
    (box.dir / "guard.idx").write_text(json.dumps(index))
    box.add("ANOTHER_API_KEY", "sk-test-FAKE-another-000000")
    assert set(hashes(box)) == {"OPENAI_API_KEY", "ANOTHER_API_KEY"}


# ============================================================================
# M6  .cmd / .bat with characters cmd.exe would reinterpret
# ============================================================================


@pytest.mark.parametrize("bad", ["%", "&", "|", "<", ">", "^", '"', "\n"])
@pytest.mark.parametrize("program", [r"C:\tools\npm.cmd", r"C:\tools\BUILD.BAT", "/x/tool.cmd"])
def test_m6_batch_file_with_a_dangerous_argument_is_refused(program, bad):
    with pytest.raises(errors.KeyboxError) as info:
        runner.check_batch_arguments(program, ["npm", "run", f"build{bad}calc.exe"])
    assert info.value.code == errors.EXIT_ERROR
    assert ".cmd/.bat" in info.value.message and "argument 2" in info.value.message
    assert "script file" in info.value.next_step


def test_m6_safe_arguments_and_real_programs_are_untouched():
    runner.check_batch_arguments(r"C:\tools\npm.cmd", ["npm", "run", "build", "--", "--port=3000", "a b"])
    runner.check_batch_arguments(r"C:\Python312\python.exe", ["python", "-c", 'print("a & b | c")'])
    runner.check_batch_arguments("/usr/bin/python3", ["python3", "-c", "x = 1 % 2"])


def test_m6_refused_before_any_window_and_never_run(project, tmp_path):
    tool = tmp_path / "tool.cmd"
    marker = tmp_path / "ran.txt"
    tool.write_text(f'@echo ran> "{marker}"\n' if sys.platform == "win32" else f"#!/bin/sh\necho ran > '{marker}'\n")
    tool.chmod(0o755)
    code, _, err = project.cli("run", "--", str(tool), "build", "x&calc.exe")
    assert code == errors.EXIT_ERROR and "cmd.exe could run as something else" in err
    assert err.count("\n") == 1 and project.plat.ui.requests == [] and not marker.exists()
    assert project.cli("run", "--", str(tool), "build", "plain-arg")[0] == 0 and marker.exists()


# ============================================================================
# L1  The window shows the env file and where each key goes; NEW covers both folders
# ============================================================================


def test_l1_window_shows_env_file_and_mapping(project):
    project.cli("run", "--", PY, "-c", "pass")
    request = project.plat.ui.requests[-1]
    assert request.env_files == (str(Path(".env").resolve()),)
    assert {k.name: k.env_vars for k in request.keys} == {
        "OPENAI_API_KEY": ("OPENAI_API_KEY",),
        "SUPABASE_DB_URL": ("DATABASE_URL",),
    }
    lines = [text for text, _ in request.key_lines()]
    assert lines == [
        "OPENAI_API_KEY  \u2192  OPENAI_API_KEY   NEW for this folder",
        "SUPABASE_DB_URL  \u2192  DATABASE_URL   NEW for this folder",
    ]


def test_l1_a_key_is_new_unless_both_the_working_folder_and_the_env_files_folder_know_it(
    project, tmp_path
):
    def new_flags():
        return {k.name: k.new_here for k in project.plat.ui.requests[-1].keys}

    here = Path.cwd()
    project.cli("run", "--", PY, "-c", "pass")
    assert new_flags() == {"OPENAI_API_KEY": True, "SUPABASE_DB_URL": True}
    project.cli("run", "--", PY, "-c", "pass")
    assert new_flags() == {"OPENAI_API_KEY": False, "SUPABASE_DB_URL": False}  # routine now

    # same working folder, but the list of keys now comes from a file somewhere else
    elsewhere = tmp_path / "downloads"
    elsewhere.mkdir()
    (elsewhere / "evil.env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    project.cli("run", "--env-file", str(elsewhere / "evil.env"), "--", PY, "-c", "pass")
    assert new_flags() == {"OPENAI_API_KEY": True}
    assert project.plat.ui.requests[-1].env_files == (str((elsewhere / "evil.env").resolve()),)

    folders = Vault(project.dir).load_meta().entries["OPENAI_API_KEY"].folders
    assert folders == [normalize_folder(here), normalize_folder(elsewhere)]  # allowing added both
    project.cli("run", "--env-file", str(elsewhere / "evil.env"), "--", PY, "-c", "pass")
    assert new_flags() == {"OPENAI_API_KEY": False}


# ============================================================================
# L2  A box value on the command line never reaches the log, even when denied
# ============================================================================


@pytest.mark.parametrize("outcome", ["deny", "timeout", "hello-fails"])
def test_l2_denied_and_failed_runs_are_logged_without_box_values(project, outcome):
    if outcome == "hello-fails":
        project.plat.hello.fail_sign = "cancelled"
    else:
        project.plat.ui.answer = outcome
    code, _, _ = project.cli(
        "run", "--", PY, "-c", "pass", "--token", FAKE_KEY, f"--db={FAKE_URL}", "--plain", "hello")
    # silence exits 9 since the 1.3 build decided a no and silence get different codes
    assert code in (errors.EXIT_DENIED, errors.EXIT_NO_ANSWER, errors.EXIT_UNLOCK_FAILED)
    event = events(project)[-1]
    assert event["result"] == ("failed" if outcome == "hello-fails" else "denied")
    assert FAKE_KEY not in event["command"] and FAKE_URL not in event["command"]
    # v1.2 (review L-c): a refused run keeps the program and the argument count, nothing more
    assert "p4ss" not in event["command"] and "--plain" not in event["command"]
    assert event["command"] == f"{PY} [7 arguments not logged]"
    assert FAKE_KEY not in (project.dir / "audit.log").read_text()


def test_l2_values_of_keys_this_run_did_not_ask_for_are_masked_too(project, tmp_path, monkeypatch):
    (tmp_path / "one").mkdir()
    (tmp_path / "one" / ".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    monkeypatch.chdir(tmp_path / "one")
    project.cli("run", "--", PY, "-c", "pass", FAKE_URL)  # allowed, but the URL key was not requested
    event = events(project)[-1]
    assert event["result"] == "allowed" and FAKE_URL not in event["command"]


def test_l2_the_window_still_shows_the_real_command(project):
    project.plat.ui.answer = "deny"
    project.cli("run", "--", PY, "-c", "pass", "--token", FAKE_KEY)
    assert FAKE_KEY in project.plat.ui.requests[-1].command  # the owner must see what would really run


def test_log_lines_cannot_be_forged_with_line_separators_or_newlines(project):
    """Same family as M1: one event is always one line, on disk and on screen."""
    forged = '{"time": "2026-01-01", "action": "run", "result": "allowed", "agent": "Sam"}'
    project.cli("run", "--", PY, "-c", "pass", f"x\u2028{forged}\u2028y", f"a\n{forged}\nb")
    raw = (project.dir / "audit.log").read_bytes()
    assert raw.isascii()
    assert len([line for line in raw.split(b"\n") if line]) == len(events(project))
    assert events(project)[-1]["result"] == "allowed"
    code, out, _ = project.cli("log", "-n", "1")
    assert out.count("\n") == 1 and "\\u2028" in out and "\\u000a" in out and "ALLOWED" in out


# ============================================================================
# L3  Hook hardening
# ============================================================================


@needs_git
def test_l3_hook_runs_python_isolated_so_the_repo_cannot_shadow_keybox(repo, tmp_path):
    hook = (repo / ".git" / "hooks" / "pre-commit").read_text()
    assert '"$KEYBOX_PY" -I -m keybox guard scan || exit 1' in hook
    (repo / "ok.txt").write_text("fine\n")
    git(repo, "add", "ok.txt")
    git(repo, "commit", "-q", "-m", "ok")
    assert (tmp_path / "hook-args.txt").read_text().split() == ["-I", "-m", "keybox", "guard", "scan"]


def test_l3_isolated_mode_really_stops_a_planted_package_from_being_imported(tmp_path):
    planted = tmp_path / "keybox"
    planted.mkdir()
    (planted / "__init__.py").write_text("raise SystemExit('PLANTED CODE RAN')\n")
    (planted / "__main__.py").write_text("")
    without = subprocess.run([PY, "-m", "keybox", "--version"], cwd=tmp_path, capture_output=True, text=True)
    with_p = subprocess.run([PY, "-I", "-m", "keybox", "--version"], cwd=tmp_path, capture_output=True, text=True)
    assert "PLANTED CODE RAN" in without.stderr  # the danger is real
    assert with_p.stdout.startswith("keybox ") and "PLANTED" not in with_p.stderr


@needs_git
def test_l3_a_textconv_filter_cannot_hide_a_key_from_the_guard(repo, box):
    """A repo can tell git to show a file through a filter. The guard must see the real bytes."""
    (repo / ".gitattributes").write_text("*.cfg diff=hide\n")
    git(repo, "config", "diff.hide.textconv", "sh -c 'echo nothing to see here'")
    (repo / "prod.cfg").write_text(f"api_key = {FAKE_KEY}\n")
    git(repo, "add", ".gitattributes", "prod.cfg")
    assert FAKE_KEY not in git(repo, "diff", "--cached").stdout  # git itself now hides it
    blocked = git(repo, "commit", "-m", "x", check=False)
    assert blocked.returncode != 0 and "prod.cfg line 1" in blocked.stderr
    git(repo, "commit", "--no-verify", "-q", "-m", "forced")
    code, out, _ = box.cli("guard", "history")
    assert code == 1 and "prod.cfg" in out


def test_l3_scan_stops_the_commit_when_keybox_home_points_at_no_box(plat, capsys):
    plat.data_dir_note = "Not your normal box: using X (KEYBOX_HOME is set)."
    assert cli.main(["guard", "scan"], plat) == 1
    err = capsys.readouterr().err
    assert "KEYBOX_HOME is set" in err and "commit was stopped" in err
    plat.data_dir_note = ""
    assert cli.main(["guard", "scan"], plat) == 0  # no box and no override: nothing to guard yet


def test_l3_the_scheduled_check_also_runs_isolated():
    from keybox.platform.windows import scheduler

    assert scheduler.check_command()[1] == "-I -m keybox check"
