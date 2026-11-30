"""
Tests for scheduling.py — pure date logic plus the state file.
"""
from datetime import datetime

import pytest

from scheduling import Schedule, is_due, read_last_sent, record_sent

# 2026-11-30 is a Monday.
MON_0800 = datetime(2026, 11, 30, 8, 0)
MON_0900 = datetime(2026, 11, 30, 9, 0)
MON_1500 = datetime(2026, 11, 30, 15, 0)
SAT_1200 = datetime(2026, 12, 5, 12, 0)

DAILY_9 = Schedule("daily", 9)
WEEKLY_MON_9 = Schedule("weekly", 9, weekday=1)  # launchd: 1 = Monday


# ---------------------------------------------------------------------------
# latest_slot
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "now, expected",
    [
        (MON_0800, datetime(2026, 11, 29, 9, 0)),  # before today's slot -> yesterday
        (MON_0900, MON_0900),  # exactly at the slot
        (MON_1500, MON_0900),
    ],
)
def test_latest_slot__daily(now, expected):
    assert DAILY_9.latest_slot(now) == expected


@pytest.mark.parametrize(
    "now, expected",
    [
        (MON_0800, datetime(2026, 11, 23, 9, 0)),  # Monday before 9 -> last Monday
        (MON_0900, MON_0900),
        (MON_1500, MON_0900),
        (SAT_1200, MON_0900),
    ],
)
def test_latest_slot__weekly(now, expected):
    assert WEEKLY_MON_9.latest_slot(now) == expected


def test_latest_slot__weekly_sunday_uses_launchd_numbering():
    sunday_9 = Schedule("weekly", 9, weekday=0)
    assert sunday_9.latest_slot(MON_1500) == datetime(2026, 11, 29, 9, 0)


# ---------------------------------------------------------------------------
# is_due
# ---------------------------------------------------------------------------


def test_is_due__never_sent():
    assert is_due(WEEKLY_MON_9, MON_1500, None)


def test_is_due__already_sent_this_slot():
    assert not is_due(WEEKLY_MON_9, SAT_1200, datetime(2026, 11, 30, 9, 0, 5))


def test_is_due__catches_up_after_missed_slot():
    # Mac was off Monday morning; first check after boot is Saturday.
    last_week = datetime(2026, 11, 23, 9, 0)
    assert is_due(WEEKLY_MON_9, SAT_1200, last_week)


def test_is_due__not_before_slot_time():
    sent_last_week = datetime(2026, 11, 23, 9, 0)
    assert not is_due(WEEKLY_MON_9, MON_0800, sent_last_week)


def test_is_due__manual_send_after_slot_counts():
    assert not is_due(DAILY_9, MON_1500, datetime(2026, 11, 30, 10, 0))


# ---------------------------------------------------------------------------
# from_env
# ---------------------------------------------------------------------------


def test_from_env__weekly(monkeypatch):
    monkeypatch.setenv("CADENCE", "Weekly")
    monkeypatch.setenv("SEND_HOUR", "7")
    monkeypatch.setenv("SEND_WEEKDAY", "3")
    assert Schedule.from_env() == Schedule("weekly", 7, 3)


def test_from_env__daily_ignores_weekday(monkeypatch):
    monkeypatch.setenv("CADENCE", "daily")
    monkeypatch.setenv("SEND_HOUR", "9")
    monkeypatch.setenv("SEND_WEEKDAY", "99")
    assert Schedule.from_env() == Schedule("daily", 9, None)


@pytest.mark.parametrize(
    "env",
    [
        {"CADENCE": "monthly"},
        {"SEND_HOUR": "24"},
        {"SEND_HOUR": "nine"},
        {"CADENCE": "weekly", "SEND_WEEKDAY": "7"},
    ],
)
def test_from_env__rejects_invalid(monkeypatch, env):
    for key in ("CADENCE", "SEND_HOUR", "SEND_WEEKDAY"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(ValueError):
        Schedule.from_env()


def test_describe():
    assert DAILY_9.describe() == "daily at 09:00"
    assert WEEKLY_MON_9.describe() == "every Monday at 09:00"


# ---------------------------------------------------------------------------
# State file
# ---------------------------------------------------------------------------


def test_state__round_trip(tmp_path):
    state = tmp_path / "state.json"
    record_sent(MON_0900, state)
    assert read_last_sent(state) == MON_0900


def test_state__missing_file(tmp_path):
    assert read_last_sent(tmp_path / "nope.json") is None


def test_state__corrupt_file(tmp_path):
    state = tmp_path / "state.json"
    state.write_text("{not json")
    assert read_last_sent(state) is None
