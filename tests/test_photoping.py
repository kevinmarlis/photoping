"""
Tests for photoping.py — focuses on _years_ago_label, which is pure logic.
"""
from datetime import date
from unittest.mock import MagicMock

import pytest

import photoping
from photoping import _years_ago_label

FIXED_TODAY = date(2026, 2, 20)


@pytest.fixture
def fixed_today(monkeypatch):
    """Patch photoping.date_type so .today() returns FIXED_TODAY (2026-02-20)."""
    mock_date_type = MagicMock()
    mock_date_type.today.return_value = FIXED_TODAY
    monkeypatch.setattr("photoping.date_type", mock_date_type)
    return FIXED_TODAY


def test__years_ago_label__one_year_singular(fixed_today):
    assert _years_ago_label("2025-02-20") == "On this day, 1 year ago"


def test__years_ago_label__multiple_years_plural(fixed_today):
    assert _years_ago_label("2021-02-20") == "On this day, 5 years ago"


def test__years_ago_label__invalid_date_fallback():
    assert _years_ago_label("not-a-date") == "On this day"


def test__years_ago_label__empty_string_fallback():
    assert _years_ago_label("") == "On this day"


# ---------------------------------------------------------------------------
# main() with --if-due
# ---------------------------------------------------------------------------


@pytest.fixture
def main_env(monkeypatch, tmp_path, photo_a, photo_on_this_day):
    """Wire main() to fakes: no Photos, no SMTP, no caffeinate, temp state file."""
    state = tmp_path / "state.json"
    monkeypatch.setattr("scheduling.STATE_FILE", state)
    monkeypatch.setenv("CADENCE", "daily")
    monkeypatch.setenv("SEND_HOUR", "0")
    monkeypatch.delenv("PERSON_NAME", raising=False)
    monkeypatch.setattr(photoping, "_prevent_idle_sleep", lambda: None)
    get_photos = MagicMock(return_value=[photo_a, photo_on_this_day])
    send = MagicMock()
    monkeypatch.setattr(photoping.photo_selector, "get_photos", get_photos)
    monkeypatch.setattr(photoping.email_sender, "send_photos", send)
    return {"state": state, "get_photos": get_photos, "send": send}


def _run_main(monkeypatch, *args):
    monkeypatch.setattr("sys.argv", ["photoping.py", *args])
    photoping.main()


def test_main__if_due_sends_and_records(monkeypatch, main_env):
    _run_main(monkeypatch, "--if-due")
    main_env["send"].assert_called_once()
    assert main_env["state"].exists()


def test_main__if_due_skips_when_already_sent(monkeypatch, main_env):
    _run_main(monkeypatch, "--if-due")
    _run_main(monkeypatch, "--if-due")
    assert main_env["send"].call_count == 1
    assert main_env["get_photos"].call_count == 1  # second run never touched Photos


def test_main__failed_send_is_not_recorded(monkeypatch, main_env):
    main_env["send"].side_effect = SystemExit(1)
    with pytest.raises(SystemExit):
        _run_main(monkeypatch, "--if-due")
    assert not main_env["state"].exists()


def test_main__dry_run_is_not_recorded(monkeypatch, main_env):
    _run_main(monkeypatch, "--dry-run")
    main_env["send"].assert_not_called()
    assert not main_env["state"].exists()
