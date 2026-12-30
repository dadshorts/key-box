"""Start over (WORK-11, so-k1 to so-k6). Fake keys and the fake Hello only."""

import json
from dataclasses import fields
from datetime import date

import pytest
from conftest import FAKE_KEY, PASSPHRASE

from keybox.cli import _enroll_hello
from keybox.core import audit, crypto, startover, words
from keybox.core.vault import Vault, data_key_from_passphrase

SECOND = "ghp_FAKE-0123456789abcdefghijklmnopqrstuv"
TODAY = date(2026, 12, 18)


@pytest.fixture
def full_box(box, tmp_path):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.add("GITHUB_TOKEN", SECOND)
    vault = Vault(box.dir)
    vault.record_use({"OPENAI_API_KEY": FAKE_KEY}, str(tmp_path / "app"))
    return box, vault


def sign_with(plat):
    return lambda credential, challenge: plat.hello.sign(credential, challenge, None)


def opens_with(root, phrase):
    try:
        return data_key_from_passphrase(Vault(root).load_sealed(), phrase)
    except crypto.WrongKey:
        return None


def test_case_a_hello_works_new_words_and_nothing_lost(full_box):
    box, vault = full_box
    meta_before = vault.paths.meta.read_bytes()
    sealed, sign = vault.load_sealed(), sign_with(box.plat)
    data_key = startover.open_with_hello(sealed, sign)  # so-k1
    assert data_key is not None
    signature = sign(sealed.hello["credential"], crypto.b64d(sealed.hello["challenge"]))
    new = words.pick()
    startover.new_words(vault, data_key, signature, new)
    data_key = startover.open_with_hello(vault.load_sealed(), sign)
    assert vault.decrypt(data_key, ["OPENAI_API_KEY", "GITHUB_TOKEN"]) == {
        "OPENAI_API_KEY": FAKE_KEY, "GITHUB_TOKEN": SECOND}
    assert vault.paths.meta.read_bytes() == meta_before
    assert opens_with(box.dir, new.phrase()) is not None
    # the lost words open nothing: not the box, not its backup copy
    assert opens_with(box.dir, PASSPHRASE) is None
    backup = json.loads((box.dir / "vault.kbx.bak").read_text())["wraps"]["recovery"]
    assert backup == vault.load_sealed().recovery
    assert not (box.dir / startover.SET_ASIDE).exists()


def test_case_b_hello_reset_and_paper_lost(full_box):
    box, vault = full_box
    box.plat.hello.forget()  # Windows Hello was reset
    assert startover.open_with_hello(vault.load_sealed(), sign_with(box.plat)) is None
    old_files = {p.name: p.read_bytes() for p in box.dir.iterdir() if p.is_file() and p.name != ".lock"}

    new = words.pick()
    data_key, aside, old = startover.start_over(
        vault, new, lambda vault_id, key: _enroll_hello(box.plat, vault_id, key))

    # so-k3: set aside, nothing deleted, every old file kept byte for byte
    assert aside.parent == box.dir / startover.SET_ASIDE
    for name, data in old_files.items():
        moved = name in ("vault.kbx", "meta.json", "guard.idx") or name.endswith(".bak")
        where = aside / name if moved else box.dir / name  # audit.log stays: it is the history
        assert where.read_bytes()[: len(data)] == data
    assert {"vault.kbx", "meta.json", "guard.idx"} <= {p.name for p in aside.iterdir()}
    # the old words still open the set-aside box, with the old values
    old_key = opens_with(aside, PASSPHRASE)
    assert Vault(aside).decrypt(old_key, ["OPENAI_API_KEY"]) == {"OPENAI_API_KEY": FAKE_KEY}

    # an empty new box, opened by the new words and by the new Hello lock
    assert vault.load_meta().entries == {}
    assert opens_with(box.dir, new.phrase()) == data_key
    assert startover.open_with_hello(vault.load_sealed(), sign_with(box.plat)) == data_key

    # so-k4: the old list, names, dates and folders, never a value
    assert [k.name for k in old] == ["GITHUB_TOKEN", "OPENAI_API_KEY"]
    openai = old[1]
    assert openai.folders == (str(Vault(aside).load_meta().entries["OPENAI_API_KEY"].folders[0]),)
    assert "value" not in {f.name for f in fields(startover.OldKey)}
    assert FAKE_KEY not in repr(old) and SECOND not in repr(old)

    # so-k5: each new key saved under its old name, with its old folders
    for item, value in zip(old, ["ghp_FAKE-new-0123456789abcdefghijklmnopqrs", "sk-test-FAKE-new-0123456789abcdefghijk"]):
        startover.readd(vault, data_key, item, value, TODAY)
    entries = vault.load_meta().entries
    assert sorted(entries) == ["GITHUB_TOKEN", "OPENAI_API_KEY"]
    assert tuple(entries["OPENAI_API_KEY"].folders) == openai.folders
    assert entries["OPENAI_API_KEY"].added == TODAY

    # so-k6: the old key can't be tested, so the log says "you told me"
    startover.told_me_deleted(vault, "OPENAI_API_KEY")
    last = audit.read(vault.paths.audit)[-1]
    assert last["action"] == "old-key-deleted" and last["keys"] == ["OPENAI_API_KEY"]
    assert last["proof"] == "you told me"


def test_hello_failing_during_start_over_leaves_the_old_box_in_place(full_box):
    box, vault = full_box
    box.plat.hello.forget()
    box.plat.hello.fail_enroll = "no Windows Hello"
    with pytest.raises(Exception):
        startover.start_over(vault, words.pick(), lambda vault_id, key: _enroll_hello(box.plat, vault_id, key))
    assert sorted(vault.load_meta().entries) == ["GITHUB_TOKEN", "OPENAI_API_KEY"]
    assert not (box.dir / startover.SET_ASIDE).exists()


def test_a_cancelled_hello_reads_as_not_opened(full_box):
    box, vault = full_box
    box.plat.hello.fail_sign = "cancelled"
    assert startover.open_with_hello(vault.load_sealed(), sign_with(box.plat)) is None
