"""
setup_schedule.py

Install or uninstall the macOS launchd job that runs photoping.py.
Schedule settings are read from .env (CADENCE, SEND_HOUR, SEND_WEEKDAY).

The job is triggered hourly (and on login/wake); photoping.py itself decides
whether a send is due — see scheduling.py for why.

Usage:
    python setup_schedule.py install     # install and start the launchd job
    python setup_schedule.py uninstall   # stop and remove the launchd job
    python setup_schedule.py status      # show job state and last send
    python setup_schedule.py check       # verify Photos access from launchd (dry run)
"""

import argparse
import os
import pathlib
import plistlib
import subprocess
import sys
import time
from datetime import datetime

from dotenv import load_dotenv

import scheduling

load_dotenv()

LABEL = "com.photoping"
CHECK_LABEL = "com.photoping.check"
LAUNCH_AGENTS = pathlib.Path.home() / "Library" / "LaunchAgents"
PLIST_PATH = LAUNCH_AGENTS / f"{LABEL}.plist"
PROJECT_DIR = pathlib.Path(__file__).parent.resolve()
VENV_PYTHON = PROJECT_DIR / ".venv" / "bin" / "python"
SCRIPT = PROJECT_DIR / "photoping.py"
LOG_FILE = PROJECT_DIR / "photoping.log"
CHECK_TIMEOUT_S = 600

DOMAIN = f"gui/{os.getuid()}"
FDA_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Privacy_AllFiles"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _read_schedule() -> scheduling.Schedule:
    try:
        return scheduling.Schedule.from_env()
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


def _build_plist(label: str, script_args: list, calendar: bool) -> dict:
    """Build a launchd plist dictionary that runs photoping.py with `script_args`."""
    plist = {
        "Label": label,
        "ProgramArguments": [str(VENV_PYTHON), str(SCRIPT), *script_args],
        "WorkingDirectory": str(PROJECT_DIR),
        "StandardOutPath": str(LOG_FILE),
        "StandardErrorPath": str(LOG_FILE),
        # Without this, print() output is block-buffered under launchd and shows
        # up out of order in the log, or is lost entirely if the process dies.
        "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"},
        "RunAtLoad": True,
    }
    if calendar:
        # Fire at the top of every hour. Unlike StartInterval, calendar triggers
        # missed during sleep are coalesced and fired once on wake.
        plist["StartCalendarInterval"] = {"Minute": 0}
    return plist


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def _bootstrap(plist_path: pathlib.Path, label: str) -> None:
    _launchctl("bootout", f"{DOMAIN}/{label}")  # ignore failure: may not be loaded
    result = _launchctl("bootstrap", DOMAIN, str(plist_path))
    if result.returncode != 0:
        print(f"Error loading launchd job: {result.stderr.strip()}", file=sys.stderr)
        sys.exit(1)


def _real_interpreter() -> pathlib.Path:
    return VENV_PYTHON.resolve()


def _uses_floating_python() -> bool:
    """True if the venv points at uv's floating minor-version link (e.g. cpython-3.13-…)."""
    cfg = PROJECT_DIR / ".venv" / "pyvenv.cfg"
    try:
        for line in cfg.read_text().splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "home":
                home = pathlib.Path(value.strip())
                return home.resolve() != home.absolute()
    except OSError:
        pass
    return False


def _print_fda_instructions() -> None:
    real = _real_interpreter()
    print(
        f"""
Full Disk Access
----------------
Scheduled runs need Full Disk Access granted to the Python interpreter itself.
Your terminal's access does not carry over to launchd jobs, and clicking "Allow"
on the per-run prompt is not remembered. Grant it once to:

    {real}

  1. open -R "{real}"      # reveals the binary in Finder
  2. open "{FDA_SETTINGS_URL}"
  3. Drag python3.13 from Finder into the Full Disk Access list and enable it.

Then confirm it works from launchd with:  python setup_schedule.py check"""
    )
    if _uses_floating_python():
        print(
            "\nWarning: .venv points at uv's floating Python link, so a `uv python upgrade`\n"
            "will swap the binary and silently revoke the grant. Pin it with:\n"
            "    uv venv --clear --python \"$(cat .python-version)\" && uv sync"
        )


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def install() -> None:
    if not VENV_PYTHON.exists():
        print(
            f"Error: Virtual environment not found at {VENV_PYTHON}\nRun: uv sync",
            file=sys.stderr,
        )
        sys.exit(1)

    schedule = _read_schedule()

    # Seed the state file so installing doesn't trigger an immediate send for a
    # slot that passed before the job existed.
    if scheduling.read_last_sent() is None:
        scheduling.record_sent(datetime.now())

    LAUNCH_AGENTS.mkdir(parents=True, exist_ok=True)
    with open(PLIST_PATH, "wb") as f:
        plistlib.dump(_build_plist(LABEL, ["--if-due"], calendar=True), f)
    _bootstrap(PLIST_PATH, LABEL)

    print(f"Installed. photoping will send {schedule.describe()}.")
    print("If the Mac is asleep or off at that time, it sends at the next hourly check after it wakes.")
    print(f"Plist: {PLIST_PATH}")
    print(f"Logs:  {LOG_FILE}")
    _print_fda_instructions()


def uninstall() -> None:
    _launchctl("bootout", f"{DOMAIN}/{LABEL}")
    if PLIST_PATH.exists():
        PLIST_PATH.unlink()
        print(f"Uninstalled. Removed {PLIST_PATH}.")
    else:
        print("No launchd job found — nothing to uninstall.")


def status() -> None:
    result = _launchctl("list", LABEL)
    print(f"Job '{LABEL}' is {'loaded' if result.returncode == 0 else 'not loaded'}.")
    if not PLIST_PATH.exists():
        print("No plist found — run 'install' to set up.")

    schedule = _read_schedule()
    last_sent = scheduling.read_last_sent()
    print(f"Schedule:    {schedule.describe()}")
    print(f"Last sent:   {last_sent or 'never'}")
    print(f"Due now:     {scheduling.is_due(schedule, datetime.now(), last_sent)}")
    print(f"Interpreter: {_real_interpreter()}")
    if _uses_floating_python():
        print("Warning: venv uses a floating Python link; see 'install' output.")


def check() -> None:
    """Run a dry run as a one-off launchd job to verify Photos access in that context."""
    plist_path = LAUNCH_AGENTS / f"{CHECK_LABEL}.plist"
    with open(plist_path, "wb") as f:
        plistlib.dump(_build_plist(CHECK_LABEL, ["--dry-run", "--refresh-cache"], calendar=False), f)

    print(f"Running a dry run under launchd (output → {LOG_FILE})...")
    try:
        _bootstrap(plist_path, CHECK_LABEL)
        exit_status = _wait_for_exit(CHECK_LABEL, CHECK_TIMEOUT_S)
    finally:
        _launchctl("bootout", f"{DOMAIN}/{CHECK_LABEL}")
        plist_path.unlink(missing_ok=True)

    if exit_status == 0:
        print("OK — launchd can read the Photos library.")
    else:
        print(f"Failed (status {exit_status}). See the end of {LOG_FILE}.", file=sys.stderr)
        _print_fda_instructions()
        sys.exit(1)


def _job_fields(label: str) -> dict:
    """Parse the top-level `key = value` lines of `launchctl print` for a job."""
    fields = {}
    for line in _launchctl("print", f"{DOMAIN}/{label}").stdout.splitlines():
        # Top-level fields are indented by exactly one tab; nested blocks by more.
        if line.startswith("\t") and not line.startswith("\t\t") and " = " in line:
            key, _, value = line.strip().partition(" = ")
            fields[key] = value
    return fields


def _wait_for_exit(label: str, timeout_s: int) -> int:
    """Poll launchd until the job has run once and exited; return its exit code."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        time.sleep(1)
        fields = _job_fields(label)
        if fields.get("runs", "0") != "0" and fields.get("state") != "running":
            if "last terminating signal" in fields:
                print(f"Job was killed: {fields['last terminating signal']}", file=sys.stderr)
                return -1
            return int(fields.get("last exit code", "-1"))
    print(f"Timed out after {timeout_s}s waiting for the check to finish.", file=sys.stderr)
    return -1


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Install or uninstall the photoping launchd schedule."
    )
    parser.add_argument(
        "command",
        choices=["install", "uninstall", "status", "check"],
        help="Action to perform.",
    )
    args = parser.parse_args()

    actions = {"install": install, "uninstall": uninstall, "status": status, "check": check}
    actions[args.command]()


if __name__ == "__main__":
    main()
