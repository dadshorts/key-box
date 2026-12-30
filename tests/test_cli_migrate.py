"""`keybox migrate`: values into the box, files rewritten to pointers."""

import builtins

import pytest
from conftest import FAKE_KEY, FAKE_URL

from keybox import errors
from keybox.core import migrate as migrate_mod
from keybox.core import pointers
from keybox.core.vault import Vault

ENV = (
    "# travelapp settings\r\n"
    f"OPENAI_API_KEY={FAKE_KEY}\r\n"
    f'DATABASE_URL="{FAKE_URL}"  # prod\r\n'
    "HELPER_IN_DEVICE=2\r\n"
    "export adminToken='tok-FAKE-admin-1234567890'\r\n"
    "PUBLIC_URL=https://travel.example.test\r\n"
)


@pytest.fixture
def repo(box, tmp_path):
    folder = tmp_path / "travelapp"
    folder.mkdir()
    (folder / ".env").write_bytes(ENV.encode())
    return folder


def decrypt_all(box):
    """Open the box with the fake Hello key, as a test-only check of what is stored."""
    from keybox.core import crypto
    from keybox.core.vault import data_key_from_signature

    v = Vault(box.dir)
    sealed = v.load_sealed()
    sig = box.plat.hello.sign(sealed.hello["credential"], crypto.b64d(sealed.hello["challenge"]), None)
    return v.decrypt(data_key_from_signature(sealed, sig), sorted(v.load_meta().entries))


def test_a1_migrated_env_holds_only_pointers_and_list_shows_every_name(box, repo):
    code, out, err = box.cli("migrate", str(repo / ".env"), "--yes")
    assert code == 0, err
    text = (repo / ".env").read_bytes().decode()
    assert text == (
        "# travelapp settings\r\n"
        "OPENAI_API_KEY=keybox:OPENAI_API_KEY\r\n"
        "DATABASE_URL=keybox:DATABASE_URL  # prod\r\n"
        "HELPER_IN_DEVICE=2\r\n"  # non-secret line stays as it is
        "export adminToken=keybox:ADMIN_TOKEN\r\n"
        "PUBLIC_URL=https://travel.example.test\r\n"
    )
    for secret in (FAKE_KEY, FAKE_URL, "tok-FAKE-admin-1234567890", "p4ss"):
        assert secret not in text and secret not in out + err
    listed = box.cli("list")[1]
    for name in ("OPENAI_API_KEY", "DATABASE_URL", "ADMIN_TOKEN"):
        assert name in listed
    assert decrypt_all(box) == {
        "OPENAI_API_KEY": FAKE_KEY,
        "DATABASE_URL": FAKE_URL,
        "ADMIN_TOKEN": "tok-FAKE-admin-1234567890",
    }
    assert pointers.find_pointers(text) == {
        "OPENAI_API_KEY": "OPENAI_API_KEY", "DATABASE_URL": "DATABASE_URL", "adminToken": "ADMIN_TOKEN"}


def test_migrated_keys_get_kind_and_a_replace_by_date(box, repo):
    box.cli("migrate", str(repo / ".env"), "--yes")
    entries = Vault(box.dir).load_meta().entries
    assert entries["DATABASE_URL"].kind == "db_url" and entries["OPENAI_API_KEY"].kind == "api_key"
    assert entries["ADMIN_TOKEN"].kind == "token"
    assert all(e.replace_by is not None for e in entries.values())


def test_backup_is_encrypted_and_outside_the_repo(box, repo):
    box.cli("migrate", str(repo / ".env"), "--yes")
    assert sorted(p.name for p in repo.iterdir()) == [".env"]  # nothing with values left in the repo
    backups = list((box.dir / "migrate-backup").iterdir())
    assert len(backups) == 1 and backups[0].suffix == ".kbxbak"
    text = backups[0].read_text()
    for secret in (FAKE_KEY, FAKE_URL, "tok-FAKE-admin", "p4ss"):
        assert secret not in text  # migrate leaves no plaintext copy anywhere
    assert str((repo / ".env").resolve()) in text.replace("\\\\", "\\")
    assert "migrate --undo" in box.cli("list")[1]


def test_cleanup_deletes_the_backups_only_after_confirmation(box, repo):
    box.cli("migrate", str(repo / ".env"), "--yes")
    box.plat.ui.confirm_answer = False
    code, _, err = box.cli("migrate", "--cleanup")
    assert code == errors.EXIT_ERROR and "kept the backups" in err
    assert len(list((box.dir / "migrate-backup").iterdir())) == 1

    box.plat.ui.confirm_answer = True
    code, out, _ = box.cli("migrate", "--cleanup")
    assert code == 0 and not (box.dir / "migrate-backup").exists()
    assert "migrate --undo" not in box.cli("list")[1]
    assert box.cli("migrate", "--cleanup")[1].strip() == "No migrate backups to delete."


def test_undo_puts_the_original_file_back_behind_hello(box, repo):
    box.cli("migrate", str(repo / ".env"), "--yes")
    box.plat.hello.fail_sign = "cancelled"
    assert box.cli("migrate", "--undo")[0] == errors.EXIT_UNLOCK_FAILED
    assert "keybox:" in (repo / ".env").read_text()  # still pointers: undo needs the gesture

    box.plat.hello.fail_sign = None
    code, out, _ = box.cli("migrate", "--undo")
    assert code == 0 and str((repo / ".env").resolve()) in out
    assert (repo / ".env").read_bytes() == ENV.encode()  # byte for byte
    assert not list((box.dir / "migrate-backup").glob("*.kbxbak"))
    assert FAKE_KEY not in out
    assert box.cli("migrate", "--undo")[1].strip() == "No migrate backups to put back."


def test_backup_cannot_be_moved_to_another_path(box, repo):
    import json

    box.cli("migrate", str(repo / ".env"), "--yes")
    backup = next((box.dir / "migrate-backup").iterdir())
    record = json.loads(backup.read_text())
    record["path"] = str(repo / "somewhere-else.txt")  # tampering with the target
    backup.write_text(json.dumps(record))
    code, _, err = box.cli("migrate", "--undo")
    assert code == errors.EXIT_ERROR and "cannot be read" in err
    assert not (repo / "somewhere-else.txt").exists()  # the path is bound into the backup


def test_migrate_is_behind_hello_and_changes_nothing_if_denied(box, repo):
    box.plat.hello.fail_sign = "cancelled"
    code, _, _ = box.cli("migrate", str(repo / ".env"), "--yes")
    assert code == errors.EXIT_UNLOCK_FAILED
    assert (repo / ".env").read_bytes() == ENV.encode()
    assert Vault(box.dir).load_meta().entries == {}
    assert not (box.dir / "migrate-backup").exists()


def test_same_name_with_a_different_value_gets_its_own_entry(box, repo, tmp_path):
    box.add("DATABASE_URL", "postgres://other:FAKE-other@h.example.test/db")
    code, out, _ = box.cli("migrate", str(repo / ".env"), "--yes")
    assert code == 0
    assert "DATABASE_URL=keybox:TRAVELAPP_DATABASE_URL" in (repo / ".env").read_text()
    assert "already holds a different value" in out
    stored = decrypt_all(box)
    assert stored["DATABASE_URL"] == "postgres://other:FAKE-other@h.example.test/db"
    assert stored["TRAVELAPP_DATABASE_URL"] == FAKE_URL


def test_same_name_with_the_same_value_is_reused(box, repo):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.cli("migrate", str(repo / ".env"), "--yes")
    assert "OPENAI_API_KEY=keybox:OPENAI_API_KEY" in (repo / ".env").read_text()
    assert sorted(Vault(box.dir).load_meta().entries) == ["ADMIN_TOKEN", "DATABASE_URL", "OPENAI_API_KEY"]


def test_two_files_in_one_go(box, repo, tmp_path):
    other = tmp_path / "helper"
    other.mkdir()
    (other / ".env.local").write_text("OPENAI_API_KEY=sk-test-FAKE-a-different-key-000\nTOKEN=tok-FAKE-9876543210\n")
    code, _, err = box.cli("migrate", str(repo / ".env"), str(other / ".env.local"), "--yes")
    assert code == 0, err
    assert (other / ".env.local").read_text() == (
        "OPENAI_API_KEY=keybox:HELPER_OPENAI_API_KEY\nTOKEN=keybox:HELPER_TOKEN\n")
    assert len(list((box.dir / "migrate-backup").iterdir())) == 2


def test_running_migrate_twice_is_harmless(box, repo):
    box.cli("migrate", str(repo / ".env"), "--yes")
    first = (repo / ".env").read_bytes()
    code, out, _ = box.cli("migrate", str(repo / ".env"), "--yes")
    assert code == 0 and "Nothing chosen" in out
    assert (repo / ".env").read_bytes() == first


def test_interactive_review_can_flip_a_line_and_quit(box, repo, monkeypatch):
    answers = iter(["PUBLIC_URL, OPENAI_API_KEY", ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))
    code, out, _ = box.cli("migrate", str(repo / ".env"))
    assert code == 0
    text = (repo / ".env").read_text()
    assert "PUBLIC_URL=keybox:PUBLIC_URL" in text and f"OPENAI_API_KEY={FAKE_KEY}" in text
    assert FAKE_KEY not in out  # the plan shows names only


def test_interactive_quit_changes_nothing(box, repo, monkeypatch):
    monkeypatch.setattr(builtins, "input", lambda prompt="": "q")
    code, _, err = box.cli("migrate", str(repo / ".env"))
    assert code == errors.EXIT_ERROR and "nothing was changed" in err
    assert (repo / ".env").read_bytes() == ENV.encode()


def test_utf16_env_file_from_powershell_round_trips(box, tmp_path):
    path = tmp_path / "proj" / ".env"
    path.parent.mkdir()
    path.write_bytes(f"OPENAI_API_KEY={FAKE_KEY}\r\n".encode("utf-16"))
    assert box.cli("migrate", str(path), "--yes")[0] == 0
    assert path.read_bytes().decode("utf-16") == "OPENAI_API_KEY=keybox:OPENAI_API_KEY\r\n"


def test_missing_file_and_no_files(box, tmp_path):
    assert box.cli("migrate", str(tmp_path / "nope.env"), "--yes")[0] == errors.EXIT_ERROR
    assert box.cli("migrate")[0] == errors.EXIT_ERROR


@pytest.mark.parametrize(
    "name, value, expected",
    [
        ("OPENAI_API_KEY", "sk-test-FAKE", True),
        ("DB_PASSWORD", "hunter2-FAKE", True),
        ("DATABASE_URL", "postgres://u:FAKEpw@h/db", True),
        ("PUBLIC_URL", "https://example.test/app", False),
        ("HELPER_IN_DEVICE", "2", False),
        ("NODE_ENV", "production", False),
        ("SOMETHING_ELSE", "a1b2c3d4e5f6a7b8c9d0e1f2a3b4", True),
        ("EMPTY_KEY", "", False),
        ("adminToken", "tok-FAKE-123", True),
        ("KEYBOX_ACCEPT_PLAIN", "2", False),  # "KEY" inside another word does not count
        ("KEYBOARD_LAYOUT", "us-intl", False),
        ("API_KEY_ENABLED", "true", False),  # a switch, whatever it is called
        ("SESSION_TIMEOUT", "3600", False),
        ("ADMIN_PIN_SECRET", "123456", True),
    ],
)
def test_secret_guess(name, value, expected):
    assert migrate_mod.looks_secret(name, value) is expected


def test_cleanup_and_undo_can_be_limited_to_one_file(box, repo, tmp_path):
    other = tmp_path / "helper"
    other.mkdir()
    (other / ".env").write_text("HELPER_API_KEY=sk-test-FAKE-helper-0000000000\n")
    box.cli("migrate", str(repo / ".env"), str(other / ".env"), "--yes")
    assert len(list((box.dir / "migrate-backup").iterdir())) == 2

    code, _, _ = box.cli("migrate", "--cleanup", str(other / ".env"))
    assert code == 0
    left = list((box.dir / "migrate-backup").iterdir())
    assert len(left) == 1 and "travelapp" in left[0].read_text()

    assert box.cli("migrate", "--undo", str(other / ".env"))[1].strip() == "No migrate backups to put back."
    code, out, _ = box.cli("migrate", "--undo", str(repo / ".env"))
    assert code == 0 and (repo / ".env").read_bytes() == ENV.encode()
    assert "keybox:" in (other / ".env").read_text()  # the other project was left alone
    assert not (box.dir / "migrate-backup").exists()


def test_rewrite_failure_is_explained_and_loses_nothing(box, repo, monkeypatch):
    from keybox.core import migrate as migrate_module

    real = migrate_module.atomic_write

    def flaky(path, data):
        if path.name == ".env":
            raise PermissionError(13, "The process cannot access the file")
        return real(path, data)

    monkeypatch.setattr(migrate_module, "atomic_write", flaky)
    code, _, err = box.cli("migrate", str(repo / ".env"), "--yes")
    assert code == errors.EXIT_ERROR and "could not rewrite" in err and "already safe in the box" in err
    assert (repo / ".env").read_bytes() == ENV.encode()  # untouched
    monkeypatch.setattr(migrate_module, "atomic_write", real)
    assert box.cli("migrate", str(repo / ".env"), "--yes")[0] == 0  # running it again finishes the job
    assert "OPENAI_API_KEY=keybox:OPENAI_API_KEY" in (repo / ".env").read_text()


# --- WORK-06: the side door marks each moved key "replace soon" -------------------------


def test_work06_moved_keys_are_marked_replace_soon_by_name_only(box, repo):
    code, out, err = box.cli("migrate", str(repo / ".env"), "--yes")
    assert code == 0, err
    entries = Vault(box.dir).load_meta().entries
    assert {name for name, e in entries.items() if e.replace_soon} == {
        "OPENAI_API_KEY", "DATABASE_URL", "ADMIN_TOKEN"}
    assert '"replace soon"' in out and "keybox replace NAME" in out
    listed = box.cli("list")[1]
    assert "OPENAI_API_KEY (replace soon)" in listed
    import json

    items = json.loads(box.cli("list", "--json")[1])["items"]
    assert all(item["replace_soon"] for item in items)
    for secret in (FAKE_KEY, FAKE_URL, "tok-FAKE-admin-1234567890"):
        assert secret not in out + err + listed  # the AI saw names, never values


def test_work06_a_key_added_the_front_door_is_not_marked(box, test_build):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    assert not Vault(box.dir).load_meta().entries["OPENAI_API_KEY"].replace_soon
    assert "(replace soon)" not in box.cli("list")[1]


def test_work06_replacing_a_moved_key_clears_the_mark(box, repo, test_build):
    box.cli("migrate", str(repo / ".env"), "--yes")
    new = "sk-test-FAKE-9876543210zyxwvutsrqponm9c1e"
    test_build.keys.add(new)
    box.plat.ui.secrets.append(new)
    code, _, err = box.cli("replace", "OPENAI_API_KEY")
    assert code == 0, err
    assert not Vault(box.dir).load_meta().entries["OPENAI_API_KEY"].replace_soon
