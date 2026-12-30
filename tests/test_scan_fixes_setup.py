"""The 22 December scan, issues 20 to 27: setup, the git guard, start over and
the browser pause. Fake keys, fake Hello, throwaway folders."""

import base64
import json
import os
import shutil
from pathlib import Path

import pytest
from conftest import FAKE_KEY, PASSPHRASE

from keybox import errors, keyflows, setupflow
from keybox.cli import main
from keybox.core import aitools, audit, crypto, guard, online, pause, startover, words
from keybox.core.vault import Vault, data_key_from_passphrase, data_key_from_signature
from keybox.platform.filelock import FileLock

SECRET = "sk-ant-FAKE-in-the-settings-file-0123456789"
HOOK = "keybox hook"
BROWSER = "mcp__claude-in-chrome__navigate"


@pytest.fixture
def pc(box):
    (box.plat.home / ".claude").mkdir(parents=True)
    return box.plat


# --- 20: the copies of the AI tools' settings are not readable -------------------------------


def test_the_copy_of_an_ai_tools_settings_is_encrypted(box, pc, capsys):
    settings = pc.home / ".claude" / "settings.json"
    original = json.dumps({"env": {"ANTHROPIC_API_KEY": SECRET}}).encode()
    settings.write_bytes(original)
    assert main(["setup"], pc) == 0, capsys.readouterr().err
    copies = list((pc.data_dir / setupflow.BACKUP_DIR).glob("*.bak"))
    assert copies and SECRET not in box.files_text()
    assert settings.read_bytes() != original
    assert main(["setup", "--undo"], pc) == 0
    assert settings.read_bytes() == original


def test_a_copy_that_cannot_be_opened_still_undoes_only_key_boxs_lines(box, pc, capsys):
    settings = pc.home / ".claude" / "settings.json"
    settings.write_text(json.dumps({"model": "opus"}))
    assert main(["setup"], pc) == 0
    for copy in (pc.data_dir / setupflow.BACKUP_DIR).glob("*.bak"):
        copy.write_bytes(b"from another Windows account")

    def locked(data):
        raise OSError("not yours")

    pc.unseal = locked
    assert main(["setup", "--undo"], pc) == 0
    assert json.loads(settings.read_text()) == {"model": "opus"}


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_windows_own_encryption_opens_its_own_and_refuses_the_rest():
    from keybox.platform.windows import dpapi

    sealed = dpapi.seal(SECRET.encode())
    assert SECRET.encode() not in sealed and dpapi.unseal(sealed) == SECRET.encode()
    assert dpapi.unseal(dpapi.seal(b"")) == b""
    with pytest.raises(OSError):
        dpapi.unseal(sealed[:-1] + bytes([sealed[-1] ^ 1]))
    with pytest.raises(OSError):
        dpapi.unseal(b"plain text")


# --- 21: undo writes only the AI tools' own files -----------------------------------------------


@pytest.mark.parametrize("trick", ["write", "delete", "read"])
def test_undo_never_touches_a_file_setup_could_not_have_changed(box, pc, tmp_path, trick, capsys):
    settings = pc.home / ".claude" / "settings.json"
    settings.write_text("{}")
    assert main(["setup"], pc) == 0
    backup = pc.data_dir / setupflow.BACKUP_DIR
    target = tmp_path / "profile.ps1"
    target.write_text("the person's own script")
    manifest = json.loads((backup / "manifest.json").read_text())
    entry = {**manifest["files"][0], "path": str(target), "existed": trick != "delete", "edited": False,
             "written": aitools._sha(target.read_bytes()), "backup": "9.bak"}
    (backup / "9.bak").write_bytes(pc.seal(b"planted"))
    if trick == "read":  # the right file, but its contents taken from somewhere else
        (tmp_path / "elsewhere").write_bytes(pc.seal(b"planted"))
        entry = {**entry, "path": str(settings), "written": aitools._sha(settings.read_bytes()),
                 "backup": os.path.relpath(tmp_path / "elsewhere", backup)}
        manifest["files"] = [f for f in manifest["files"] if f["path"] != str(settings)]
    manifest["files"].append(entry)
    (backup / "manifest.json").write_text(json.dumps(manifest))
    main(["setup", "--undo"], pc)
    assert target.read_text() == "the person's own script"
    assert b"planted" not in settings.read_bytes()
    assert "never changes" in capsys.readouterr().err


# --- 22: a key ending in = on a very long line ----------------------------------------------------

BASE64_KEY = base64.b64encode(b"foobarFAKE1234567890abcdefghijkl").decode().rstrip("=")


@pytest.mark.parametrize("end", ["=", "=="])
@pytest.mark.parametrize("after", ['";', "", " x", ")}"])
def test_the_git_guard_finds_a_key_ending_in_equals_on_a_long_line(end, after):
    index = guard.new_index()
    assert guard.set_value(index, "K", BASE64_KEY + end)
    salt, by_hash = crypto.b64d(index["salt"]), {h: n for n, h in index["hashes"].items()}
    for padding in ("", "var a=1;" * 400):
        assert guard.find_in_line(salt, by_hash, f'{padding}k="{BASE64_KEY}{end}{after}') == "K"


# --- 23: a value in more pieces than the guard tries is not called covered -----------------------

PIECES = " ".join(f"wR{i}xQ" for i in range(25))
LINES = "-----BEGIN KEY-----\nMIIEabc123FAKEabcdef\nQUJDREVGR0hJSktMTU5P\n-----END KEY-----"


@pytest.mark.parametrize("value", [PIECES, LINES])
def test_a_value_the_git_guard_could_never_match_is_said_not_to_be_covered(box, value):
    box.plat.ui.secrets.append(value)
    code, out, err = box.cli("add", "LONG_KEY")
    assert code == 0 and "git guard does not cover it" in err.replace("\n", " ")
    assert Vault(box.dir).load_meta().entries["LONG_KEY"].guarded is False


def test_a_value_of_24_pieces_is_covered():
    value = " ".join(f"wR{i}xQ" for i in range(24))
    index = guard.new_index()
    assert guard.set_value(index, "K", value)
    assert guard.find_in_line(crypto.b64d(index["salt"]), {h: n for n, h in index["hashes"].items()}, value) == "K"


# --- 24: no log line, no test -----------------------------------------------------------------------


def test_a_key_is_not_sent_when_its_log_line_cannot_be_written(box, monkeypatch):
    box.add("SOME_KEY", FAKE_KEY)
    went = []
    monkeypatch.setattr(online, "check_test", lambda *a, **k: None)
    monkeypatch.setattr(online, "check_unknown", lambda *a: went.append(a) or online.WORKED)
    flags = ("test", "SOME_KEY", "--address", "https://example.test/x", "--header", "X-Key")
    real = audit.append

    def full(*args, **event):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(audit, "append", full)
    code, _, err = box.cli(*flags)
    assert code != 0 and went == [] and "log" in err
    monkeypatch.setattr(audit, "append", real)
    assert box.cli(*flags)[0] == 0 and len(went) == 1


# --- 25: lost words open nothing that is made from now on --------------------------------------------


def test_new_words_change_the_boxs_key_and_every_copy_in_the_folder(box, tmp_path):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    env = Path.cwd() / ".env"
    env.write_text("DB_TOKEN=tok-FAKE-9z8y7x6w5v4u3t2s1r0qPONM\n")
    assert box.cli("migrate", str(env), "--yes")[0] == 0
    vault = Vault(box.dir)
    before = tmp_path / "copy"
    shutil.copytree(box.dir, before, ignore=shutil.ignore_patterns("*.lock", ".lock"))
    old_key = data_key_from_passphrase(vault.load_sealed(), PASSPHRASE)
    vault.write_settings(old_key, {"git-guard": False})
    signed = {}

    def sign(credential, challenge):
        signed["it"] = box.plat.hello.sign(credential, challenge, None)
        return signed["it"]

    new = words.pick()
    startover.new_words(vault, startover.open_with_hello(vault.load_sealed(), sign), signed["it"], new)

    sealed = vault.load_sealed()
    new_key = data_key_from_signature(sealed, box.plat.hello.sign(
        sealed.hello["credential"], crypto.b64d(sealed.hello["challenge"]), None))
    assert new_key != old_key and data_key_from_passphrase(sealed, new.phrase()) == new_key
    assert vault.decrypt(new_key, ["OPENAI_API_KEY"]) == {"OPENAI_API_KEY": FAKE_KEY}
    assert vault.read_settings(new_key) == {"git-guard": False}
    # the lost words plus any older copy give the old key: it opens nothing in the folder now
    for name in ("vault.kbx", "vault.kbx.bak"):
        raw = json.loads((box.dir / name).read_text())
        for blob in [*raw["entries"].values(), raw["settings"], *raw.get("retired", {}).values()]:
            with pytest.raises(crypto.WrongKey):
                crypto.decrypt_blob(old_key, b"", blob)
            for n in raw["entries"]:
                with pytest.raises(crypto.WrongKey):
                    crypto.decrypt_value(old_key, raw["vault_id"], n, blob)
    with pytest.raises(errors.KeyboxError):
        __import__("keybox.core.migrate", fromlist=["x"]).undo(vault, old_key)
    # nothing was lost: the .env can still be put back
    assert box.cli("migrate", "--undo", str(env))[0] == 0
    assert env.read_text() == "DB_TOKEN=tok-FAKE-9z8y7x6w5v4u3t2s1r0qPONM\n"
    assert data_key_from_passphrase(Vault(before).load_sealed(), PASSPHRASE) == old_key  # said plainly, below


def test_start_over_says_an_older_copy_still_opens(box, pc):
    from fakes import WORDS

    box.add("OPENAI_API_KEY", FAKE_KEY)
    pc.ui.secrets.append(WORDS)
    code, out, err = box.cli("start-over")
    assert code == 0, err
    assert "older copy" in out and "open nothing now" not in out


# --- 26: no other Key Box window over the recovery words --------------------------------------------


def test_the_recovery_words_hold_the_one_window_lock(box, pc):
    vault = Vault(box.dir)
    held = []

    def show(shown):
        try:
            with FileLock(vault.paths.approve_lock, timeout=0, busy=errors.busy_window):
                held.append(False)
        except errors.KeyboxError:
            held.append(True)
        return None

    pc.ui.show_words = show
    assert setupflow.choose_phrase(pc, vault) is None
    assert held == [True]


# --- 27: one command never ends another's pause -------------------------------------------------------


def test_a_second_command_ending_leaves_the_first_ones_pause_on(box):
    marker = pause.marker_path(box.dir)
    with keyflows._Pause(box.plat):
        with keyflows._Pause(box.plat):
            assert pause.decide(BROWSER, marker).block
        assert pause.decide(BROWSER, marker).block
        box.add("SOME_KEY", FAKE_KEY)  # a whole other command, start to finish
        assert pause.decide(BROWSER, marker).block
    assert not pause.decide(BROWSER, marker).block
    assert not list(box.dir.glob("keychange*"))


def test_a_refused_command_leaves_a_running_pause_on(box):
    marker = pause.marker_path(box.dir)
    with keyflows._Pause(box.plat):
        box.plat.ui.answer = "denied"
        box.cli("add", "OTHER_KEY")
        assert pause.decide(BROWSER, marker).block


def test_old_markers_are_tidied_and_never_block(tmp_path):
    marker = tmp_path / "keychange"
    pause.start_key_change(marker, 1000.0)
    assert not pause.decide(BROWSER, marker, 1000.0 + pause.MAX_AGE_SECONDS).block
    own = pause.start_key_change(marker, 1000.0 + pause.MAX_AGE_SECONDS)
    assert list(tmp_path.iterdir()) == [own]
