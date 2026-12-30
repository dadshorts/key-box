"""Settings change only with a yes (SEC-11, UX-11, spec gap 8).

Decided in the 1.3 build: protective settings live encrypted inside the box,
so editing a plain file can't switch one off, and anything Key Box can't
read is the safe value. Amendment 5 (as recommended): your AI may open the
window; switching a protection off needs the setting's name typed, then Hello.
"""

import json

import pytest

from keybox import errors
from keybox.core import crypto, settings
from keybox.core.vault import Vault, make_recovery_wrap

DATA_KEY = bytes(range(32))


@pytest.fixture
def data(tmp_path):
    folder = tmp_path / "KeyBox"
    Vault(folder).create("f00dfeedf00dfeed", make_recovery_wrap("f00dfeedf00dfeed", DATA_KEY,
                                                                "correct horse battery staple"), None)
    return folder


class FakeHelloYes:
    """Stands in for the one-line window plus Windows Hello: gives the box's key."""

    def __init__(self, answer=DATA_KEY, fail=None):
        self.answer = answer
        self.fail = fail
        self.asks = []

    def __call__(self, ask):
        self.asks.append(ask)
        if self.fail:
            raise self.fail
        return self.answer


def sealed_settings(data):
    return json.loads((data / "vault.kbx").read_text()).get("settings")


def test_defaults_are_the_protected_state(data):
    for name in settings.SETTINGS:
        assert settings.get(data, name) is True
        assert settings.get(data, name, DATA_KEY) is True


def test_no_change_without_the_yes(data):
    no = FakeHelloYes(answer=None)
    with pytest.raises(errors.KeyboxError) as info:
        settings.change(data, "git-guard", False, no)
    assert info.value.code == errors.EXIT_DENIED
    assert [a.line for a in no.asks] == ["Stop adding the git guard to new projects?"]  # one line, then Hello
    assert settings.get(data, "git-guard", DATA_KEY) is True
    assert sealed_settings(data) is None


def test_a_failed_or_cancelled_hello_changes_nothing(data):
    with pytest.raises(RuntimeError):
        settings.change(data, "pause-ai-browser", False, FakeHelloYes(fail=RuntimeError("cancelled")))
    assert settings.get(data, "pause-ai-browser", DATA_KEY) is True


def test_only_the_box_key_counts_as_yes(data):
    for answer in (True, "yes", b""):
        with pytest.raises(errors.KeyboxError):
            settings.change(data, "git-guard", False, FakeHelloYes(answer=answer))
    assert settings.get(data, "git-guard", DATA_KEY) is True


def test_with_the_yes_it_changes_and_warns_once(data):
    yes = FakeHelloYes()
    done = settings.change(data, "git-guard", False, yes)
    assert done.changed
    assert done.line == settings.SETTINGS["git-guard"].warning
    assert settings.get(data, "git-guard", DATA_KEY) is False
    # Then silence: asking again is no change and no repeat of the warning.
    # (Decided in the build: the value is only readable after Hello, so the window shows again.)
    again = settings.change(data, "git-guard", False, yes)
    assert not again.changed and again.line == "git-guard is already off."


def test_switching_a_protection_off_needs_its_name_typed_and_on_is_a_plain_yes(data):
    yes = FakeHelloYes()
    settings.change(data, "pause-ai-browser", False, yes)
    settings.change(data, "pause-ai-browser", True, yes)
    assert [(a.line, a.word) for a in yes.asks] == [
        ("Let your AI use the browser and screen while you change a key?", "pause-ai-browser"),
        ("Block your AI's browser and screen tools while you change a key?", ""),
    ]
    assert settings.get(data, "pause-ai-browser", DATA_KEY) is True


def test_amendment5_an_agent_may_open_the_window(data):
    # was: refused for agents before any window; now the typed name plus Hello is the wall
    done = settings.change(data, "git-guard", False, FakeHelloYes())
    assert done.changed


def test_editing_a_plain_file_cannot_switch_a_protection_off(data):
    (data / settings.FILE).write_text('{"git-guard": false, "pause-ai-browser": false}', encoding="utf-8")
    assert settings.get(data, "git-guard", DATA_KEY) is True
    assert settings.get(data, "pause-ai-browser", DATA_KEY) is True


def test_the_values_are_encrypted_in_the_box(data):
    settings.change(data, "git-guard", False, FakeHelloYes())
    raw = (data / "vault.kbx").read_text()
    assert "git-guard" not in raw and sealed_settings(data)["ct"]


def test_without_the_key_or_with_damage_it_reads_as_the_protected_value(data):
    settings.change(data, "git-guard", False, FakeHelloYes())
    assert settings.get(data, "git-guard") is True  # no Hello yes at hand: the safe value
    assert settings.get(data, "git-guard", bytes(32)) is True  # wrong key: unreadable
    box = json.loads((data / "vault.kbx").read_text())
    box["settings"]["ct"] = crypto.b64e(b"x" * 40)  # tampered
    (data / "vault.kbx").write_text(json.dumps(box))
    assert settings.get(data, "git-guard", DATA_KEY) is True


def test_unknown_setting_is_refused(data):
    with pytest.raises(errors.KeyboxError):
        settings.change(data, "hello-before-use", False, FakeHelloYes())
