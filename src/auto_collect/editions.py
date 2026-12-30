"""Rules shared by the Actions basic edition and the local enrichment run."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from scripts.build_search_index import canonical_url, valid_publication_date
from .claim_evidence import article_fingerprint
from .config import AI_TOPIC
from .editorial import History
from .publication_priority import should_publish
from .quality import article_errors


JST = timezone(timedelta(hours=9))
BASIC_MODEL = "Qwen3-4B-Q4_K_M"
MAX_BASIC_ARTICLES = 12
# Repeats fill the basic edition only up to here. From 10 inputs the 30% exclusion
# limit tolerates three rejected drafts, as with a full edition. At 6 it tolerates one.
MIN_BASIC_ARTICLES = 10
# Even the AI sections of broad technology publications can include unrelated
# reviews or business stories. Require a signal in the actual source excerpt.
_GENERAL_FEEDS = {"GIGAZINE", "MIT Tech Review", "TechCrunch AI", "The Verge AI"}


def edition_day() -> date:
    return datetime.now(JST).date()


def read_edition(root: Path) -> dict | None:
    path = root / "daily-news/data.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data.get("date"):
        raise ValueError("Missing daily edition identity")
    return data


def basic_plan(root: Path, today: date) -> bool:
    """Run before downloading the model. A late cloud job must never downgrade main."""
    return should_publish(read_edition(root), {"date": today.isoformat(), "edition": "basic"})


def _source_time(row: dict, day: date) -> datetime | None:
    stamp = row.get("published_at")
    if not valid_publication_date(stamp):
        return None
    published = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if published.tzinfo is None:
        published = published.replace(tzinfo=JST)
    published = published.astimezone(JST)
    if not day - timedelta(days=1) <= published.date() <= day:
        return None
    return published


def basic_candidates(articles: list[dict], day: date, history: History | None = None) -> list[dict]:
    """Prefer stories that no recent edition has published."""
    repeats = [row for row in articles if history and history.published(row)]
    fresh = _select([row for row in articles if row not in repeats], day)
    sources = {row["rss_source"] for row in fresh}
    needed = max(MIN_BASIC_ARTICLES - len(fresh), 2 - len(sources), 0)
    if not needed:
        return fresh
    # One busy outlet alone cannot pass the source gate. Start with the others.
    fill = sorted(_select(repeats, day), key=lambda row: row["rss_source"] in sources)[:needed]
    return fresh[:MAX_BASIC_ARTICLES - len(fill)] + fill


def _select(articles: list[dict], day: date) -> list[dict]:
    """Select bounded, dated, attributable RSS excerpts before CPU inference.

    Rotate between sources so one high-volume outlet cannot fill all the slots.
    Headline-only entries and unrelated stories from general feeds are ineligible.
    """
    sources = defaultdict(list)
    for row in articles:
        source = str(row.get("rss_source") or "").strip()
        published = _source_time(row, day)
        title = " ".join(str(row.get("name") or "").split())
        context = " ".join(str(row.get("description") or row.get("tagline") or "").split())
        if not (source and title and published and canonical_url(row.get("links", {}).get("official"))):
            continue
        if len(context) < 40 or context.casefold() == title.casefold():
            continue
        if source in _GENERAL_FEEDS and not AI_TOPIC.search(title + " " + context):
            continue
        sources[source].append((published, row))
    ordered = sorted(sources.values(), key=lambda group: min(r.get("source_rank", 99) for _, r in group))
    for group in ordered:
        group.sort(key=lambda pair: pair[0], reverse=True)
    selected = []
    seen = set()
    for position in range(max(map(len, ordered), default=0)):
        for group in ordered:
            if position >= len(group):
                continue
            row = group[position][1]
            url = canonical_url(row["links"]["official"])
            if url not in seen:
                selected.append(row)
                seen.add(url)
            if len(selected) == MAX_BASIC_ARTICLES:
                return selected
    return selected


def inherited_headlines(data: dict | None, today: date) -> list[dict]:
    """Recover each reviewed source and its Japanese copy from today's basic edition."""
    if not data or data["date"] != today.isoformat() or data.get("edition") != "basic":
        return []
    quality = data.get("quality") or {}
    items = data.get("items", [])
    if (quality.get("status") != "passed" or quality.get("edition") != "basic"
            or quality.get("provider") != "llama_cpp" or quality.get("model") != BASIC_MODEL
            or not isinstance(items, list) or len(items) < 3 or len(items) != data.get("total")
            or len(items) != quality.get("article_count")):
        raise ValueError("Invalid basic edition metadata")
    headlines = []
    for item in items:
        if (not isinstance(item, dict) or item.get("type") != "news" or item.get("processing_status") != "llm"
                or article_errors(item) or not _source_time(item, today)):
            raise ValueError("Invalid inherited headline")
        # Check the original basic edition before any new reviewed corrections
        # or re-ranking can rebind a stale check to a different summary.
        if "editorial" in item and (not isinstance(item["editorial"], dict)
                                    or item["editorial"].get("copy_hash") != article_fingerprint(item)):
            raise ValueError("Invalid inherited headline: copy changed after review")
        headlines.append({**item, "category": item.get("category_raw") or item["category"],
                          "summary_model": quality["model"]})
    return headlines
