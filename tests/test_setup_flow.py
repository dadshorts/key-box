"""`keybox setup` and `keybox start-over`, on the fakes (UX-01, UX-03, WORK-01
amendment 1, WORK-02, WORK-11, SEC-07). Fake keys, a fake home folder, a fake
Windows Hello: nothing here touches the real PC."""

import json
import subprocess

import pytest
from conftest import FAKE_KEY
from fakes import CLAUDE_CHAIN, WORDS, WRONG_WORDS, make_platform

from keybox import errors, setupflow
from keybox.cli import main
from keybox.core import aitools, crypto, pause, startover
from keybox.core.vault import Vault, data_key_from_passphrase, normalize_folder
from keybox.platform.base import HelloTimeout

OWN = "my own long recovery phrase FAKE"


@pytest.fixture
def pc(tmp_path, capsys):
    """A PC with no box yet. Claude Code and Codex are installed; Antigravity isn't."""
    plat = make_platform(tmp_path)
    (plat.home / ".claude").mkdir(parents=True)
    (plat.home / ".codex").mkdir(parents=True)
    plat.capsys = capsys
    return plat


def setup(plat, *argv):
    plat.capsys.readouterr()
    code = main(["setup", *argv], plat)
    captured = plat.capsys.readouterr()
    return code, captured.out, captured.err


def phrase_opens(plat, phrase, folder=None):
    sealed = Vault(folder or plat.data_dir).load_sealed()
    try:
        data_key_from_passphrase(sealed, phrase)
        return True
    except crypto.WrongKey:
        return False


def all_text(*folders):
    chunks = []
    for folder in folders:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                chunks.append(path.read_bytes().decode("utf-8", "replace"))
    return "\n".join(chunks)


# --- UX-01: five stops, three Hello prompts at most ---------------------------------------


def test_ux01_setup_end_to_end_in_its_stops(pc):
    pc.ui.secrets.append(WORDS)
    code, out, err = setup(pc)
    assert code == 0, err
    assert len(pc.ui.shown_words) == 1 and len(pc.ui.shown_words[0]) == 6  # stop 2: write them
    assert len(pc.ui.asked) == 1  # stop 3: typed back once
    assert pc.ui.windows == [setupflow.HELLO_SENTENCE]  # stop 4, with the PIN sentence
    assert "PIN or fingerprint" in setupflow.HELLO_SENTENCE
    assert len(pc.hello.enroll_calls) + len(pc.hello.sign_calls) <= 3  # Hello prompts
    assert len(pc.ui.tools_offered) == 1  # stop 5: Enter
    assert Vault(pc.data_dir).exists() and pc.scheduler.installs == 1
    assert phrase_opens(pc, " ".join(pc.ui.shown_words[0]))
    assert pc.ui.notices[-1][0] == "Key Box is ready"


# --- UX-03: AI tools listed ticked; untick to leave one alone; one line to paste -----------


def test_ux03_found_tools_are_listed_ticked_and_connected(pc):
    pc.ui.secrets.append(WORDS)
    code, out, _ = setup(pc)
    assert code == 0
    offered = pc.ui.tools_offered[0]
    assert offered == [("claude-code", "Claude Code", True), ("codex", "Codex", True),
                       ("antigravity", "Antigravity", False)]
    claude_md = (pc.home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8")
    assert aitools.BEGIN in claude_md and "keybox run --" in claude_md
    settings = json.loads((pc.home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert "_pause-hook" in json.dumps(settings) and "Read(//**/.env)" in settings["permissions"]["deny"]
    assert "Connected Claude Code." in out
    assert out.count(aitools.PASTE_LINE) == 2  # Codex (not verified yet) and Antigravity (not found)
    assert "Antigravity wasn't found" in out


def test_ux03_an_unticked_tool_is_left_alone_with_exactly_one_line_to_paste(pc):
    pc.ui.secrets.append(WORDS)
    pc.ui.untick = {"claude-code"}
    code, out, _ = setup(pc)
    assert code == 0
    assert list((pc.home / ".claude").iterdir()) == []  # untouched
    left = [line for line in out.splitlines() if line.startswith("Left Claude Code alone")]
    assert len(left) == 1 and left[0].endswith(aitools.PASTE_LINE)
    assert str(pc.home / ".claude" / "CLAUDE.md") in left[0]


# --- WORK-02: the "if not" paths ----------------------------------------------------------


def test_work02_mistyped_words_are_shown_again(pc):
    pc.ui.secrets += [WRONG_WORDS, WORDS]
    code, _, err = setup(pc)
    assert code == 0, err
    assert len(pc.ui.shown_words) == 2
    assert pc.ui.asked[1]["prompt"].startswith(setupflow.NOT_MATCHING)
    assert phrase_opens(pc, " ".join(pc.ui.shown_words[1]))
    assert not phrase_opens(pc, " ".join(pc.ui.shown_words[0]))


@pytest.mark.parametrize("quit_at", ["words", "typing back", "hello"])
def test_work02_quitting_before_stop_4_leaves_no_box_and_a_rerun_works(pc, quit_at):
    if quit_at == "words":
        pc.ui.word_answers.append(None)
    elif quit_at == "typing back":
        pc.ui.secrets.append(None)
    else:
        pc.ui.secrets.append(WORDS)
        pc.hello.fail_enroll = "cancelled"
        pc.ui.confirm_answer = False  # "Try again?" No
    code, _, err = setup(pc)
    assert code != 0 and "Next:" in err
    assert not Vault(pc.data_dir).exists()
    assert not (pc.home / ".claude" / "CLAUDE.md").exists()  # no tool touched either
    pc.hello.fail_enroll = None
    pc.ui.secrets.append(WORDS)
    code, _, err = setup(pc)
    assert code == 0, err
    assert Vault(pc.data_dir).exists()


def test_work02_a_missed_hello_asks_again_and_keeps_the_six_words(pc):
    """The owner walked away at Hello on 21 Dec and had to write six new words."""
    pc.ui.secrets.append(WORDS)
    pc.ui.confirm_answer = True
    real, missed = pc.hello.enroll, []

    def enroll(credential, hwnd):
        if len(missed) < 2:
            missed.append(credential)
            raise HelloTimeout("no answer")
        real(credential, hwnd)

    pc.hello.enroll = enroll
    code, _, err = setup(pc)
    assert code == 0, err
    assert len(missed) == 2 and pc.ui.confirms == [
        f"Windows Hello failed or was cancelled (no answer). {setupflow.HELLO_AGAIN}"] * 2
    assert len(pc.ui.shown_words) == 1  # the same paper still counts
    assert phrase_opens(pc, " ".join(pc.ui.shown_words[0]))


def test_work02_no_after_a_missed_hello_stops_setup(pc):
    pc.ui.secrets.append(WORDS)
    pc.ui.confirm_answer = False
    pc.hello.fail_enroll = "cancelled"
    code, _, err = setup(pc)
    assert code == errors.EXIT_UNLOCK_FAILED and len(pc.ui.confirms) == 1
    assert not Vault(pc.data_dir).exists()


def test_work02_no_pin_opens_windows_page_and_makes_nothing(pc):
    opened = []
    pc.open_signin_options = lambda: opened.append(True)
    pc.hello.is_available = False
    code, _, err = setup(pc)
    assert code == errors.EXIT_ERROR and opened == [True]
    assert "sign-in page opened" in err and pc.ui.shown_words == []
    assert not Vault(pc.data_dir).exists()


def test_work02_a_rerun_after_the_box_exists_goes_straight_to_the_ai_tools(pc):
    pc.ui.secrets.append(WORDS)
    pc.ui.close_tools = True  # quit at stop 5: the box exists, no tool connected
    assert setup(pc)[0] == 0
    assert not (pc.home / ".claude" / "CLAUDE.md").exists()
    pc.ui.close_tools = False
    code, out, _ = setup(pc)
    assert code == 0 and len(pc.ui.shown_words) == 1  # no new words
    assert "Connected Claude Code." in out


def test_own_phrase_needs_12_characters(pc):
    pc.ui.word_answers.append("own")
    pc.ui.secrets += ["too short", OWN]
    code, _, err = setup(pc)
    assert code == 0, err
    assert pc.ui.asked[1]["prompt"].startswith("That phrase is too short.")
    assert pc.ui.asked[0]["confirm"] is True  # typed twice
    assert phrase_opens(pc, OWN)


def test_s5_an_agent_cannot_run_setup_or_undo(pc):
    pc.processes.chain = list(CLAUDE_CHAIN)
    for argv in ([], ["--undo"]):
        code, _, err = setup(pc, *argv)
        assert code == errors.EXIT_ERROR and "for you only" in err and "Claude Code" in err
    assert pc.ui.shown_words == [] and not Vault(pc.data_dir).exists()


# --- SEC-07: the words are never on disk, in the log, on screen output or the clipboard -----


def test_sec07_the_words_are_never_written_anywhere(pc):
    pc.ui.secrets.append(WORDS)
    code, out, err = setup(pc)
    assert code == 0
    shown = pc.ui.shown_words[0]
    phrase = " ".join(shown)
    everything = all_text(pc.data_dir, pc.home) + out + err
    assert phrase not in everything
    assert not all(word in everything for word in shown)


# --- WORK-01, amendment 1: uninstall keeps the person's edits --------------------------------


def test_work01_undo_restores_unchanged_files_and_keeps_later_edits(pc):
    settings = pc.home / ".claude" / "settings.json"
    original = b'{\n  "model": "opus"\n}\n'
    settings.write_bytes(original)
    pc.ui.secrets.append(WORDS)
    assert setup(pc)[0] == 0
    claude_md = pc.home / ".claude" / "CLAUDE.md"
    claude_md.write_text(claude_md.read_text(encoding="utf-8") + "\nMy own rule.\n", encoding="utf-8")
    code, out, _ = setup(pc, "--undo")
    assert code == 0
    assert settings.read_bytes() == original  # unchanged since setup: byte for byte
    kept = claude_md.read_text(encoding="utf-8")
    assert "My own rule." in kept and aitools.BEGIN not in kept  # only Key Box's text went
    assert setup(pc, "--undo")[1].strip() == "No AI tool settings to put back."


def test_the_uninstaller_runs_setup_undo_before_removing_the_program():
    from pathlib import Path

    text = (Path(__file__).resolve().parent.parent / "scripts" / "uninstall.ps1").read_text(encoding="utf-8")
    assert "-m keybox setup --undo" in text
    assert text.index("setup --undo") < text.index("Remove the program folder")


# --- the AI tools' hook (T12) -------------------------------------------------------------


def test_the_pause_hook_blocks_browser_tools_during_a_key_change(pc, monkeypatch):
    import io
    import sys

    def hook(tool):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"tool_name": tool})))
        return main(["_pause-hook"], pc)

    pc.data_dir.mkdir(parents=True)
    assert hook("mcp__claude-in-chrome__navigate") == 0
    pause.start_key_change(pause.marker_path(pc.data_dir))
    assert hook("mcp__claude-in-chrome__navigate") == 2
    assert hook("Bash") == 0
    assert setupflow.hook_command()[1:] == ["-I", "-m", "keybox", "_pause-hook"]


# --- WORK-11: start over -------------------------------------------------------------------


@pytest.fixture
def ready(pc):
    """Set up, with one key added from a project."""
    pc.ui.secrets.append(WORDS)
    assert setup(pc)[0] == 0
    pc.old_phrase = " ".join(pc.ui.shown_words[-1])
    return pc


def start_over(plat):
    plat.capsys.readouterr()
    code = main(["start-over"], plat)
    captured = plat.capsys.readouterr()
    return code, captured.out, captured.err


def add_key(plat, folder, value=FAKE_KEY, name="OPENAI_API_KEY"):
    import os

    here = os.getcwd()
    os.chdir(folder)
    try:
        plat.ui.secrets.append(value)
        assert main(["add", name], plat) == 0
    finally:
        os.chdir(here)


def test_work11_case_a_hello_works_new_words_and_nothing_lost(ready, tmp_path):
    project = tmp_path / "app"
    (project / ".git").mkdir(parents=True)
    add_key(ready, project)
    ready.ui.secrets.append(WORDS)
    code, out, err = start_over(ready)
    assert code == 0, err
    assert "nothing was lost" in out
    new_phrase = " ".join(ready.ui.shown_words[-1])
    assert phrase_opens(ready, new_phrase) and not phrase_opens(ready, ready.old_phrase)
    assert "OPENAI_API_KEY" in Vault(ready.data_dir).load_meta().entries
    assert not (ready.data_dir / startover.SET_ASIDE).exists()
    assert ready.ui.confirms == []  # Hello worked: no question


def test_work11_a_cancelled_hello_is_asked_about_and_sets_nothing_aside(ready, tmp_path):
    project = tmp_path / "app"
    (project / ".git").mkdir(parents=True)
    add_key(ready, project)
    before = {p.name: p.read_bytes() for p in ready.data_dir.iterdir() if p.is_file()
              and p.name in ("vault.kbx", "meta.json", "guard.idx")}
    ready.hello.fail_sign = "cancelled"
    ready.ui.confirm_answer = False  # "I just cancelled"
    code, _, err = start_over(ready)
    assert code == errors.EXIT_ERROR and "nothing changed" in err
    assert "reset" in ready.ui.confirms[-1] and "cancelled" in ready.ui.confirms[-1]
    assert not (ready.data_dir / startover.SET_ASIDE).exists()
    assert {name: (ready.data_dir / name).read_bytes() for name in before} == before


def test_work11_case_b_hello_reset_sets_the_old_box_aside_and_keys_come_back_by_name(ready, tmp_path, monkeypatch):
    project = tmp_path / "app"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    add_key(ready, project)
    ready.hello.forget()  # Windows Hello was reset
    ready.ui.confirm_answer = True
    ready.ui.secrets.append(WORDS)
    code, out, err = start_over(ready)
    assert code == 0, err
    aside = next((ready.data_dir / startover.SET_ASIDE).iterdir())
    assert (aside / "vault.kbx").exists()  # set aside, not deleted
    assert phrase_opens(ready, ready.old_phrase, aside)  # the old words open the old box
    assert Vault(ready.data_dir).load_meta().entries == {}  # a new, empty box
    assert "OPENAI_API_KEY  (app)" in out  # the old list, names only
    assert FAKE_KEY not in out + err
    # the git guard keeps watching the old key
    index = Vault(ready.data_dir).load_guard()
    assert "OPENAI_API_KEY (set aside)" in index["hashes"]
    # re-added under its old name, it keeps its old project
    new_key = "sk-test-FAKE-9876543210zyxwvutsrqponm9c1e"
    (tmp_path / "Downloads").mkdir()
    add_key(ready, tmp_path / "Downloads", new_key)
    entry = Vault(ready.data_dir).load_meta().entries["OPENAI_API_KEY"]
    assert entry.folders == [normalize_folder(project)]  # so-k5; added from outside any project
    assert "OPENAI_API_KEY (set aside)" in Vault(ready.data_dir).load_guard()["hashes"]


def test_work11_the_old_key_is_still_blocked_by_the_git_guard(ready, tmp_path, monkeypatch):
    project = tmp_path / "app"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    add_key(ready, project)
    ready.hello.forget()
    ready.ui.confirm_answer = True
    ready.ui.secrets.append(WORDS)
    assert start_over(ready)[0] == 0
    (project / "config.py").write_text(f"KEY = '{FAKE_KEY}'\n")
    subprocess.run(["git", "-C", str(project), "add", "config.py"], check=True)
    monkeypatch.chdir(project)
    ready.capsys.readouterr()
    code = main(["guard", "scan"], ready)
    err = ready.capsys.readouterr().err
    assert code != 0 and "OPENAI_API_KEY (set aside)" in err


def test_work11_an_agent_cannot_start_over(ready):
    ready.processes.chain = list(CLAUDE_CHAIN)
    code, _, err = start_over(ready)
    assert code == errors.EXIT_ERROR and "for you only" in err
    assert ready.ui.confirms == [] and len(ready.ui.shown_words) == 1


def test_a_settings_file_setup_undo_cannot_read_is_named_and_fails(pc):
    pc.ui.secrets.append(WORDS)
    assert setup(pc)[0] == 0
    path = pc.home / ".claude" / "settings.json"
    path.write_text(path.read_text() + "{ broken")
    code, out, err = setup(pc, "--undo")
    assert code == 1 and "NOT put back" in err and "settings.json" in err and "Next:" in err


def test_a_tool_that_could_not_be_connected_says_why(pc):
    (pc.home / ".claude").mkdir(parents=True, exist_ok=True)
    (pc.home / ".claude" / "settings.json").write_text("{ broken")
    pc.ui.secrets.append(WORDS)
    out = setup(pc)[1]
    assert "couldn't connect Claude Code: settings.json is not valid JSON" in out


def test_the_to_do_list_after_start_over_stays_in_the_list_until_each_is_added_again(ready, tmp_path):
    add_key(ready, tmp_path)
    ready.hello.forget()
    ready.ui.secrets.append(WORDS)
    ready.ui.confirm_answer = True
    code, out, err = start_over(ready)
    assert code == 0, err
    assert "KEYBOX_HOME" in out and "init --repair-hello" in out
    ready.capsys.readouterr()
    main(["list"], ready)
    assert "not added again yet: OPENAI_API_KEY" in ready.capsys.readouterr().out
    add_key(ready, tmp_path, value="sk-test-FAKE-9876543210zyxwvutsrqponm9c1e")
    assert "still works until it's deleted" in ready.capsys.readouterr().out
    main(["list"], ready)
    assert "not added again" not in ready.capsys.readouterr().out


def test_the_old_words_open_the_set_aside_box_the_way_the_message_says(ready, tmp_path):
    add_key(ready, tmp_path)
    ready.hello.forget()
    ready.ui.secrets.append(WORDS)
    ready.ui.confirm_answer = True
    assert start_over(ready)[0] == 0
    aside = next((ready.data_dir / startover.SET_ASIDE).iterdir())
    ready.data_dir = aside  # what KEYBOX_HOME does
    ready.ui.secrets.append(ready.old_phrase)
    assert main(["init", "--repair-hello"], ready) == 0, ready.capsys.readouterr().err
    key = data_key_from_passphrase(Vault(aside).load_sealed(), ready.old_phrase)
    assert Vault(aside).decrypt(key, ["OPENAI_API_KEY"]) == {"OPENAI_API_KEY": FAKE_KEY}
