"""A5 / SPEC 3.10: every failure is one line plus "do this next", and non-zero."""

import sys

import pytest
from conftest import FAKE_KEY

from keybox import errors
from keybox.cli import main

PY = sys.executable


def one_line(err: str) -> str:
    assert err.endswith("\n") and err.count("\n") == 1, repr(err)
    assert err.startswith("keybox: ") and " Next: " in err
    return err.strip()


@pytest.fixture
def project(box, tmp_path, monkeypatch):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / ".env").write_text("OPENAI_API_KEY=keybox:OPENAI_API_KEY\n")
    monkeypatch.chdir(tmp_path / "proj")
    return box


def test_code_2_denied(project):
    project.plat.ui.answer = "deny"
    code, out, err = project.cli("run", "--", PY, "-c", "pass")
    assert code == 2 and out == ""
    # 1.3 SPEC rule 2: "you said no" and "no one answered" are different messages
    assert one_line(err) == (
        "keybox: denied: you said no, so nothing was released. Next: stop, and don't run it again unless you're asked to.")


def test_code_9_no_answer(project):
    # Decided in the 1.3 build: a no (2) and silence (9) get different exit codes
    project.plat.ui.answer = "timeout"
    code, out, err = project.cli("run", "--", PY, "-c", "pass")
    assert code == 9 and out == ""
    assert one_line(err) == (
        "keybox: no answer, so nothing was released. "
        "Next: check the person is at the PC, then ask once more.")


def test_code_3_unknown_key(project):
    open(".env", "w").write("X=keybox:MISSING_API_KEY\n")
    code, _, err = project.cli("run", "--", PY, "-c", "pass")
    assert code == 3
    assert one_line(err) == "keybox: unknown key MISSING_API_KEY. Next: keybox add MISSING_API_KEY"


@pytest.mark.parametrize(
    "argv",
    [["list"], ["add", "OPENAI_API_KEY"], ["edit", "OPENAI_API_KEY"], ["remove", "OPENAI_API_KEY"],
     ["check"], ["log"], ["restore"], ["migrate", "--cleanup"], ["init", "--repair-hello"]],
)
def test_code_4_no_vault(plat, capsys, argv):
    code = main(argv, plat)
    assert code == 4
    assert one_line(capsys.readouterr().err) == "keybox: no vault yet. Next: keybox setup"


def test_code_4_no_vault_on_run(plat, capsys, tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("A_B=keybox:A_B\n")
    monkeypatch.chdir(tmp_path)
    assert main(["run", "--", PY, "-c", "pass"], plat) == 4
    assert one_line(capsys.readouterr().err) == "keybox: no vault yet. Next: keybox setup"


def test_code_5_hello_failed(project):
    project.plat.hello.fail_sign = "cancelled"
    code, _, err = project.cli("run", "--", PY, "-c", "pass")
    assert code == 5
    line = one_line(err)
    assert line.startswith("keybox: Windows Hello failed or was cancelled")
    assert "keybox init --repair-hello" in line and "--recovery" not in line


def test_code_6_bad_name(box):
    code, _, err = box.cli("add", "openai key")
    assert code == 6 and one_line(err) == 'keybox: bad name "openai key". Next: try OPENAI_KEY'


def test_code_7_vault_busy(project, monkeypatch):
    monkeypatch.setattr("keybox.platform.filelock.DEFAULT_TIMEOUT", 0.2)
    from keybox.core.vault import Vault
    from keybox.platform.filelock import FileLock

    monkeypatch.setattr(Vault, "lock", lambda self: FileLock(self.paths.lock, timeout=0.2))
    holder = FileLock(project.dir / ".lock")
    holder.acquire()
    try:
        code, _, err = project.cli("run", "--", PY, "-c", "pass")
    finally:
        holder.release()
    assert code == 7
    assert one_line(err) == (
        "keybox: vault is busy (another keybox is writing). Next: retry in a few seconds.")


def test_code_8_vault_damaged(project):
    (project.dir / "vault.kbx").write_text("{ not json")
    code, _, err = project.cli("run", "--", PY, "-c", "pass")
    assert code == 8
    line = one_line(err)
    assert line.startswith("keybox: vault file damaged") and line.endswith("Next: keybox restore (from .bak)")


def test_code_8_meta_damaged(project):
    (project.dir / "meta.json").write_text("[]")
    code, _, err = project.cli("list")
    assert code == 8 and one_line(err).startswith("keybox: vault file damaged")


def test_child_exit_code_passes_through(project):
    assert project.cli("run", "--", PY, "-c", "import sys; sys.exit(17)")[0] == 17


def test_catalog_codes_are_the_spec_numbers():
    assert (errors.EXIT_DENIED, errors.EXIT_UNKNOWN_KEY, errors.EXIT_NO_VAULT,
            errors.EXIT_UNLOCK_FAILED, errors.EXIT_BAD_NAME, errors.EXIT_BUSY,
            errors.EXIT_DAMAGED, errors.EXIT_NO_ANSWER) == (2, 3, 4, 5, 6, 7, 8, 9)


def test_bad_usage_is_not_mistaken_for_denied(plat, capsys):
    assert main(["add"], plat) == 1  # argparse alone would exit 2 = "denied"
    assert one_line(capsys.readouterr().err)
    assert main(["no-such-command"], plat) == 1


def test_unexpected_error_is_one_line_never_a_traceback(project, monkeypatch):
    from keybox.core import vault as vault_mod

    def boom(self):
        raise RuntimeError("something odd")

    monkeypatch.setattr(vault_mod.Vault, "load_meta", boom)
    code, out, err = project.cli("list")
    assert code == 1 and "Traceback" not in err
    assert one_line(err).startswith("keybox: unexpected error (RuntimeError: something odd).")


def test_no_command_prints_help(plat, capsys):
    assert main([], plat) == 0
    assert "usage: keybox" in capsys.readouterr().out
