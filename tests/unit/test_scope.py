"""Time hints from the description narrow the search range (no database)."""
from datetime import datetime, timedelta

from app.investigator import scope

START, END = datetime(2026, 10, 1), datetime(2026, 10, 1, 23, 59, 59)


def test_time_hints_parse_12h_and_24h():
    assert scope.time_hints("Users could not log in around 9 AM") == [(9, 0)]
    assert scope.time_hints("failures at 2:30pm") == [(14, 30)]
    assert scope.time_hints("since 14:05") == [(14, 5)]
    assert scope.time_hints("error at 14:05:33") == [(14, 5)]
    assert scope.time_hints("12 AM then 12 PM") == [(0, 0), (12, 0)]


def test_time_hints_do_not_double_count_am_pm_times():
    assert scope.time_hints("9:30 pm") == [(21, 30)]   # not also 09:30


def test_time_hints_ignore_text_without_a_clock_time():
    assert scope.time_hints("Users reported failures") == []
    assert scope.time_hints("500 errors on 3 requests") == []
    assert scope.time_hints("") == [] and scope.time_hints(None) == []


def test_scoped_range_is_hint_plus_minus_one_hour():
    s, e, info = scope.scoped_range("Users could not log in around 9 AM", START, END)
    assert (s, e) == (datetime(2026, 10, 1, 8), datetime(2026, 10, 1, 10))
    assert info["hints"] == ["09:00"] and info["used"] is True


def test_scoped_range_is_clipped_to_the_requested_range():
    s, e, _ = scope.scoped_range("around 9 AM", datetime(2026, 10, 1, 8, 30), datetime(2026, 10, 1, 9, 15))
    assert (s, e) == (datetime(2026, 10, 1, 8, 30), datetime(2026, 10, 1, 9, 15))


def test_no_hint_or_multi_day_range_is_left_alone():
    assert scope.scoped_range("failures", START, END) == (START, END, None)
    assert scope.scoped_range("around 9 AM", START, START + timedelta(days=3)) == (START, START + timedelta(days=3), None)


def test_hint_outside_the_range_is_ignored():
    s, e, info = scope.scoped_range("around 9 AM", datetime(2026, 10, 1, 14), datetime(2026, 10, 1, 16))
    assert info is None and (s, e) == (datetime(2026, 10, 1, 14), datetime(2026, 10, 1, 16))


def test_collect_scoped_uses_the_narrow_range_first():
    seen = []

    def collect(s, e):
        seen.append((s, e))
        return {"ok": True}

    evidence, info = scope.collect_scoped(collect, "around 9 AM", START, END)
    assert evidence == {"ok": True} and info["used"] is True
    assert seen == [(datetime(2026, 10, 1, 8), datetime(2026, 10, 1, 10))]


def test_collect_scoped_falls_back_to_the_full_range():
    seen = []

    def collect(s, e):
        seen.append((s, e))
        return None if len(seen) == 1 else {"ok": True}

    evidence, info = scope.collect_scoped(collect, "around 9 AM", START, END)
    assert evidence == {"ok": True}
    assert info["used"] is False
    assert seen[-1] == (START, END)
