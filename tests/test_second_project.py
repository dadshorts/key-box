"""One key in many projects, or a key of its own for each (the owner, 23 Dec 2026:
"who am i to say how people should manage their stack"), and the git guard at
the first add. Through the CLI on the fakes. Fake keys only."""

import json
import subprocess
import sys

import pytest
from fakes import CLAUDE_CHAIN

from keybox import errors
from keybox.cli import _HOOK_START
from keybox.core import moment
from keybox.core.vault import Vault

PY = sys.executable
SHARED = "made-up-FAKE-shared-key-0001-blue-kite"
OWN = "made-up-FAKE-own-key-0002-red-boat-xy"
NEWER = "made-up-FAKE-newer-key-0003-gold-lamp-q"
SHOW = "import os, sys; sys.stderr.write(str(len(os.environ['SHOP_KEY'])))"


@pytest.fixture
def two(box, tmp_path, monkeypatch):
    """SHOP_KEY was added in project one; Claude Code is now in project two."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    box.plat.processes.chain = list(CLAUDE_CHAIN)
    box.one, box.two = tmp_path / "one-shop", tmp_path / "two-shop"
    for folder in (box.one, box.two):
        folder.mkdir()
        subprocess.run(["git", "init", "-q", str(folder)], check=True)
    monkeypatch.chdir(box.one)
    box.add("SHOP_KEY", SHARED)
    monkeypatch.chdir(box.two)
    box.go = monkeypatch.chdir
    return box


def names(box):
    return sorted(Vault(box.dir).load_meta().entries)


def size(box):
    """The length of the key a program in this project really gets."""
    code, _, err = box.cli("run", "--", PY, "-c", SHOW)
    assert code == 0, err
    return int(err.strip().splitlines()[-1])


# --- share the key ---------------------------------------------------------------------


def test_add_connects_a_saved_key_to_a_second_project_with_nothing_to_paste(two):
    windows = len(two.plat.ui.jobs)
    code, out, err = two.cli("add", "SHOP_KEY")
    assert code == 0, err
    assert (two.two / ".env").read_text() == "SHOP_KEY=keybox:SHOP_KEY\n"
    assert len(two.plat.ui.jobs) == windows and names(two) == ["SHOP_KEY"]
    assert "keybox add SHOP_KEY --own" in out and "keybox run -- <command>" in out
    assert "replace" not in out  # it used to send the AI off to swap the key


def test_the_first_use_in_the_second_project_still_asks_for_its_name(two):
    two.cli("add", "SHOP_KEY")
    assert size(two) == len(SHARED)
    asked = moment.decide(two.plat.ui.requests[-1])
    assert asked.reasons == (moment.FIRST_TIME,) and asked.word == "two-shop"
    size(two)
    assert moment.decide(two.plat.ui.requests[-1]).kind == moment.EVERYDAY


def test_one_replace_reaches_both_projects(two):
    two.cli("add", "SHOP_KEY")
    two.plat.ui.secrets.append(NEWER)
    assert two.cli("replace", "SHOP_KEY")[0] == 0
    assert size(two) == len(NEWER)
    two.go(two.one)
    assert size(two) == len(NEWER)


def test_connecting_is_logged_without_a_window(two):
    two.cli("add", "SHOP_KEY")
    last = json.loads((two.dir / "audit.log").read_text().splitlines()[-1])
    assert (last["action"], last["keys"], last["folder"]) == ("connect", ["SHOP_KEY"], str(two.two))


def test_add_again_where_it_is_connected_says_how_to_swap_it(two):
    two.cli("add", "SHOP_KEY")
    code, _, err = two.cli("add", "SHOP_KEY")
    assert code == errors.EXIT_ERROR
    assert err.strip() == "keybox: SHOP_KEY is already in the box. Next: keybox replace SHOP_KEY"


def test_a_loose_value_under_that_name_is_left_alone(two):
    (two.two / ".env").write_text("SHOP_KEY=something-else\n")
    code, _, err = two.cli("add", "SHOP_KEY")
    assert code == errors.EXIT_ERROR and "keybox migrate .env" in err
    assert (two.two / ".env").read_text() == "SHOP_KEY=something-else\n"


def test_a_shared_folder_is_no_project_to_connect(two, tmp_path):
    (tmp_path / "Downloads").mkdir()
    two.go(tmp_path / "Downloads")
    assert two.cli("add", "SHOP_KEY")[0] == errors.EXIT_ERROR
    assert not (tmp_path / "Downloads" / ".env").exists()


# --- a key of its own ------------------------------------------------------------------


def add_own(box, value=OWN):
    box.plat.ui.secrets.append(value)
    return box.cli("add", "SHOP_KEY", "--own")


@pytest.mark.parametrize("connected_first", [False, True])
def test_own_gives_the_project_its_own_key_under_the_same_name(two, connected_first):
    if connected_first:
        two.cli("add", "SHOP_KEY")
    code, out, err = add_own(two)
    assert code == 0, err
    assert names(two) == ["SHOP_KEY", "TWO_SHOP_SHOP_KEY"]
    assert (two.two / ".env").read_text() == "SHOP_KEY=keybox:TWO_SHOP_SHOP_KEY\n"
    assert "TWO_SHOP_SHOP_KEY" in out
    assert size(two) == len(OWN)
    assert moment.decide(two.plat.ui.requests[-1]).kind == moment.EVERYDAY  # added here
    two.go(two.one)
    assert size(two) == len(SHARED)


@pytest.mark.parametrize("said", ["SHOP_KEY", "TWO_SHOP_SHOP_KEY"])
def test_replace_and_remove_mean_the_key_this_project_uses(two, said):
    add_own(two)
    two.plat.ui.secrets.append(NEWER)
    assert two.cli("replace", said)[0] == 0
    assert two.plat.ui.jobs[-1].name == "TWO_SHOP_SHOP_KEY"
    assert size(two) == len(NEWER)
    assert two.cli("replace", said)[0] == 0  # finish: the old one was deleted
    assert two.cli("remove", said)[0] == 0
    assert names(two) == ["SHOP_KEY"] and (two.two / ".env").read_text() == ""
    two.go(two.one)
    assert size(two) == len(SHARED)


def test_add_where_the_project_has_its_own_key_says_so(two):
    add_own(two)
    for more in ([], ["--own"]):
        code, _, err = two.cli("add", "SHOP_KEY", *more)
        assert code == errors.EXIT_ERROR
        assert "already has its own SHOP_KEY" in err and "keybox replace SHOP_KEY" in err
    assert names(two) == ["SHOP_KEY", "TWO_SHOP_SHOP_KEY"]


def test_a_service_key_of_its_own_is_still_tested_with_its_service(two, stub, monkeypatch):
    seen = []
    from keybox import keyflows

    monkeypatch.setattr(keyflows.online, "check_key", lambda service, value: seen.append(service) or "works")
    two.plat.ui.secrets.append("sk-test-FAKE-0123456789abcdefghijklmnop")
    assert two.cli("add", "OPENAI_API_KEY", "--own")[0] == 0
    assert seen == ["openai"]


def test_own_outside_a_project_is_refused(two, tmp_path):
    (tmp_path / "Downloads").mkdir()
    two.go(tmp_path / "Downloads")
    code, _, err = two.cli("add", "SHOP_KEY", "--own")
    assert code == errors.EXIT_ERROR and "project" in err and names(two) == ["SHOP_KEY"]


def test_a_run_with_no_pointers_says_how_to_connect_a_key(two):
    for text in (None, "PORT=3000\n"):
        if text:
            (two.two / ".env").write_text(text)
        _, _, err = two.cli("run", "--", PY, "-c", "pass")
        assert "keybox add NAME" in err and "add a line" not in err


# --- the git guard comes with the first key added in a project ---------------------------


def hook(folder):
    path = folder / ".git" / "hooks" / "pre-commit"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def test_sec09_adding_a_key_adds_the_guard_and_says_so_once(two):
    assert _HOOK_START in hook(two.one)  # the fixture only added a key there
    job = two.plat.ui.jobs[0]
    assert job.guard.line == "Key Box adds its git guard to one-shop. It only stops a commit that holds a key."
    two.go(two.one)
    two.cli("run", "--", PY, "-c", "pass")
    assert two.plat.ui.requests[-1].guard_line == ""  # said once per project


def test_sec09_dont_add_it_here_works_in_the_add_window(two):
    two.plat.ui.dont_add_guard = True
    two.add("OTHER_KEY", OWN)
    two.plat.ui.dont_add_guard = False
    two.cli("run", "--", PY, "-c", "pass")
    assert hook(two.two) == "" and two.plat.ui.requests[-1].guard_line == ""


def test_a_no_in_the_add_window_adds_no_guard(two):
    two.plat.ui.answer = "deny"
    two.cli("add", "OTHER_KEY")
    assert hook(two.two) == ""


# --- three messages --------------------------------------------------------------------


def test_a_short_password_is_not_promised_masking(two):
    two.plat.ui.secrets.append("hunter2")
    code, out, err = two.cli("add", "DB_PASSWORD")
    assert code == 0 and "cannot be scrubbed" in err
    assert "masking still applies" not in out + err


def test_removing_a_mistyped_name_points_at_the_list(two):
    code, _, err = two.cli("remove", "SHOP_KEYY")
    assert code == errors.EXIT_UNKNOWN_KEY
    assert err.strip() == "keybox: unknown key SHOP_KEYY. Next: keybox list"


def test_the_help_gives_the_real_time_for_add_and_replace(capsys, plat):
    from keybox.cli import main

    main(["--help"], plat)
    said = " ".join(capsys.readouterr().out.split())
    assert said.count("up to 7 minutes") == 2 and "up to 5 minutes" not in said


@pytest.mark.skipif(sys.platform != "win32", reason="the real window")
def test_sec09_the_real_add_window_has_the_line_and_the_button(monkeypatch):
    from keybox.core.keychange import ADD, GuardAsk, KeyJob
    from keybox.platform.base import ApprovalRequest, KeyAsk, KeyResult
    from keybox.platform.windows import approval, dialogs, keywindow

    monkeypatch.setattr(approval, "idle_seconds", lambda: None)
    request = ApprovalRequest(agent="Claude Code", agent_detail="claude.exe (pid 1)", keys=(KeyAsk("SHOP_KEY", False),),
                              command="keybox add SHOP_KEY", folder=r"C:\code\app", action="add SHOP_KEY to the box")
    seen = []

    def hook(kind, parts):
        button = parts["guard_button"]
        if button:
            button.invoke()
            seen.append(button.cget("text"))
        parts["root"].after(200, lambda: parts["finish"](KeyResult("denied")))

    monkeypatch.setattr(dialogs, "_test_hook", hook, raising=False)
    ask = GuardAsk("Key Box adds its git guard to app.")
    for guard in (ask, None):
        keywindow.change_key(KeyJob(ADD, "SHOP_KEY", None, request, guard=guard), lambda hwnd: b"fake",
                             lambda value, signed: None, mode="light")
    assert ask.declined and seen == ["Won't add it here"]
