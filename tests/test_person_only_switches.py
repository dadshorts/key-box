"""Only a person can turn off one of Key Box's protections (29 December 2026)."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import FAKE_KEY
from fakes import CLAUDE_CHAIN
from keybox import errors, keyflows
from keybox.cli import main
from keybox.core import aitools
from keybox.core.vault import Vault
from keybox.platform.base import ProcInfo

PY = sys.executable
SECOND_KEY = "sk-test-FAKE-second-0123456789abcdefghijk"
ORDINARY = [ProcInfo(900, "keybox.exe"), ProcInfo(800, "helper.exe"), ProcInfo(600, "explorer.exe")]


# --- 1: `setup --undo` takes the AI's rules and its browser pause away -------------------


@pytest.fixture
def connected(box):
    """Claude Code is set up: rules, instruction and pause hook."""
    (box.plat.home / ".claude").mkdir(parents=True)
    assert box.cli("setup")[0] == 0
    box.plat.ui.confirms.clear()
    return box


def rules(box):
    folder = box.plat.home / ".claude"
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def test_undo_asks_in_a_window_whatever_started_it_and_a_no_changes_nothing(connected):
    before = rules(connected)
    connected.plat.processes.chain = list(ORDINARY)  # no AI's name to be seen
    connected.plat.ui.confirm_answer = False
    code, _, err = connected.cli("setup", "--undo")
    assert code == errors.EXIT_ERROR and "nothing was changed" in err
    assert len(connected.plat.ui.confirms) == 1 and "rules" in connected.plat.ui.confirms[0]
    assert rules(connected) == before


def test_undo_after_a_yes_works_when_windows_hello_is_broken(connected):
    connected.plat.hello.is_available = False
    connected.plat.hello.fail_sign = "broken"
    assert connected.cli("setup", "--undo")[0] == 0
    assert len(connected.plat.ui.confirms) == 1
    assert all(aitools.BEGIN.encode() not in data and b"_pause-hook" not in data for data in rules(connected).values())


def test_undo_with_nothing_to_undo_opens_no_window(box):
    box.plat.ui.confirm_answer = False
    code, out, _ = box.cli("setup", "--undo")
    assert code == 0 and "No AI tool settings to put back." in out and box.plat.ui.confirms == []


# --- 2: `restore` can drop a key that was just added -----------------------------------


def test_restore_is_refused_when_an_ai_started_it(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.add("SECOND_API_KEY", SECOND_KEY)
    box.plat.processes.chain = list(CLAUDE_CHAIN)
    code, _, err = box.cli("restore")
    assert code == errors.EXIT_ERROR and "is for you only" in err and box.plat.ui.confirms == []
    assert "SECOND_API_KEY" in Vault(box.dir).load_meta().entries


# --- 3: the window said the guard is added, and it wasn't ------------------------------


@pytest.fixture
def own_hooks(box, tmp_path, monkeypatch):
    """A git project that points git at a hooks folder of its own."""
    folder = tmp_path / "shop"
    folder.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    subprocess.run(["git", "-C", str(folder), "config", "core.hooksPath", ".githooks"], check=True)
    monkeypatch.chdir(folder)
    return box


def told(box):
    return [lines for title, lines in box.plat.ui.notices if title == keyflows.UNGUARDED]


def test_the_person_is_told_once_when_adding_a_key(own_hooks):
    own_hooks.add("OPENAI_API_KEY", FAKE_KEY)
    assert len(told(own_hooks)) == 1 and "didn't add its git guard to shop" in told(own_hooks)[0][0]
    assert own_hooks.cli("run", "--", PY, "-c", "pass")[0] == 0
    assert len(told(own_hooks)) == 1


def test_the_person_is_told_at_the_first_run_and_the_command_still_runs(own_hooks, tmp_path, monkeypatch):
    project = Path.cwd()
    elsewhere = tmp_path / "plain"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    own_hooks.add("OPENAI_API_KEY", FAKE_KEY)
    monkeypatch.chdir(project)
    Path(".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    assert told(own_hooks) == []
    code, _, err = own_hooks.cli("run", "--", PY, "-c", "open('ran', 'w')")
    assert code == 0 and Path("ran").exists() and "didn't add its git guard" in err
    assert len(told(own_hooks)) == 1


def test_on_windows_the_notice_gets_a_process_of_its_own(own_hooks, monkeypatch):
    started = []
    monkeypatch.setattr(keyflows, "_own_process", lambda what, payload: started.append((what, payload)) or True)
    own_hooks.add("OPENAI_API_KEY", FAKE_KEY)
    assert started == [("_guard-notice", {"project": "shop"})] and told(own_hooks) == []


@pytest.mark.parametrize("sent, shown", [('{"project": "shop"}', 1), ("", 0), ("[]", 0), ('{"project": 5}', 0)])
def test_the_notice_process_shows_only_that_notice(box, monkeypatch, sent, shown):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO(sent))
    assert (main(["_guard-notice"], box.plat) == 0) is bool(shown)
    assert len(told(box)) == shown and len(box.plat.ui.notices) == shown


# --- 4: nothing Key Box prints shows an AI how to skip the guard -----------------------


def test_no_message_names_the_way_past_the_guard_and_the_ai_is_told_not_to():
    source = Path(keyflows.__file__).parent
    assert [p.name for p in source.rglob("*.py") if "no-verify" in p.read_text(encoding="utf-8")] == []
    agents = (Path(__file__).resolve().parent.parent / "docs" / "agents.md").read_text(encoding="utf-8")
    for text in (aitools.INSTRUCTION, aitools.PASTE_LINE, agents):
        assert re.search(r"Never skip, change or remove the git guard or these rules; ask the (person|user)\.", text)


# --- the log says when masking was off -------------------------------------------------


@pytest.mark.parametrize("answer, result", [("allow", "allowed"), ("deny", "denied")])
def test_the_log_says_when_a_run_had_masking_off(box, tmp_path, monkeypatch, answer, result):
    folder = tmp_path / "app"
    folder.mkdir()
    monkeypatch.chdir(folder)
    box.add("OPENAI_API_KEY", FAKE_KEY)
    Path(".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    assert box.cli("run", "--", PY, "-c", "pass")[0] == 0
    box.plat.ui.answer = answer
    box.cli("run", "--no-scrub", "--", PY, "-c", "pass")
    plain, off = [event for event in json.loads(box.cli("log", "--json")[1])["items"] if event["action"] == "run"]
    assert "masking" not in plain and off["masking"] == "off" and off["result"] == result
    assert box.cli("log")[1].count("masking=off") == 1
