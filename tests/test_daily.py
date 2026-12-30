"""The daily check leads into replace (WORK-14)."""

from datetime import date, timedelta

from keybox.core import crypto, daily
from keybox.core import vault as vault_mod
from keybox.core.vault import Entry, Vault

TODAY = date(2026, 12, 18)
FAKE = "sk-test-FAKE-0123456789abcdefghijklmnop"


def box_with(tmp_path, **due_in):
    v = Vault(tmp_path / "KeyBox")
    key = crypto.new_data_key()
    v.create("feedbeef", vault_mod.make_recovery_wrap("feedbeef", key, "a long test passphrase"), None)
    v.put(key, [
        (name, FAKE + name, lambda _e, name=name, days=days: Entry(
            name=name, added=date(2026, 6, 1), replace_by=TODAY + timedelta(days=days)))
        for name, days in due_in.items()
    ])
    return v


class Toasts:
    def __init__(self):
        self.shown = []

    def __call__(self, title, lines):
        self.shown.append((title, lines))


def test_work14_key_13_days_out_shows_once_and_leads_into_replace(tmp_path):
    v, toasts = box_with(tmp_path, OPENAI_API_KEY=13), Toasts()
    notice = daily.run(v, TODAY, toasts)
    assert notice is not None and notice.replace == ("OPENAI_API_KEY",)
    assert toasts.shown == [(daily.TITLE, [
        "OPENAI_API_KEY needs replacing in 13 days (2026-12-31)",
        'To replace it, tell your AI: "Replace my OPENAI_API_KEY."',
    ])]
    # the check runs again (at login, on the timer): no second notice
    assert daily.run(v, TODAY, toasts) is None
    assert daily.run(v, TODAY + timedelta(days=1), toasts) is None  # 14 already said
    assert len(toasts.shown) == 1


def test_past_due_key_gets_one_notice_a_day_not_one_per_run(tmp_path):
    v, toasts = box_with(tmp_path, OLD_KEY=-2), Toasts()
    for _ in range(3):
        daily.run(v, TODAY, toasts)
    assert len(toasts.shown) == 1
    daily.run(v, TODAY + timedelta(days=1), toasts)
    assert len(toasts.shown) == 2


def test_nothing_due_shows_nothing(tmp_path):
    v, toasts = box_with(tmp_path, LATER_KEY=40), Toasts()
    assert daily.run(v, TODAY, toasts) is None and toasts.shown == []


def test_most_urgent_key_is_the_one_named_for_replace(tmp_path):
    v, toasts = box_with(tmp_path, A_KEY=10, B_KEY=1), Toasts()
    notice = daily.run(v, TODAY, toasts)
    assert notice.replace == ("B_KEY", "A_KEY")
    assert notice.lines[-1] == 'To replace it, tell your AI: "Replace my B_KEY."'


# --- an old key that was never proven dead: Key Box remembers it for you -------------------


def replaced(v, name, state="still works", on=TODAY):
    def build(entry):
        entry.old_state, entry.replaced, entry.replace_by = state, on, TODAY + timedelta(days=90)
        return entry

    v.update_entry(name, build)


def test_an_old_key_not_proven_dead_is_mentioned_next_day_then_weekly_until_settled(tmp_path):
    v, toasts = box_with(tmp_path, OPENAI_API_KEY=90), Toasts()
    replaced(v, "OPENAI_API_KEY", "not sure")
    shown = [day for day in range(0, 16) if daily.run(v, TODAY + timedelta(days=day), toasts)]
    assert shown == [1, 8, 15]
    assert toasts.shown[0] == (daily.OLD_TITLE, [
        "OPENAI_API_KEY was replaced on 2026-12-18, but its old key isn't proven dead",
        'Delete the old one at its service, then tell your AI: "Finish replacing my OPENAI_API_KEY."',
    ])
    replaced(v, "OPENAI_API_KEY", "")  # settled
    assert daily.run(v, TODAY + timedelta(days=30), toasts) is None


def test_a_due_key_and_an_old_key_share_the_one_notice(tmp_path):
    v, toasts = box_with(tmp_path, DUE_KEY=1, OLD_KEY=90), Toasts()
    replaced(v, "OLD_KEY", on=TODAY - timedelta(days=2))
    notice = daily.run(v, TODAY, toasts)
    assert notice.replace == ("DUE_KEY", "OLD_KEY") and len(toasts.shown) == 1
    assert any("old key isn't proven dead" in line for line in notice.lines)


def test_a_damaged_record_still_reminds(tmp_path):
    v, toasts = box_with(tmp_path, OLD_KEY=90), Toasts()
    replaced(v, "OLD_KEY", on=TODAY - timedelta(days=2))
    (v.paths.root / daily.FILE).write_text('{"old_keys": ["x"], "last_notice": 3}')
    assert daily.run(v, TODAY, toasts) is not None
