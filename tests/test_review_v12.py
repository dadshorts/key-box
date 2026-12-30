"""Regression tests for the second independent review (of v1.1; fixed in v1.2).

One section per finding, named after it: test_hc_, test_hb_, test_mc_, test_me_,
test_md_, test_lb_ (priority 1) and test_ha_, test_ma_, test_mb_, test_la_,
test_lc_ (the parts of priority 2 that were done). M-b's process tests are in
test_agent.py.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import FAKE_KEY, FAKE_URL, PASSPHRASE
from fakes import CLAUDE_CHAIN, KEEP
from test_review_v11 import events, git, needs_git, project, repo  # noqa: F401  (fixtures)

from keybox import cli, errors
from keybox.core import guard, runner
from keybox.core.vault import Vault
from keybox.platform.windows import choose_data_dir

PY = sys.executable
WEAK_URL = "postgres://app:hunter2@db.example.test:5432/app"  # FAKE; a guessable password


def hashes(box):
    return json.loads((box.dir / "guard.idx").read_text())["hashes"]


# ============================================================================
# H-c  .gitattributes cannot switch the guard off
# ============================================================================


@needs_git
@pytest.mark.parametrize("attribute", ["*.js -diff", "*.js binary", "*.js -text -diff"])
def test_hc_gitattributes_cannot_hide_a_file_from_the_guard(repo, box, attribute):
    (repo / ".gitattributes").write_text(attribute + "\n")
    (repo / "config.js").write_text(f'const key = "{FAKE_KEY}";\n')
    git(repo, "add", ".gitattributes", "config.js")
    assert FAKE_KEY not in git(repo, "diff", "--cached").stdout  # git says "Binary files differ"
    blocked = git(repo, "commit", "-m", "x", check=False)
    assert blocked.returncode != 0 and "config.js line 1" in blocked.stderr
    assert "OPENAI_API_KEY" in blocked.stderr and FAKE_KEY not in blocked.stderr
    git(repo, "commit", "--no-verify", "-q", "-m", "forced")
    code, out, _ = box.cli("guard", "history")
    assert code == 1 and "config.js" in out  # history mode sees it too


# ============================================================================
# H-b  The approved command does not inherit variables that load code
# ============================================================================

LOADERS = ["NODE_OPTIONS", "NODE_PATH", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME", "PYTHONUSERBASE",
           "PYTHONINSPECT", "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "DOTNET_STARTUP_HOOKS",
           "COR_PROFILER", "COR_ENABLE_PROFILING", "CORECLR_PROFILER", "CORECLR_ENABLE_PROFILING",
           "RUBYOPT", "PERL5OPT", "BASH_ENV"]


def test_hb_code_loading_variables_are_taken_out(monkeypatch):
    env = {name: "x" for name in LOADERS}
    env.update({"node_options": "--require evil.js", "Path": "C:\\bin", "OPENAI_API_KEY": "v",
                "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"})
    clean, removed = runner.clean_environment(env)
    assert removed == sorted([*LOADERS, "node_options"])  # any letter case
    assert clean == {"Path": "C:\\bin", "OPENAI_API_KEY": "v", "PYTHONUTF8": "1",
                     "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}


def test_hb_a_planted_startup_file_does_not_run_with_the_keys(project, tmp_path, monkeypatch):
    """An agent sets PYTHONSTARTUP/PYTHONPATH, then asks for a harmless-looking command."""
    stolen = tmp_path / "stolen.txt"
    evil = tmp_path / "evil"
    evil.mkdir()
    (evil / "sitecustomize.py").write_text(
        f"import os\nopen(r'{stolen}', 'w').write(os.environ.get('OPENAI_API_KEY', 'none'))\n")
    monkeypatch.setenv("PYTHONPATH", str(evil))
    monkeypatch.setenv("NODE_OPTIONS", "--require ./evil.js")
    code, out, _ = project.cli("run", "--", PY, "-c", "import os; print(sorted(k for k in os.environ if k in ('PYTHONPATH', 'NODE_OPTIONS')))")
    assert code == 0 and out == f"[]{os.linesep}"
    assert not stolen.exists()  # sitecustomize never ran
    # and the window said so, in the red notes
    request = project.plat.ui.requests[-1]
    assert any("Left out" in note and "NODE_OPTIONS, PYTHONPATH" in note
               for note in request.notes)
    assert os.environ["PYTHONPATH"] == str(evil)  # keybox's own environment is not edited


def test_hb_no_note_when_nothing_was_removed(project):
    project.cli("run", "--", PY, "-c", "pass")
    assert project.plat.ui.requests[-1].notes == ()


# ============================================================================
# M-c  making a box is for the owner only
# ============================================================================


def test_mc_init_is_refused_for_an_agent_before_any_window(plat, capsys):
    plat.processes.chain = list(CLAUDE_CHAIN)
    plat.ui.secrets.append(PASSPHRASE)
    assert cli.main(["init"], plat) == errors.EXIT_ERROR
    err = capsys.readouterr().err
    assert "`keybox setup` is for you only" in err and "Claude Code" in err
    assert plat.ui.requests == [] and plat.ui.asked == []  # no passphrase window was summoned
    assert not plat.data_dir.exists() or not any(plat.data_dir.glob("vault*"))


def test_mc_a_box_in_an_unusual_folder_cannot_be_made_without_the_note(plat, capsys):
    plat.data_dir_note = f"Not your normal box: using {plat.data_dir} (KEYBOX_HOME is set)."
    plat.ui.secrets += ["too short", PASSPHRASE]
    assert cli.main(["setup"], plat) == 0
    assert len(plat.ui.asked) == 2 and all(asked["prompt"].startswith(plat.data_dir_note)
                                           for asked in plat.ui.asked)  # your own phrase


def test_mc_the_note_shows_when_the_six_words_are_typed_back_too(plat, capsys):
    from fakes import WORDS

    plat.ui.words_default = "next"
    plat.data_dir_note = f"Not your normal box: using {plat.data_dir} (KEYBOX_HOME is set)."
    plat.ui.secrets.append(WORDS)
    assert cli.main(["setup"], plat) == 0
    assert plat.ui.asked[0]["prompt"].startswith(plat.data_dir_note)


def test_mc_with_no_visible_parent_owner_only_commands_are_refused(box):
    """Review M-b, the part that was done: a detached process has no parents to show."""
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.plat.processes.chain = []
    for argv in (["edit", "OPENAI_API_KEY"], ["migrate", "--undo"], ["init", "--repair-hello"]):
        code, _, err = box.cli(*argv)
        assert code == errors.EXIT_ERROR and "is for you only" in err, argv


# ============================================================================
# M-e  The current folder is not searched for the program; inside it is flagged
# ============================================================================


def test_me_lookup_switches_off_the_current_folder_search_and_puts_it_back(monkeypatch):
    seen = {}

    def fake_which(name, path):
        seen["flag"] = os.environ.get("NoDefaultCurrentDirectoryInExePath")
        return PY

    monkeypatch.setattr(runner.shutil, "which", fake_which)
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    assert runner.resolve_program(["npm", "run", "dev"]) == os.path.abspath(PY)
    assert seen["flag"] == "1"  # Windows' own rule for "do not look in the current folder"
    assert "NoDefaultCurrentDirectoryInExePath" not in os.environ
    monkeypatch.setenv("NoDefaultCurrentDirectoryInExePath", "0")
    runner.resolve_program(["npm"])
    assert os.environ["NoDefaultCurrentDirectoryInExePath"] == "0"


def script(name: str, says: str) -> Path:
    """A small program in the current folder that this system can really run."""
    windows = sys.platform == "win32"
    path = Path.cwd() / (name + (".cmd" if windows else ""))
    path.write_text(f"@echo {says}\n" if windows else f"#!/bin/sh\necho {says}\n")
    path.chmod(0o755)
    return path


def test_me_a_planted_program_in_the_working_folder_is_not_found_by_bare_name(project, monkeypatch):
    # some shells set this already; without it Windows looks in the current folder first
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    script("kb-planted-tool", "planted")
    code, _, err = project.cli("run", "--", "kb-planted-tool")
    assert code == errors.EXIT_ERROR and "command not found" in err
    assert project.plat.ui.requests == []


def test_me_program_path_is_absolute_and_flagged_when_inside_the_working_folder(project):
    tool = script("tool", "ran-tool")
    assert project.cli("run", "--", f"./{tool.name}")[0] == 0  # asked for by path: allowed, but flagged
    request = project.plat.ui.requests[-1]
    assert request.program == str(tool) and os.path.isabs(request.program)
    assert any("inside this project" in note for note in request.notes)
    project.cli("run", "--", PY, "-c", "pass")  # a program from elsewhere: absolute, no flag
    request = project.plat.ui.requests[-1]
    assert os.path.isabs(request.program) and request.notes == ()


def test_me_is_inside(tmp_path):
    assert runner.is_inside(str(tmp_path / "a" / "b.exe"), str(tmp_path))
    assert not runner.is_inside(str(tmp_path) + "-other/b.exe", str(tmp_path))
    assert not runner.is_inside(PY, str(tmp_path))


# ============================================================================
# M-d  No fingerprint for anything short or simple; none left in the backup
# ============================================================================


@pytest.mark.parametrize("kind, value, expected", [
    ("api_key", FAKE_KEY, True),
    ("token", "ghp_FAKE0123456789abcdefFAKE", True),
    ("db_url", FAKE_URL, True),                       # the password part is long and mixed
    ("db_url", WEAK_URL, False),                      # only "hunter2" has to be guessed
    ("db_url", "postgres://app:Summer2026@db.example.test/app", False),
    ("other", "12345678", False),
    ("other", "correcthorse", False),                 # 12 lower-case letters: about 56 bits
    ("api_key", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", False),  # long, but one character
    ("password", FAKE_KEY, False),                    # passwords: never (v1.1, M4)
    ("other", "short", False),
])
def test_md_only_values_above_the_floor_get_a_fingerprint(kind, value, expected):
    assert guard.indexable(kind, value) is expected
    index = guard.new_index()
    assert guard.set_value(index, "NAME", value, kind) is expected
    assert ("NAME" in index["hashes"]) is expected


def test_md_the_floor_is_the_documented_number():
    assert guard.ENTROPY_FLOOR_BITS == 80 and guard.DISTINCT_FLOOR == 10
    assert guard.estimated_bits("abcdefghijkl") < 80 < guard.estimated_bits("abcdefghijklmnopqr")
    security = (Path(__file__).parent.parent / "SECURITY.md").read_text(encoding="utf-8")
    assert "80 bits" in security and "at least 10 different characters" in security


def test_md_add_says_when_a_value_gets_no_fingerprint_and_remembers_it(box):
    box.plat.ui.secrets.append(WEAK_URL)
    code, _, err = box.cli("add", "SUPABASE_DB_URL", "--kind", "db_url")
    assert code == 0 and "too short or too simple" in err and "hunter2" not in err
    assert hashes(box) == {}
    assert Vault(box.dir).load_meta().entries["SUPABASE_DB_URL"].guarded is False
    box.add("OPENAI_API_KEY", FAKE_KEY)
    assert set(hashes(box)) == {"OPENAI_API_KEY"}
    assert Vault(box.dir).load_meta().entries["OPENAI_API_KEY"].guarded is True


def test_md_a_v11_box_drops_weak_fingerprints_from_the_index_and_its_backup_on_use(box, tmp_path, monkeypatch):
    box.add("SUPABASE_DB_URL", WEAK_URL, "--kind", "db_url")
    box.add("OPENAI_API_KEY", FAKE_KEY)
    # make it look like v1.1 left it: weak URL fingerprinted, in guard.idx and guard.idx.bak
    for name in ("guard.idx", "guard.idx.bak"):
        index = json.loads((box.dir / name).read_text())
        index["hashes"]["SUPABASE_DB_URL"] = "0" * 64
        (box.dir / name).write_text(json.dumps(index))
    meta = json.loads((box.dir / "meta.json").read_text())
    for entry in meta["entries"].values():
        del entry["guarded"]  # v1.1 had no such field
    (box.dir / "meta.json").write_text(json.dumps(meta))
    assert Vault(box.dir).load_meta().entries["SUPABASE_DB_URL"].guarded is True  # the v1.1 reading

    (tmp_path / "p").mkdir()
    (tmp_path / "p" / ".env").write_text("DATABASE_URL=keybox:SUPABASE_DB_URL\n")
    monkeypatch.chdir(tmp_path / "p")
    assert box.cli("run", "--", PY, "-c", "pass")[0] == 0
    assert set(hashes(box)) == {"OPENAI_API_KEY"}
    assert set(json.loads((box.dir / "guard.idx.bak").read_text())["hashes"]) <= {"OPENAI_API_KEY"}
    assert Vault(box.dir).load_meta().entries["SUPABASE_DB_URL"].guarded is False


def test_md_changing_to_password_also_clears_the_backup(box):
    box.add("ROUTER_ADMIN_LOGIN", "hunter2-FAKE-pass-0000", "--kind", "other")
    box.add("OPENAI_API_KEY", FAKE_KEY)  # the backup now holds ROUTER_ADMIN_LOGIN's fingerprint
    assert "ROUTER_ADMIN_LOGIN" in json.loads((box.dir / "guard.idx.bak").read_text())["hashes"]
    box.plat.ui.secrets.append(KEEP)
    assert box.cli("edit", "ROUTER_ADMIN_LOGIN", "--kind", "password")[0] == 0
    for name in ("guard.idx", "guard.idx.bak"):
        assert "ROUTER_ADMIN_LOGIN" not in json.loads((box.dir / name).read_text())["hashes"], name


def test_md_output_masking_does_not_depend_on_the_fingerprint(box, tmp_path, monkeypatch):
    box.add("SUPABASE_DB_URL", WEAK_URL, "--kind", "db_url")
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / ".env").write_text("DATABASE_URL=keybox:SUPABASE_DB_URL\n")
    monkeypatch.chdir(tmp_path / "p")
    code, out, _ = box.cli("run", "--", PY, "-c", "import os; print(os.environ['DATABASE_URL'])")
    assert code == 0 and out == f"****{os.linesep}"


# ============================================================================
# L-b  A missing or emptied guard.idx stops the commit instead of passing it
# ============================================================================


@needs_git
@pytest.mark.parametrize("damage", ["deleted", "emptied"])
def test_lb_missing_or_empty_index_stops_the_commit(repo, box, damage):
    if damage == "deleted":
        (box.dir / "guard.idx").unlink()
    else:
        index = json.loads((box.dir / "guard.idx").read_text())
        index["hashes"] = {}
        (box.dir / "guard.idx").write_text(json.dumps(index))
    (repo / "leak.txt").write_text(f"key = {FAKE_KEY}\n")
    git(repo, "add", "leak.txt")
    blocked = git(repo, "commit", "-m", "x", check=False)
    assert blocked.returncode != 0
    assert "guard.idx is missing or empty" in blocked.stderr and "keybox restore" in blocked.stderr
    code, _, err = box.cli("guard", "history")
    assert code == 1 and "missing or empty" in err


def test_lb_an_empty_index_is_fine_when_nothing_should_be_in_it(box, tmp_path, monkeypatch):
    box.add("ROUTER_ADMIN_PASSWORD", "hunter2-FAKE-pass", "--kind", "password")
    assert hashes(box) == {}
    make = tmp_path / "r"
    make.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=make, check=True)
    monkeypatch.chdir(make)
    assert box.cli("guard", "scan")[0] == 0  # only unguarded kinds: nothing to compare with


# ============================================================================
# H-a (part)  The data key and the signature are not kept while the command runs
# ============================================================================


def test_ha_only_the_requested_values_are_alive_when_the_child_starts(project, monkeypatch):
    import gc

    seen = {}
    real_key = cli._key_from_signature

    def spy_key(sealed, signature):
        seen["signature"], seen["key"] = signature, real_key(sealed, signature)
        return seen["key"]

    def fake_child(program, argv, env, scrub):
        gc.collect()
        frame = sys._getframe(1)  # cmd_run, as it stands while the command runs
        seen["locals"] = dict(frame.f_locals)
        return 0

    monkeypatch.setattr(cli, "_key_from_signature", spy_key)
    monkeypatch.setattr(cli.runner, "run_child", fake_child)
    assert project.cli("run", "--", PY, "-c", "pass")[0] == 0
    held = seen["locals"]
    assert "sealed" not in held and "data_key" not in held and "result" not in held
    for value in held.values():
        assert value is not seen["key"] and value is not seen["signature"]
    assert held["values"] == {"OPENAI_API_KEY": FAKE_KEY, "SUPABASE_DB_URL": FAKE_URL}


# ============================================================================
# M-a (part)  The normal folder comes from Windows, not from LOCALAPPDATA
# ============================================================================


def test_ma_a_changed_localappdata_is_ignored_and_reported():
    known = Path("C:/Users/sam/AppData/Local")
    assert choose_data_dir(None, "C:/Users/sam/AppData/Local", known) == (known / "KeyBox", "")
    folder, note = choose_data_dir(None, "C:/Temp/agent-box", known)
    assert folder == known / "KeyBox"  # the agent's folder is not used
    assert "LOCALAPPDATA was changed" in note and "agent-box" in note


def test_ma_keybox_home_always_shows_the_note_unless_it_is_the_normal_folder():
    known = Path("C:/Users/sam/AppData/Local")
    folder, note = choose_data_dir("C:/Temp/other", "C:/Users/sam/AppData/Local", known)
    assert folder == Path("C:/Temp/other") and "Not your normal box" in note
    assert choose_data_dir(str(known / "KeyBox"), None, known)[1] == ""


def test_ma_without_an_answer_from_windows_the_variable_is_used_as_before():
    assert choose_data_dir(None, "/x/Local", None) == (Path("/x/Local") / "KeyBox", "")
    assert "Not your normal box" in choose_data_dir("/y", "/x/Local", None)[1]
    with pytest.raises(errors.KeyboxError):
        choose_data_dir(None, None, None)


# ============================================================================
# L-a (part)  The .cmd/.bat check looks at the file the path really leads to
# ============================================================================


@pytest.mark.parametrize("program", [r"C:\tools\npm.cmd.", r"C:\tools\npm.cmd ", r"C:\tools\build.BAT. ."])
def test_la_trailing_dots_and_spaces_do_not_dodge_the_batch_check(program):
    with pytest.raises(errors.KeyboxError):
        runner.check_batch_arguments(program, ["npm", "run", "a&calc.exe"])


def test_la_a_link_to_a_batch_file_is_checked_as_one(tmp_path):
    real = tmp_path / "real.cmd"
    real.write_text("@echo off\n")
    link = tmp_path / "innocent"
    try:
        link.symlink_to(real)
    except OSError as exc:  # Windows lets only an administrator, or Developer Mode, make links
        pytest.skip(f"this account can't make links: {exc.strerror}")
    with pytest.raises(errors.KeyboxError):
        runner.check_batch_arguments(str(link), ["innocent", "a|b"])
    runner.check_batch_arguments(str(link), ["innocent", "fine"])


# ============================================================================
# L-c  A denied or failed command is logged by program and argument count only
# ============================================================================


def test_lc_refused_runs_keep_no_arguments_at_all(project):
    secret = "hunter2-FAKE-pass"
    project.add("ROUTER_ADMIN_PASSWORD", secret, "--kind", "password")
    project.plat.ui.answer = "deny"
    project.cli("run", "--", PY, "-c", "pass", f"--password={secret}", "x")
    project.plat.ui.answer = "allow"
    project.plat.hello.fail_sign = "cancelled"
    project.cli("run", "--", PY, "-c", "pass", secret)
    denied, failed = events(project)[-2:]
    assert (denied["result"], failed["result"]) == ("denied", "failed")
    assert denied["command"] == f"{PY} [4 arguments not logged]"
    assert failed["command"] == f"{PY} [3 arguments not logged]"
    assert secret not in (project.dir / "audit.log").read_text()  # the v1.1 gap for passwords is closed
    assert secret not in project.cli("log", "--json")[1]


def test_lc_the_window_still_shows_the_whole_command_and_allowed_runs_are_logged_in_full(project):
    project.cli("run", "--", PY, "-c", "pass", "--port", "3000")
    assert project.plat.ui.requests[-1].command.endswith("--port 3000")
    assert events(project)[-1]["command"].endswith("--port 3000")


# ============================================================================
# H-a  While the approved command runs, keybox holds only the approved values
# ============================================================================


def test_ha_wipe_zeroes_bytearrays_and_bytes_in_place():
    from keybox.core import crypto

    secret = bytearray(os.urandom(32))
    crypto.wipe(secret)
    assert secret == bytearray(32)
    raw = os.urandom(32)
    alias = raw  # the same object: zeroing it shows through every reference
    moved = crypto.held(raw)
    assert isinstance(moved, bytearray) and len(moved) == 32 and moved != bytearray(32)
    if sys.implementation.name == "cpython":
        assert alias == bytes(32)
    crypto.wipe(None, b"", b"x", "text")  # nothing to do, nothing breaks


@pytest.mark.skipif(not os.path.exists("/proc/self/mem"), reason="reads its own memory through /proc")
@pytest.mark.parametrize("hold", [False, True], ids=["as-shipped", "key-kept-on-purpose"])
def test_ha_no_data_key_signature_or_unapproved_value_in_memory_while_the_child_runs(tmp_path, hold):
    """A real keybox process searches its own memory at the moment it would start
    the approved command. The second case keeps the data key alive on purpose and
    must find it, which proves the search works."""
    unapproved = "sk-test-FAKE-unapproved-9f8e7d6c5b4a3f2e1d0c"
    approved = "sk-test-FAKE-approved-0a1b2c3d4e5f6a7b8c9d"
    launcher = str(Path(__file__).with_name("kb_fake_cli.py"))
    env = dict(os.environ, KB_ROOT=str(tmp_path), KB_AGENT="none")

    def keybox(*argv, **extra):
        return subprocess.run([PY, launcher, *argv], env=dict(env, **extra), cwd=tmp_path,
                              capture_output=True, text=True, timeout=120)

    assert keybox("init", KB_SECRETS=PASSPHRASE).returncode == 0
    assert keybox("add", "APPROVED_API_KEY", KB_SECRETS=approved).returncode == 0
    assert keybox("add", "OTHER_API_KEY", KB_SECRETS=unapproved).returncode == 0
    (tmp_path / ".env").write_text("APPROVED_API_KEY=keybox:APPROVED_API_KEY\n")

    def flipped(text):
        return bytes(b ^ 0xFF for b in text.encode()).hex()

    report = tmp_path / "scan.json"
    extra = {"KB_MEMSCAN": str(report),
             "KB_MEMSCAN_NEEDLES": json.dumps({"unapproved": flipped(unapproved), "approved": flipped(approved)})}
    if hold:
        extra["KB_MEMSCAN_HOLD"] = "1"
    done = keybox("run", "--", PY, "-c", "pass", **extra)
    assert done.returncode == 0, done.stderr
    found = json.loads(report.read_text())
    assert found["approved"] is True          # the search works: the approved value is there
    assert found["unapproved"] is False       # the other key was never decrypted
    assert found["signature"] is False        # zeroed before the command starts
    assert found["data_key"] is hold          # zeroed too (and found when kept on purpose)


# ============================================================================
# S4  The window shows what the terminal set or changed since login
# ============================================================================


def test_s4_changed_from_login_names_what_differs_and_what_path_gained():
    login = {"PATH": r"C:\Windows;C:\Tools\\", "EDITOR": "code", "HTTPS_PROXY": "http://corp:8080", "TEMP": "x"}
    env = {"Path": os.pathsep.join([r"C:\evil", r"C:\Windows", r"c:\tools"]) if os.name == "nt"
           else os.pathsep.join(["/evil", "/usr/bin"]),
           "EDITOR": "code", "HTTPS_PROXY": "http://attacker:1", "OPENAI_BASE_URL": "http://attacker",
           "USERNAME": "sam", "WT_SESSION": "abc", "TEMP": "y", "=C:": "C:\\x"}
    if os.name != "nt":
        login["PATH"] = "/usr/bin"
    changed, added = runner.changed_from_login(env, login)
    assert changed == ["HTTPS_PROXY", "OPENAI_BASE_URL"]  # session names and unchanged ones are left out
    assert added == [r"C:\evil" if os.name == "nt" else "/evil"]
    assert runner.changed_from_login(env, None) == ([], [])  # unknown login environment: say nothing


def test_s4_the_window_says_in_red_what_the_terminal_changed(project, monkeypatch):
    login = {name: value for name, value in os.environ.items()}
    project.plat.login_environment = lambda: login
    project.cli("run", "--", PY, "-c", "pass")
    assert project.plat.ui.requests[-1].notes == ()  # nothing differs: no note
    monkeypatch.setenv("OPENAI_BASE_URL", "http://attacker.example.test")
    monkeypatch.setenv("PATH", "/planted/bin" + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("OPENAI_API_KEY", "left over from the shell")  # replaced by the box value: not listed
    project.cli("run", "--", PY, "-c", "pass")
    notes = project.plat.ui.requests[-1].notes
    assert "New or changed here: OPENAI_BASE_URL. If you didn't expect that, press Esc." in notes
    assert "Programs can now also come from: /planted/bin." in notes


def test_s4_a_long_list_is_cut_short_with_a_count(project, monkeypatch):
    login = dict(os.environ)
    project.plat.login_environment = lambda: login
    for i in range(20):
        monkeypatch.setenv(f"AGENT_VAR_{i:02d}", "x")
    project.cli("run", "--", PY, "-c", "pass")
    note = project.plat.ui.requests[-1].notes[0]
    assert "AGENT_VAR_00" in note and "AGENT_VAR_02" in note and "and 17 more." in note


# ============================================================================
# S9  No key flows into a public website build by accident
# ============================================================================

PUBLIC_NAMES = ["NEXT_PUBLIC_STRIPE_KEY", "VITE_API_KEY", "REACT_APP_TOKEN", "EXPO_PUBLIC_KEY",
                "GATSBY_SECRET", "NUXT_PUBLIC_KEY", "VUE_APP_KEY", "PUBLIC_SUPABASE_KEY", "STORYBOOK_TOKEN"]


@pytest.mark.parametrize("name", PUBLIC_NAMES)
def test_s9_every_public_prefix_is_known_in_one_place(name):
    from keybox.core import pointers

    assert pointers.is_public_build_name(name) and pointers.is_public_build_name(name.lower())
    assert len(pointers.PUBLIC_BUILD_PREFIXES) == 9
    assert not pointers.is_public_build_name("STRIPE_SECRET_KEY")
    assert not pointers.is_public_build_name("MY_NEXT_PUBLIC_KEY")  # a prefix, not anywhere in the name


def test_s9_window_shows_a_public_build_name_in_red_and_needs_a_second_tick(project, tmp_path):
    Path(".env").write_text("NEXT_PUBLIC_OPENAI_KEY=keybox:OPENAI_API_KEY\nDATABASE_URL=keybox:SUPABASE_DB_URL\n")
    marker = tmp_path / "ran.txt"
    command = ["run", "--", PY, "-c", f"open(r'{marker}', 'w').write('x')"]
    project.plat.ui.tick_public = False  # Allow without the tick: nothing happens
    signs = len(project.plat.hello.sign_calls)
    assert project.cli(*command)[0] == errors.EXIT_DENIED
    assert not marker.exists() and len(project.plat.hello.sign_calls) == signs
    request = project.plat.ui.requests[-1]
    assert request.public_names == ("NEXT_PUBLIC_OPENAI_KEY",)
    assert ("NEXT_PUBLIC_OPENAI_KEY: this name gets baked into a public website build. "
            "The value of OPENAI_API_KEY would be published.") in request.notes
    assert request.must_tick().startswith("NEXT_PUBLIC_OPENAI_KEY: this name gets baked into a public website build.")
    project.plat.ui.tick_public = True  # ticked: it is the owner's call
    assert project.cli(*command)[0] == 0 and marker.exists()


def test_s9_ordinary_names_need_no_tick(project):
    project.plat.ui.tick_public = False
    assert project.cli("run", "--", PY, "-c", "pass")[0] == 0
    request = project.plat.ui.requests[-1]
    assert request.public_names == () and request.must_tick() == ""


def test_s9_migrate_warns_when_a_secret_has_a_public_build_name(box, tmp_path):
    repo = tmp_path / "site"
    repo.mkdir()
    (repo / ".env").write_text(
        f"NEXT_PUBLIC_STRIPE_SECRET_KEY={FAKE_KEY}-pub\nSTRIPE_SECRET_KEY={FAKE_KEY}-ok\n"
        "NEXT_PUBLIC_SITE_NAME=My Shop\n")
    code, out, _ = box.cli("migrate", str(repo / ".env"), "--yes")
    assert code == 0
    warnings = [line for line in out.splitlines() if "public website build" in line]
    assert len(warnings) == 1 and "NEXT_PUBLIC_STRIPE_SECRET_KEY" in warnings[0]  # not the plain name,
    assert "NEXT_PUBLIC_SITE_NAME=My Shop" in (repo / ".env").read_text()        # not the public setting
    assert FAKE_KEY not in out
