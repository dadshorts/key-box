"""Release checks the other files don't cover, on the fakes (EVALS.md).

UX-09 (a normal day: one window and one Hello per command, no typed word),
WORK-15 (50 approvals in a row, and a missed Hello never breaks the next one)
and SEC-10 (Key Box killed while its window is open).
"""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import FAKE_KEY, PASSPHRASE
from fakes import CLAUDE_CHAIN

from keybox import errors
from keybox.core import moment
from keybox.platform.filelock import FileLock

PY = sys.executable


@pytest.fixture
def folders(box, tmp_path, monkeypatch):
    """Three projects that have each used the key once before."""
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.plat.processes.chain = list(CLAUDE_CHAIN)
    made = []
    for name in ("corner-bookshop", "bike-repair", "bakery"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / ".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
        monkeypatch.chdir(folder)
        assert box.cli("run", "--", PY, "-c", "pass")[0] == 0
        made.append(folder)
    box.plat.ui.requests.clear()
    box.plat.hello.sign_calls.clear()
    return made


def test_ux09_a_normal_day_is_one_plain_window_and_one_hello_per_command(box, folders, monkeypatch):
    for n in range(20):
        monkeypatch.chdir(folders[n % 3])
        assert box.cli("run", "--", PY, "-c", "pass")[0] == 0
    assert len(box.plat.ui.requests) == 20
    assert len(box.plat.hello.sign_calls) == 20
    assert {moment.decide(r).kind for r in box.plat.ui.requests} == {moment.EVERYDAY}
    assert box.plat.ui.notices == []


def test_work15_50_approvals_in_a_row_with_missed_hellos_between(box, folders):
    for n in range(50):
        if n % 10 == 5:
            box.plat.hello.fail_sign = "cancelled"
            assert box.cli("run", "--", PY, "-c", "pass")[0] == 5  # Hello failed, nothing ran
            box.plat.hello.fail_sign = None
        assert box.cli("run", "--", PY, "-c", "pass")[0] == 0, f"approval {n + 1}"


def test_sec10_killed_with_the_window_open_releases_nothing_and_blocks_nothing(tmp_path):
    launcher = str(Path(__file__).with_name("kb_fake_cli.py"))
    env = dict(os.environ, KB_ROOT=str(tmp_path / "root"))
    project = tmp_path / "corner-bookshop"
    project.mkdir()
    (project / ".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")

    def keybox(*args, **more):
        return [PY, launcher, *args], dict(cwd=project, env=dict(env, **more), text=True,
                                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    for args, secret in ((("init",), PASSPHRASE), (("add", "OPENAI_API_KEY"), FAKE_KEY)):
        command, how = keybox(*args, KB_SECRETS=secret)
        done = subprocess.run(command, **how)
        assert done.returncode == 0, done.stderr

    use = ("run", "--", PY, "-c", "import os; open('ran.txt', 'w').write(str(len(os.environ['OPENAI_API_KEY'])))")
    lock = next((tmp_path / "root").rglob("approve.lock"))
    command, how = keybox(*use, KB_SLOW="60")
    with subprocess.Popen(command, **how) as asking:
        for _ in range(300):  # until its window holds the one-window lock
            try:
                with FileLock(lock, timeout=0.05):
                    pass  # a look only: holding it would keep the window from opening
            except errors.KeyboxError:
                break
            time.sleep(0.05)
        else:
            pytest.fail("the window never opened")
        asking.kill()
    assert not (project / "ran.txt").exists()

    command, how = keybox(*use)
    done = subprocess.run(command, **how)  # the next one is not stuck behind the dead window
    assert done.returncode == 0, done.stderr
    assert (project / "ran.txt").read_text() == str(len(FAKE_KEY))
