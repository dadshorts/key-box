"""The simple window, when an AI app asks. An AI app brings dozens of its own
settings along. The first yes in a project covers them; after that only a new
one, or a changed one that could send a key elsewhere, is worth stopping for.
Fake keys, made-up values."""

import os
import sys
from pathlib import Path

import pytest
from conftest import FAKE_KEY

from keybox.core import moment
from keybox.core.vault import Vault

RUN = ("run", "--", sys.executable, "-c", "pass")
SESSION = {  # what the Claude app sets, by kind
    "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "11111111-aaaa", "CLAUDE_PID": "4242",
    "CLAUDE_CODE_CHILD_NOTES_DIR": "/tmp/claude/11111111/notes",
    "ANTHROPIC_BASE_URL": "https://api.example.test", "GIT_EDITOR": "true",
}


@pytest.fixture
def ai(box, tmp_path, monkeypatch):
    """A project whose key is used from an AI app; `ai()` runs once and returns the window's request."""
    login = dict(os.environ)
    box.plat.login_environment = lambda: login
    box.add("SOME_KEY", FAKE_KEY)  # not from inside the project, so its first time there is typed
    shop = tmp_path / "corner-bookshop"
    shop.mkdir()
    monkeypatch.chdir(shop)
    Path(".env").write_text("SOME_KEY=keybox:SOME_KEY\n")
    for name, value in SESSION.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("PATH", os.environ["PATH"] + os.pathsep + str(tmp_path / "app-bin"))

    def ask(answer="allow"):
        box.plat.ui.answer = answer
        code, _, err = box.cli(*RUN)
        assert code == (0 if answer == "allow" else 2), err
        return box.plat.ui.requests[-1]

    ask.box, ask.tmp = box, tmp_path
    return ask


def odd(request):
    return moment.decide(request).odd


def told(request):
    """The simple window, with a plain line about something new."""
    found = moment.decide(request)
    assert not found.odd and found.word == ""  # never typed: the process map, UX-12
    return bool(found.careful)


def test_the_first_time_asks_to_look_closely_and_the_next_is_simple(ai):
    first = ai()
    assert odd(first) and "ANTHROPIC_BASE_URL" in " ".join(first.notes)
    second = ai()
    assert not odd(second) and second.notes == ()


def test_a_new_day_with_the_same_app_is_still_simple(ai, monkeypatch):
    ai()
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "22222222-bbbb")
    monkeypatch.setenv("CLAUDE_PID", "777")
    monkeypatch.setenv("CLAUDE_CODE_CHILD_NOTES_DIR", "/tmp/claude/22222222/notes")
    assert not told(ai())
    monkeypatch.delenv("GIT_EDITOR")  # one fewer is not something new
    assert not told(ai())


@pytest.mark.parametrize("name, value", [
    ("ANTHROPIC_BASE_URL", "https://elsewhere.test"),
    ("ANTHROPIC_BASE_URL", "https://elsewhere.test#@api.example.test"),  # same ending, other address
    ("GIT_EDITOR", "planted"),
    ("HTTPS_PROXY", "http://elsewhere.test"),
    ("SOMETHING_NEW", "1"),
    ("SOMETHING_NEW", "https://elsewhere.test"),
])
def test_a_new_setting_or_a_changed_address_still_stops_and_only_it_is_named(ai, monkeypatch, name, value):
    ai()
    monkeypatch.setenv(name, value)
    request = ai("deny")
    notes = " ".join(request.notes)
    assert told(request) and name in notes and "CLAUDECODE" not in notes and "app-bin" not in notes
    assert told(ai())  # a no teaches nothing: asked again
    assert not told(ai())  # that yes did


@pytest.mark.parametrize("name", ["OPENAI_API_BASE", "SSL_CERT_FILE", "AWS_CONFIG_FILE", "REQUESTS_CA_BUNDLE", "SMTP_ADDR"])
def test_a_changed_value_stops_for_every_name_that_can_steer_a_program(ai, monkeypatch, name):
    monkeypatch.setenv(name, "one")
    ai()
    assert not told(ai())
    monkeypatch.setenv(name, "two")
    assert told(ai("deny"))


def test_an_address_counts_whatever_the_setting_is_called(ai, monkeypatch):
    monkeypatch.setenv("WHERE_TO", "https://api.example.test")
    ai()
    monkeypatch.setenv("WHERE_TO", "https://elsewhere.test")
    assert told(ai("deny"))


def test_a_new_path_folder_still_stops(ai, monkeypatch):
    ai()
    monkeypatch.setenv("PATH", str(ai.tmp / "planted") + os.pathsep + os.environ["PATH"])
    request = ai("deny")
    assert told(request) and "planted" in " ".join(request.notes) and "app-bin" not in " ".join(request.notes)


def test_a_taken_out_setting_is_said_once(ai, monkeypatch):
    monkeypatch.setenv("NODE_OPTIONS", "--require ./x.js")
    assert "NODE_OPTIONS" in " ".join(ai().notes)
    assert not told(ai())


def test_a_yes_in_one_project_says_nothing_about_another(ai, monkeypatch):
    ai()
    other = ai.tmp / "tea-garden"
    other.mkdir()
    (other / ".env").write_text("SOME_KEY=keybox:SOME_KEY\n")
    monkeypatch.chdir(other)
    assert "ANTHROPIC_BASE_URL" in " ".join(ai().notes)


@pytest.mark.parametrize("how", ["added", "moved in"])
def test_a_key_that_came_in_from_inside_the_project_has_nothing_to_type_or_read(ai, monkeypatch, how):
    """The map's Add and its side door: the first run is an everyday one."""
    if how == "added":
        ai.box.add("OTHER_KEY", FAKE_KEY)
    else:
        Path(".env").write_text(f"OTHER_KEY={FAKE_KEY}\n")
        assert ai.box.cli("migrate", ".env", "--yes")[0] == 0
    Path(".env").write_text("OTHER_KEY=keybox:OTHER_KEY\n")
    assert not told(ai())
    monkeypatch.setenv("OTHER_BASE_URL", "https://elsewhere.test")
    assert "OTHER_BASE_URL" in " ".join(ai("deny").notes)


def test_no_value_is_written_down(ai, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://sam:hunter2-FAKE@proxy.example.test:8080")
    monkeypatch.setenv("DB_PASSWORD", "plain-FAKE")
    ai()
    text = (ai.box.dir / "meta.json").read_text()
    for value in ("hunter2", "plain-FAKE", "proxy.example.test", "api.example.test", "11111111"):
        assert value not in text
    monkeypatch.setenv("HTTPS_PROXY", "http://sam:other-FAKE@proxy.example.test:8080")
    assert not told(ai())  # so a guessed password can't be checked against the file


def test_a_setting_cannot_be_named_to_pass_for_an_approved_one(ai, monkeypatch):
    ai()
    seen = next(iter(Vault(ai.box.dir).load_meta().seen.values()))
    assert all("=" in mark or mark.isupper() or mark.startswith("_") for mark in seen)  # no name can hold "="


def test_a_box_from_before_this_opens_and_asks_once(ai):
    ai()
    import json
    path = ai.box.dir / "meta.json"
    raw = json.loads(path.read_text())
    raw.pop("seen")
    path.write_text(json.dumps(raw))
    assert told(ai())
    assert not told(ai())


def test_a_brand_new_folder_is_the_project_too(ai, monkeypatch):
    """No .env and no git yet: the folder the AI works in is still the project."""
    new = ai.tmp / "tea-garden"
    new.mkdir()
    monkeypatch.chdir(new)
    ai.box.add("OTHER_KEY", FAKE_KEY)
    assert Path(".env").read_text().strip() == "OTHER_KEY=keybox:OTHER_KEY"
    assert not told(ai())


@pytest.mark.parametrize("place", ["home", "home/Downloads", ""])
def test_a_shared_folder_is_not_a_project(ai, monkeypatch, place):
    home = ai.tmp / "home"
    (home / "Downloads").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.chdir(ai.tmp / place)
    ai.box.add("OTHER_KEY", FAKE_KEY)
    assert not Path(".env").exists()
    assert Vault(ai.box.dir).load_meta().entries["OTHER_KEY"].folders == []
