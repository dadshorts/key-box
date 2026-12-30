"""`--json` on list, log and check (v1.2): for the front end, never a value."""

import base64
import hashlib
import json
import os
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import pytest
from conftest import FAKE_KEY, FAKE_URL
from fakes import CLAUDE_CHAIN

from keybox.core.vault import Vault

PY = sys.executable
LAUNCHER = str(Path(__file__).parent / "kb_fake_cli.py")
FAKE_PASSWORD = "hunter2-FAKE-pass"
VALUES = {
    "OPENAI_API_KEY": FAKE_KEY,
    "SUPABASE_DB_URL": FAKE_URL,
    "ROUTER_ADMIN_PASSWORD": FAKE_PASSWORD,
}


def load(text):
    data = json.loads(text)
    assert set(data) == {"schema", "command", "generated", "items"}
    assert data["schema"] == "keybox/1"
    datetime.fromisoformat(data["generated"])  # a real timestamp, with an offset
    assert data["generated"][-6] in "+-"
    assert isinstance(data["items"], list)
    return data


@pytest.fixture
def full(box, tmp_path, monkeypatch):
    """A box with three kinds of key, used, denied, failed and nearly due."""
    box.add("OPENAI_API_KEY", FAKE_KEY, "--kind", "api_key", "--expires", "+13d")
    box.add("SUPABASE_DB_URL", FAKE_URL, "--kind", "db_url")
    box.add("ROUTER_ADMIN_PASSWORD", FAKE_PASSWORD, "--kind", "password", "--expires", "+0d")
    project = tmp_path / "project"
    project.mkdir()
    (project / ".env").write_text("".join(f"V{i}=keybox:{name}\n" for i, name in enumerate(VALUES)))
    monkeypatch.chdir(project)
    box.plat.processes.chain = list(CLAUDE_CHAIN)
    echo = "import os; print(os.environ['V0'], os.environ['V1'], os.environ['V2'])"
    assert box.cli("run", "--", PY, "-c", echo)[0] == 0
    # a box value typed straight onto a command line: allowed, denied and failed
    typed = ["run", "--", PY, "-c", "pass", FAKE_KEY, f"--url={FAKE_URL}"]
    assert box.cli(*typed)[0] == 0
    box.plat.ui.answer = "deny"
    assert box.cli(*typed)[0] == 2
    box.plat.ui.answer = "allow"
    box.plat.hello.fail_sign = "cancelled"
    assert box.cli(*typed)[0] == 5
    box.plat.hello.fail_sign = None
    box.plat.ui.notices.clear()
    return box


def forms_of(value):
    """The value, and the things that could be worked out from it."""
    raw = value.encode()
    forms = {value, quote(value, safe=""), base64.b64encode(raw).decode().rstrip("="),
             hashlib.sha256(raw).hexdigest(), hashlib.sha1(raw).hexdigest(),
             hashlib.md5(raw).hexdigest(), value[:12], value[-12:]}
    return {form for form in forms if len(form) >= 8}


# --- the proof the front end relies on ----------------------------------------


def test_no_value_ever_appears_in_any_json_output(full):
    outputs = []
    for argv in (["list", "--json"], ["log", "--json"], ["log", "--json", "-n", "500"],
                 ["check", "--json"]):
        code, out, err = full.cli(*argv)
        assert code == 0 and err == ""
        load(out)
        outputs.append(out)
    everything = "\n".join(outputs)
    assert "OPENAI_API_KEY" in everything and "****" in everything  # names and masks: yes
    for name, value in VALUES.items():
        for form in forms_of(value):
            assert form not in everything, (name, form)
    # and nothing that is stored only to recognise a value: no guard fingerprints
    index = json.loads((full.dir / "guard.idx").read_text())
    for fingerprint in index["hashes"].values():
        assert fingerprint not in everything
    assert index["salt"] not in everything


def test_json_fields_are_a_fixed_list_with_no_room_for_a_value(full):
    listed = load(full.cli("list", "--json")[1])["items"]
    logged = load(full.cli("log", "--json")[1])["items"]
    due = load(full.cli("check", "--json")[1])["items"]
    # decision UX-07 (EVALS 1.3): list also says the service, the test, and a replace's date and old-key state
    assert {key for item in listed for key in item} == {
        "name", "kind", "expires", "replace_by", "days_left", "added", "last_used", "folders", "warned",
        "service", "tested", "replaced", "old_key", "old_key_dead",
        "went_back",  # the day a replace was undone (the owner, 21 Dec: Key Box remembers it, not you)
        "replace_soon"}  # WORK-06: a key moved in by migrate is marked "replace soon"
    assert {key for item in logged for key in item} - {"which", "answer", "proof"} == {
        "time", "action", "result", "agent", "keys", "command", "folder"}  # the three: only when known
    assert {key for item in due for key in item} == {
        "name", "which", "date", "days_left", "status", "threshold", "new_thresholds", "message"}
    # no lengths, no hashes, no notes: nothing about the value at all
    for item in listed + logged + due:
        for banned in ("value", "length", "len", "hash", "fingerprint", "notes"):
            assert banned not in item


def test_json_never_needs_hello_or_a_window_and_changes_nothing(full):
    signs = len(full.plat.hello.sign_calls)
    asked = len(full.plat.ui.requests)
    before = {p.name: p.read_bytes() for p in full.dir.iterdir() if p.is_file()}
    for argv in (["list", "--json"], ["log", "--json"], ["check", "--json"]):
        assert full.cli(*argv)[0] == 0
    assert len(full.plat.hello.sign_calls) == signs
    assert len(full.plat.ui.requests) == asked and full.plat.ui.notices == []
    assert {p.name: p.read_bytes() for p in full.dir.iterdir() if p.is_file()} == before


# --- list ---------------------------------------------------------------------


def test_list_json_has_every_key_with_dates_and_use(full, tmp_path):
    items = {item["name"]: item for item in load(full.cli("list", "--json")[1])["items"]}
    assert list(items) == sorted(VALUES)
    key = items["OPENAI_API_KEY"]
    today = date.today()
    assert key["kind"] == "api_key"
    assert key["expires"] == (today + timedelta(days=13)).isoformat()
    assert key["replace_by"] is None  # only an expiry date was given
    assert items["SUPABASE_DB_URL"]["replace_by"] == (today + timedelta(days=180)).isoformat()
    assert items["SUPABASE_DB_URL"]["days_left"] == 180
    assert key["days_left"] == 13 and key["added"] == today.isoformat()
    assert key["warned"] == []
    datetime.fromisoformat(key["last_used"])
    assert [os.path.basename(folder) for folder in key["folders"]] == ["project"]
    assert items["ROUTER_ADMIN_PASSWORD"]["days_left"] == 0


def test_list_json_for_an_empty_box_and_a_key_with_no_date(box):
    assert load(box.cli("list", "--json")[1])["items"] == []
    box.add("OPENAI_API_KEY", FAKE_KEY)
    v = Vault(box.dir)
    with v.lock():
        meta = v.load_meta()
        meta.entries["OPENAI_API_KEY"].replace_by = None
        v._save_meta(meta)
    item = load(box.cli("list", "--json")[1])["items"][0]
    assert item["days_left"] is None and item["expires"] is None and item["replace_by"] is None
    assert item["last_used"] is None and item["folders"] == []


def test_list_json_shows_past_due_as_a_negative_number(box):
    box.add("OPENAI_API_KEY", FAKE_KEY, "--expires", "+5d")
    v = Vault(box.dir)
    with v.lock():
        meta = v.load_meta()
        meta.entries["OPENAI_API_KEY"].expires = date.today() - timedelta(days=3)
        v._save_meta(meta)
    assert load(box.cli("list", "--json")[1])["items"][0]["days_left"] == -3


def test_plain_list_and_log_are_unchanged_without_the_flag(full):
    out = full.cli("list")[1]
    assert out.splitlines()[0].startswith("NAME") and not out.lstrip().startswith("{")
    assert not full.cli("log")[1].lstrip().startswith("{")


# --- log ----------------------------------------------------------------------


def test_log_json_gives_the_audit_events_oldest_first(full):
    items = load(full.cli("log", "--json", "-n", "500")[1])["items"]
    # decision SEC-14 (1.3): key tests have lines of their own between these
    assert [item["action"] for item in items if item["action"] != "test"][:4] == ["setup", "add", "add", "add"]
    runs = [item for item in items if item["action"] == "run"]
    assert [item["result"] for item in runs] == ["allowed", "allowed", "denied", "failed"]
    assert runs[0]["agent"] == "Claude Code" and runs[0]["keys"] == sorted(VALUES)
    assert os.path.basename(runs[0]["folder"]) == "project"
    assert "****" in runs[1]["command"] and "--url=****" in runs[1]["command"]  # allowed: masked
    for item in runs[2:]:  # denied, failed: program and argument count only
        assert item["command"] == f"{PY} [4 arguments not logged]"
    for item in items:
        datetime.fromisoformat(item["time"])
    assert len(load(full.cli("log", "--json", "-n", "2")[1])["items"]) == 2


def test_log_json_survives_a_damaged_line_and_odd_characters(full):
    with open(full.dir / "audit.log", "a", encoding="utf-8") as log:
        log.write("not json at all\n")
        log.write(json.dumps({"time": "2026-12-14T10:00:00+00:00", "action": "run", "result": "denied",
                              "agent": "x", "keys": "oops", "command": "echo   \x1b[2J",
                              "folder": None, "surprise": FAKE_KEY}) + "\n")
    code, out, _ = full.cli("log", "--json", "-n", "2")
    assert code == 0 and out.isascii() and "\x1b" not in out
    broken, odd = load(out)["items"]
    assert broken["result"] == "unreadable line" and broken["keys"] == []
    assert odd["keys"] == [] and odd["folder"] == "" and "surprise" not in odd  # known fields only
    assert FAKE_KEY not in out


# --- check --------------------------------------------------------------------


def test_check_json_reports_what_would_warn_without_popup_or_marking(full):
    data = load(full.cli("check", "--json")[1])
    items = {item["name"]: item for item in data["items"]}
    assert set(items) == {"OPENAI_API_KEY", "ROUTER_ADMIN_PASSWORD"}
    soon = items["OPENAI_API_KEY"]
    assert soon["which"] == "expires" and soon["days_left"] == 13 and soon["status"] == "upcoming"
    assert soon["threshold"] == 14 and soon["new_thresholds"] == [14]
    assert soon["date"] == (date.today() + timedelta(days=13)).isoformat()
    assert soon["message"].startswith("OPENAI_API_KEY expires in 13 days")
    today = items["ROUTER_ADMIN_PASSWORD"]
    assert today["status"] == "due_today" and today["threshold"] == 1
    assert today["new_thresholds"] == [14, 7, 1]
    # nothing was shown and nothing was marked ...
    assert full.plat.ui.notices == []
    assert all(entry.warned == [] for entry in Vault(full.dir).load_meta().entries.values())
    # ... so asking again gives the same answer, and the real check still warns
    assert load(full.cli("check", "--json")[1])["items"] == data["items"]
    full.cli("check")
    assert len(full.plat.ui.notices) == 1
    assert Vault(full.dir).load_meta().entries["OPENAI_API_KEY"].warned == [14]


def test_check_json_after_the_real_check_keeps_only_what_is_still_due(full):
    full.cli("check")  # the pop-up was shown: 14 is now marked for the key that is 13 days out
    items = {item["name"]: item for item in load(full.cli("check", "--json")[1])["items"]}
    assert set(items) == {"ROUTER_ADMIN_PASSWORD"}  # due today: listed every time
    assert items["ROUTER_ADMIN_PASSWORD"]["new_thresholds"] == []


def test_check_json_says_past_due_and_replace_by(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    v = Vault(box.dir)
    with v.lock():
        meta = v.load_meta()
        meta.entries["OPENAI_API_KEY"].replace_by = date.today() - timedelta(days=2)
        v._save_meta(meta)
    item = load(box.cli("check", "--json")[1])["items"][0]
    assert item["which"] == "replace_by" and item["status"] == "past_due" and item["days_left"] == -2
    assert load(box.cli("check", "--json")[1])["command"] == "check"


def test_check_json_with_nothing_due_is_an_empty_list(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    assert load(box.cli("check", "--json")[1])["items"] == []


def test_check_json_and_install_do_not_mix(box):
    code, out, err = box.cli("check", "--install", "--json")
    assert code == 1 and out == "" and "do not go together" in err
    assert box.plat.scheduler.installs == 1  # only the one from init


# --- errors and real processes ------------------------------------------------


def test_json_errors_stay_one_plain_line_on_stderr_with_nothing_on_stdout(plat, capsys):
    from keybox.cli import main

    for argv in (["list", "--json"], ["log", "--json"], ["check", "--json"]):
        assert main(argv, plat) == 4
        captured = capsys.readouterr()
        assert captured.out == "" and captured.err.startswith("keybox: no vault yet.")
        assert captured.err.count("\n") == 1


def test_json_from_a_real_process_is_clean_ascii_on_stdout(full):
    env = dict(os.environ, KB_ROOT=str(full.dir.parent))
    for argv in (["list", "--json"], ["log", "--json"], ["check", "--json"]):
        done = subprocess.run([PY, LAUNCHER, *argv], env=env, capture_output=True)
        assert done.returncode == 0 and done.stderr == b""
        assert done.stdout.isascii()
        assert load(done.stdout.decode("ascii"))["command"] == argv[0]
        for value in VALUES.values():
            assert value.encode() not in done.stdout
