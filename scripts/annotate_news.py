#!/usr/bin/env python3
"""Connect finished editions to later updates and to checked figures.

Reads local files only. Every page is prepared and checked in memory before the
first write, so an unreadable edition or record leaves the published pages alone.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_search_index import atomic_write
from src.auto_collect.news_notes import annotate_page, as_published
from src.auto_collect.number_readings import READINGS_PATH, load_readings, render_reading
from src.auto_collect.story_threads import THREADS_PATH, load_threads, render_thread, story_href
from src.auto_collect.story_updates_page import public_threads, render_page

THREADS_JSON = "public-pages/news/story_threads.json"
THREADS_PAGE = "presentations/story-updates.html"


def _latest_date(root: Path, relative: str) -> str:
    path = root / relative
    return json.loads(path.read_text(encoding="utf-8")).get("date", "") if path.exists() else ""


def _registries(root: Path) -> list[str]:
    """Reviewed records in use. Losing one would silently strip published notes."""
    present = [name for name in (THREADS_PATH, READINGS_PATH) if (root / name).exists()]
    published = root / THREADS_JSON
    if published.exists():
        used = json.loads(published.read_text(encoding="utf-8")).get("registries", [])
        lost = sorted(set(used) - set(present))
        if lost:
            raise ValueError(f"reviewed records are missing: {', '.join(lost)}")
    return present


def build(root: Path) -> dict[Path, str]:
    registries = _registries(root)
    threads, readings = load_threads(root), load_readings(root)
    linked = threads.nodes()
    notes: dict[str, dict[str, str]] = {}
    for node in sorted(threads.items):
        note = render_thread(threads, node) if node in linked else ""
        if node.key in readings:
            note += render_reading(readings[node.key])
        page = notes.setdefault(node.day, {})
        if note:
            page[node.key] = note
    latest = {"daily-news/index.html": (_latest_date(root, "daily-news/data.json"), True),
              "presentations/auto_daily_report.html": (_latest_date(root, "presentations/auto_daily_report.json"), False)}
    pages = {}
    for day in notes:
        pages[f"daily-news/archive/{day}.html"] = (day, True)
        pages[f"presentations/daily_reports/auto_daily_report_{day.replace('-', '_')}.html"] = (day, False)
    pages.update(latest)
    outputs = {}
    for relative, (day, daily) in pages.items():
        path = root / relative
        if day not in notes or not path.exists():
            continue
        old = path.read_bytes().decode("utf-8")
        new = annotate_page(old, notes[day], daily=daily)
        if as_published(new) != as_published(old):
            raise ValueError(f"{relative}: a note changed the published text")
        outputs[path] = new
    for day, page in notes.items():
        markup = outputs.get(root / f"daily-news/archive/{day}.html", "")
        missing = [key for key, note in page.items() if note not in markup]
        if missing:
            raise ValueError(f"{day}: noted stories are missing from the archive page: {missing}")
    # The homepage reads these checked copies, so it needs neither the URL rules
    # nor the unvalidated records.
    shown = [{"date": node.day, "url": threads.items[node]["url"], "href": story_href(node, threads.items[node]["url"]),
              **{key: readings[node.key][key] for key in ("question", "publisher", "shows", "limits")}}
             for node in sorted(threads.items) if node.key in readings]
    data = {**public_threads(threads), "readings": shown, "registries": registries}
    outputs[root / THREADS_JSON] = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    outputs[root / THREADS_PAGE] = render_page(threads)
    return outputs


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--check", action="store_true", help="Report stale pages without writing")
    args = parser.parse_args(argv)
    try:
        outputs = build(args.root)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"[annotate_news] ERROR: {error}; previous pages preserved", file=sys.stderr)
        return 1
    changed = [path for path, text in outputs.items()
               if not path.exists() or path.read_bytes() != text.encode("utf-8")]
    for path in [] if args.check else changed:
        atomic_write(path, outputs[path].encode("utf-8"))
    print(f"[annotate_news] {len(changed)} of {len(outputs)} pages {'are stale' if args.check else 'updated'}")
    return 1 if args.check and changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
