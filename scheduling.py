"""
scheduling.py

Decide whether a scheduled send is due.

launchd wakes photoping every hour (and immediately after the Mac wakes from
sleep or logs in). Each run compares the most recent scheduled slot against
the time of the last successful send recorded in a small state file. This
makes delivery idempotent and self-healing:

- Mac asleep at send time   -> sends shortly after it wakes
- Mac powered off           -> sends at the next hourly check after boot/login
- Network not up after wake -> send fails, state isn't updated, retried next hour
- Multiple wakes per day    -> only one email per slot
"""

import json
import os
import pathlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

STATE_FILE = pathlib.Path(__file__).parent / ".photoping_state.json"

WEEKDAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]


@dataclass(frozen=True)
class Schedule:
    cadence: str  # "daily" or "weekly"
    hour: int  # 0-23, local time
    weekday: Optional[int] = None  # 0=Sunday ... 6=Saturday (launchd convention); weekly only

    @classmethod
    def from_env(cls) -> "Schedule":
        """Build a Schedule from CADENCE / SEND_HOUR / SEND_WEEKDAY. Raises ValueError."""
        cadence = os.environ.get("CADENCE", "daily").strip().lower()
        if cadence not in ("daily", "weekly"):
            raise ValueError(f"CADENCE must be 'daily' or 'weekly', got '{cadence}'.")

        hour = _parse_int_env("SEND_HOUR", "9", 0, 23)
        weekday = (
            _parse_int_env("SEND_WEEKDAY", "1", 0, 6) if cadence == "weekly" else None
        )
        return cls(cadence=cadence, hour=hour, weekday=weekday)

    def latest_slot(self, now: datetime) -> datetime:
        """Return the most recent scheduled send time at or before `now`."""
        slot = now.replace(hour=self.hour, minute=0, second=0, microsecond=0)
        if self.cadence == "daily":
            return slot if slot <= now else slot - timedelta(days=1)

        # Convert launchd weekday (Sun=0) to Python's (Mon=0).
        target = (self.weekday - 1) % 7
        slot -= timedelta(days=(now.weekday() - target) % 7)
        return slot if slot <= now else slot - timedelta(days=7)

    def describe(self) -> str:
        time_str = f"{self.hour:02d}:00"
        if self.cadence == "daily":
            return f"daily at {time_str}"
        return f"every {WEEKDAY_NAMES[self.weekday]} at {time_str}"


def _parse_int_env(key: str, default: str, lo: int, hi: int) -> int:
    raw = os.environ.get(key, default).strip()
    try:
        value = int(raw)
    except ValueError:
        value = None
    if value is None or not lo <= value <= hi:
        raise ValueError(f"{key} must be an integer between {lo} and {hi}, got '{raw}'.")
    return value


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------


def read_last_sent(state_file: Optional[pathlib.Path] = None) -> Optional[datetime]:
    state_file = state_file or STATE_FILE
    try:
        data = json.loads(state_file.read_text())
        return datetime.fromisoformat(data["last_sent"])
    except (FileNotFoundError, KeyError, ValueError, TypeError):
        return None


def record_sent(when: datetime, state_file: Optional[pathlib.Path] = None) -> None:
    """Atomically record the time of the last successful send."""
    state_file = state_file or STATE_FILE
    tmp = state_file.with_suffix(".tmp")
    tmp.write_text(json.dumps({"last_sent": when.isoformat(timespec="seconds")}) + "\n")
    tmp.replace(state_file)


def is_due(schedule: Schedule, now: datetime, last_sent: Optional[datetime]) -> bool:
    """A send is due if nothing has been sent since the most recent slot."""
    return last_sent is None or last_sent < schedule.latest_slot(now)
