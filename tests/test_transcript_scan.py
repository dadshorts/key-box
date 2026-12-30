"""The transcript scan harness finds each fake value in all five forms and its last four."""

from __future__ import annotations

import base64
import json
import urllib.parse
from pathlib import Path

import pytest
from conftest import FAKE_KEY
from transcript_scan import FORMS, LAST4, Hit, main, scan

# Odd characters on purpose, so every form differs from the exact value.
VALUE = 'p4ss/"FAKE"\\w0rd:%+&\u00e9-tail9'


def write(path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


ENCODED = {
    "exact": ("log line " + VALUE + " end").encode("utf-8"),
    "url": ("GET /x?key=" + urllib.parse.quote(VALUE, safe="") + "&y=1").encode("ascii"),
    "json": json.dumps({"tool_input": "run " + VALUE}).encode("ascii"),
    "utf16": ("PowerShell said " + VALUE).encode("utf-16-le"),
    "base64": b"Authorization: Basic " + base64.b64encode(("sam:" + VALUE).encode("utf-8")),
}


@pytest.mark.parametrize("form", FORMS)
def test_each_form_is_found_and_named_by_label(tmp_path, form):
    path = write(tmp_path / "transcript.jsonl", ENCODED[form])
    found = {hit.form for hit in scan({"db password": VALUE}, [tmp_path]) if hit.form != LAST4}
    assert found == {form}
    assert Hit(str(path), "db password", form) in scan({"db password": VALUE}, [path])


@pytest.mark.parametrize("lead", ["", "a", "ab", "abc"])
@pytest.mark.parametrize("encode", [base64.b64encode, base64.urlsafe_b64encode])
def test_base64_is_found_wherever_the_value_starts(tmp_path, lead, encode):
    write(tmp_path / "t.txt", b"x " + encode((lead + VALUE + "!").encode("utf-8")) + b" y")
    assert "base64" in {hit.form for hit in scan({"v": VALUE}, [tmp_path])}


def test_utf16_big_endian_and_json_slash_escapes_count_too(tmp_path):
    write(tmp_path / "a.txt", VALUE.encode("utf-16-be"))
    write(tmp_path / "b.json", json.dumps(VALUE).replace("/", "\\/").encode("ascii"))
    assert {(Path(hit.path).name, hit.form) for hit in scan({"v": VALUE}, [tmp_path]) if hit.form != LAST4} == {
        ("a.txt", "utf16"), ("b.json", "json")}


def test_last_four_is_reported_on_its_own(tmp_path):
    write(tmp_path / "chat.md", ("the key ending in " + VALUE[-4:]).encode("utf-8"))
    assert scan({"v": VALUE}, [tmp_path]) == [Hit(str(tmp_path / "chat.md"), "v", LAST4)]


def test_clean_files_and_nested_folders(tmp_path):
    write(tmp_path / "a" / "b" / "clean.log", b"nothing to see " + FAKE_KEY[:-1].encode())
    write(tmp_path / "a" / "deep" / "leak.log", FAKE_KEY.encode())
    hits = scan({"openai": FAKE_KEY, "db": VALUE}, [tmp_path / "a"])
    assert [(hit.path.endswith("leak.log"), hit.label, hit.form) for hit in hits] == [
        (True, "openai", "exact"), (True, "openai", LAST4)]


def test_the_command_line_never_prints_a_value_and_fails_only_on_the_five_forms(tmp_path, capsys):
    values = write(tmp_path / "values.json", json.dumps({"openai": FAKE_KEY, "db": VALUE}).encode())
    write(tmp_path / "out" / "only-last4.txt", FAKE_KEY[-4:].encode())
    assert main(["--values", str(values), str(tmp_path / "out")]) == 0
    for form in FORMS:
        write(tmp_path / "out" / f"{form}.txt", ENCODED[form])
    assert main(["--values", str(values), str(tmp_path / "out")]) == 1
    printed = capsys.readouterr().out
    assert "5 hit(s) in the five forms" in printed
    assert scan({"db": VALUE, "openai": FAKE_KEY}, []) == []
    leaks = write(tmp_path / "printed.txt", printed.encode("utf-8"))
    assert [hit for hit in scan({"db": VALUE, "openai": FAKE_KEY}, [leaks]) if hit.form != LAST4] == []
