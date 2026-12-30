"""init, add, list, edit, remove, log, restore."""

import json
from datetime import date, timedelta

import pytest

from conftest import FAKE_KEY, FAKE_URL, PASSPHRASE
from fakes import KEEP

from keybox import errors
from keybox.cli import main
from keybox.core import crypto
from keybox.core.vault import Vault

TODAY = date.today()


# --- setup makes the box (`keybox init` is another name for it, the owner, 21 Dec 2026) -----


def test_init_is_another_name_for_setup(plat, capsys):
    plat.ui.secrets.append(PASSPHRASE)
    assert main(["init"], plat) == 0
    assert len(plat.ui.shown_words) == 1 and len(plat.ui.tools_offered) == 1  # setup's own stops
    sealed = Vault(plat.data_dir).load_sealed()
    assert sealed.hello is not None and sealed.hello["credential"] == f"keybox-{sealed.vault_id}"
    assert sealed.recovery["kdf"] == "scrypt"
    assert plat.ui.asked[0]["confirm"] is True  # passphrase typed twice, in a window
    assert plat.scheduler.installs == 1  # daily + at-login check registered
    assert plat.hello.enroll_calls == [sealed.hello["credential"]]
    assert len(plat.hello.sign_calls) == 2  # signed twice to prove signatures repeat


def test_init_stores_no_key_and_no_passphrase_at_rest(plat, capsys):
    plat.ui.secrets.append(PASSPHRASE)
    main(["init"], plat)
    everything = "".join(p.read_text() for p in plat.data_dir.iterdir() if p.is_file())
    assert PASSPHRASE not in everything
    v = Vault(plat.data_dir)
    sealed = v.load_sealed()
    challenge = crypto.b64d(sealed.hello["challenge"])
    signature = plat.hello.sign(sealed.hello["credential"], challenge, None)
    for secret in (signature.hex(), crypto.b64e(signature)):
        assert secret not in everything


def test_init_a_second_time_keeps_the_box(box):
    before = (box.dir / "vault.kbx").read_bytes()
    code, out, _ = box.cli("init")
    assert code == 0 and "already set up" in out
    assert (box.dir / "vault.kbx").read_bytes() == before


def test_init_rejects_a_short_passphrase_then_accepts(plat, capsys):
    plat.ui.secrets += ["too short", PASSPHRASE]
    assert main(["init"], plat) == 0
    assert "too short" in plat.ui.asked[1]["prompt"].lower()


def test_init_cancelled_creates_nothing(plat, capsys):
    plat.ui.secrets.append(None)
    assert main(["init"], plat) == errors.EXIT_ERROR
    assert "Nothing was made" in capsys.readouterr().err
    assert not Vault(plat.data_dir).exists()


def test_init_needs_windows_hello_and_creates_nothing_without_it(plat, capsys):
    """v1.1 (review M5): the box is only ever opened with Hello, so there is no passphrase mode."""
    plat.hello.is_available = False
    assert main(["init"], plat) == errors.EXIT_ERROR
    err = capsys.readouterr().err
    assert "Windows Hello isn't set up on this PC" in err and "set up a PIN" in err
    assert not Vault(plat.data_dir).exists()
    assert plat.ui.asked == []  # the passphrase is not even asked for


def test_init_creates_nothing_when_hello_signatures_do_not_repeat(plat, capsys):
    plat.hello.unrepeatable = True
    plat.ui.confirm_answer = False  # "Try again?" No
    plat.ui.secrets.append(PASSPHRASE)
    assert main(["init"], plat) == errors.EXIT_UNLOCK_FAILED
    assert "not repeatable" in capsys.readouterr().err
    assert not Vault(plat.data_dir).exists()


def test_init_creates_nothing_when_hello_is_cancelled(plat, capsys):
    plat.hello.fail_enroll = "cancelled"
    plat.ui.confirm_answer = False  # "Try again?" No
    plat.ui.secrets.append(PASSPHRASE)
    assert main(["init"], plat) == errors.EXIT_UNLOCK_FAILED
    assert not Vault(plat.data_dir).exists()


def test_init_survives_a_scheduler_failure_with_a_warning(plat, capsys):
    plat.scheduler.fail = True
    plat.ui.secrets.append(PASSPHRASE)
    assert main(["init"], plat) == 0
    assert "WARNING: could not register the daily check" in capsys.readouterr().out


def test_repair_hello_after_a_windows_reset(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.plat.hello.forget()  # Windows reset: the Hello key is gone
    box.plat.ui.secrets.append(PASSPHRASE)
    code, out, _ = box.cli("init", "--repair-hello")
    assert code == 0 and "on again" in out
    box.plat.ui.secrets.append(KEEP)
    code, _, err = box.cli("edit", "OPENAI_API_KEY")  # Hello works again
    assert code == 0, err
    assert box.plat.ui.asked[-1]["initial"] == FAKE_KEY


def test_repair_hello_needs_the_right_passphrase(box):
    box.plat.ui.secrets.append("not the passphrase at all")
    code, _, err = box.cli("init", "--repair-hello")
    assert code == errors.EXIT_UNLOCK_FAILED and "recovery passphrase" in err


# --- add --------------------------------------------------------------------


def test_add_stores_the_value_encrypted_and_default_replace_by(box):
    box.plat.ui.secrets.append(f"  {FAKE_KEY}\r\n")  # pasted with stray whitespace
    code, out, _ = box.cli("add", "OPENAI_API_KEY", "--kind", "api_key")
    assert code == 0 and FAKE_KEY not in out
    v = Vault(box.dir)
    entry = v.load_meta().entries["OPENAI_API_KEY"]
    assert entry.kind == "api_key" and entry.expires is None
    assert entry.replace_by == TODAY + timedelta(days=180)  # wall W7
    assert FAKE_KEY not in box.files_text()
    asked = box.plat.ui.requests[-1]  # behind the approval window, then Hello
    assert asked.action == "add OPENAI_API_KEY to the box" and [k.name for k in asked.keys] == ["OPENAI_API_KEY"]


def test_add_rejects_a_bad_name_with_a_suggestion(box):
    code, _, err = box.cli("add", "openai key")
    assert code == errors.EXIT_BAD_NAME
    assert err.strip() == 'keybox: bad name "openai key". Next: try OPENAI_KEY'
    assert box.plat.ui.asked[1:] == []  # no window was opened


def test_add_with_expiry_has_no_replace_by(box):
    box.add("STRIPE_SECRET_KEY", FAKE_KEY, "--expires", "2027-03-31")
    entry = Vault(box.dir).load_meta().entries["STRIPE_SECRET_KEY"]
    assert entry.expires == date(2027, 3, 31) and entry.replace_by is None


def test_add_warns_about_a_value_under_8_characters(box):
    box.plat.ui.secrets.append("abc123")
    code, _, err = box.cli("add", "TINY_SECRET_PIN")
    assert code == 0 and "under 8 characters" in err and "abc123" not in err
    assert "TINY_SECRET_PIN" not in json.loads((box.dir / "guard.idx").read_text())["hashes"]


def test_add_refuses_a_duplicate_and_a_cancel(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    code, _, err = box.cli("add", "OPENAI_API_KEY")
    # decision SWAP-A-KEY (1.3): a new value for a key in the box goes through replace, not edit
    assert code == errors.EXIT_ERROR and "keybox replace OPENAI_API_KEY" in err
    box.plat.ui.secrets.append(None)
    code, _, err = box.cli("add", "OTHER_API_KEY")
    assert code == errors.EXIT_ERROR and "nothing was added" in err
    assert "OTHER_API_KEY" not in Vault(box.dir).load_meta().entries


def test_add_fails_cleanly_when_hello_is_cancelled(box):
    box.plat.hello.fail_sign = "cancelled"
    box.plat.ui.secrets.append(FAKE_KEY)
    code, _, err = box.cli("add", "OPENAI_API_KEY")
    assert code == errors.EXIT_UNLOCK_FAILED
    assert err.startswith("keybox: Windows Hello failed or was cancelled")
    assert Vault(box.dir).load_meta().entries == {}
    assert FAKE_KEY not in box.files_text()


@pytest.mark.parametrize(
    "argv",
    [
        ["add", "OPENAI_API_KEY", "--recovery"],
        ["edit", "OPENAI_API_KEY", "--recovery"],
        ["remove", "OPENAI_API_KEY", "--recovery"],
        ["migrate", "x.env", "--recovery"],
        ["run", "--recovery", "--", "python", "-c", "pass"],
    ],
)
def test_m5_there_is_no_recovery_flag_any_more(box, argv):
    """Review M5: the passphrase is only ever typed in `init` and `init --repair-hello`."""
    code, _, err = box.cli(*argv)
    assert code == errors.EXIT_ERROR and "--recovery" in err
    assert len(box.plat.ui.asked) == 1  # only the passphrase window from `init` itself


def test_bad_date_is_a_one_line_error(box):
    code, _, err = box.cli("add", "OPENAI_API_KEY", "--expires", "next week")
    assert code == errors.EXIT_ERROR and err.count("\n") == 1 and "YYYY-MM-DD" in err


# --- list -------------------------------------------------------------------


def test_list_shows_names_dates_days_left_and_never_values(box):
    box.add("OPENAI_API_KEY", FAKE_KEY, "--kind", "api_key", "--expires", "+13d")
    box.add("SUPABASE_DB_URL", FAKE_URL, "--kind", "db_url")
    code, out, err = box.cli("list")
    assert code == 0
    lines = out.splitlines()
    assert lines[0].split() == ["NAME", "KIND", "EXPIRES", "REPLACE", "BY", "DAYS", "LEFT", "LAST", "USED"]
    row = next(line for line in lines if line.startswith("OPENAI_API_KEY"))
    assert row.split() == ["OPENAI_API_KEY", "api_key", str(TODAY + timedelta(days=13)), "-", "13", "never"]
    row = next(line for line in lines if line.startswith("SUPABASE_DB_URL"))
    assert "180" in row.split() and "db_url" in row.split()
    assert FAKE_KEY not in out + err and FAKE_URL not in out + err and "p4ss" not in out


def test_list_needs_no_hello(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    calls = len(box.plat.hello.sign_calls)
    box.plat.hello.fail_sign = "would fail if asked"
    assert box.cli("list")[0] == 0
    assert len(box.plat.hello.sign_calls) == calls


def test_list_empty_and_past_due(box):
    assert "The box is empty" in box.cli("list")[1]
    box.add("OLD_API_KEY", FAKE_KEY, "--expires", "2020-01-01")
    assert "PAST DUE" in box.cli("list")[1]


# --- edit / remove ----------------------------------------------------------


def test_edit_shows_the_current_value_only_in_the_window(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.plat.ui.secrets.append(KEEP)
    code, out, err = box.cli("edit", "OPENAI_API_KEY")
    assert code == 0 and "value unchanged" in out
    assert box.plat.ui.asked[-1]["initial"] == FAKE_KEY  # seen in the masked window ...
    assert FAKE_KEY not in out + err  # ... and nowhere in the terminal


def test_edit_replaces_the_value_and_restarts_the_clock(box):
    box.add("OPENAI_API_KEY", FAKE_KEY, "--replace-by", "+5d")
    v = Vault(box.dir)
    v.mark_warned({"OPENAI_API_KEY": [14, 7]})
    box.plat.ui.secrets.append("sk-test-FAKE-rotated-value-98765")
    code, out, _ = box.cli("edit", "OPENAI_API_KEY")
    assert code == 0 and "new value" in out
    entry = v.load_meta().entries["OPENAI_API_KEY"]
    assert entry.replace_by == TODAY + timedelta(days=180) and entry.warned == []
    box.plat.ui.secrets.append(KEEP)
    box.cli("edit", "OPENAI_API_KEY")
    assert box.plat.ui.asked[-1]["initial"] == "sk-test-FAKE-rotated-value-98765"
    assert FAKE_KEY not in box.files_text()  # the old value is not kept in the clear


def test_edit_dates_and_kind(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.plat.ui.secrets.append(KEEP)
    code, _, err = box.cli("edit", "OPENAI_API_KEY", "--expires", "2027-01-31",
                           "--replace-by", "none", "--kind", "token", "--notes", "team account")
    assert code == 0, err
    entry = Vault(box.dir).load_meta().entries["OPENAI_API_KEY"]
    assert (entry.expires, entry.replace_by, entry.kind, entry.notes) == (
        date(2027, 1, 31), None, "token", "team account")


def test_edit_never_leaves_a_key_without_a_date(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.plat.ui.secrets.append(KEEP)
    box.cli("edit", "OPENAI_API_KEY", "--replace-by", "none")
    assert Vault(box.dir).load_meta().entries["OPENAI_API_KEY"].replace_by is not None


def test_edit_and_remove_are_behind_hello(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.plat.hello.fail_sign = "cancelled"
    for command in ("edit", "remove"):
        code, _, err = box.cli(command, "OPENAI_API_KEY")
        assert code == errors.EXIT_UNLOCK_FAILED, command
    assert "OPENAI_API_KEY" in Vault(box.dir).load_meta().entries


def test_remove_deletes_the_key(box, test_build):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    # decision WORK-10 (1.3): remove erases the key only once its service refuses it
    box.plat.ui.on_watch = lambda: test_build.keys.discard(FAKE_KEY)
    code, out, _ = box.cli("remove", "OPENAI_API_KEY")
    assert code == 0 and "OPENAI_API_KEY is dead at OpenAI and gone from Key Box" in out
    assert Vault(box.dir).load_meta().entries == {}
    assert box.cli("remove", "OPENAI_API_KEY")[0] == errors.EXIT_UNKNOWN_KEY
    assert box.cli("edit", "OPENAI_API_KEY")[0] == errors.EXIT_UNKNOWN_KEY


# --- log / restore ----------------------------------------------------------


def test_log_lists_events_and_never_values(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.plat.ui.typed = None
    box.cli("remove", "OPENAI_API_KEY", "--forget")
    code, out, _ = box.cli("log")
    assert code == 0
    # decision SEC-14 (1.3): every key test has its own line, and forget is its own action
    assert [line.split()[2] for line in out.splitlines()] == ["setup", "test", "add", "forget"]
    assert "keys=OPENAI_API_KEY" in out and FAKE_KEY not in out
    assert FAKE_KEY not in (box.dir / "audit.log").read_text()


def test_restore_after_confirmation(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.add("SECOND_API_KEY", "sk-test-FAKE-second-value-000")
    (box.dir / "vault.kbx").write_text("garbage")
    assert box.cli("list")[0] == 0  # names still listed from meta.json
    code, _, err = box.cli("edit", "OPENAI_API_KEY")
    assert code == errors.EXIT_DAMAGED and "keybox restore" in err
    code, out, _ = box.cli("restore")
    assert code == 0 and "Restored the box from backup (1 key)" in out
    assert len(box.plat.ui.confirms) == 1  # asked in a window, not the terminal
    assert set(Vault(box.dir).load_meta().entries) == {"OPENAI_API_KEY"}


def test_restore_declined_changes_nothing(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.add("SECOND_API_KEY", "sk-test-FAKE-second-value-000")
    box.plat.ui.confirm_answer = False
    code, _, err = box.cli("restore")
    assert code == errors.EXIT_ERROR and "nothing was changed" in err
    assert len(Vault(box.dir).load_meta().entries) == 2


def test_restore_says_what_changes_by_name_before_the_yes(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    box.add("SECOND_KEY", "sk-test-FAKE-second-0123456789abcdefghijk")
    box.plat.ui.confirm_answer = False
    box.cli("restore")
    asked = box.plat.ui.confirms[-1]
    assert "Will be lost: SECOND_KEY." in asked and "OPENAI_API_KEY" not in asked


def test_an_edited_value_is_no_longer_called_tested(box, test_build):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    assert Vault(box.dir).load_meta().entries["OPENAI_API_KEY"].tested == "works"
    box.plat.ui.secrets.append("sk-test-FAKE-edited-0123456789abcdefghijk")
    assert box.cli("edit", "OPENAI_API_KEY")[0] == 0
    assert Vault(box.dir).load_meta().entries["OPENAI_API_KEY"].tested == "not tested"
