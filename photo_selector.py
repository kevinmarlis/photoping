"""
photo_selector.py

Select a random photo from the Mac Photos library.
- With a person name: selects from photos tagged with that person.
- Without a person name: selects from the entire library.

Photo data is cached to disk and only rebuilt when the Photos library changes.

Usage:
    python photo_selector.py                    # random from entire library
    python photo_selector.py "Alice Smith"      # random photo of Alice Smith
    python photo_selector.py --list-persons     # list all known person names
    python photo_selector.py --refresh-cache    # force a cache rebuild
"""

import argparse
import calendar
import os
import pickle
import pathlib
import random
import sys
from dataclasses import dataclass, field
from datetime import date as date_type, datetime
from typing import Optional

import osxphotos

CACHE_FILE = pathlib.Path(__file__).parent / ".photos_cache.pkl"
CACHE_VERSION = 4  # increment when PhotoRecord fields or their meaning change


@dataclass
class PhotoRecord:
    """Lightweight snapshot of a photo's metadata, used in place of PhotoInfo after caching."""

    path: str
    original_filename: str
    date: Optional[str]
    persons: list = field(default_factory=list)
    title: Optional[str] = None
    size_bytes: Optional[int] = None
    location: Optional[str] = None


# ---------------------------------------------------------------------------
# Cache management
# ---------------------------------------------------------------------------


def _db_mtime(library_path: str) -> Optional[float]:
    """Return the mtime of the Photos SQLite file, or None if not found."""
    sqlite_path = pathlib.Path(library_path) / "database" / "Photos.sqlite"
    try:
        return sqlite_path.stat().st_mtime
    except FileNotFoundError:
        return None


def _load_cache() -> Optional[dict]:
    """Load the cache if it exists, is still fresh, and matches the current schema version."""
    if not CACHE_FILE.exists():
        return None
    try:
        with open(CACHE_FILE, "rb") as f:
            cache = pickle.load(f)
        if cache.get("version") != CACHE_VERSION:
            return None  # schema changed, rebuild
        current_mtime = _db_mtime(cache["library_path"])
        if current_mtime is not None and cache["db_mtime"] == current_mtime:
            return cache
    except Exception:
        pass
    return None


def _build_and_save_cache(db: osxphotos.PhotosDB) -> dict:
    """Extract photo records from the library, save to disk, and return the cache dict."""
    print("Building photo cache (this runs once, then stays fast)...")
    photos = []
    for p in db.photos(movies=False):
        if p.path is None:  # not downloaded locally (iCloud "Optimize Mac Storage")
            continue
        if p.screenshot or p.screen_recording or p.hidden:
            continue

        # Prefer the edited render so crops/rotations/adjustments are respected.
        path = p.path_edited or p.path

        try:
            size_bytes = os.path.getsize(path)
        except OSError:
            size_bytes = None

        location = None
        try:
            if p.place:
                location = p.place.name
        except Exception:
            pass

        photos.append(
            PhotoRecord(
                path=path,
                original_filename=p.original_filename,
                date=p.date.strftime("%Y-%m-%d") if p.date else None,
                persons=p.persons or [],
                title=p.title or None,
                size_bytes=size_bytes,
                location=location,
            )
        )

    cache = {
        "version": CACHE_VERSION,
        "library_path": db.library_path,
        "db_mtime": _db_mtime(db.library_path),
        "photos": photos,
    }
    # Write atomically: a run interrupted by sleep or a kill mustn't leave a
    # truncated cache behind.
    tmp = CACHE_FILE.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        pickle.dump(cache, f)
    tmp.replace(CACHE_FILE)
    print(f"Cached {len(photos)} local photos.")
    return cache


def get_photos(force_refresh: bool = False) -> list:
    """
    Return a list of PhotoRecord objects, using the on-disk cache when possible.
    Rebuilds the cache if it is missing, stale, or force_refresh is True.
    """
    if not force_refresh:
        cache = _load_cache()
        if cache:
            return cache["photos"]

    # Cache miss — load osxphotos, build cache
    try:
        db = osxphotos.PhotosDB()
    except Exception as e:
        print(f"Error: Could not open Photos library: {e}", file=sys.stderr)
        if sys.stdin.isatty():
            who = "this terminal app"
        else:  # launchd: TCC checks the interpreter binary itself
            who = f"the Python interpreter at {os.path.realpath(sys.executable)}"
        print(
            f"Make sure {who} has Full Disk Access enabled in\n"
            "System Settings → Privacy & Security → Full Disk Access.\n"
            "For scheduled runs, see: python setup_schedule.py install",
            file=sys.stderr,
        )
        sys.exit(1)

    cache = _build_and_save_cache(db)
    return cache["photos"]


# ---------------------------------------------------------------------------
# Selection logic
# ---------------------------------------------------------------------------


def list_persons(photos: list) -> None:
    """Print all named persons and their photo counts."""
    counts: dict = {}
    for p in photos:
        for name in p.persons:
            counts[name] = counts.get(name, 0) + 1

    if not counts:
        print("No named persons found in the Photos library.")
        return

    print(f"{'Person':<40} {'Photos':>6}")
    print("-" * 48)
    for name, count in sorted(counts.items(), key=lambda x: x[0].lower()):
        print(f"{name:<40} {count:>6}")


def resolve_person(photos: list, person: str) -> Optional[str]:
    """
    Return the library's canonical spelling of `person` (case-insensitive match),
    or None if nobody by that name is tagged. Prints suggestions on a miss.
    """
    known: dict = {}
    for p in photos:
        for name in p.persons:
            known.setdefault(name.lower(), name)

    canonical = known.get(person.lower())
    if canonical is None:
        print(f"Error: No person named '{person}' found in the library.", file=sys.stderr)
        close = sorted(n for n in known.values() if person.lower() in n.lower())
        if close:
            print(f"Did you mean one of: {', '.join(close)}?", file=sys.stderr)
    return canonical


def select_photo(photos: list, person: Optional[str] = None) -> Optional[PhotoRecord]:
    """
    Select a random photo from the cached photo list.

    Args:
        photos: Full list of PhotoRecord objects.
        person: Person name to filter by, or None to use the entire library.

    Returns:
        A PhotoRecord, or None if no eligible photos were found.
    """
    if person:
        canonical = resolve_person(photos, person)
        if canonical is None:
            return None
        pool = [p for p in photos if canonical in p.persons]
        label = f"'{canonical}'"
    else:
        pool = photos
        label = "entire library"

    if not pool:
        print(f"No locally available photos found for {label}.", file=sys.stderr)
        return None

    chosen = random.choice(pool)
    print(f"Selected 1 of {len(pool)} eligible photos from {label}.")
    return chosen


def _matches_on_this_day(photo_date: date_type, today: date_type) -> bool:
    if photo_date.year >= today.year:
        return False
    if (photo_date.month, photo_date.day) == (today.month, today.day):
        return True
    # Leap-day photos would otherwise only surface once every four years:
    # show them on Feb 28 in non-leap years.
    return (
        (photo_date.month, photo_date.day) == (2, 29)
        and (today.month, today.day) == (2, 28)
        and not calendar.isleap(today.year)
    )


def select_on_this_day(
    photos: list,
    person: Optional[str] = None,
    exclude: Optional[PhotoRecord] = None,
) -> Optional[PhotoRecord]:
    """
    Select a random photo taken on today's month and day in a previous year.

    Args:
        photos: Full list of PhotoRecord objects.
        person: Only consider photos of this person. If the person isn't found
            in the library, returns None (never falls back to other people).
            When None, photos with any tagged person are preferred.
        exclude: A photo to leave out (e.g. the one already chosen at random).

    Returns:
        A PhotoRecord, or None if no matching photos exist.
    """
    today = date_type.today()

    if person:
        canonical = resolve_person(photos, person)
        if canonical is None:
            return None
        photos = [p for p in photos if canonical in p.persons]

    candidates = []
    for p in photos:
        if not p.date or p is exclude:
            continue
        try:
            d = datetime.strptime(p.date, "%Y-%m-%d").date()
        except ValueError:
            continue
        if _matches_on_this_day(d, today):
            candidates.append(p)

    if not person:
        # Prefer photos of people; fall back to untagged only if that's all there is.
        candidates = [p for p in candidates if p.persons] or candidates

    return random.choice(candidates) if candidates else None


def print_photo_info(photo: PhotoRecord) -> None:
    """Print a summary of the selected photo."""
    print(f"  Path:     {photo.path}")
    print(f"  Filename: {photo.original_filename}")
    print(f"  Date:     {photo.date or 'unknown'}")
    if photo.location:
        print(f"  Location: {photo.location}")
    if photo.size_bytes is not None:
        print(f"  Size:     {photo.size_bytes / (1024 * 1024):.1f} MB")
    if photo.persons:
        print(f"  Persons:  {', '.join(photo.persons)}")
    if photo.title:
        print(f"  Title:    {photo.title}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Select a random photo from your Mac Photos library."
    )
    parser.add_argument(
        "person",
        nargs="?",
        metavar="PERSON_NAME",
        help="Name of the person to filter by (optional). Use quotes for full names.",
    )
    parser.add_argument(
        "--list-persons",
        action="store_true",
        help="List all named persons in the library and exit.",
    )
    parser.add_argument(
        "--refresh-cache",
        action="store_true",
        help="Force a rebuild of the photo cache, then exit.",
    )
    args = parser.parse_args()

    photos = get_photos(force_refresh=args.refresh_cache)

    if args.refresh_cache:
        print("Cache refreshed.")
        return

    if args.list_persons:
        list_persons(photos)
        return

    photo = select_photo(photos, person=args.person)
    if photo:
        print_photo_info(photo)


if __name__ == "__main__":
    main()
