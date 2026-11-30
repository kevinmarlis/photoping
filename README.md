# photoping

Sends a random photo from your Mac Photos library to a recipient via email on a regular cadence, plus an "on this day" photo from a previous year when one exists.

## Setup

### 1. Grant Full Disk Access

`osxphotos` reads the Photos SQLite database directly and requires Full Disk Access:

1. Open **System Settings → Privacy & Security → Full Disk Access**
2. Add your terminal app (Terminal, iTerm2, etc.) for manual runs

Scheduled runs need a separate grant for the Python interpreter itself — see step 7.

### 2. Create a virtual environment and install dependencies

`osxphotos` requires Python 3.13. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) if you haven't already, then:

```bash
uv venv --python "$(cat .python-version)"
uv sync
source .venv/bin/activate
```

`.python-version` pins an exact patch release on purpose: the Full Disk Access grant for scheduled runs is tied to the interpreter binary, and uv's floating `3.13` link would silently swap it on upgrade.

### 3. Configure credentials and settings

```bash
cp .env.example .env
```

Edit `.env` with your values:

| Variable | Required | Description |
|---|---|---|
| `SENDER_EMAIL` | Yes | Your Gmail address |
| `SENDER_PASSWORD` | Yes | Gmail App Password (see below) |
| `RECIPIENT_EMAIL` | Yes | Where photos are delivered |
| `EMAIL_SUBJECT` | No | Subject line (default: "A photo for you") |
| `PERSON_NAME` | No | Filter to a specific person; leave blank for full library |
| `CADENCE` | Yes | `daily` or `weekly` |
| `SEND_HOUR` | Yes | Hour to send, 0–23 (e.g. `9` = 9 AM, local time) |
| `SEND_WEEKDAY` | Weekly only | 0=Sunday … 6=Saturday |

**Gmail App Password:**
- Requires 2-Step Verification on your Google account
- Generate one at [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords)
- It will look like `xxxx xxxx xxxx xxxx`

### 4. Test photo selection

```bash
python photo_selector.py --list-persons
python photo_selector.py "Alice Smith"
python photo_selector.py
```

### 5. Test the full flow (dry run)

```bash
python photoping.py --dry-run
```

### 6. Send a test email

```bash
python photoping.py
```

### 7. Install the schedule

```bash
python setup_schedule.py install
```

This installs a launchd agent that runs `photoping.py --if-due` at the top of every hour (and at login). Each run checks `CADENCE` / `SEND_HOUR` / `SEND_WEEKDAY` against the last successful send (recorded in `.photoping_state.json`) and only sends when a slot is due. That makes it robust to a Mac that is often asleep:

- **Asleep at send time:** launchd fires the missed hourly trigger on wake, so the email goes out shortly after.
- **Powered off:** it sends at the first hourly check after login.
- **Network not ready after wake:** the send fails, nothing is recorded, and it retries the next hour.
- **Mid-run sleep:** the run holds a `caffeinate` assertion so the Mac doesn't idle-sleep partway through.

Re-run `install` after changing schedule settings in `.env`.

**Grant Full Disk Access to the interpreter.** launchd jobs don't inherit your terminal's access, and clicking "Allow" on the per-run prompt isn't remembered. `install` prints the exact binary path and the commands to reveal it in Finder and open the right Settings pane. Drag it into the Full Disk Access list, then verify from launchd itself:

```bash
python setup_schedule.py check      # dry run as a one-off launchd job
python setup_schedule.py status     # schedule, last send, whether a send is due
python setup_schedule.py uninstall
```

Note that granting Full Disk Access to the interpreter applies to any script run with it, not just photoping.

## Running tests

Dev dependencies are declared in `pyproject.toml` under `[dependency-groups] dev` and installed by `uv sync`.

```bash
uv run pytest -v
```

## Project Structure

```
photoping/
├── photoping.py        # Main runner — selects a photo and sends it
├── photo_selector.py   # Queries the Photos library and picks a random photo
├── image_prep.py       # Resizes/re-encodes photos to email-friendly JPEGs (in memory)
├── email_sender.py     # Sends a photo via Gmail SMTP
├── scheduling.py       # "Is a send due?" logic and last-sent state
├── setup_schedule.py   # Installs/uninstalls/checks the launchd background job
├── tests/              # Test suite (no Photos access required)
├── pyproject.toml      # Project metadata, dependencies, and tool config
├── .python-version     # Exact Python patch version (keeps the FDA grant stable)
├── .env.example        # Template for credentials and settings
├── .env                # Your credentials (not committed to git)
├── photoping.log       # Log output from scheduled runs (auto-created)
└── README.md
```

## Notes

- **Python version**: `osxphotos` requires Python 3.13. Use `uv venv --python 3.13` to get it automatically.
- **iCloud Optimize Storage**: If you have "Optimize Mac Storage" enabled, some photos may not be stored locally. The selector filters these out automatically.
- **What gets sent**: Videos, screenshots, and hidden photos are excluded. If a photo has been edited in Photos, the edited version is sent. Every photo is downscaled to at most 2048px on the long edge and re-encoded as JPEG (so HEIC displays everywhere), typically well under 1 MB. This happens in memory — files in the Photos library are never modified. Location metadata (GPS) is stripped from the sent copy.
- **On this day**: When `PERSON_NAME` is set, the "on this day" photo is always of that person too; if they have no photo from today's date in a prior year, the email just contains the one photo.
- **Person names**: Names are matched case-insensitively. Use `--list-persons` to see the exact names in your library.
- **Photo cache**: The first run builds a local cache (`.photos_cache.pkl`) so subsequent runs are fast. The cache auto-refreshes when your Photos library changes. Force a rebuild with:
  ```bash
  python photo_selector.py --refresh-cache
  ```
- **Logs**: When running on a schedule, all output goes to `photoping.log`. Tail it to monitor:
  ```bash
  tail -f photoping.log
  ```
