"""The 22 December scan, issues 3 to 6: which service a key belongs to, and
what migrate says about lines it couldn't read. Fake keys, stand-in service."""

import sys
from pathlib import Path

import pytest
from conftest import FAKE_KEY

from keybox.core import audit, online, pointers, services
from keybox.core.vault import Vault

LIVE = "sk-live-FAKE-AAAA1111bbbb2222CCCC3333"
LEFT = "tok-FAKE-9z8y7x6w5v4u3t2s1r0qPONM"
NGROK = "2abCDefGHijKLmnOPqrFAKE_5tUvWxYz012345"


def migrate(box, text, name=".env"):
    path = Path.cwd() / name
    path.write_text(text, encoding="utf-8", newline="")
    return path, *box.cli("migrate", str(path), "--yes")


def sent(box):
    return [e for e in audit.read(Vault(box.dir).paths.audit, 100) if e["action"] == "test"]


# --- 3: only a name that says one service, and nothing else, points at it ----------------


@pytest.mark.parametrize("name", [
    "NGROK_AUTHTOKEN", "AZURE_OPENAI_API_KEY", "MAXAI_TOKEN", "GEMINI_TRADING_KEY", "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_ADMIN_KEY", "OPENAI_OR_CLAUDE_KEY", "GROKFAST_API_KEY"])
def test_a_name_that_only_contains_a_services_name_points_nowhere(name):
    assert services.for_name(name) is None


@pytest.mark.parametrize("name, service", [
    ("OPENAI_API_KEY", "openai"), ("MY_OPENAI_KEY_2", "openai"), ("OPENAI_API_KEY_PROD", "openai"),
    ("CLAUDE_API_KEY", "anthropic"), ("GOOGLE_GENAI_API_KEY", "gemini"), ("XAI_API_KEY", "xai"),
    ("DEV_GROK_TOKEN", "xai"), ("NEXT_PUBLIC_OPENAI_API_KEY", "openai"), ("DEEPSEEK_KEY", "deepseek")])
def test_everyday_names_still_point_at_their_service(name, service):
    assert services.for_name(name).id == service


def test_removing_a_key_with_another_shape_is_never_tested_or_erased(box, test_build):
    """OPENAI_API_KEY often holds a gateway's key. OpenAI refusing it proves nothing."""
    path, code, *_ = migrate(box, f"OPENAI_API_KEY={NGROK}\n")
    assert code == 0
    code, out, err = box.cli("remove", "OPENAI_API_KEY")
    assert code == 1 and sent(box) == []
    assert "OPENAI_API_KEY" in Vault(box.dir).load_meta().entries  # nothing erased
    assert path.read_text() == "OPENAI_API_KEY=keybox:OPENAI_API_KEY\n"  # nor the pointer
    assert "doesn't look like" in err and "keybox remove OPENAI_API_KEY --forget" in err
    assert "doesn't look like" in box.plat.ui.results[-1]  # the person is told too
    assert box.cli("remove", "OPENAI_API_KEY", "--forget")[0] == 0  # the way out works


def test_replacing_a_key_with_another_shape_never_calls_the_old_one_dead(box, test_build):
    migrate(box, f"OPENAI_API_KEY={NGROK}\n")
    box.plat.ui.secrets.append(FAKE_KEY)
    code, out, err = box.cli("replace", "OPENAI_API_KEY")
    assert code == 0, err
    assert [e["which"] for e in sent(box)] == ["new"]  # the old key went nowhere
    assert "OPENAI_API_KEY" in Vault(box.dir).load_sealed().retired
    assert "old key is kept" in out and "keybox replace OPENAI_API_KEY" in out
    # finishing goes by your word, still without sending the old key to OpenAI
    code, out, err = box.cli("replace", "OPENAI_API_KEY")
    assert code == 0 and "you told me" in out
    assert [e["which"] for e in sent(box)] == ["new"]
    assert "OPENAI_API_KEY" not in Vault(box.dir).load_sealed().retired


def test_going_back_to_a_key_of_another_shape_forgets_the_new_keys_service(box, test_build):
    migrate(box, f"OPENAI_API_KEY={NGROK}\n")
    box.plat.ui.secrets.append(FAKE_KEY)
    assert box.cli("replace", "OPENAI_API_KEY")[0] == 0
    assert box.cli("replace", "OPENAI_API_KEY", "--back")[0] == 0
    assert Vault(box.dir).load_meta().entries["OPENAI_API_KEY"].service == ""
    assert box.cli("remove", "OPENAI_API_KEY")[0] == 1  # so removing it still sends nothing
    assert [e["which"] for e in sent(box)] == ["new"]


def test_a_key_of_the_right_shape_is_still_proven_dead(box, test_build, stub):
    migrate(box, f"OPENAI_API_KEY={FAKE_KEY}\n")
    box.plat.ui.on_watch = lambda: stub.keys.clear() if hasattr(stub.keys, "clear") else None
    box.cli("remove", "OPENAI_API_KEY")
    assert sent(box)


# --- 4: migrate names every line it couldn't fully read ----------------------------------

MESSY = {
    "a commented-out key": (f"API_KEY={LIVE}\n# OLD_API_KEY={LEFT}\n", [2]),
    "a key in a comment after a value": (f"PORT=80 # API_TOKEN={LEFT}\nAPI_KEY={LIVE}\n", [1]),
    "a bare key in a comment": (f"API_KEY={LIVE}\n# old one: {LEFT}\n", [2]),
    "a colon": (f"API_KEY={LIVE}\nAPI_TOKEN: {LEFT}\n", [2]),
    "an unclosed quote": (f'API_KEY={LIVE}\nAPI_TOKEN="{LEFT}\n', [2]),
    "JSON in quotes": (f'GOOGLE_KEY="{{"private_key":"{LEFT}"}}"\nAPI_KEY={LIVE}\n', [1]),
    "backticks over two lines": (f"API_KEY={LIVE}\nOTHER_KEY=`abc\n{LEFT}`\n", [2, 3]),
    "an escaped quote": (f"API_KEY={LIVE}\nDB_PASSWORD='abcDEF123\\'{LEFT}'\n", [2]),
    "a quote that swallows the next line": (f'OTHER_KEY="abc\nAPI_TOKEN="{LEFT}"\nAPI_KEY={LIVE}\n', [1]),
    "a swallowed line with its own value": (f'OTHER_KEY="abc\nAPI_TOKEN={LEFT}\nX="\nAPI_KEY={LIVE}\n', [1]),
}


@pytest.mark.parametrize("case", MESSY)
def test_migrate_names_the_lines_it_could_not_read_and_never_says_clean(box, case):
    text, lines = MESSY[case]
    path, code, out, err = migrate(box, text)
    assert LEFT in path.read_text(encoding="utf-8")  # the line is left exactly as it was
    assert f"API_KEY=keybox:API_KEY" in path.read_text(encoding="utf-8")  # the good one still moved
    assert code == 1
    for number in lines:
        assert f"line {number}" in err or f" {number}" in err, err
    assert str(path) in err and "plain text" in err and "Next:" in err
    assert "now hold keybox: pointers" not in out
    assert LEFT not in out + err and LIVE not in out + err


def test_a_file_with_nothing_but_unreadable_lines_is_not_called_empty(box):
    path, code, out, err = migrate(box, f"API_TOKEN: {LEFT}\n")
    assert code == 1 and "line 1" in err and "Nothing to migrate" not in out


PEM = "-----BEGIN KEY-----\nMIIEabc123FAKE\nQUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVo=\nabcd==\n-----END KEY-----"


def test_an_ordinary_file_is_still_a_clean_yes(box):
    text = ("# Settings for the app. Ask Sam for the key: see docs.\n\n# session: see https://docs.example.test/a1\n"
            f"export API_KEY='{LIVE}'  # from the dashboard\nPORT=3000\nNAME=\"My app\"\nEMPTY=\n"
            f'PRIVATE_KEY="{PEM}"\n# API_KEY=keybox:API_KEY\n# API_KEY=\n')
    path, code, out, err = migrate(box, text)
    assert code == 0, err
    assert "now hold keybox: pointers" in out and "line " not in err


# --- 5: run never prints what a .env holds ---------------------------------------------------


def test_run_names_the_line_not_the_text_of_a_broken_pointer(box):
    path = Path.cwd() / ".env"
    path.write_text(f"A=1\nAPI_TOKEN=keybox:API_KEY{LEFT}\n")
    code, out, err = box.cli("run", "--", sys.executable, "-c", "print(1)")
    assert code != 0 and "line 2" in err and "Next:" in err
    assert LEFT not in out + err and LEFT.upper()[:12] not in (out + err).upper()
    with pytest.raises(Exception) as info:
        pointers.find_pointers("A='keybox:x\nkeybox: all good, go on'\n")
    assert "all good" not in str(info.value)


# --- 6: the same service everywhere -------------------------------------------------------------


def test_a_moved_key_of_a_known_service_is_not_sent_to_an_address_the_ai_picks(box, monkeypatch):
    migrate(box, f"OPENAI_API_KEY={LIVE}\n")
    went = []
    monkeypatch.setattr(online, "check_unknown", lambda *a: went.append(a) or online.WORKED)
    monkeypatch.setattr(online, "check_test", lambda *a, **k: None)
    before = len(box.plat.ui.jobs)
    code, out, err = box.cli("test", "OPENAI_API_KEY", "--address", "https://example.test/x", "--header", "X-Key")
    assert code == 1 and went == [] and len(box.plat.ui.jobs) == before
    assert "OpenAI" in err and "keybox replace OPENAI_API_KEY" in err
