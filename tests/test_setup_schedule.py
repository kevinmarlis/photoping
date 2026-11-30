"""
Tests for setup_schedule.py plist generation (launchctl is never invoked).
"""
import setup_schedule


def test_build_plist__scheduled_job_runs_hourly_with_due_check():
    plist = setup_schedule._build_plist("com.photoping", ["--if-due"], calendar=True)

    assert plist["ProgramArguments"][-1] == "--if-due"
    assert plist["StartCalendarInterval"] == {"Minute": 0}
    assert plist["RunAtLoad"] is True
    assert plist["EnvironmentVariables"]["PYTHONUNBUFFERED"] == "1"


def test_build_plist__check_job_has_no_calendar():
    plist = setup_schedule._build_plist("com.photoping.check", ["--dry-run"], calendar=False)
    assert "StartCalendarInterval" not in plist
    assert plist["ProgramArguments"][-1] == "--dry-run"


def test_job_fields__parses_top_level_only(monkeypatch):
    output = (
        "gui/501/com.photoping = {\n"
        "\tstate = not running\n"
        "\truns = 3\n"
        "\tlast exit code = 1\n"
        "\tendpoints = {\n"
        "\t\tstate = active\n"
        "\t}\n"
        "}\n"
    )
    monkeypatch.setattr(
        setup_schedule, "_launchctl", lambda *a: type("R", (), {"stdout": output})()
    )
    fields = setup_schedule._job_fields("com.photoping")
    assert fields["state"] == "not running"
    assert fields["runs"] == "3"
    assert fields["last exit code"] == "1"
