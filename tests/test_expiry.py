from datetime import date, timedelta

import pytest

from keybox import errors
from keybox.core import expiry
from keybox.core.vault import Entry

TODAY = date(2026, 12, 13)


def entry(name="OPENAI_API_KEY", expires=None, replace_by=None, warned=()):
    return Entry(name=name, added=date(2026, 6, 1), expires=expires, replace_by=replace_by,
                 warned=list(warned))


def in_days(n):
    return TODAY + timedelta(days=n)


def test_a2_key_dated_13_days_out_warns_at_the_next_check():
    report = expiry.due_report([entry(expires=in_days(13))], TODAY)
    assert len(report) == 1
    assert report[0].fired == (14,)
    assert report[0].line() == "OPENAI_API_KEY expires in 13 days (2026-12-26)"


def test_nothing_fires_before_14_days():
    assert expiry.due_report([entry(expires=in_days(15))], TODAY) == []


def test_exactly_14_days_fires():
    assert expiry.due_report([entry(expires=in_days(14))], TODAY)[0].fired == (14,)


def test_each_threshold_fires_once_per_key():
    e = entry(expires=in_days(13))
    first = expiry.due_report([e], TODAY)
    e.warned = list(first[0].fired)
    assert expiry.due_report([e], TODAY) == []  # same day again: quiet
    assert expiry.due_report([e], TODAY + timedelta(days=5)) == []  # 8 days left: still quiet
    seven = expiry.due_report([e], TODAY + timedelta(days=6))  # 7 days left
    assert seven[0].fired == (7,)
    e.warned += [7]
    assert expiry.due_report([e], TODAY + timedelta(days=11)) == []  # 2 days left
    one = expiry.due_report([e], TODAY + timedelta(days=12))  # 1 day left
    assert one[0].fired == (1,) and one[0].line().endswith("in 1 day (2026-12-26)")


def test_a_key_added_late_fires_all_crossed_thresholds_as_one_line():
    report = expiry.due_report([entry(expires=in_days(5))], TODAY)
    assert len(report) == 1 and report[0].fired == (14, 7)


def test_past_due_is_shown_every_time_even_when_all_warned():
    e = entry(expires=in_days(-3), warned=(14, 7, 1))
    report = expiry.due_report([e], TODAY)
    assert report[0].fired == () and report[0].line() == "OPENAI_API_KEY expired 3 days ago (2026-12-10)"


def test_due_today_is_shown():
    e = entry(replace_by=TODAY, warned=(14, 7, 1))
    assert expiry.due_report([e], TODAY)[0].line() == "OPENAI_API_KEY needs replacing TODAY (2026-12-13)"


def test_replace_by_wording():
    report = expiry.due_report([entry(replace_by=in_days(7))], TODAY)
    assert report[0].line() == "OPENAI_API_KEY needs replacing in 7 days (2026-12-20)"
    late = expiry.due_report([entry(replace_by=in_days(-1))], TODAY)
    assert late[0].line() == "OPENAI_API_KEY was due for replacing 1 day ago (2026-12-12)"


def test_the_earlier_of_the_two_dates_counts():
    e = entry(expires=in_days(40), replace_by=in_days(10))
    assert expiry.deadline(e) == (in_days(10), "replace by")
    assert expiry.days_left(e, TODAY) == 10


def test_report_is_sorted_most_urgent_first():
    report = expiry.due_report(
        [entry("B_LATER", expires=in_days(12)), entry("A_SOON", expires=in_days(-2)),
         entry("C_FINE", expires=in_days(90))],
        TODAY,
    )
    assert [d.name for d in report] == ["A_SOON", "B_LATER"]


def test_default_replace_by_is_180_days_after_added():
    assert expiry.default_replace_by(date(2026, 12, 13)) == date(2027, 6, 11)
    assert (expiry.default_replace_by(TODAY) - TODAY).days == 180


def test_parse_date_forms():
    assert expiry.parse_date("2027-03-31") == date(2027, 3, 31)
    assert expiry.parse_date("+90d", TODAY) == in_days(90)
    for bad in ("03/31/2027", "tomorrow", "2027-13-01", ""):
        with pytest.raises(errors.KeyboxError) as info:
            expiry.parse_date(bad)
        assert info.value.code == errors.EXIT_ERROR
