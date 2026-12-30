"""`keybox guard refresh` (v1.2): after Key Box moves, hooks must follow it."""

import subprocess
import sys
import shutil
import pytest

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

from conftest import FAKE_KEY

from keybox import cli

PY = sys.executable


def git(folder, *args):
    return subprocess.run(["git", *args], cwd=folder, capture_output=True, text=True)


def make_repo(folder):
    folder.mkdir(parents=True)
    assert git(folder, "init", "-q").returncode == 0
    return folder


def use_key_in(box, folder, monkeypatch):
    (folder / ".env").write_text("K=keybox:OPENAI_API_KEY\n")
    monkeypatch.chdir(folder)
    assert box.cli("run", "--", PY, "-c", "pass")[0] == 0


def hook_python(repo):
    text = (repo / ".git" / "hooks" / "pre-commit").read_text()
    return text.split('KEYBOX_PY="', 1)[1].split('"', 1)[0]


def test_refresh_repoints_hooks_in_repos_where_keys_were_used(box, tmp_path, monkeypatch):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    used = make_repo(tmp_path / "used")
    nested = make_repo(tmp_path / "mono")
    (nested / "apps" / "web").mkdir(parents=True)
    monkeypatch.setattr(cli.sys, "executable", "/old/place/python")  # the v1.1 install
    for repo in (used, nested):
        monkeypatch.chdir(repo)
        assert box.cli("guard", "install")[0] == 0
    use_key_in(box, used, monkeypatch)
    use_key_in(box, nested / "apps" / "web", monkeypatch)  # a subfolder: the repo is above it
    assert hook_python(used) == "/old/place/python"

    monkeypatch.setattr(cli.sys, "executable", "/new/place/venv/python")  # after install.ps1
    monkeypatch.chdir(tmp_path)
    signs = len(box.plat.hello.sign_calls)
    code, out, err = box.cli("guard", "refresh")
    assert code == 0 and err == ""
    assert hook_python(used) == hook_python(nested) == "/new/place/venv/python"
    assert f"updated: {used}" in out and f"updated: {nested}" in out
    assert "Guard hooks updated: 2." in out
    assert 'cd "<that repo>"; keybox guard install' in out  # the one-line fix for the rest
    assert len(box.plat.hello.sign_calls) == signs and box.plat.ui.requests[-1].action != "refresh"


def test_refresh_leaves_other_hooks_and_plain_repos_alone(box, tmp_path, monkeypatch):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    theirs = make_repo(tmp_path / "theirs")
    hook = theirs / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho someone else's hook\n")
    bare = make_repo(tmp_path / "nohook")
    # Decision changed in 1.3 (SEC-09, 18 Dec 2026 ET): the first yes in a git folder adds the
    # git guard unless the person clicks "Don't add it here". They click it here, so these
    # repos stay without Key Box's hook and refresh must still leave them alone.
    box.plat.ui.dont_add_guard = True
    use_key_in(box, theirs, monkeypatch)
    use_key_in(box, bare, monkeypatch)
    code, out, _ = box.cli("guard", "refresh")
    assert code == 0 and "Guard hooks updated: 0." in out
    assert hook.read_text() == "#!/bin/sh\necho someone else's hook\n"
    assert not (bare / ".git" / "hooks" / "pre-commit").exists()


def test_refresh_takes_extra_folders_and_copes_with_folders_that_are_gone(box, tmp_path, monkeypatch):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    gone = make_repo(tmp_path / "gone")
    use_key_in(box, gone, monkeypatch)
    monkeypatch.chdir(tmp_path)
    import shutil

    shutil.rmtree(gone)
    extra = make_repo(tmp_path / "extra")  # a guarded repo no key was ever used in
    monkeypatch.setattr(cli.sys, "executable", "/old/place/python")
    monkeypatch.chdir(extra)
    box.cli("guard", "install")
    monkeypatch.setattr(cli.sys, "executable", "/new/place/venv/python")
    monkeypatch.chdir(tmp_path)
    assert "Guard hooks updated: 0." in box.cli("guard", "refresh")[1]
    code, out, _ = box.cli("guard", "refresh", str(extra))
    assert code == 0 and hook_python(extra) == "/new/place/venv/python"


def test_refresh_prints_the_exact_fix_for_a_hook_it_cannot_write(box, tmp_path, monkeypatch):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    repo = make_repo(tmp_path / "locked")
    monkeypatch.chdir(repo)
    box.cli("guard", "install")
    use_key_in(box, repo, monkeypatch)

    def refuse(hook):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(cli, "_install_hook", refuse)
    code, out, _ = box.cli("guard", "refresh")
    assert code == 1
    assert f'NOT updated (Permission denied): {repo}   Fix: cd "{repo}"; keybox guard install' in out


def test_refresh_keeps_the_rest_of_a_shared_hook(box, tmp_path, monkeypatch):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    repo = make_repo(tmp_path / "shared")
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho lint first\n")
    monkeypatch.setattr(cli.sys, "executable", "/old/place/python")
    monkeypatch.chdir(repo)
    box.cli("guard", "install")
    use_key_in(box, repo, monkeypatch)
    monkeypatch.setattr(cli.sys, "executable", "/new/place/venv/python")
    box.cli("guard", "refresh")
    text = hook.read_text()
    assert "echo lint first" in text and text.count("# >>> keybox guard >>>") == 1
    assert "/old/place/python" not in text


def test_folders_are_only_for_refresh(box):
    code, _, err = box.cli("guard", "install", "some/folder")
    assert code == 1 and "folders only go with `keybox guard refresh`" in err


def test_hook_says_what_to_do_when_keybox_was_removed_from_its_python(box, tmp_path, monkeypatch):
    """The owner's case: the hook points at the Python that had `pip install --user keybox`,
    and that copy is uninstalled. The commit must stop with a next step, not a traceback."""
    repo = make_repo(tmp_path / "repo")
    git(repo, "config", "user.email", "t@example.test")
    git(repo, "config", "user.name", "T")
    bare_python = tmp_path / "python-without-keybox"
    bare_python.write_text(f'#!/bin/sh\nexec "{PY}" -I -S "$@"\n')  # -S: no site-packages, so no keybox
    bare_python.chmod(0o755)
    monkeypatch.setattr(cli.sys, "executable", str(bare_python))
    monkeypatch.chdir(repo)
    assert box.cli("guard", "install")[0] == 0
    (repo / "a.txt").write_text("hello\n")
    git(repo, "add", "a.txt")
    done = git(repo, "commit", "-q", "-m", "x")
    assert done.returncode != 0
    assert "keybox guard: Key Box is not installed for" in done.stderr
    assert "Next: keybox guard install" in done.stderr and "Traceback" not in done.stderr
