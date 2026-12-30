import json
import multiprocessing
import os
import threading
import time
from datetime import date

import pytest

from keybox import errors
from keybox.core import crypto, vault as vault_mod
from keybox.core.vault import Entry, Vault

VALUE = "sk-test-FAKE-0123456789abcdef"


def new_vault(tmp_path, passphrase="a long test passphrase"):
    v = Vault(tmp_path / "KeyBox")
    data_key = crypto.new_data_key()
    v.create("feedbeef", vault_mod.make_recovery_wrap("feedbeef", data_key, passphrase), None)
    return v, data_key


def entry(name, **kw):
    return Entry(name=name, added=date(2026, 12, 1), **kw)


def change(e, value):
    return (e.name, value, lambda existing: e)


def test_missing_vault_is_exit_code_4(tmp_path):
    with pytest.raises(errors.KeyboxError) as info:
        Vault(tmp_path / "nope").load_meta()
    assert info.value.code == errors.EXIT_NO_VAULT


def test_unlock_boundary_values_only_in_vault_kbx_and_encrypted(tmp_path):
    v, key = new_vault(tmp_path)
    v.put(key, [change(entry("OPENAI_API_KEY", kind="api_key", notes="main account"), VALUE)])

    meta_text = v.paths.meta.read_text()
    sealed_text = v.paths.vault.read_text()
    guard_text = v.paths.guard.read_text()
    # names, kinds and dates are plaintext metadata ...
    assert "OPENAI_API_KEY" in meta_text and "api_key" in meta_text and "2026-12-01" in meta_text
    # ... the value is nowhere in the clear, and neither is the data key
    for text in (meta_text, sealed_text, guard_text):
        assert VALUE not in text
        assert key.hex() not in text and crypto.b64e(key) not in text
    # meta.json has no field that could hold a value
    assert set(json.loads(meta_text)["entries"]["OPENAI_API_KEY"]) == {
        "kind", "expires", "replace_by", "added", "last_used", "notes", "warned", "folders", "guarded"
    }
    assert v.decrypt(key, ["OPENAI_API_KEY"]) == {"OPENAI_API_KEY": VALUE}


def test_each_entry_is_encrypted_separately(tmp_path):
    v, key = new_vault(tmp_path)
    v.put(key, [change(entry("A_ONE"), "value-number-one"), change(entry("B_TWO"), "value-number-two")])
    sealed = v.load_sealed()
    assert set(sealed.entries) == {"A_ONE", "B_TWO"}
    assert sealed.entries["A_ONE"]["nonce"] != sealed.entries["B_TWO"]["nonce"]
    # decrypting one does not need (or touch) the other
    broken = json.loads(v.paths.vault.read_text())
    broken["entries"]["B_TWO"]["ct"] = crypto.b64e(b"garbage-garbage-garbage")
    v.paths.vault.write_text(json.dumps(broken))
    assert v.decrypt(key, ["A_ONE"]) == {"A_ONE": "value-number-one"}
    with pytest.raises(errors.KeyboxError) as info:
        v.decrypt(key, ["B_TWO"])
    assert info.value.code == errors.EXIT_DAMAGED


def test_ciphertext_cannot_be_swapped_between_names(tmp_path):
    v, key = new_vault(tmp_path)
    v.put(key, [change(entry("A_ONE"), "value-number-one"), change(entry("B_TWO"), "value-number-two")])
    raw = json.loads(v.paths.vault.read_text())
    raw["entries"]["A_ONE"], raw["entries"]["B_TWO"] = raw["entries"]["B_TWO"], raw["entries"]["A_ONE"]
    v.paths.vault.write_text(json.dumps(raw))
    with pytest.raises(errors.KeyboxError) as info:
        v.decrypt(key, ["A_ONE"])
    assert info.value.code == errors.EXIT_DAMAGED


def test_recovery_wrap_unlocks_and_rejects_wrong_passphrase(tmp_path):
    v, key = new_vault(tmp_path, "the right passphrase 123")
    sealed = v.load_sealed()
    assert vault_mod.data_key_from_passphrase(sealed, "the right passphrase 123") == key
    with pytest.raises(crypto.WrongKey):
        vault_mod.data_key_from_passphrase(sealed, "the wrong passphrase 123")


def test_hello_wrap_unlocks_only_with_the_same_signature(tmp_path):
    v, key = new_vault(tmp_path)
    signature = os.urandom(256)
    v.set_hello_wrap(vault_mod.make_hello_wrap("feedbeef", key, "keybox-feedbeef", b"c" * 32, signature))
    sealed = v.load_sealed()
    assert sealed.hello["credential"] == "keybox-feedbeef"
    assert vault_mod.data_key_from_signature(sealed, signature) == key
    with pytest.raises(crypto.WrongKey):
        vault_mod.data_key_from_signature(sealed, os.urandom(256))
    assert signature.hex() not in v.paths.vault.read_text()
    assert crypto.b64e(signature) not in v.paths.vault.read_text()


def test_a_copied_vault_needs_the_passphrase_or_the_hello_key(tmp_path):
    v, key = new_vault(tmp_path)
    v.put(key, [change(entry("A_ONE"), VALUE)])
    copy = Vault(tmp_path / "stolen")
    copy.paths.root.mkdir()
    for name in ("meta.json", "vault.kbx", "guard.idx"):
        (copy.paths.root / name).write_bytes((v.paths.root / name).read_bytes())
    with pytest.raises(errors.KeyboxError):
        copy.decrypt(crypto.new_data_key(), ["A_ONE"])  # no key at rest to find


def test_backup_on_every_structural_save_and_restore(tmp_path):
    v, key = new_vault(tmp_path)
    v.put(key, [change(entry("A_ONE"), "value-number-one")])
    v.put(key, [change(entry("B_TWO"), "value-number-two")])
    bak_meta = json.loads((v.paths.root / "meta.json.bak").read_text())
    assert set(bak_meta["entries"]) == {"A_ONE"}  # the state before the last change
    assert (v.paths.root / "vault.kbx.bak").exists() and (v.paths.root / "guard.idx.bak").exists()

    v.paths.vault.write_text("{ this is not json")  # corruption
    with pytest.raises(errors.KeyboxError) as info:
        v.load_all()
    assert info.value.code == errors.EXIT_DAMAGED
    assert v.restore() == 1
    assert v.decrypt(key, ["A_ONE"]) == {"A_ONE": "value-number-one"}
    assert set(v.load_guard()["hashes"]) == {"A_ONE"}


def test_usage_updates_do_not_touch_the_backup(tmp_path):
    v, key = new_vault(tmp_path)
    v.put(key, [change(entry("A_ONE"), "value-number-one")])
    v.put(key, [change(entry("B_TWO"), "value-number-two")])
    before = (v.paths.root / "meta.json.bak").read_bytes()
    v.record_use({"A_ONE": "value-number-one"}, str(tmp_path))
    v.mark_warned({"A_ONE": [14]})
    assert (v.paths.root / "meta.json.bak").read_bytes() == before
    live = v.load_meta().entries["A_ONE"]
    assert live.warned == [14] and live.last_used and len(live.folders) == 1


def test_restore_refuses_a_damaged_backup(tmp_path):
    v, key = new_vault(tmp_path)
    v.put(key, [change(entry("A_ONE"), "value-number-one")])
    (v.paths.root / "vault.kbx.bak").write_text("nope")
    live = v.paths.vault.read_bytes()
    with pytest.raises(errors.KeyboxError) as info:
        v.restore()
    assert "backup is damaged" in info.value.message
    assert v.paths.vault.read_bytes() == live


def test_remove_drops_value_metadata_and_guard_hash(tmp_path):
    v, key = new_vault(tmp_path)
    v.put(key, [change(entry("A_ONE"), "value-number-one"), change(entry("B_TWO"), "value-number-two")])
    v.remove("A_ONE")
    assert set(v.load_meta().entries) == {"B_TWO"}
    assert set(v.load_sealed().entries) == {"B_TWO"}
    assert set(v.load_guard()["hashes"]) == {"B_TWO"}
    with pytest.raises(errors.KeyboxError) as info:
        v.remove("A_ONE")
    assert info.value.code == errors.EXIT_UNKNOWN_KEY


def test_metadata_without_a_value_is_reported_as_damage(tmp_path):
    v, key = new_vault(tmp_path)
    v.put(key, [change(entry("A_ONE"), "value-number-one")])
    raw = json.loads(v.paths.vault.read_text())
    del raw["entries"]["A_ONE"]
    v.paths.vault.write_text(json.dumps(raw))
    with pytest.raises(errors.KeyboxError) as info:
        v.load_all()
    assert info.value.code == errors.EXIT_DAMAGED and "A_ONE" in info.value.message


def test_atomic_write_leaves_the_old_file_when_the_write_fails(tmp_path, monkeypatch):
    target = tmp_path / "file.json"
    target.write_text("old")

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(vault_mod.os, "replace", boom)
    with pytest.raises(OSError):
        vault_mod.atomic_write(target, b"new")
    assert target.read_text() == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["file.json"]  # no temp file left behind


def test_busy_lock_is_exit_code_7(tmp_path, monkeypatch):
    v, key = new_vault(tmp_path)
    monkeypatch.setattr("keybox.platform.filelock.DEFAULT_TIMEOUT", 0.2)
    holder = v.lock()
    holder.acquire()
    try:
        waiter = vault_mod.FileLock(v.paths.lock, timeout=0.2)
        with pytest.raises(errors.KeyboxError) as info:
            waiter.acquire()
        assert info.value.code == errors.EXIT_BUSY
    finally:
        holder.release()
    with vault_mod.FileLock(v.paths.lock, timeout=0.2):
        pass  # free again


def _record(root, folder, rounds):
    v = Vault(root)
    for i in range(rounds):
        v.record_use({"A_ONE": "value-number-one"}, f"{folder}-{i}")


def test_two_processes_writing_at_once_lose_nothing(tmp_path):
    """The lost-update guard: every folder from both writers must survive."""
    v, key = new_vault(tmp_path)
    v.put(key, [change(entry("A_ONE"), "value-number-one")])
    ctx = multiprocessing.get_context("spawn")
    rounds = 25
    workers = [
        ctx.Process(target=_record, args=(v.paths.root, f"/proj/{tag}", rounds))
        for tag in ("alpha", "beta", "gamma")
    ]
    for w in workers:
        w.start()
    for w in workers:
        w.join(60)
        assert w.exitcode == 0
    folders = v.load_meta().entries["A_ONE"].folders
    assert len(folders) == 3 * rounds == len(set(folders))


def test_lock_serialises_threads(tmp_path):
    v, _ = new_vault(tmp_path)
    inside, overlaps = [0], [0]

    def work():
        for _ in range(20):
            with v.lock():
                inside[0] += 1
                if inside[0] > 1:
                    overlaps[0] += 1
                time.sleep(0.001)
                inside[0] -= 1

    threads = [threading.Thread(target=work) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert overlaps[0] == 0


def test_create_refuses_to_overwrite(tmp_path):
    v, key = new_vault(tmp_path)
    with pytest.raises(errors.KeyboxError):
        v.create("other", vault_mod.make_recovery_wrap("other", key, "another passphrase"), None)


def test_put_builds_the_entry_from_what_is_on_disk_under_the_lock(tmp_path):
    """An edit must not undo a usage update that landed while its window was open."""
    v, key = new_vault(tmp_path)
    v.put(key, [change(entry("A_ONE"), "value-number-one")])
    stale = v.load_meta().entries["A_ONE"]  # what an edit read before its window opened
    v.record_use({"A_ONE": "value-number-one"}, "/proj/x")  # meanwhile, a run was approved
    assert stale.folders == []
    seen = []

    def build(current):
        seen.append(list(current.folders))
        assert v.lock()._fd is None  # (a fresh handle; the real lock is held by put)
        current.notes = "edited"
        return current

    v.put(key, [("A_ONE", "value-number-two", build)])
    saved = v.load_meta().entries["A_ONE"]
    assert seen == [[vault_mod.normalize_folder("/proj/x")]]
    assert saved.notes == "edited" and saved.folders == [vault_mod.normalize_folder("/proj/x")]
    assert saved.last_used is not None


def test_guard_index_heals_itself_when_a_key_is_used(tmp_path):
    v, key = new_vault(tmp_path)
    v.put(key, [change(entry("A_ONE"), "value-number-one"), change(entry("B_TWO"), "value-number-two")])
    good = v.load_guard()

    v.paths.guard.unlink()  # lost
    v.record_use({"A_ONE": "value-number-one"}, "/proj")
    healed = v.load_guard()
    assert set(healed["hashes"]) == {"A_ONE"}
    from keybox.core import guard as guard_mod

    salt = crypto.b64d(healed["salt"])
    assert healed["hashes"]["A_ONE"] == guard_mod.value_hash(salt, "value-number-one")

    v.paths.guard.write_text("garbage")  # damaged
    v.record_use({"B_TWO": "value-number-two"}, "/proj")
    assert set(v.load_guard()["hashes"]) == {"B_TWO"}

    v.paths.guard.write_text(__import__("json").dumps(good))  # healthy: left exactly as it is
    before = v.paths.guard.read_bytes()
    v.record_use({"A_ONE": "value-number-one"}, "/proj")
    assert v.paths.guard.read_bytes() == before
