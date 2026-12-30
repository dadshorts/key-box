"""`keybox check`: the 14 / 7 / 1 day pop-up, with no Hello."""

from datetime import date, timedelta

from conftest import FAKE_KEY

from keybox import errors
from keybox.cli import main
from keybox.core import daily, keychange
from keybox.core.vault import Vault


def set_deadline(box, name, days):
    """Move a key's expiry so it is `days` from today (as if time had passed)."""
    v = Vault(box.dir)
    with v.lock():
        meta = v.load_meta()
        meta.entries[name].expires = date.today() + timedelta(days=days)
        meta.entries[name].replace_by = None
        v._save_meta(meta)


def next_day(box):
    """The notice shows at most once a day (decided in the 1.3 build): forget
    that today's was shown, as if the next day had come."""
    (box.dir / daily.FILE).unlink(missing_ok=True)


def test_a2_key_13_days_out_pops_up_at_the_next_check(box):
    box.add("OPENAI_API_KEY", FAKE_KEY, "--expires", "+13d")
    signs = len(box.plat.hello.sign_calls)
    code, out, _ = box.cli("check")
    assert code == 0
    assert len(box.plat.ui.notices) == 1
    title, lines = box.plat.ui.notices[0]
    assert title == daily.TITLE  # 1.3: the daily notice (WORK-14)
    assert lines[0].startswith("OPENAI_API_KEY expires in 13 days")
    assert len(box.plat.hello.sign_calls) == signs  # unattended: no Hello
    assert Vault(box.dir).load_meta().entries["OPENAI_API_KEY"].warned == [14]


def test_each_threshold_fires_once_per_key(box):
    box.add("OPENAI_API_KEY", FAKE_KEY, "--expires", "+13d")
    box.cli("check")
    box.cli("check")  # the login check right after the daily one
    assert len(box.plat.ui.notices) == 1
    set_deadline(box, "OPENAI_API_KEY", 7)
    next_day(box)
    box.cli("check")
    box.cli("check")
    assert len(box.plat.ui.notices) == 2 and "in 7 days" in box.plat.ui.notices[1][1][0]
    set_deadline(box, "OPENAI_API_KEY", 1)
    next_day(box)
    box.cli("check")
    box.cli("check")
    assert len(box.plat.ui.notices) == 3 and "in 1 day " in box.plat.ui.notices[2][1][0]
    assert Vault(box.dir).load_meta().entries["OPENAI_API_KEY"].warned == [14, 7, 1]


def test_past_due_keeps_popping_up(box):
    box.add("OPENAI_API_KEY", FAKE_KEY, "--expires", "+13d")
    set_deadline(box, "OPENAI_API_KEY", -2)
    box.cli("check")
    box.cli("check")  # the same day: at most once a day (1.3)
    assert len(box.plat.ui.notices) == 1
    next_day(box)
    box.cli("check")
    assert len(box.plat.ui.notices) == 2
    assert "expired 2 days ago" in box.plat.ui.notices[1][1][0]


def test_one_popup_lists_every_key_that_is_due(box):
    box.add("OPENAI_API_KEY", FAKE_KEY, "--expires", "+13d")
    box.add("STRIPE_SECRET_KEY", "sk-test-FAKE-stripe-00000000", "--replace-by", "+3d")
    box.add("FAR_AWAY_KEY", "sk-test-FAKE-faraway-0000000")
    box.cli("check")
    assert len(box.plat.ui.notices) == 1
    lines = box.plat.ui.notices[0][1]
    assert lines[0].startswith("STRIPE_SECRET_KEY needs replacing in 3 days")
    assert lines[1].startswith("OPENAI_API_KEY expires in 13 days")
    assert not any("FAR_AWAY_KEY" in line for line in lines)
    assert all(FAKE_KEY not in line for line in lines)


def test_nothing_due_means_no_popup(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)
    code, out, _ = box.cli("check")
    assert code == 0 and "nothing is due" in out and box.plat.ui.notices == []


def test_changing_the_date_re_arms_the_warnings(box):
    from fakes import KEEP

    box.add("OPENAI_API_KEY", FAKE_KEY, "--expires", "+13d")
    box.cli("check")
    box.plat.ui.secrets.append(KEEP)
    box.cli("edit", "OPENAI_API_KEY", "--expires", "+10d")
    next_day(box)
    box.cli("check")
    assert len(box.plat.ui.notices) == 2


def test_warning_is_not_marked_if_the_popup_could_not_be_shown(box):
    box.add("OPENAI_API_KEY", FAKE_KEY, "--expires", "+13d")

    def broken(title, lines):
        raise RuntimeError("no display")

    box.plat.ui.notify = broken
    assert box.cli("check")[0] == errors.EXIT_ERROR
    assert Vault(box.dir).load_meta().entries["OPENAI_API_KEY"].warned == []


def test_check_works_with_no_console(box, monkeypatch):
    """The scheduled task runs under pythonw.exe, where stdout and stderr are None."""
    import sys

    box.add("OPENAI_API_KEY", FAKE_KEY, "--expires", "+13d")
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    assert main(["check"], box.plat) == 0
    assert len(box.plat.ui.notices) == 1


def test_check_without_a_vault_is_exit_4(plat, capsys):
    assert main(["check"], plat) == errors.EXIT_NO_VAULT
    assert plat.ui.notices == []


def test_check_install_registers_the_task(box):
    before = box.plat.scheduler.installs
    code, out, _ = box.cli("check", "--install")
    assert code == 0 and box.plat.scheduler.installs == before + 1


# --- WORK-14: the daily check leads into replace ------------------------------------


def test_work14_a_key_13_days_out_shows_once_and_offers_the_replace(box):
    box.add("OPENAI_API_KEY", FAKE_KEY, "--expires", "+13d")
    code, out, _ = box.cli("check")
    assert code == 0 and box.plat.ui.offers == [daily.OFFER]
    lines = box.plat.ui.notices[0][1]
    assert lines[-1] == 'To replace it, tell your AI: "Replace my OPENAI_API_KEY."'
    assert box.plat.ui.jobs[-1].kind == keychange.ADD  # nothing started without the click
    box.cli("check")  # the login check later the same day
    assert len(box.plat.ui.notices) == 1


def test_work14_clicking_replace_it_now_starts_the_replace_flow(box, test_build):
    box.add("OPENAI_API_KEY", FAKE_KEY, "--expires", "+13d")
    new = "sk-test-FAKE-9876543210zyxwvutsrqponm9c1e"
    test_build.keys.add(new)
    box.plat.ui.take_offer = True
    box.plat.ui.secrets.append(new)
    code, out, err = box.cli("check")
    assert code == 0, err
    job = box.plat.ui.jobs[-1]
    assert job.kind == keychange.REPLACE and job.name == "OPENAI_API_KEY"
    assert job.old_last4 == "" and job.saved  # repair 3: name and date before the yes
    assert Vault(box.dir).load_meta().entries["OPENAI_API_KEY"].replaced == date.today()


def test_work14_walking_away_from_the_replace_changes_nothing(box):
    box.add("OPENAI_API_KEY", FAKE_KEY, "--expires", "+13d")
    box.plat.ui.take_offer = True
    box.plat.ui.answer = "deny"
    code, _, _ = box.cli("check")
    assert code == errors.EXIT_DENIED
    assert Vault(box.dir).load_meta().entries["OPENAI_API_KEY"].replaced is None
    assert Vault(box.dir).load_meta().entries["OPENAI_API_KEY"].warned == [14]  # the notice was seen


def test_the_daily_check_offers_to_finish_an_old_key_not_proven_dead(box):
    box.add("OPENAI_API_KEY", FAKE_KEY)

    def build(entry):
        entry.old_state, entry.replaced = "still works", date.today() - timedelta(days=1)
        return entry

    Vault(box.dir).update_entry("OPENAI_API_KEY", build)
    assert box.cli("check")[0] == 0
    assert box.plat.ui.notices[-1][0] == daily.OLD_TITLE and box.plat.ui.offers == ["Finish it now"]
