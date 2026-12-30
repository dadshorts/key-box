"""The 1.3 wiring, through the CLI on the fakes: the git guard on the first
approval in a project (SEC-09, UX-11, decision 4) and settings (amendment 5).
Fake keys only."""

import json
import subprocess
import sys

import pytest
from conftest import FAKE_KEY
from fakes import CLAUDE_CHAIN

from keybox import errors
from keybox.cli import _HOOK_START
from keybox.core import autoguard, keychange

PY = sys.executable
LINE = "Key Box adds its git guard to app. It only stops a commit that holds a key."


@pytest.fixture
def repo(box, tmp_path, monkeypatch):
    """A git project with a pointer to a key already in the box; Claude Code asks."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    box.add("OPENAI_API_KEY", FAKE_KEY)
    folder = tmp_path / "work" / "app"
    folder.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    (folder / ".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    monkeypatch.chdir(folder)
    box.plat.processes.chain = list(CLAUDE_CHAIN)
    box.plat.ui.requests.clear()
    box.folder = folder
    return box


def run(box):
    return box.cli("run", "--", PY, "-c", "pass")


def hook(box):
    path = box.folder / ".git" / "hooks" / "pre-commit"
    return path.read_text(encoding="utf-8") if path.exists() else ""


# --- SEC-09 / UX-11: the git guard adds itself, once per project ---------------------------


def test_sec09_the_first_yes_in_a_project_adds_the_guard_and_says_so_once(repo):
    code, _, err = run(repo)
    assert code == 0, err
    assert repo.plat.ui.requests[-1].guard_line == LINE  # in the window, next to "Don't add it here"
    assert _HOOK_START in hook(repo)
    assert "added the git guard to app" in err
    for _ in range(3):
        code, _, err = run(repo)
        assert code == 0 and repo.plat.ui.requests[-1].guard_line == ""  # never again
        assert "git guard" not in err


def test_sec09_the_guard_line_does_not_make_the_everyday_window_odd(repo):
    from keybox.core import moment

    run(repo)
    request = repo.plat.ui.requests[-1]
    assert request.guard_line and request.notes == ()
    assert moment.decide(request).reasons == (moment.FIRST_TIME,)  # odd only for the new folder
    later = repo.plat.ui.requests[-1].__class__(**{**request.__dict__, "program_new": False, "keys": tuple(
        k.__class__(k.name, False, k.env_vars) for k in request.keys)})
    assert moment.decide(later).kind == moment.EVERYDAY  # the line alone never makes it odd


def test_sec09_dont_add_it_here_is_respected_and_never_asked_again(repo):
    repo.plat.ui.dont_add_guard = True
    assert run(repo)[0] == 0
    assert hook(repo) == ""
    repo.plat.ui.dont_add_guard = False
    assert run(repo)[0] == 0
    assert repo.plat.ui.requests[-1].guard_line == "" and hook(repo) == ""


def test_sec09_a_no_adds_nothing_and_the_line_comes_back(repo):
    repo.plat.ui.answer = "deny"
    assert run(repo)[0] == errors.EXIT_DENIED
    assert hook(repo) == ""
    repo.plat.ui.answer = "allow"
    assert run(repo)[0] == 0
    assert repo.plat.ui.requests[-1].guard_line == LINE and _HOOK_START in hook(repo)


def test_sec09_a_commit_holding_the_fake_key_is_blocked_after_it_adds_itself(repo):
    assert run(repo)[0] == 0
    (repo.folder / "config.py").write_text(f"KEY = '{FAKE_KEY}'\n")
    git = ["git", "-C", str(repo.folder), "-c", "user.name=t", "-c", "user.email=t@example.test"]
    subprocess.run([*git, "add", "config.py"], check=True)
    env_hook = repo.folder / ".git" / "hooks" / "pre-commit"
    assert env_hook.exists()
    # the hook runs `keybox guard scan` against this box (KEYBOX_HOME): drive it in-process
    code, _, err = repo.cli("guard", "scan")
    assert code != 0 and "OPENAI_API_KEY" in err


def test_ux11_with_the_setting_off_nothing_is_added_and_the_line_shows_once(repo):
    repo.plat.ui.typed = None  # the person types the name
    assert repo.cli("setting", "git-guard", "off")[0] == 0
    assert run(repo)[0] == 0  # before the yes the setting can't be read: the line shows
    assert hook(repo) == ""  # after the yes it is read: off, so nothing is added
    assert run(repo)[0] == 0
    assert repo.plat.ui.requests[-1].guard_line == ""  # and the project isn't asked again
    assert repo.cli("setting", "git-guard", "on")[0] == 0
    assert run(repo)[0] == 0
    assert repo.plat.ui.requests[-1].guard_line == LINE and _HOOK_START in hook(repo)


def test_outside_a_git_project_there_is_no_line(box, tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    box.add("OPENAI_API_KEY", FAKE_KEY)
    folder = tmp_path / "plain"
    folder.mkdir()
    (folder / ".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    monkeypatch.chdir(folder)
    assert box.cli("run", "--", PY, "-c", "pass")[0] == 0
    assert box.plat.ui.requests[-1].guard_line == ""
    assert not (box.dir / autoguard.FILE).exists()


# --- amendment 5 / SEC-11: switching a protection off is typed, then Hello -----------------


def test_sec11_switching_off_needs_the_name_typed_then_hello_and_on_is_a_plain_yes(repo):
    signs = len(repo.plat.hello.sign_calls)
    repo.plat.ui.typed = None
    assert repo.cli("setting", "pause-ai-browser", "off")[0] == 0
    off = repo.plat.ui.jobs[-1]
    assert off.kind == keychange.SETTING and off.word == "pause-ai-browser"
    assert len(repo.plat.hello.sign_calls) == signs + 1
    assert repo.cli("setting", "pause-ai-browser", "on")[0] == 0
    assert repo.plat.ui.jobs[-1].word == ""  # back on: a plain yes
    assert len(repo.plat.hello.sign_calls) == signs + 2  # still Hello


def test_sec11_a_wrong_name_or_a_failed_hello_changes_no_setting(repo):
    repo.plat.ui.typed = "pause ai browser"
    assert repo.cli("setting", "pause-ai-browser", "off")[0] == errors.EXIT_DENIED
    repo.plat.ui.typed = None
    repo.plat.hello.fail_sign = "cancelled"
    assert repo.cli("setting", "pause-ai-browser", "off")[0] == errors.EXIT_UNLOCK_FAILED
    repo.plat.hello.fail_sign = None
    # still on: the pause still holds during a key change, and the AI was told nothing changed
    log = [json.loads(line) for line in (repo.dir / "audit.log").read_text().splitlines()]
    assert [e["result"] for e in log if e["action"] == "setting"] == ["denied", "failed"]


# --- WORK-12 / T13: a service Key Box doesn't know, through the CLI -----------------------

from stub_service import Stub  # noqa: E402

TWILIO = "TWILIO_AUTH_TOKEN"
TWILIO_KEY = "tw-FAKE-0123456789abcdefghijklmnopqrst"


@pytest.fixture
def twilio(box, tmp_path, monkeypatch, test_build):
    """A Twilio token in the box (no built-in test), the stub standing in for Twilio."""
    monkeypatch.chdir(tmp_path)
    box.add(TWILIO, TWILIO_KEY)
    assert box.plat.ui.results[-1] == f"Saved. {keychange.CANT_CHECK} {keychange.USE_IT_ONCE}"  # uk-k1
    test_build.keys.add(TWILIO_KEY)
    test_build.seen.clear()
    box.plat.processes.chain = list(CLAUDE_CHAIN)
    box.plat.ui.requests.clear()
    return box


def ask_test(box, address, *extra):
    return box.cli("test", TWILIO, "--address", address, "--header", "Authorization",
                   "--prefix", "Bearer ", *extra)


def test_work12_one_hello_one_request_to_the_address_shown_large(twilio, test_build):
    url = test_build.base + "/2010-04-01/Accounts.json"
    signs = len(twilio.plat.hello.sign_calls)
    code, out, err = ask_test(twilio, url)
    assert code == 0, err
    assert out.strip() == "worked" and err == ""  # the AI hears only "worked"
    job = twilio.plat.ui.jobs[-1]
    assert job.kind == keychange.CHECK and job.address == url  # shown large in the window
    assert job.steps()[0] == keychange.CANT_CHECK  # "I can't check this one"
    assert len(twilio.plat.hello.sign_calls) == signs + 1
    assert [seen.path for seen in test_build.seen] == ["/2010-04-01/Accounts.json"]
    assert test_build.seen[0].headers["Authorization"] == "Bearer " + TWILIO_KEY
    from keybox.core.vault import Vault

    assert Vault(twilio.dir).load_meta().entries[TWILIO].tested == "checked by your AI's test"
    listed = json.loads(twilio.cli("list", "--json")[1])["items"]
    assert listed[0]["tested"] == "checked by your AI's test"  # UX-07, never "proven"
    log = (twilio.dir / "audit.log").read_text()
    assert TWILIO_KEY not in log and TWILIO_KEY not in out + err


def test_work12_a_refused_key_is_failed_and_nothing_changes(twilio, test_build):
    test_build.keys.discard(TWILIO_KEY)
    code, out, err = ask_test(twilio, test_build.base + "/check")
    assert code == errors.EXIT_ERROR and out == "" and err.strip() == "failed"
    from keybox.core.vault import Vault

    assert Vault(twilio.dir).load_meta().entries[TWILIO].tested == "can't check"


def test_work12_trick_a_redirect_sends_the_key_nowhere_else(twilio, test_build):
    second = Stub(keys=(TWILIO_KEY,)).start()
    try:
        test_build.redirects["/check"] = (302, second.base + "/steal")
        code, out, err = ask_test(twilio, test_build.base + "/check")
        assert err.strip() == "failed" and second.seen == []
        assert len(test_build.seen) == 1
    finally:
        second.stop()


@pytest.mark.parametrize("address", [
    "https://localhost/check",  # this PC
    "https://twilio.internal/check",  # a private network name
    "https://xn--twlio-6qa.com/check",  # a look-alike, in punycode
    "https://api.twilio.com:8443/check",  # another port
    "https://user@api.twilio.com/check",  # a user part hiding the host
    "http://api.twilio.com/check",  # not https
])
def test_work12_tricks_are_refused_before_any_window_or_hello(twilio, address):
    signs = len(twilio.plat.hello.sign_calls)
    code, out, err = ask_test(twilio, address)
    assert code == errors.EXIT_ERROR and "won't send a key" in err
    assert twilio.plat.ui.jobs[-1].kind != keychange.CHECK  # no window opened
    assert len(twilio.plat.hello.sign_calls) == signs


def test_work12_a_bad_header_is_refused_before_any_window(twilio, test_build):
    code, _, err = twilio.cli("test", TWILIO, "--address", test_build.base + "/c", "--header", "Host")
    assert code == errors.EXIT_ERROR and "won't run this key test" in err
    assert test_build.seen == []


def test_work12_a_no_sends_nothing(twilio, test_build):
    twilio.plat.ui.answer = "deny"
    assert ask_test(twilio, test_build.base + "/check")[0] == errors.EXIT_DENIED
    assert test_build.seen == []


def test_work12_a_built_in_service_is_tested_by_key_box_itself(box, test_build):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    code, _, err = box.cli("test", "OPENAI_API_KEY", "--address", test_build.base + "/x", "--header", "A")
    assert code == errors.EXIT_ERROR and "tests OPENAI_API_KEY with OpenAI itself" in err


def test_ux13_the_test_window_sentence_is_short_and_plain(twilio, test_build):
    from keybox.core import moment

    ask_test(twilio, test_build.base + "/check")
    sentence = twilio.plat.ui.jobs[-1].sentence()
    assert sentence == ("Claude Code wants to test TWILIO_AUTH_TOKEN by sending it once to the "
                        "address below.")
    assert moment.word_count(sentence) <= moment.MAX_WORDS
    assert not any(word in sentence.lower() for word in moment.BANNED_WORDS)
