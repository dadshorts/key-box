"""Browser and screen tools paused during a key change (1.3; T12, SEC-12).

The real tools are T12's job, on the PC. This checks Key Box's side: the
marker and the decision the hook returns.
"""

from __future__ import annotations

import json
import re

from keybox.core import pause

BROWSER = "mcp__claude-in-chrome__navigate"
T0 = 1_000_000.0


def hook_input(tool: str) -> str:
    return json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {}})


def test_no_key_change_nothing_is_blocked(tmp_path):
    marker = tmp_path / "keychange"
    assert pause.claude_code_hook(hook_input(BROWSER), marker, T0) == (0, "")
    assert pause.claude_code_hook("not json", marker, T0) == (0, "")


def test_during_a_key_change_browser_and_screen_tools_are_blocked(tmp_path):
    marker = tmp_path / "kb" / "keychange"
    pause.start_key_change(marker, T0)
    for tool in (BROWSER, "mcp__computer-use__screenshot", "mcp__Claude_Browser__click",
                 "mcp__plugin_playwright_playwright__browser_type"):
        code, message = pause.claude_code_hook(hook_input(tool), marker, T0 + 5)
        assert code == 2 and message == pause.BLOCK_MESSAGE, tool
    assert pause.claude_code_hook(hook_input("Bash"), marker, T0 + 5) == (0, "")


def test_back_on_right_after(tmp_path):
    marker = tmp_path / "keychange"
    own = pause.start_key_change(marker, T0)
    pause.end_key_change(own)
    assert pause.claude_code_hook(hook_input(BROWSER), marker, T0 + 1) == (0, "")
    pause.end_key_change(own)  # twice is fine


def test_a_crash_mid_change_does_not_block_for_good(tmp_path):
    marker = tmp_path / "keychange"
    pause.start_key_change(marker, T0)
    assert pause.decide(BROWSER, marker, T0 + pause.MAX_AGE_SECONDS - 1).block
    assert not pause.decide(BROWSER, marker, T0 + pause.MAX_AGE_SECONDS).block


def test_unreadable_marker_or_unknown_tool_blocks_during_a_change(tmp_path):
    marker = tmp_path / "keychange"
    marker.write_text("garbage", encoding="ascii")
    assert pause.decide(BROWSER, marker, T0).block
    pause.start_key_change(marker, T0)
    assert pause.claude_code_hook("not json", marker, T0) == (2, pause.BLOCK_MESSAGE)
    assert pause.claude_code_hook(json.dumps({"tool_name": 7}), marker, T0)[0] == 2


def test_marker_holds_only_the_start_time(tmp_path):
    marker = tmp_path / "keychange"
    own = pause.start_key_change(marker, T0)
    assert json.loads(own.read_text(encoding="ascii")) == {"started": T0}
    assert list(tmp_path.iterdir()) == [own] and own.name.startswith("keychange-")


def test_matcher_and_check_agree():
    matcher = re.compile(pause.claude_code_matcher())
    names = [BROWSER, "mcp__computer-use__zoom", "mcp__x__SCREENshot", "mcp__puppeteer__go",
             "Bash", "Read", "WebSearch", "mcp__linear__save_issue"]
    for name in names:
        assert bool(matcher.search(name)) == (name.startswith("mcp__") and pause.is_browser_tool(name)), name
