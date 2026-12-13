"""Distinguish missing local enrichment from a failed daily publication.

The 05:53 JST basic edition intentionally has no private sources. Surface a
warning if only that edition is available, and keep the existing X streak
failure for extended and legacy pages.

A single zero day is legitimate (no bookmarks inside the 36h lookback), so only
consecutive zero days are treated as a failure.

Counting reads the archived page rather than daily-news/data.json because the
archive keeps one committed file per date. `class="x-pill"` marks exactly one
rendered X card, so its occurrence count equals that day's x_count.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path

ARCHIVE_DIR = Path("daily-news/archive")
ARCHIVE_NAME = re.compile(r"^(\d{4})-(\d{2})-(\d{2})\.html$")
X_CARD = re.compile(r'class="x-pill"')
DEFAULT_TOLERATED_ZERO_DAYS = 1
REPORT_DAYS = 7


def verified_basic(repo: Path, day: date) -> bool:
    if not (repo / "daily-news/data.json").is_file():
        return False
    if str(Path(__file__).resolve().parents[1]) not in sys.path:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from scripts.check_daily_publication import Source, verify
    source = Source(repo)
    try:
        if source.json("daily-news/data.json").get("edition") != "basic":
            return False
        verify(source, day.isoformat(), require_quality=True, require_archive=True, expected_edition="basic")
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
    return True


def archive_dates(repo: Path) -> list[date]:
    directory = repo / ARCHIVE_DIR
    if not directory.is_dir():
        return []
    dates: list[date] = []
    for path in directory.iterdir():
        match = ARCHIVE_NAME.match(path.name)
        if match and path.is_file():
            try:
                dates.append(date(*(int(part) for part in match.groups())))
            except ValueError:
                continue
    return sorted(dates)


def count_x_cards(repo: Path, day: date) -> int:
    path = repo / ARCHIVE_DIR / f"{day.isoformat()}.html"
    return len(X_CARD.findall(path.read_text(encoding="utf-8", errors="replace")))


def check(repo: Path, tolerated_zero_days: int) -> int:
    dates = archive_dates(repo)
    if not dates:
        print(f"no archived daily-news pages under {ARCHIVE_DIR}", file=sys.stderr)
        return 1

    recent = dates[-REPORT_DAYS:]
    counts = {day: count_x_cards(repo, day) for day in recent}
    for day in recent:
        print(f"{day.isoformat()} x={counts[day]}")

    window = tolerated_zero_days + 1
    if len(recent) < window:
        print(f"only {len(recent)} archived day(s); need {window} to judge a streak")
        return 0

    streak = recent[-window:]
    if any(counts[day] for day in streak):
        return 0

    days = ", ".join(day.isoformat() for day in streak)
    if verified_basic(repo, recent[-1]):
        print(f"::warning::The verified basic edition has no X bookmarks by design. "
              f"No X posts for {window} editions ({days}). Check the Windows extended edition task.")
        return 0
    print(
        f"daily-news shipped with no X posts on {window} consecutive days ({days}).\n"
        "The 08:00 JST local override is the only source of X bookmarks, so it is\n"
        "worth checking. Inspect bookmark availability, quality exclusions and the override log:\n"
        "  C:\\develop\\ai-news-site-automation\\logs\\run_daily_override.log\n"
        "A '[X] collected N bookmarks' line means collection is fine and the\n"
        "publish/git stage is at fault.",
        file=sys.stderr,
    )
    return 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument(
        "--tolerated-zero-days",
        type=int,
        default=DEFAULT_TOLERATED_ZERO_DAYS,
        help="how many consecutive X-less days are still acceptable (default: 1)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.tolerated_zero_days < 0:
        print("--tolerated-zero-days must not be negative", file=sys.stderr)
        return 2
    return check(args.repo.resolve(), args.tolerated_zero_days)


if __name__ == "__main__":
    raise SystemExit(main())
