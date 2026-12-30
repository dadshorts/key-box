"""Connecting the AI tools at setup, and uninstall (1.3; decision 4;
UX-03, WORK-01, WORK-02, su-k6, su-k7).

Temp folders only: the fixture below makes any look at the real home folder
fail the test.
"""

from __future__ import annotations

import builtins
import json
import os
import re
from pathlib import Path

import pytest

from keybox.core import aitools

HOOK = [r"C:\KB\python.exe", "pause-hook"]

# 1.2.1's rule keeping agents out of the KeyBox data folder (docs/agents.md),
# word for word: the deny rules, and the folder named in the instruction.
KEYBOX_FOLDER_DENY = ["Read(~/AppData/Local/KeyBox/**)", "Edit(~/AppData/Local/KeyBox/**)"]
KEYBOX_FOLDER_RULE = "the KeyBox folder (%LOCALAPPDATA%\\KeyBox)"


@pytest.fixture(autouse=True)
def no_real_home(monkeypatch, tmp_path):
    """Fail on any attempt to find the real home folder, and on any write
    outside this test's temp folder."""

    def refuse(*_a, **_k):
        raise AssertionError("looked for the real home folder")

    monkeypatch.setattr(Path, "home", classmethod(refuse))
    monkeypatch.setattr(Path, "expanduser", refuse)
    monkeypatch.setattr(os.path, "expanduser", refuse)
    real_open, real_replace = builtins.open, os.replace
    root = str(tmp_path.resolve())

    def inside(path) -> bool:
        return str(Path(path).resolve()).startswith(root)

    def guarded_open(file, mode="r", *args, **kwargs):
        if any(flag in mode for flag in "wax+") and not inside(file):
            raise AssertionError(f"write outside the temp folder: {file}")
        return real_open(file, mode, *args, **kwargs)

    def guarded_replace(src, dst, *args, **kwargs):
        if not inside(dst):
            raise AssertionError(f"write outside the temp folder: {dst}")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(os, "replace", guarded_replace)


def test_the_guard_refuses_the_real_home(tmp_path):
    with pytest.raises(AssertionError):
        Path.home()
    with pytest.raises(AssertionError):
        os.path.expanduser("~")
    with pytest.raises(AssertionError):
        open(tmp_path.parent / "outside.txt", "w")
    assert not (tmp_path.parent / "outside.txt").exists()


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    (h / ".claude").mkdir(parents=True)
    (h / ".codex").mkdir()
    (h / ".gemini" / "antigravity").mkdir(parents=True)
    return h


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def dirs(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_dir())


# --- finding ----------------------------------------------------------------


def test_detect_finds_only_the_tools_whose_folder_exists(tmp_path):
    h = tmp_path / "home"
    (h / ".claude").mkdir(parents=True)
    (h / ".gemini").mkdir()  # Gemini CLI alone is not Antigravity
    assert aitools.detect(h) == {"claude-code": True, "codex": False, "antigravity": False}


def test_found_tools_are_connected_and_none_needs_a_paste(home, tmp_path):
    out = aitools.connect(home, set(aitools.TOOLS), tmp_path / "bk", HOOK, allow_unverified=True)
    assert [(o.tool, o.status, o.paste) for o in out] == [
        ("claude-code", "connected", None),
        ("codex", "connected", None),
        ("antigravity", "connected", None),
    ]


# --- what gets written -------------------------------------------------------


def test_claude_code_gets_instruction_keep_out_rule_and_pause_hook(home, tmp_path):
    aitools.connect(home, {"claude-code"}, tmp_path / "bk", HOOK)
    md = (home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8")
    assert md.count(aitools.BEGIN) == 1 and "keybox run --" in md and "`.env`" in md
    # repair 9: paste 300 s plus approval 100 s, so at least 600 s (was 300 s, EVALS gap 1)
    assert "at least 600 seconds" in md and "300 seconds" not in md
    settings = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert settings["permissions"]["deny"] == ["Read(//**/.env)", "Read(//**/.env.*)", *KEYBOX_FOLDER_DENY]
    (entry,) = settings["hooks"]["PreToolUse"]
    assert entry["hooks"] == [{"type": "command", "command": HOOK[0], "args": ["pause-hook", "claude-code"]}]
    matcher = re.compile(entry["matcher"])
    for name in ("mcp__claude-in-chrome__navigate", "mcp__computer-use__screenshot",
                 "mcp__plugin_playwright_playwright__browser_click", "mcp__Claude_Browser__navigate"):
        assert matcher.search(name), name
    for name in ("Bash", "Read", "Edit", "mcp__linear__get_issue"):
        assert not matcher.search(name), name


def test_existing_settings_are_kept_and_a_second_setup_adds_nothing(home, tmp_path):
    settings = home / ".claude" / "settings.json"
    settings.write_text(json.dumps({
        "model": "x",
        "permissions": {"deny": ["Read(./secrets/**)", "Read(//**/.env)"], "allow": ["Bash(ls)"]},
        "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}]},
    }), encoding="utf-8")
    (home / ".claude" / "CLAUDE.md").write_text("# My rules\r\nBe kind.\r\n", encoding="utf-8")
    aitools.connect(home, {"claude-code"}, tmp_path / "bk", HOOK)
    first = snapshot(home)
    aitools.connect(home, {"claude-code"}, tmp_path / "bk", HOOK)
    assert snapshot(home) == first
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["model"] == "x" and data["permissions"]["allow"] == ["Bash(ls)"]
    assert data["permissions"]["deny"] == [
        "Read(./secrets/**)", "Read(//**/.env)", "Read(//**/.env.*)", *KEYBOX_FOLDER_DENY]
    assert [e["hooks"][0]["command"] for e in data["hooks"]["PreToolUse"]] == ["mine", HOOK[0]]
    md = (home / ".claude" / "CLAUDE.md").read_bytes()
    assert md.startswith(b"# My rules\r\nBe kind.\r\n") and b"\n" not in md.replace(b"\r\n", b"")


def test_unverified_parts_are_skipped_unless_allowed(home, tmp_path):
    out = {o.tool: o for o in aitools.connect(home, set(aitools.TOOLS), tmp_path / "bk", HOOK)}
    assert out["claude-code"].status == "connected" and out["claude-code"].skipped == ()
    assert out["codex"].status == "needs paste" and out["codex"].paste is not None
    assert set(out["codex"].skipped) == {"instruction", "browser pause hook", "keep-out rule"}
    assert out["antigravity"].status == "connected"
    assert set(out["antigravity"].skipped) == {"browser pause hook", "keep-out rule"}
    assert not (home / ".codex" / "AGENTS.md").exists()
    assert not (home / ".gemini" / "antigravity" / "hooks.json").exists()
    assert (home / ".gemini" / "GEMINI.md").exists()
    for change in aitools.plan("codex", home, HOOK) + aitools.plan("antigravity", home, HOOK):
        if not change.verified:
            assert change.note.startswith("unverified"), change


# --- opt-outs and the one line ----------------------------------------------


def test_unticked_tool_is_left_untouched_with_exactly_one_line_to_paste(home, tmp_path):
    (home / ".claude" / "CLAUDE.md").write_text("mine\n", encoding="utf-8")
    (home / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    before = snapshot(home / ".claude")
    out = {o.tool: o for o in aitools.connect(home, {"antigravity"}, tmp_path / "bk", HOOK)}
    assert snapshot(home / ".claude") == before
    assert out["claude-code"].status == "left alone"
    line = out["claude-code"].paste.line
    assert line == aitools.PASTE_LINE and "\n" not in line and line.strip() == line
    assert "keybox run --" in line and ".env" in line
    assert out["claude-code"].paste.where == home / ".claude" / "CLAUDE.md"
    manifest = json.loads((tmp_path / "bk" / "manifest.json").read_text(encoding="utf-8"))
    assert all(entry["tool"] == "antigravity" for entry in manifest["files"])


def test_tool_not_found_is_named_with_one_line(tmp_path):
    h = tmp_path / "home"
    (h / ".claude").mkdir(parents=True)
    out = {o.tool: o for o in aitools.connect(h, set(aitools.TOOLS), tmp_path / "bk", HOOK)}
    assert out["codex"].status == "not found" and out["antigravity"].status == "not found"
    assert out["codex"].paste.line == aitools.PASTE_LINE
    assert not (h / ".codex").exists() and not (h / ".gemini").exists()


def test_settings_key_box_cannot_read_are_left_alone(home, tmp_path):
    bad = b'{"permissions": {"deny": [ oops'
    (home / ".claude" / "settings.json").write_bytes(bad)
    (home / ".claude" / "CLAUDE.md").write_bytes(b"mine\n")
    out = {o.tool: o for o in aitools.connect(home, {"claude-code"}, tmp_path / "bk", HOOK)}
    assert out["claude-code"].status == "needs paste"
    assert "settings.json" in out["claude-code"].detail
    assert (home / ".claude" / "settings.json").read_bytes() == bad
    assert (home / ".claude" / "CLAUDE.md").read_bytes() == b"mine\n"  # rolled back too


# --- backups and uninstall ---------------------------------------------------


ODD = {
    ".claude/settings.json": b'\xef\xbb\xbf{\r\n  "theme": "dark"\r\n}',  # BOM, CRLF, no final newline
    ".claude/CLAUDE.md": "caf\u00e9 \u2014 rules\n\n\n".encode("utf-8"),
    ".gemini/GEMINI.md": b"",
}


def test_uninstall_restores_every_file_byte_for_byte(home, tmp_path):
    for rel, data in ODD.items():
        (home / rel).write_bytes(data)
    before_files, before_dirs = snapshot(home), dirs(home)
    aitools.connect(home, set(aitools.TOOLS), tmp_path / "bk", HOOK, allow_unverified=True)
    assert snapshot(home) != before_files
    restored = aitools.uninstall(tmp_path / "bk", home)
    assert snapshot(home) == before_files  # includes: files setup created are gone
    assert dirs(home) == before_dirs
    assert len(restored) == 6
    assert list((tmp_path / "bk").iterdir()) == []  # backups go once restored


def test_uninstall_after_two_setups_still_gives_back_the_original(home, tmp_path):
    for rel, data in ODD.items():
        (home / rel).write_bytes(data)
    before = snapshot(home)
    aitools.connect(home, {"claude-code"}, tmp_path / "bk", HOOK)
    aitools.connect(home, {"claude-code", "antigravity"}, tmp_path / "bk", [*HOOK, "2"])
    manifest = json.loads((tmp_path / "bk" / "manifest.json").read_text(encoding="utf-8"))
    paths = [entry["path"] for entry in manifest["files"]]
    assert len(paths) == len(set(paths)) == 3  # one backup per file: the first
    aitools.uninstall(tmp_path / "bk", home)
    assert snapshot(home) == before


def test_uninstall_twice_is_harmless(home, tmp_path):
    aitools.connect(home, {"claude-code"}, tmp_path / "bk", HOOK)
    aitools.uninstall(tmp_path / "bk", home)
    after = snapshot(home)
    assert aitools.uninstall(tmp_path / "bk", home) == []
    assert snapshot(home) == after


def test_backup_is_written_before_the_file_changes(home, tmp_path, monkeypatch):
    original = b'{"keep": true}\n'
    (home / ".claude" / "settings.json").write_bytes(original)
    real = aitools._atomic_write
    order = []

    def spy(path, data):
        order.append(path.name)
        if path.name == "settings.json":
            assert original in [p.read_bytes() for p in (tmp_path / "bk").glob("*.bak")]
        real(path, data)

    monkeypatch.setattr(aitools, "_atomic_write", spy)
    aitools.connect(home, {"claude-code"}, tmp_path / "bk", HOOK)
    assert order.index("settings.json") > order.index("manifest.json")



# --- uninstall never loses an edit made after setup (1.3 fix) -----------------


def test_an_edit_to_the_instruction_file_after_setup_survives_uninstall(home, tmp_path):
    md = home / ".claude" / "CLAUDE.md"
    md.write_bytes(b"# My rules\r\nBe kind.\r\n")
    aitools.connect(home, {"claude-code"}, tmp_path / "bk", HOOK)
    md.write_bytes(md.read_bytes().replace(b"Be kind.", b"Be very kind.") + b"\r\nNew rule.\r\n")
    aitools.uninstall(tmp_path / "bk", home)
    text = md.read_bytes()
    assert b"Be very kind." in text and b"New rule." in text  # the edits survive
    assert b"keybox" not in text.lower()  # Key Box's text and markers are gone
    assert text.startswith(b"# My rules\r\n") and b"\n" not in text.replace(b"\r\n", b"")


def test_an_edit_to_a_file_setup_created_keeps_only_the_edit(home, tmp_path):
    aitools.connect(home, {"claude-code"}, tmp_path / "bk", HOOK)
    md = home / ".claude" / "CLAUDE.md"
    md.write_text(md.read_text(encoding="utf-8") + "\nMine.\n", encoding="utf-8")
    aitools.uninstall(tmp_path / "bk", home)
    assert md.read_text(encoding="utf-8") == "Mine.\n"


def test_an_edit_to_settings_after_setup_survives_and_only_key_boxs_entries_go(home, tmp_path):
    settings = home / ".claude" / "settings.json"
    settings.write_text(json.dumps({
        "model": "x",
        "permissions": {"deny": ["Read(//**/.env)"]},  # the person's own, before setup
    }), encoding="utf-8")
    aitools.connect(home, {"claude-code"}, tmp_path / "bk", HOOK)
    data = json.loads(settings.read_text(encoding="utf-8"))
    data["model"] = "y"
    data["permissions"]["deny"].append("Read(./secrets/**)")
    data["permissions"]["allow"] = ["Bash(ls)"]
    data["hooks"]["PreToolUse"].append({"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]})
    settings.write_text(json.dumps(data), encoding="utf-8")
    aitools.uninstall(tmp_path / "bk", home)
    after = json.loads(settings.read_text(encoding="utf-8"))
    assert after == {
        "model": "y",
        "permissions": {"deny": ["Read(//**/.env)", "Read(./secrets/**)"], "allow": ["Bash(ls)"]},
        "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}]},
    }


def test_containers_setup_made_go_when_only_key_box_used_them(home, tmp_path):
    settings = home / ".claude" / "settings.json"
    settings.write_text('{"theme": "dark"}', encoding="utf-8")
    aitools.connect(home, {"claude-code"}, tmp_path / "bk", HOOK)
    data = json.loads(settings.read_text(encoding="utf-8"))
    data["theme"] = "light"
    settings.write_text(json.dumps(data), encoding="utf-8")
    aitools.uninstall(tmp_path / "bk", home)
    assert json.loads(settings.read_text(encoding="utf-8")) == {"theme": "light"}


def test_an_edit_to_hooks_json_setup_created_survives(home, tmp_path):
    aitools.connect(home, {"codex"}, tmp_path / "bk", HOOK, allow_unverified=True)
    hooks = home / ".codex" / "hooks.json"
    data = json.loads(hooks.read_text(encoding="utf-8"))
    data["mine"] = True
    hooks.write_text(json.dumps(data), encoding="utf-8")
    aitools.uninstall(tmp_path / "bk", home)
    assert json.loads(hooks.read_text(encoding="utf-8")) == {"mine": True}
    assert not (home / ".codex" / "AGENTS.md").exists()  # unedited and created: deleted


def test_an_edit_between_two_setups_survives_uninstall(home, tmp_path):
    """The second setup rewrites settings.json on top of the edit: the edit,
    including a deny rule the person added, must still survive."""
    md, settings = home / ".claude" / "CLAUDE.md", home / ".claude" / "settings.json"
    md.write_text("Original.\n", encoding="utf-8")
    settings.write_text('{"theme": "dark"}', encoding="utf-8")
    aitools.connect(home, {"claude-code"}, tmp_path / "bk", HOOK)
    md.write_text(md.read_text(encoding="utf-8") + "\nAdded later.\n", encoding="utf-8")
    data = json.loads(settings.read_text(encoding="utf-8"))
    data["model"] = "mine"
    data["permissions"]["deny"].append("Read(./secrets/**)")
    settings.write_text(json.dumps(data), encoding="utf-8")
    aitools.connect(home, {"claude-code"}, tmp_path / "bk", [*HOOK, "2"])
    aitools.uninstall(tmp_path / "bk", home)
    text = md.read_text(encoding="utf-8")
    assert "Original." in text and "Added later." in text and "keybox" not in text.lower()
    assert json.loads(settings.read_text(encoding="utf-8")) == {
        "theme": "dark", "model": "mine", "permissions": {"deny": ["Read(./secrets/**)"]}}


def test_a_file_deleted_after_setup_stays_deleted(home, tmp_path):
    md = home / ".claude" / "CLAUDE.md"
    md.write_text("Original.\n", encoding="utf-8")
    aitools.connect(home, {"claude-code"}, tmp_path / "bk", HOOK)
    md.unlink()
    aitools.uninstall(tmp_path / "bk", home)
    assert not md.exists()
    assert list((tmp_path / "bk").iterdir()) == []


# --- 1.2.1's KeyBox data folder rule (1.3 fix) --------------------------------


def test_the_instruction_and_the_paste_line_keep_agents_out_of_the_keybox_folder():
    for text in (aitools.INSTRUCTION, aitools.PASTE_LINE):
        assert KEYBOX_FOLDER_RULE in text, text
        assert re.search(r"[Nn]ever [^\n]*read [^\n]*" + re.escape(KEYBOX_FOLDER_RULE), text), text


def test_claude_code_gets_every_keybox_folder_deny_rule(home, tmp_path):
    aitools.connect(home, {"claude-code"}, tmp_path / "bk", HOOK)
    deny = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))["permissions"]["deny"]
    for rule in KEYBOX_FOLDER_DENY:
        assert rule in deny
    assert not any(rule.startswith("Bash(") for rule in deny)  # 1.2.1: no Bash rule, it can block keybox run


def test_tools_without_a_deny_rule_still_get_the_folder_rule_in_their_instruction(home, tmp_path):
    aitools.connect(home, set(aitools.TOOLS), tmp_path / "bk", HOOK, allow_unverified=True)
    for tool in ("codex", "antigravity"):
        assert aitools.NOT_AVAILABLE[tool] == ("keep-out rule",)
        text = aitools.instruction_file(tool, home).read_text(encoding="utf-8")
        assert KEYBOX_FOLDER_RULE in text, tool


def test_repair9_every_ai_instruction_asks_for_at_least_600_seconds():
    from pathlib import Path

    agents_md = (Path(__file__).resolve().parent.parent / "docs" / "agents.md").read_text(encoding="utf-8")
    for text in (aitools.INSTRUCTION, aitools.PASTE_LINE, agents_md):
        assert "at least 600 seconds" in text and "at least 300 seconds" not in text


def test_every_ai_instruction_gives_the_name_that_works_in_git_bash():
    # Claude Code on Windows runs many commands in Git Bash, which can't find keybox.cmd as `keybox`.
    agents_md = (Path(__file__).resolve().parent.parent / "docs" / "agents.md").read_text(encoding="utf-8")
    for text in (aitools.INSTRUCTION, aitools.PASTE_LINE, agents_md):
        assert re.search(r"[Ii]n Git Bash,? [^\n]*`keybox\.cmd`", text), text
