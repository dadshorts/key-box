"""The git guard's kanso eval: one receipt per boundary (KANSO-EVAL.md, K1 to K7)."""

import subprocess
import time

import pytest
from conftest import FAKE_KEY, FAKE_URL
from test_cli_guard import git, pytestmark, repo  # noqa: F401  (a real repo with the real hook)

from keybox.core import guard


def index_with(**values):
    index = guard.new_index()
    for name, value in values.items():
        assert guard.set_value(index, name, value, "db_url" if "URL" in name else "other")
    return index


def found(index, line):
    diff = f"+++ b/a.txt\n@@ -0,0 +1 @@\n+{line}\n"
    return [hit.key_name for hit in guard.scan_diff(index, diff)]


def stopped(repo, *args):  # noqa: F811
    done = git(repo, "commit", "-m", "x", *args, check=False)
    assert FAKE_KEY not in done.stdout + done.stderr  # never shown, stopped or not
    return done.returncode != 0 and "BLOCKED" in done.stderr


TOUCHING = ["The key is {}.", "**{}**", "_{}_", "#{}", "~~{}~~", "{}!", "\u201c{}\u201d", "\ufeff{}", "\u200b{}\u200b",
            '{{"log": "key:\\n{}"}}', '"\\t{}\\n"', '"\\u000a{}"', '"\\n**{}**."']


@pytest.mark.parametrize("shape", TOUCHING)
@pytest.mark.parametrize("value", [FAKE_KEY, FAKE_URL])
def test_k1_a_key_is_found_whatever_touches_it(shape, value):
    assert found(index_with(MY_URL=value), shape.format(value)) == ["MY_URL"]


def test_k1_also_on_a_long_line_and_for_keys_with_their_own_punctuation():
    index = index_with(OPENAI_API_KEY=FAKE_KEY, EDGY_KEY="_-FAKE-0123456789abcdefgh-_")
    assert found(index, "x;" * 2000 + f"**{FAKE_KEY}**.") == ["OPENAI_API_KEY"]
    assert found(index, "**_-FAKE-0123456789abcdefgh-_**") == ["EDGY_KEY"]


def test_k1_in_a_real_commit(repo):  # noqa: F811
    (repo / "README.md").write_text(f"The key is {FAKE_KEY}.\n")
    git(repo, "add", "README.md")
    assert stopped(repo)


@pytest.mark.parametrize("how", ["diff.interHunkContext", "GIT_DIFF_OPTS"])
def test_k2_no_display_setting_hides_a_line(repo, monkeypatch, how):  # noqa: F811
    lines = [f"line{i}" for i in range(9)]
    (repo / "a.txt").write_text("\n".join(lines) + "\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-m", "start")
    if how == "GIT_DIFF_OPTS":
        monkeypatch.setenv(how, "--unified=3")
    else:
        git(repo, "config", how, "3")
    git(repo, "config", "diff.suppressBlankEmpty", "true")
    lines[1], lines[2], lines[4] = "changed", "", f'k = "{FAKE_KEY}"'
    (repo / "a.txt").write_text("\n".join(lines) + "\n")
    git(repo, "add", "a.txt")
    done = git(repo, "commit", "-m", "x", check=False)
    assert done.returncode != 0 and "a.txt line 5 contains" in done.stderr  # and the line number is right


@pytest.mark.parametrize("diff", ["+++ b/a\n@@ -0,0 +1,2 @@\n+one\n?what\n", "+++ b/a\n@@ -0,0 +1,2 @@\n+one\n"])
def test_k3_a_diff_it_cannot_follow_is_not_waved_through(repo, box, monkeypatch, diff):  # noqa: F811
    from keybox import cli

    with pytest.raises(guard.DiffUnreadable):
        guard.scan_diff(index_with(OPENAI_API_KEY=FAKE_KEY), diff)
    monkeypatch.setattr(cli, "_git", lambda *args: diff)
    code, _, err = box.cli("guard", "scan")
    assert code == 1 and "stopped" in err and "Next:" in err


def test_k4_a_file_that_replaces_a_link_is_read(repo):  # noqa: F811
    def blob(text):
        return subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=repo, input=text, text=True,
                              capture_output=True, check=True).stdout.strip()

    git(repo, "update-index", "--add", "--cacheinfo", f"120000,{blob('other.js')},config.js")
    git(repo, "commit", "-m", "a link")
    git(repo, "update-index", "--cacheinfo", f"100644,{blob(FAKE_KEY)},config.js")
    assert stopped(repo)


@pytest.mark.parametrize("ending", ["", "exit 0\n", "exec true\n"])
def test_k5_files_your_own_hook_adds_are_checked(repo, box, ending):  # noqa: F811
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text(f'#!/bin/sh\necho "k={FAKE_KEY}" > dist.js\ngit add dist.js\n{ending}')
    assert box.cli("guard", "install")[0] == 0
    (repo / "a.txt").write_text("harmless\n")
    git(repo, "add", "a.txt")
    assert stopped(repo)


def test_k5_a_commit_msg_hook_of_your_own_is_kept(repo, box):  # noqa: F811
    hook = repo / ".git" / "hooks" / "commit-msg"
    hook.write_text("#!/usr/bin/env python3\nprint('mine')\n")
    code, _, err = box.cli("guard", "install")
    assert code == 0 and "commit-msg" in err and "Next:" in err
    assert hook.read_text() == "#!/usr/bin/env python3\nprint('mine')\n"
    hook.write_text("#!/bin/sh\necho mine\n")
    box.cli("guard", "install")
    assert "keybox guard scan" in hook.read_text() and "echo mine" in hook.read_text()


@pytest.mark.parametrize("content", ["", "x\n", FAKE_KEY + "\n"])
def test_k6_a_key_in_a_file_name_stops_the_commit_unshown(repo, box, content):  # noqa: F811
    (repo / f"{FAKE_KEY}.backup.txt").write_text(content)
    git(repo, "add", "-A")
    assert stopped(repo)
    git(repo, "commit", "--no-verify", "-m", "forced")
    code, out, _ = box.cli("guard", "history")
    assert code == 1 and "OPENAI_API_KEY" in out and FAKE_KEY not in out


def test_k6_the_name_stays_hidden_when_git_prints_paths_its_own_way(repo):  # noqa: F811
    git(repo, "config", "diff.mnemonicPrefix", "true")
    (repo / f"{FAKE_KEY}.txt").write_text(FAKE_KEY + "\n")
    git(repo, "add", "-A")
    assert stopped(repo)


def test_k6_renaming_the_key_away_is_allowed(repo):  # noqa: F811
    (repo / f"{FAKE_KEY}.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "--no-verify", "-m", "forced")
    git(repo, "mv", f"{FAKE_KEY}.txt", "fine.txt")
    assert git(repo, "commit", "-m", "x", check=False).returncode == 0


def test_k7_near_misses_pass_and_long_lines_stay_fast():
    index = index_with(OPENAI_API_KEY=FAKE_KEY)
    for near in (FAKE_KEY[:-1], FAKE_KEY + "x", "x" + FAKE_KEY, "n" + FAKE_KEY, FAKE_KEY.upper()):
        assert found(index, near) == [], near
    for line in ("**_" * 30000, "-" * 100000, "; ".join(["--__--__a__--__--"] * 6000)):
        started = time.perf_counter()
        assert found(index, line) == []
        assert time.perf_counter() - started < 5
