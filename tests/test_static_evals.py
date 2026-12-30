"""The static evals of EVALS.md section 7 step 2, as tests (chunk 5).

BRAND-01  colors come only from tokens.json
UX-13     every approval sentence names who, which key, what and where
UX-15     the day-one sheet: 130 words or fewer, no commands
PUR-03    nothing from JOURNEY-SPEC's "What I left out" list is built
PUR-04    the benched hosts work is not built; the one host line is

SEC-01 is in test_docs.py. PUR-01 is a written check: build/PUR-01.md.
"""

import inspect
import re
import sys
from pathlib import Path

import pytest

from keybox import cli, keyflows
from keybox.core import keychange, moment, services, settings
from keybox.core.keychange import (ADD, CHECK, ERASE_OLD, FINISH, FORGET, GO_BACK, REMOVE, REPLACE, SETTING,
                                   KeyJob)
from keybox.platform import base
from keybox.platform.base import ApprovalRequest, KeyAsk

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "keybox"
HEX = re.compile(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?(?:[0-9a-fA-F]{2})?\b")

# --- BRAND-01: no hex color outside the code that loads tokens.json ------------------------

TOKEN_LOADER = SRC / "core" / "brand.py"
# The 1.2.1 window (`classic_approve`, still used by edit, migrate and migrate
# --undo) and the plain windows beside it (setup's words and AI tools, the
# passphrase, notice and yes/no windows) write their own colors. Listed as a
# defect in chunk 5, not restyled.
OLDER_WINDOWS = SRC / "platform" / "windows" / "dialogs.py"


def _hex_colors(paths):
    found = {}
    for path in paths:
        colors = HEX.findall(path.read_text(encoding="utf-8"))
        if colors:
            found[str(path.relative_to(SRC))] = colors
    return found


def test_brand01_no_hex_color_anywhere_outside_the_token_loader():
    code = [p for p in SRC.rglob("*.py") if p not in (TOKEN_LOADER, OLDER_WINDOWS)]
    assert len(code) > 30  # the whole program, not a sample
    assert _hex_colors(code) == {}


def test_brand01_the_older_windows_take_their_colors_from_tokens_too():
    # repair 12: restyled; the strict xfail (chunk 5 defect) is gone
    assert _hex_colors([OLDER_WINDOWS]) == {}


@pytest.mark.skipif(sys.platform != "win32", reason="Key Box's windows are drawn on Windows")
@pytest.mark.parametrize("mode", ["light", "dark"])
def test_brand01_the_older_windows_are_painted_from_the_tokens(mode, monkeypatch):
    from keybox.core import brand
    from keybox.platform.windows import approval, dialogs

    monkeypatch.setattr(approval, "color_mode", lambda: mode)
    root, c = dialogs._branded_root("Key Box")
    try:
        assert c == brand.colors(mode)
        assert root.cget("background") == c["paper"]
        label = dialogs._tk().Label(root, text="x")
        assert (label.cget("background"), label.cget("foreground")) == (c["paper"], c["ink"])
    finally:
        root.destroy()


# --- UX-13: every approval sentence names who, which key, what and where -------------------

AGENT = "Claude Code"
FOLDER = r"C:\code\corner-bookshop"
PROJECT = "corner-bookshop"
KEY = "OPENAI_API_KEY"
OPENAI = services.get("openai")


def _run_request(**more):
    fields = dict(agent=AGENT, agent_detail="claude.exe (pid 1)", keys=(KeyAsk(KEY, False),),
                  command="npm run dev", folder=FOLDER, program=r"C:\Program Files\nodejs\npm.cmd")
    fields.update(more)
    return ApprovalRequest(**fields)


def _run_sentences():
    """`keybox run`: everyday, and every odd case (SEC-04's red cases)."""
    cases = {
        "everyday": _run_request(),
        "first time in this folder": _run_request(keys=(KeyAsk(KEY, True),)),
        "program in the folder": _run_request(program_inside=True),
        "masking off": _run_request(no_scrub=True),
        "public build": _run_request(public_names=("NEXT_PUBLIC_OPENAI_API_KEY",)),
        "something changed": _run_request(notes=("Set or changed in this terminal: HTTPS_PROXY.",)),
        "long command": _run_request(command="node scripts/" + "very-long-segment/" * 12 + "seed.js --all"),
        "four keys": _run_request(keys=tuple(KeyAsk(k, False) for k in (
            KEY, "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "XAI_API_KEY"))),
    }
    for label, request in cases.items():
        yield f"run, {label}", moment.decide(request).sentence, [], ("wants", "to run"), (PROJECT,)


def _job(kind, service, project="", **more):
    request = _run_request(action="(set by the command)")
    return KeyJob(kind, KEY, service, request, project=project, old_last4="4f2a", **more)


# where each key window's sentence says the change happens
WHERE = {
    ADD: lambda job: (job.project,) if job.project else ("Key Box",),
    REPLACE: lambda job: (job.project,) if job.project else ("Key Box",),
    REMOVE: lambda job: (job.service_name,),
    FORGET: lambda job: ("this PC",),
    FINISH: lambda job: (job.service_name,),
    ERASE_OLD: lambda job: ("Key Box",),
    GO_BACK: lambda job: ("Key Box",),
}
WHAT = {ADD: "to add", REPLACE: "to replace", REMOVE: "to remove", FORGET: "to forget",
        FINISH: "to finish replacing", ERASE_OLD: "to erase the old", GO_BACK: "to put the old"}


def _key_window_sentences():
    for kind in (ADD, REPLACE, REMOVE, FORGET, FINISH, ERASE_OLD, GO_BACK):
        for service in (OPENAI, None):
            for project in (PROJECT, ""):
                job = _job(kind, service, project)
                label = f"{kind}, {'OpenAI' if service else 'unknown service'}, " \
                        f"{'from a project' if project else 'no project'}"
                yield label, job.sentence(), job.steps(), ("wants", WHAT[kind]), WHERE[kind](job)
    job = KeyJob(CHECK, "TWILIO_AUTH_TOKEN", None, _run_request(action="(set)"),
                 address="https://api.twilio.com/2010-04-01/Accounts.json")
    # the address itself is shown large right under the sentence (uk-k3)
    yield "keybox test", job.sentence(), job.steps(), ("wants", "to test"), ("the address below",)


def _named_key(sentence, label):
    if "four keys" in label:  # "A, B and 2 more keys"
        return KEY in sentence and "2 more keys" in sentence
    if label == "keybox test":
        return "TWILIO_AUTH_TOKEN" in sentence
    return KEY in sentence


SENTENCES = list(_run_sentences()) + list(_key_window_sentences())


@pytest.mark.parametrize("label, sentence, lines, what, where", SENTENCES, ids=[s[0] for s in SENTENCES])
def test_ux13_every_approval_sentence_names_who_which_key_what_and_where(label, sentence, lines, what, where):
    assert sentence.startswith(AGENT + " "), sentence  # who
    assert _named_key(sentence, label), sentence  # which key
    assert all(word in sentence for word in what), sentence  # what
    assert any(place in sentence for place in where), (sentence, where)  # where
    assert moment.word_count(sentence) <= moment.MAX_WORDS, sentence
    for text in [sentence, *lines]:  # the sentence and the lines under it
        assert [w for w in moment.BANNED_WORDS if w.lower() in text.lower()] == [], text


@pytest.mark.parametrize("name", sorted(settings.SETTINGS))
@pytest.mark.parametrize("on", [True, False])
def test_ux13_a_setting_sentence_names_who_which_setting_what_and_where(name, on):
    """Repair 11: a setting's sentence names who asks, which setting, what
    changes (on or off) and where it applies; the one line to ask sits under it."""
    setting = settings.SETTINGS[name]
    ask = settings.ask(name, on)
    job = KeyJob(SETTING, name, None, _run_request(keys=(), action="(set)"),
                 typed=ask.word, notes=(ask.line,), switch=ask.switch, applies=ask.applies)
    sentence = job.sentence()
    assert sentence.startswith(AGENT + " ")  # who
    assert name in sentence  # which setting
    assert f"to switch {name} {'on' if on else 'off'}" in sentence  # what
    assert setting.applies and setting.applies in sentence  # where
    assert job.steps()[0] == (setting.ask_on if on else setting.ask_off)  # the one line, under it
    assert moment.word_count(sentence) <= moment.MAX_WORDS
    for text in [sentence, *job.steps()]:
        assert [w for w in moment.BANNED_WORDS if w.lower() in text.lower()] == [], text


# --- UX-15: the day-one sheet still fits ------------------------------------------------

DAY_ONE = ROOT / "docs" / "day-one.md"


def _words(text):
    return re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", text)


def test_ux15_the_day_one_sheet_is_130_words_or_fewer_and_has_no_commands():
    text = DAY_ONE.read_text(encoding="utf-8")
    assert 60 <= len(_words(text)) <= 130, len(_words(text))
    lowered = text.lower()
    assert "`" not in text and "--" not in text  # no command, no flag
    for command_word in ("keybox ", "powershell", "cmd", ".exe", ".ps1", "c:\\", "%"):
        assert command_word not in lowered, command_word
    # gap 11: PIN or fingerprint, and face stays off the sheet until T1 and T2 pass for face
    assert "pin or fingerprint" in lowered and "face" not in lowered
    assert "six recovery words" in lowered and "press esc" in lowered


# --- PUR-03: nothing from the "left out" list ---------------------------------------------

COMMANDS = {"setup", "start-over", "init", "add", "replace", "list", "run", "edit", "remove", "test",
            "setting", "check", "migrate", "guard", "log", "restore",
            "_pause-hook", "_watch",  # hidden: the AI tools' hook and the old-key watch
            "_guard-notice"}  # hidden: tells the person that the git guard wasn't added
WINDOWS = {"approve", "with_window", "ask_secret", "change_key", "watch", "show_result", "notify",
           "confirm", "show_words", "choose_tools"}
LEFT_OUT = re.compile(r"home|dashboard|keys?_?list|all_keys|settings?_?(screen|window|view)|history|"
                      r"rotate|auto|sweep|scan_pc|update|upgrade|phone|mobile|mac|sync", re.I)


def test_pur03_the_commands_are_these_and_no_more():
    """Any new command must first get a row in the purpose audit (PUR-01)."""
    sub = next(a for a in cli._parser()._actions if a.dest == "cmd")
    assert set(sub.choices) == COMMANDS
    assert not [name for name in sub.choices if LEFT_OUT.search(name)]


def test_pur03_the_windows_are_these_and_no_more():
    """No home screen, key list, settings screen or history view: the window
    inventory is exactly these, and each is a step in a flow."""
    from keybox.platform.windows import dialogs

    protocol = {name for name, _ in inspect.getmembers(base.UI, inspect.isfunction) if not name.startswith("_")}
    drawn = {name for name, _ in inspect.getmembers(dialogs.TkUI, inspect.isfunction) if not name.startswith("_")}
    assert protocol == WINDOWS
    assert drawn == WINDOWS | {"classic_approve"}  # the 1.2.1 window, behind approve()
    assert not [name for name in drawn if LEFT_OUT.search(name)]


def test_pur03_list_and_log_stay_in_the_terminal():
    """`keybox list` and `keybox log` are lines for your AI, never a window."""
    for command in (cli.cmd_list, cli.cmd_log):
        source = inspect.getsource(command)
        assert "plat.ui." not in source and "_secret(" not in source and "_confirm(" not in source


def test_pur03_no_auto_replace_no_updates_no_sweep():
    """Key Box only ever reads a service's answer to one GET (no key is made
    or deleted through a service's own controls), and the only addresses in the
    program are the six services' built-in ones (no update server, nothing
    that phones home)."""
    online = (SRC / "core" / "online.py").read_text(encoding="utf-8")
    assert re.findall(r"\.request\(\s*\"(\w+)\"", online) == ["GET"]
    assert not re.search(r"\b(POST|PUT|PATCH|DELETE)\b", online)
    built_in = {s.check_url for s in services.SERVICES} | {s.key_page for s in services.SERVICES}
    found = set()
    for path in SRC.rglob("*.py"):
        found |= set(re.findall(r"https://[A-Za-z0-9.\-]+[^\s\"'`)]*", path.read_text(encoding="utf-8")))
    placeholders = {address for address in found if address.endswith("...")}  # "https://..." in a hint
    assert found - placeholders - built_in == set()


# --- PUR-04: hosts are benched ------------------------------------------------------------

HOST_NAMES = re.compile(r"railway|vercel|heroku|netlify|render\.com|fly\.io|host_page|live_check", re.I)


def test_pur04_the_one_host_line_shows_before_the_delete_step():
    assert keychange.HOST_LINE == "If an app online uses this key, update it there first."
    # replace: in the line after the yes, and on the strip that asks for the delete
    replace = inspect.getsource(keyflows.cmd_replace)
    assert replace.count("keychange.HOST_LINE") == 3  # works, not sure, not tested
    from keybox.platform.windows import keywindow

    strip = inspect.getsource(keywindow._watch)
    assert "keychange.HOST_LINE" in strip and "job.kind != keychange.REMOVE" in strip
    # finishing a replace and removing a key: in the window before anything is deleted
    assert _job(FINISH, OPENAI).steps() == [keychange.HOST_LINE]
    assert keychange.HOST_LINE in _job(REMOVE, OPENAI).steps()


def test_pur04_no_host_flow_is_built():
    """rp-y6, rp-k6 (open the host's page, copy the key there) and rp-a8's live
    check are absent: no host kind of key change, no host's name anywhere."""
    assert [name for name in vars(keychange) if "HOST" in name.upper()] == ["HOST_LINE"]
    hits = {str(p.relative_to(SRC)): HOST_NAMES.findall(p.read_text(encoding="utf-8"))
            for p in SRC.rglob("*.py")}
    assert {path: names for path, names in hits.items() if names} == {}
