"""The six acceptance tests (SPEC 1), end to end in real processes.

This is the Linux rehearsal of scripts/acceptance_windows.ps1: the real CLI,
real files, real git and real child processes. Only Windows Hello, the windows
and Task Scheduler are fakes (wall W9), so a pass here does NOT replace the
run on the owner's PC.
"""

import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

LAUNCHER = str(Path(__file__).with_name("kb_fake_cli.py"))
PY = sys.executable
PASSPHRASE = "correct horse battery staple FAKE"
KEY = "sk-test-FAKE-acceptance-0123456789abcdef"
URL = "postgres://app:p4ss-FAKE-acc@db.example.test:5432/app"
SEP = "\x1f"


class World:
    def __init__(self, root: Path):
        self.root = root
        self.box = root / "KeyBox"
        self.project = root / "travelapp"
        self.project.mkdir()

    def keybox(self, *argv, answer="allow", secrets=(), hello="ok", cwd=None, stdin=None, agent="claude"):
        if argv == ("init",):
            agent = "none"  # init is for the owner only (v1.2)
        env = dict(os.environ, KB_ROOT=str(self.root), KB_ANSWER=answer,
                   KB_SECRETS=SEP.join(secrets), KB_HELLO=hello, KB_AGENT=agent)
        return subprocess.run([PY, LAUNCHER, *argv], cwd=cwd or self.project, env=env,
                              capture_output=True, text=True, input=stdin, timeout=120)

    def audit(self):
        return [json.loads(line) for line in (self.box / "audit.log").read_text().splitlines()]


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    assert w.keybox("init", secrets=[PASSPHRASE]).returncode == 0
    (w.project / ".env").write_text(
        f"OPENAI_API_KEY={KEY}\nDATABASE_URL={URL}\nHELPER_IN_DEVICE=2\n")
    done = w.keybox("migrate", ".env", "--yes")
    assert done.returncode == 0, done.stderr
    return w


def test_a1_all_secrets_live_in_the_box(world):
    listed = world.keybox("list")
    assert listed.returncode == 0
    assert "OPENAI_API_KEY" in listed.stdout and "DATABASE_URL" in listed.stdout
    env_text = (world.project / ".env").read_text()
    assert env_text == (
        "OPENAI_API_KEY=keybox:OPENAI_API_KEY\nDATABASE_URL=keybox:DATABASE_URL\nHELPER_IN_DEVICE=2\n")
    # no file anywhere holds a value in the clear, not even migrate's own backup
    files = [path for path in world.root.rglob("*") if path.is_file()]
    assert any(path.suffix == ".kbxbak" for path in files)
    for path in files:
        data = path.read_bytes()
        assert KEY.encode() not in data and URL.encode() not in data, path
    assert KEY not in listed.stdout and URL not in listed.stdout
    assert world.keybox("migrate", "--cleanup").returncode == 0  # deleted after the owner confirms
    assert not (world.box / "migrate-backup").exists()


def test_a2_fourteen_day_warning(world):
    done = world.keybox("add", "SOON_API_KEY", "--expires", "+13d", secrets=["sk-test-FAKE-soon-000000"])
    assert done.returncode == 0, done.stderr
    check = world.keybox("check", hello="fail")  # unattended: Hello is never asked
    assert check.returncode == 0
    assert "SOON_API_KEY expires in 13 days" in check.stdout
    again = world.keybox("check", hello="fail")  # at login, right after: fires once
    assert "SOON_API_KEY" not in again.stdout


def test_a3_ask_every_time_and_deny_stops_the_command(world):
    marker = world.root / "ran.txt"
    command = ["run", "--", PY, "-c", f"open(r'{marker}', 'a').write('x')"]
    denied = world.keybox(*command, answer="deny")
    assert denied.returncode == 2 and not marker.exists()
    assert denied.stderr.startswith("keybox: denied")
    for _ in range(3):
        assert world.keybox(*command).returncode == 0
    assert marker.read_text() == "xxx"
    runs = [e for e in world.audit() if e["action"] == "run"]
    assert [e["result"] for e in runs] == ["denied", "allowed", "allowed", "allowed"]  # asked every time
    assert all(e["agent"] == "Claude Code" and e["keys"] == ["DATABASE_URL", "OPENAI_API_KEY"] for e in runs)
    assert all(e["folder"] == str(world.project) for e in runs)
    assert all(str(marker) in e["command"] for e in runs[1:])  # allowed runs: the full command
    assert runs[0]["command"] == f"{PY} [2 arguments not logged]"  # denied (v1.2, review L-c)


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_a4_zero_keys_in_chat_or_git(world, tmp_path):
    printed = world.keybox(
        "run", "--", PY, "-c",
        "import os, sys; print(os.environ['OPENAI_API_KEY']); print(os.environ['DATABASE_URL'], file=sys.stderr)")
    assert printed.returncode == 0
    assert printed.stdout == "****\n" and printed.stderr == "****\n"

    repo = world.project
    def git(*args, check=True):
        done = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
        assert not check or done.returncode == 0, done.stderr
        return done
    git("init", "-q"); git("config", "user.email", "t@example.test"); git("config", "user.name", "T")

    wrapper = tmp_path / "hook-python"
    wrapper.write_text(f'#!/bin/sh\n[ "$2" = "-c" ] && exit 0\nshift; shift; shift\nKB_ROOT="{world.root}" exec "{PY}" "{LAUNCHER}" "$@"\n')
    wrapper.chmod(0o755)
    env = dict(os.environ, KB_ROOT=str(world.root), KB_HOOK_PYTHON=str(wrapper))
    installed = subprocess.run([PY, LAUNCHER, "guard", "install"], cwd=repo, env=env,
                               capture_output=True, text=True)
    assert installed.returncode == 0, installed.stderr

    (repo / "app.py").write_text("print('hi')\n")
    git("add", "app.py", ".gitignore")
    git("commit", "-q", "-m", "clean")
    (repo / "config.py").write_text(f'API_KEY = "{KEY}"\n')
    git("add", "config.py")
    blocked = git("commit", "-m", "leak", check=False)
    assert blocked.returncode != 0 and "BLOCKED" in blocked.stderr and KEY not in blocked.stderr
    git("reset", "-q", "config.py")
    assert git("status", "--porcelain", "--ignored").stdout.count("!! .env") == 1  # .env is ignored
    for value in (KEY, URL):
        assert git("grep", "-F", value, "HEAD", check=False).returncode == 1  # nothing found


def test_a5_clear_failures(world):
    cases = {
        2: world.keybox("run", "--", PY, "-c", "pass", answer="deny"),
        5: world.keybox("run", "--", PY, "-c", "pass", hello="fail"),
    }
    (world.project / "other.env").write_text("X=keybox:NOT_IN_BOX\n")
    cases[3] = world.keybox("run", "--env-file", "other.env", "--", PY, "-c", "pass")
    for code, done in cases.items():
        assert done.returncode == code
        assert done.stdout == "" and done.stderr.count("\n") == 1 and done.stderr.startswith("keybox: ")
        assert "Next:" in done.stderr and "Traceback" not in done.stderr
    shutil.move(str(world.box), str(world.root / "moved-away"))
    missing = world.keybox("run", "--", PY, "-c", "pass")
    assert missing.returncode == 4 and missing.stderr == "keybox: no vault yet. Next: keybox setup\n"


def test_a6_ten_consecutive_runs_all_succeed(world):
    results = [
        world.keybox("run", "--", PY, "-c", "import os; print(len(os.environ['OPENAI_API_KEY']))")
        for _ in range(10)
    ]
    passed = [r for r in results if r.returncode == 0 and r.stdout.strip() == str(len(KEY))]
    assert len(passed) == 10  # the bar on the owner's PC is 9 of 10
    assert len([e for e in world.audit() if e["action"] == "run" and e["result"] == "allowed"]) == 10


def test_two_agents_at_once_lose_no_updates(world):
    """Lost-update guard, end to end: parallel runs from two folders."""
    other = world.root / "helper"
    other.mkdir()
    (other / ".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")

    def one(folder):
        return world.keybox("run", "--", PY, "-c", "pass", cwd=folder).returncode

    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(one, [world.project, other] * 8))
    assert codes == [0] * 16
    meta = json.loads((world.box / "meta.json").read_text())
    assert sorted(meta["entries"]["OPENAI_API_KEY"]["folders"]) == sorted(
        os.path.normcase(str(p)) for p in (world.project, other))
    assert len([e for e in world.audit() if e["action"] == "run"]) == 16  # no audit line lost


def test_recovery_path_end_to_end(world):
    """Hello breaks (Windows reset). Agents get a clear error; the owner repairs it."""
    (world.root / "fake-tpm.json").unlink()  # the Hello key is gone
    broken = world.keybox("run", "--", PY, "-c", "pass")
    assert broken.returncode == 5 and "keybox init --repair-hello" in broken.stderr
    by_agent = world.keybox("init", "--repair-hello", secrets=[PASSPHRASE])
    assert by_agent.returncode == 1 and "for you only" in by_agent.stderr  # never through an agent
    still = world.keybox("run", "--", PY, "-c", "pass")
    assert still.returncode == 5
    repaired = world.keybox("init", "--repair-hello", secrets=[PASSPHRASE], agent="none")
    assert repaired.returncode == 0, repaired.stderr
    rescued = world.keybox("run", "--", PY, "-c", "import os; print(os.environ['OPENAI_API_KEY'])")
    assert rescued.returncode == 0 and rescued.stdout == "****\n"
