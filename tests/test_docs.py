"""The documents must say what the program does (checked after the v1.1 review)."""

import re
import sys
from pathlib import Path

from conftest import FAKE_KEY

import keybox

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
SECURITY = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
AGENTS = (ROOT / "docs" / "agents.md").read_text(encoding="utf-8")
REFERENCE = (ROOT / "docs" / "reference.md").read_text(encoding="utf-8")
GUIDE = (ROOT / "docs" / "guide.md").read_text(encoding="utf-8")
DESIGN = (ROOT / "docs" / "design.md").read_text(encoding="utf-8")
ISSUES = (ROOT / "KNOWN-ISSUES.md").read_text(encoding="utf-8")
SCRIPT = (ROOT / "scripts" / "acceptance_windows.ps1").read_text(encoding="ascii")


def test_h3_security_md_warns_about_a_second_or_unexpected_hello_prompt():
    assert "A second or unexpected Hello prompt can give away every key" in SECURITY
    assert "Use a PIN or a fingerprint for Windows Hello, not your face" in SECURITY
    assert "exactly once" in SECURITY.lower() or "**exactly once**" in SECURITY


def test_m5_no_document_or_script_mentions_the_removed_recovery_flag():
    for name, text in (("README", README), ("guide", GUIDE), ("reference", REFERENCE), ("design", DESIGN), ("SECURITY", SECURITY), ("agents", AGENTS), ("script", SCRIPT)):
        assert "--recovery" not in text, name
    assert "keybox init --repair-hello" in REFERENCE and "You only" in REFERENCE


def test_m4_and_m6_and_h1_are_explained_to_the_user():
    assert "kind `password`" in REFERENCE and "not covered by the guard" in SECURITY
    assert ".cmd" in REFERENCE and "cmd.exe" in SECURITY
    assert "is for you only" in REFERENCE
    assert "Only one Key Box window can be open at a time" in REFERENCE


def test_agents_are_told_which_commands_are_not_for_them():
    assert "Never run `keybox edit`, `keybox restore`, `keybox migrate --undo` or `keybox init --repair-hello`" in AGENTS
    # 1.3: setup and start-over are for the person only too (S5)
    assert "Never run `keybox start-over`, `keybox setup` or `keybox init` either" in AGENTS


def test_version_is_the_same_everywhere():
    # 1.3.0: bumped in chunk 5 of the 1.3 build (BUILD-PLAN.md)
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert keybox.__version__ == "1.3.0"
    assert re.search(r'^version = "1\.3\.0"$', pyproject, re.M)
    assert "1.3.0" in README and "1.3.0" in SECURITY and "1.3.0" in ISSUES


def test_readme_takes_a_stranger_from_download_to_first_key():
    section = README.split("## From download to your first key")[1].split("\n## ")[0]
    assert re.findall(r"^### (\d)\. ", section, re.M) == ["1", "2", "3", "4", "5"]
    install = section.split("### 2. ")[1].split("### 3. ")[0]
    # v1.2.1: Smart App Control blocks downloaded files, so unblocking is the first command
    assert install.index("Get-ChildItem -Recurse | Unblock-File") < install.index(
        "powershell -ExecutionPolicy Bypass -File install.ps1")
    assert "Smart App Control" in install and "keybox setup" in section
    assert "scripts\\uninstall.ps1" in README


def test_every_link_between_the_docs_leads_somewhere():
    def anchors(text):
        return {re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-")
                for h in re.findall(r"^#+ (.+)$", text, re.M)}

    broken = []
    for doc in [*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md")]:
        for link in re.findall(r"\]\(([^)\s]+)\)", doc.read_text(encoding="utf-8")):
            if link.startswith("http"):
                continue
            name, _, anchor = link.partition("#")
            target = (doc.parent / name).resolve() if name else doc
            if not target.is_file() or (anchor and anchor not in anchors(target.read_text(encoding="utf-8"))):
                broken.append(f"{doc.name}: {link}")
    assert broken == []


def test_the_docs_say_which_ai_tools_setup_really_connects(tmp_path):
    from keybox.core import aitools

    for folder in (".claude", ".codex", ".gemini/antigravity"):
        (tmp_path / "home" / folder).mkdir(parents=True)
    done = {o.tool: (o.status, len(o.skipped))
            for o in aitools.connect(tmp_path / "home", set(aitools.TOOLS), tmp_path / "copies", ["python"])}
    assert done == {"claude-code": ("connected", 0), "antigravity": ("connected", 2), "codex": ("needs paste", 3)}
    assert "| Antigravity | The instruction only |" in README and "| Codex | Shows you one line to paste |" in README


def test_a_removed_key_cannot_be_restored_as_security_md_says(box):
    box.add("TWILIO_AUTH_TOKEN", "AC-FAKE-twilio-token-0123456789")
    assert box.cli("remove", "TWILIO_AUTH_TOKEN")[0] == 0
    assert "TWILIO" not in (box.dir / "vault.kbx.bak").read_text() + (box.dir / "guard.idx.bak").read_text()
    assert "`restore` can't bring a removed key back" in SECURITY


def test_v12_json_format_is_documented_field_by_field():
    doc = (ROOT / "docs" / "json.md").read_text(encoding="utf-8")
    assert "keybox/1" in doc and "Never a value" in doc
    for field in ("schema", "command", "generated", "items",
                  "name", "kind", "expires", "replace_by", "days_left", "added", "last_used", "folders", "warned",
                  "time", "action", "result", "agent", "keys", "folder",
                  "which", "date", "status", "threshold", "new_thresholds", "message"):
        assert f"| `{field}` |" in doc, field
    assert "docs/json.md" in README and "(json.md)" in REFERENCE and "`--json` output" in SECURITY


def test_v12_agents_are_told_to_read_the_line_not_only_the_exit_code():
    assert "keybox: denied" in AGENTS and "PowerShell can report every failure as exit code 1" in AGENTS


def test_v12_runtime_pins_are_ranges_and_the_tested_versions_are_in_constraints():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    block = pyproject.split("dependencies = [")[1].split("]")[0]
    wanted = [line.strip() for line in block.splitlines() if line.strip().startswith('"')]
    # None on Windows: Smart App Control can refuse any unsigned library (test_no_unsigned_parts.py).
    assert all(line.endswith("; sys_platform != 'win32'\",") for line in wanted)
    assert len(wanted) == 2 and not any("==" in line.split(";")[0] for line in wanted)
    assert any(line.startswith('"cryptography>=43,<60;') for line in wanted)
    constraints = (ROOT / "constraints.txt").read_text(encoding="utf-8")
    pinned = [line for line in constraints.splitlines() if line and not line.startswith("#")]
    assert all("==" in line for line in pinned) and "cryptography==51.0.1" in pinned
    names = {re.split(r"[><=]", line.strip('", '))[0].split(";")[0].strip().lower() for line in wanted}
    assert names <= {line.split("==")[0].lower() for line in pinned}  # every runtime package has a tested version


def test_sec01_the_definition_says_what_was_decided():
    """SEC-01 (decision 9, gap 3): one deliberate yes, 100 seconds, S5 narrowed."""
    assert "without one deliberate yes from me, proven by Windows Hello" in SECURITY
    s5 = next(line for line in SECURITY.splitlines() if line.startswith("| **S5**"))
    s8 = next(line for line in SECURITY.splitlines() if line.startswith("| **S8**"))
    assert "100 seconds" in s8 and "60 seconds" not in s8
    assert "open the replace window" in s5
    assert "supply a value" in s5 and "switch off a protection" in s5


def test_sec01_s4_describes_the_one_sentence_window_and_the_odd_cases():
    """SEC-01's third part (chunk 5): S4 describes the 1.3 window, not 1.2.1's."""
    s4 = next(line for line in SECURITY.splitlines() if line.startswith("| **S4**"))
    assert "one deliberate yes" in s4 and "Allow" not in s4
    assert "one sentence" in s4 and "25 words or fewer" in s4 and "0.9 seconds" in s4
    for odd in ("first time in this folder", "a file inside the working folder", "`--no-scrub`",
                "public website build", "`KEYBOX_HOME`", "type the folder's name"):
        assert odd in s4, odd
    s9 = next(line for line in SECURITY.splitlines() if line.startswith("| **S9**"))
    assert "look-closely moment" in s9 and "ticked" not in s9


def _who_may_do_what() -> dict[str, bool]:
    """SECURITY.md's table: each command, and whether it is refused for agents."""
    section = SECURITY.split("## Who may do what")[1].split("\n\n")[1]
    rows = [line for line in section.splitlines() if line.startswith("| `")]
    table = {}
    for row in rows:
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        for command in re.findall(r"`([^`]+)`", cells[0]):
            table[command] = cells[-1] == "**yes**"
    return table


def test_every_command_is_in_the_who_may_do_what_table():
    from keybox import cli

    sub = next(a for a in cli._parser()._actions if a.dest == "cmd")
    named = {command.split()[0] for command in _who_may_do_what()}
    assert {name for name in sub.choices if not name.startswith("_")} == named


def test_the_who_may_do_what_table_matches_the_code(box, tmp_path, monkeypatch):
    """Each command the table refuses for agents is refused when Claude Code
    starts it; each one it allows reaches its window (here answered with Esc)."""
    from fakes import CLAUDE_CHAIN, make_platform

    from keybox import cli, errors

    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.add("TWILIO_AUTH_TOKEN", "AC-FAKE-twilio-token-0123456789")
    Path(".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n", encoding="utf-8")
    Path("plain.env").write_text("STRIPE_SECRET_KEY=sk_live_FAKE-0123456789abcdefghij\n", encoding="utf-8")
    argv = {
        "run": ["run", "--", sys.executable, "-c", "pass"],
        "add": ["add", "ANTHROPIC_API_KEY"],
        "replace": ["replace", "OPENAI_API_KEY"],
        "remove": ["remove", "OPENAI_API_KEY"],
        "remove --forget": ["remove", "OPENAI_API_KEY", "--forget"],
        "setting NAME on": ["setting", "git-guard", "on"],
        "setting NAME off": ["setting", "git-guard", "off"],
        "test NAME --address URL": ["test", "TWILIO_AUTH_TOKEN", "--address",
                                    "https://api.example.com/check", "--header", "Authorization"],
        "migrate": ["migrate", "--yes", "plain.env"],
        "edit": ["edit", "OPENAI_API_KEY"],
        "migrate --undo": ["migrate", "--undo"],
        "setup": ["setup"],
        "start-over": ["start-over"],
        "setup --undo": ["setup", "--undo"],
        "init": ["init"],
        "init --repair-hello": ["init", "--repair-hello"],
        "restore": ["restore"],
        "migrate --cleanup": ["migrate", "--cleanup"],
        "check": ["check"],
        "list": ["list"],
        "log": ["log"],
        "guard": ["guard", "scan"],
    }
    table = _who_may_do_what()
    assert set(table) == set(argv)
    box.plat.processes.chain = list(CLAUDE_CHAIN)
    box.plat.ui.answer = "deny"
    fresh = make_platform(tmp_path / "fresh")  # `init` on a PC with no box yet
    fresh.processes.chain = list(CLAUDE_CHAIN)
    wrong = {}
    for command, refused in table.items():
        before = len(box.plat.ui.requests)
        if command == "init":
            code = cli.main(argv[command], fresh)
            err = box.capsys.readouterr().err
        else:
            code, _, err = box.cli(*argv[command])
        said_no = "is for you only" in err and code == errors.EXIT_ERROR
        if said_no != refused:
            wrong[command] = (code, err.strip())
        opens_a_window = command in ("run", "add", "replace", "remove", "remove --forget", "setting NAME on",
                                     "setting NAME off", "test NAME --address URL", "migrate")
        if opens_a_window and len(box.plat.ui.requests) == before:
            wrong[command] = (code, "no window opened for the agent: " + err.strip())
    assert wrong == {}


def test_the_exit_codes_in_the_docs_are_the_codes_in_the_code():
    """A no, silence, a cancelled Hello and an agent refusal (chunk 5)."""
    from keybox import errors

    assert f"| {errors.EXIT_DENIED} | `keybox: denied: you said no" in REFERENCE
    assert f"| {errors.EXIT_NO_ANSWER} | `keybox: no answer, so nothing was released.`" in REFERENCE
    assert f"| {errors.EXIT_UNLOCK_FAILED} | `keybox: Windows Hello failed or was cancelled.`" in REFERENCE
    assert f"| {errors.EXIT_ERROR} | `keybox: ... is for you only" in REFERENCE
    assert errors.not_for_agents("Claude Code", "keybox edit X").code == errors.EXIT_ERROR
    assert f"`keybox: denied` (exit code {errors.EXIT_DENIED})" in AGENTS
    assert f"`keybox: no answer` (exit code {errors.EXIT_NO_ANSWER})" in AGENTS
    assert f"cancelled` is exit code {errors.EXIT_UNLOCK_FAILED}" in AGENTS
    assert f"\"is for you only\" (exit code {errors.EXIT_ERROR})" in AGENTS
    assert "100 seconds" in AGENTS and "100 seconds" in REFERENCE and "60 seconds" not in REFERENCE


def test_no_dashes_in_the_docs():
    """Chunk 5 rule: no em-dash or en-dash in any doc."""
    docs = {"README.md": README, "docs/guide.md": GUIDE, "docs/reference.md": REFERENCE, "docs/design.md": DESIGN, "KNOWN-ISSUES.md": ISSUES, "SECURITY.md": SECURITY, "docs/agents.md": AGENTS,
            "docs/day-one.md": (ROOT / "docs" / "day-one.md").read_text(encoding="utf-8")}
    assert {name: text.count("\u2014") + text.count("\u2013") for name, text in docs.items()
            if "\u2014" in text or "\u2013" in text} == {}
