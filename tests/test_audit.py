import json

import pytest

from keybox.core import audit


def test_one_json_line_per_event_with_the_spec_fields(tmp_path):
    log, lock = tmp_path / "audit.log", tmp_path / ".lock"
    audit.append(log, lock, action="run", result="allowed", agent="Claude Code",
                 keys=["OPENAI_API_KEY"], command="npm run build", folder="C:\\code\\travel")
    audit.append(log, lock, action="run", result="denied", agent="Grok", keys=["A_B"],
                 command="node x.js", folder="C:\\code\\x")
    lines = log.read_text().splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert set(first) == {"time", "action", "agent", "keys", "command", "folder", "result"}
    assert first["agent"] == "Claude Code" and first["keys"] == ["OPENAI_API_KEY"]
    assert first["command"] == "npm run build" and first["result"] == "allowed"
    assert json.loads(lines[1])["result"] == "denied"


def test_append_only(tmp_path):
    log, lock = tmp_path / "audit.log", tmp_path / ".lock"
    for i in range(5):
        audit.append(log, lock, action="run", result="failed", command=f"cmd {i}")
        assert len(log.read_text().splitlines()) == i + 1
    assert [e["command"] for e in audit.read(log)] == [f"cmd {i}" for i in range(5)]
    assert [e["command"] for e in audit.read(log, 2)] == ["cmd 3", "cmd 4"]


def test_only_the_three_results_exist(tmp_path):
    with pytest.raises(ValueError):
        audit.append(tmp_path / "a.log", tmp_path / ".lock", action="run", result="maybe")


def test_a_broken_line_does_not_hide_the_rest(tmp_path):
    log, lock = tmp_path / "audit.log", tmp_path / ".lock"
    audit.append(log, lock, action="run", result="allowed")
    with log.open("a") as handle:
        handle.write("not json\n")
    audit.append(log, lock, action="run", result="denied")
    assert [e["result"] for e in audit.read(log)] == ["allowed", "unreadable line", "denied"]
