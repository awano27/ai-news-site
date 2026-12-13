"""daily-news/index.html generator.

Builds the network-wide timeline page consumed by https://visionhub.jp/daily-news/.

Distinct from auto_daily_report (curated Top 15) — this page is the full feed:
RSS / arXiv / GitHub / HuggingFace / Hacker News articles plus the user's own
X bookmarks (read from the Obsidian vault by XBookmarksCollector).

Output:
    daily-news/index.html               (always overwritten)
    daily-news/data.json                (machine-readable mirror)
    daily-news/archive/YYYY-MM-DD.html  (dated snapshot)
"""

from __future__ import annotations

import html
import json
import logging
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from .config import PROJECT_ROOT, X_LOOKBACK_HOURS
from .publication_priority import prefer_existing
from .publication_status import with_publication_status
from .quality import public_quality
from .reviewed_summaries import apply_reviewed_summary, load_reviewed_summaries
from .content_integrity import apply_financial_integrity
from .claim_evidence import render_evidence, require_valid_evidence

logger = logging.getLogger(__name__)

DAILY_NEWS_DIR = PROJECT_ROOT / "daily-news"
ARCHIVE_DIR = DAILY_NEWS_DIR / "archive"
TEMPLATE_PATH = Path(__file__).parent / "daily_news_template.html"

LATEST_PAGE_URL = "https://visionhub.jp/daily-news/"
_CANONICAL_RE = re.compile(r'<link rel="canonical" href="[^"]*">')
_OG_URL_RE = re.compile(r'<meta property="og:url" content="[^"]*">')


def archive_page_html(html: str, report_date: str) -> str:
    """Point a dated snapshot at its own URL.

    The snapshot is a copy of the latest page, whose canonical names
    /daily-news/. Left as is, search engines fold every archive day into the
    latest page.
    """
    url = f"{LATEST_PAGE_URL}archive/{report_date}.html"
    canonical = f'<link rel="canonical" href="{url}">'
    og_url = f'<meta property="og:url" content="{url}">'
    html, og_count = _OG_URL_RE.subn(og_url, html, count=1)
    html, canonical_count = _CANONICAL_RE.subn(canonical, html, count=1)
    missing = "".join(
        tag + "\n"
        for tag, count in ((og_url, og_count), (canonical, canonical_count))
        if not count
    )
    if missing:
        html = html.replace("</head>", missing + "</head>", 1)
    return html


CATEGORY_ALIASES = {
    "AI Research": "研究",
    "AI News": "ビジネス",
    "Tech News": "ビジネス",
    "Open Source": "ツール",
    "GitHub": "ツール",
    "Benchmark": "研究",
    "Funding": "ビジネス",
    "arXiv": "研究",
    "HuggingFace": "ツール",
    "X ポスト": "X",
}

TAB_ORDER = ["記事", "X", "ツール", "研究", "ビジネス"]


def _normalize_category(raw: str) -> str:
    if not raw:
        return "その他"
    return CATEGORY_ALIASES.get(raw, raw)


def _esc(s: str) -> str:
    return html.escape(s or "", quote=True)


def _truncate(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _label_class(label: str) -> str:
    return {
        "Fact": "label-fact",
        "Claim": "label-claim",
        "Rumor": "label-rumor",
        "Curated": "label-curated",
    }.get(label or "", "")


def _flatten_news(articles: List[Dict], tag: str = "記事") -> List[Dict]:
    """Map a processor-output article into the timeline item shape."""
    out = []
    reviewed = load_reviewed_summaries() if articles else {}
    for a in articles or []:
        # A final guard also covers direct callers that did not use LLMProcessor.
        a = apply_reviewed_summary(apply_financial_integrity(a), reviewed)
        if a.get("claim_evidence") is not None:
            require_valid_evidence(a["claim_evidence"], a)
        title = a.get("title") or a.get("name") or ""
        if not title:
            continue
        url = (a.get("url")
               or (a.get("links") or {}).get("official")
               or (a.get("links") or {}).get("github") or "")
        cat_raw = a.get("category") or a.get("rss_source") or tag
        cat = _normalize_category(cat_raw)
        score = int(a.get("score", 0) or 0)
        out.append({
            "type": "news",
            "processing_status": a.get("processing_status", "unverified"),
            **({"model_metrics": a["model_metrics"]} if "model_metrics" in a else {}),
            **({"summary_model": a["summary_model"]} if a.get("summary_model") else {}),
            **({"reviewed_summary": a["reviewed_summary"]} if a.get("reviewed_summary") else {}),
            "published_at": a.get("published_at") or a.get("date") or "",
            "title": title,
            "url": url,
            "summary": a.get("summary") or a.get("description") or a.get("tagline") or "",
            "tldr": a.get("tldr") or "",
            "evidence_label": a.get("evidence_label") or "",
            "score": score,
            "category": cat,
            "category_raw": cat_raw,
            "source": a.get("source_attribution") or a.get("rss_source") or a.get("source") or "",
            "tag_group": tag,
            "date": a.get("date") or a.get("published_at") or a.get("updated_at") or "",
            "financial_claims": a.get("financial_claims") or [],
            "source_attribution": a.get("source_attribution") or "",
            "correction_note": a.get("correction_note") or "",
            "integrity_status": a.get("integrity_status") or "",
            "integrity_warning": a.get("integrity_warning") or "",
            "claim_evidence": a.get("claim_evidence"),
        })
    return out


def _flatten_x(x_articles: List[Dict]) -> List[Dict]:
    out = []
    for a in x_articles or []:
        summary = a.get("summary") or ""
        out.append({
            "type": "x",
            "processing_status": a.get("processing_status") or "unverified",
            "title": a.get("title") or a.get("name") or "",
            "url": a.get("url") or (a.get("links") or {}).get("official") or "",
            "summary": summary,
            "body": summary or a.get("description") or "",
            "tldr": a.get("tldr") or "",
            "evidence_label": a.get("evidence_label") or "Curated",
            "category": "X",
            "category_raw": "X ポスト",
            "source": a.get("rss_source") or "X",
            "author": a.get("authors") or "",
            "images": a.get("x_images") or [],
            "tweet_id": a.get("x_tweet_id") or "",
            "bookmark_date": a.get("bookmark_date") or "",
            "tag_group": "X",
            "score": int(a.get("score", 75) or 75),
        })
    return out


def _render_news_card(item: Dict) -> str:
    title = _esc(item["title"])
    url = _esc(item["url"])
    cat = _esc(item["category"])
    source = _esc(item["source"])
    score = item["score"]
    summary = _esc(_truncate(item.get("summary", ""), 240))
    correction_note = _esc(item.get("correction_note", ""))
    claim_evidence_html = render_evidence(item.get("claim_evidence"), subject=item)
    tldr = _esc(_truncate(item.get("tldr", ""), 100))
    label = item.get("evidence_label", "")
    label_html = (
        f'<span class="label-pill {_label_class(label)}">{_esc(label)}</span>'
        if label else ""
    )
    high_class = " high" if score >= 80 else ""
    score_class = " s" if score >= 80 else ""
    title_html = f'<a href="{url}" target="_blank" rel="noopener">{title}</a>' if url else title
    open_link = f'<a class="open" href="{url}" target="_blank" rel="noopener">開く ↗</a>' if url else ""
    search_text = (item["title"] + " " + (item.get("summary") or "") + " " + source).lower()

    return f'''<article class="card{high_class}" data-cat="{cat}" data-search="{_esc(search_text)}">
  <div class="card-meta">
    <span class="cat-pill">{cat}</span>
    <span class="source">{source}</span>
    <span class="score{score_class}">score {score}</span>
  </div>
  <h2 class="card-title">{title_html}</h2>
  {f'<div class="card-tldr">{tldr}</div>' if tldr else ''}
  {f'<div class="card-body">{summary}</div>' if summary else ''}
  {f'<div class="card-correction">訂正: {correction_note}</div>' if correction_note else ''}
  {claim_evidence_html}
  <div class="card-foot">
    {label_html}
    {open_link}
  </div>
</article>'''


def _render_x_card(item: Dict) -> str:
    title = _esc(item["title"])
    body = _esc(_truncate(item.get("body", ""), 600))
    author = _esc(item.get("author", ""))
    url = _esc(item["url"])
    images = item.get("images") or []
    images_html = ""
    if images:
        imgs = "".join(
            f'<img src="{_esc(u)}" alt="" loading="lazy">'
            for u in images[:4] if u
        )
        images_html = f'<div class="x-images">{imgs}</div>'
    title_html = f'<a href="{url}" target="_blank" rel="noopener">{title}</a>' if url else title
    open_link = f'<a class="open" href="{url}" target="_blank" rel="noopener">X で開く ↗</a>' if url else ""
    search_text = (item["title"] + " " + (item.get("body") or "") + " " + author).lower()

    return f'''<article class="card x-post" data-cat="X" data-search="{_esc(search_text)}">
  <div class="card-meta">
    <span class="x-pill">X</span>
    <span class="source">{author}</span>
  </div>
  <h2 class="card-title">{title_html}</h2>
  <div class="card-body">{body}</div>
  {images_html}
  <div class="card-foot">
    <span class="label-pill label-curated">Curated</span>
    {open_link}
  </div>
</article>'''


def _build_tab_buttons(category_counts: Dict[str, int]) -> str:
    """Render category tab buttons in TAB_ORDER, then any leftover."""
    seen = set()
    btns = []
    for cat in TAB_ORDER:
        if cat in category_counts:
            btns.append(
                f'<button class="tab" data-cat="{_esc(cat)}">{_esc(cat)} '
                f'<span class="tab-count">{category_counts[cat]}</span></button>'
            )
            seen.add(cat)
    for cat, n in sorted(category_counts.items(), key=lambda e: -e[1]):
        if cat in seen:
            continue
        btns.append(
            f'<button class="tab" data-cat="{_esc(cat)}">{_esc(cat)} '
            f'<span class="tab-count">{n}</span></button>'
        )
    return "\n      ".join(btns)


def _render_timeline(items: List[Dict]) -> str:
    cards = []
    for it in items:
        cards.append(_render_x_card(it) if it["type"] == "x" else _render_news_card(it))
    return "\n".join(cards)


def log_publication_window_drops(target_logger, *, news_dropped: int, x_dropped: int, cutoff: date, source: str = "Main") -> None:
    """Record date-window drops separately. X removals are a warning."""
    if not news_dropped and not x_dropped:
        return
    target_logger.info(
        "[%s] Date window: left out %d news items and %d X posts older than %s",
        source, news_dropped, x_dropped, cutoff.isoformat(),
    )
    if x_dropped:
        target_logger.warning(
            "[%s] Date window removed %d X posts; collection already limits bookmarks to %s hours",
            source, x_dropped, X_LOOKBACK_HOURS,
        )


def within_publication_window(article: Dict, today: date, *, x: bool = False) -> bool:
    """Whether generate_daily_news would keep this article for `today`.

    News older than yesterday is left out before the quality gate. Those rows
    are not quality exclusions and do not enter the 20% ratio. X bookmarks are
    already limited by X_LOOKBACK_HOURS at collection, so this window does not
    drop them again. A row the flattener skips for a missing title stays
    eligible so the gate can record that failure.
    """
    flattened = _flatten_x([article]) if x else _flatten_news([article])
    if not flattened:
        return True
    return _is_recent(flattened[0], today)


def _is_recent(item: Dict, today: date) -> bool:
    """Allow news from today or yesterday; block news 2+ days old.

    The 7:00 JST daily job collects articles published the previous day,
    so yesterday's date is intentional content — only older dates are stale.
    X posts skip this cutoff. XBookmarksCollector already keeps bookmarks
    inside X_LOOKBACK_HOURS, and a 02:49 run can legally hold posts whose
    bookmark_date is two calendar days back.
    """
    if item.get("type") == "x":
        return True
    cutoff = today - timedelta(days=1)
    for key in ("bookmark_date", "date"):
        val = item.get(key, "")
        if not val:
            continue
        try:
            stamp = str(val)
            if len(stamp) > 10:
                published = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                if published.tzinfo:
                    published = published.astimezone(timezone(timedelta(hours=9)))
                day = published.date()
            else:
                day = date.fromisoformat(stamp)
            return cutoff <= day <= today
        except ValueError:
            continue
    return True


def generate_daily_news(
    today: date,
    articles: List[Dict],
    github_articles: Optional[List[Dict]] = None,
    benchmark_articles: Optional[List[Dict]] = None,
    funding_articles: Optional[List[Dict]] = None,
    x_articles: Optional[List[Dict]] = None,
    quality: Optional[Dict] = None,
    x_authoritative: bool = False,
) -> Optional[Path]:
    """Build daily-news/index.html from collector output."""
    DAILY_NEWS_DIR.mkdir(parents=True, exist_ok=True)
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

    timeline: List[Dict] = []
    timeline.extend(_flatten_news(articles, tag="記事"))
    timeline.extend(_flatten_news(github_articles or [], tag="ツール"))
    timeline.extend(_flatten_news(benchmark_articles or [], tag="研究"))
    timeline.extend(_flatten_news(funding_articles or [], tag="ビジネス"))
    timeline.extend(_flatten_x(x_articles or []))

    kept_timeline = []
    news_dropped = 0
    x_dropped = 0
    for item in timeline:
        if _is_recent(item, today):
            kept_timeline.append(item)
        elif item.get("type") == "x":
            x_dropped += 1
        else:
            news_dropped += 1
    timeline = kept_timeline
    log_publication_window_drops(
        logger, news_dropped=news_dropped, x_dropped=x_dropped,
        cutoff=today - timedelta(days=1), source="daily-news",
    )

    # Sort by date desc first (stable), then by score desc — Python sort is
    # stable, so within each score bucket items remain in date-desc order.
    # That matters most for X bookmarks, which all share score=75.
    timeline.sort(key=lambda i: i.get("bookmark_date", ""), reverse=True)
    timeline.sort(key=lambda i: -int(i.get("score", 0) or 0))

    total = len(timeline)
    x_count = sum(1 for i in timeline if i["type"] == "x")
    news_count = total - x_count
    high_count = sum(1 for i in timeline if i.get("score", 0) >= 80)

    category_counts = Counter(i["category"] for i in timeline)
    source_counts = Counter(i["source"] for i in timeline if i.get("source"))

    report_date = today.isoformat()
    generated = datetime.now(timezone(timedelta(hours=9)))
    generated_iso = generated.isoformat()

    # Trim source chart to top-8 for legibility
    top_sources = dict(source_counts.most_common(8))

    report_data = {
        "date": report_date,
        "generated_iso": generated_iso,
        "total": total,
        "news_count": news_count,
        "x_count": x_count,
        "high_count": high_count,
        "categories": dict(category_counts),
        "sources": top_sources,
        "items": timeline,
    }

    if quality is not None:
        report_data["quality"] = public_quality(quality)
        if quality.get("edition") is not None:
            report_data["edition"] = quality["edition"]
    # True only when this run read X bookmarks and judged them. A cloud run
    # with no vault leaves the flag unset so a richer same-day bundle survives.
    if x_authoritative:
        report_data["x_authoritative"] = True

    existing_path = DAILY_NEWS_DIR / "data.json"
    if existing_path.exists():
        # Invalid existing data must fail closed rather than erase curated posts.
        existing = json.loads(existing_path.read_text(encoding="utf-8"))
        if prefer_existing(existing, report_data):
            logger.info("[daily-news] preserving newer or richer X publication")
            return DAILY_NEWS_DIR / "index.html"

    template = with_publication_status(TEMPLATE_PATH.read_text(encoding="utf-8"),
                                       "/daily-news/", generated, report_data.get("edition"))
    lead = "AIニュースと運営者が選んだX投稿" if x_count else "AIニュース"
    lead += "を出典と日本語の要約付きで掲載しています。"
    breakdown = f" (X {x_count}件 / 記事 {news_count}件)" if x_count else ""
    if x_count:
        distribution = (("記事", news_count), ("X投稿", x_count))
    else:
        distribution = (("情報源", len(source_counts)),)
    metrics = "".join(
        f'<div class="metric"><div class="metric-num">{count}</div><div class="metric-label">{name}</div></div>'
        for name, count in distribution
    )
    timeline_html = _render_timeline(timeline) or '<div class="empty">掲載項目はありません</div>'

    html_out = (template
                .replace("{{REPORT_DATE}}", report_date)
                .replace("{{TOTAL}}", str(total))
                .replace("{{FEED_LEAD}}", lead)
                .replace("{{FEED_BREAKDOWN}}", breakdown)
                .replace("{{FEED_METRICS}}", metrics)
                .replace("{{HIGH_COUNT}}", str(high_count))
                .replace("{{TAB_BUTTONS}}", _build_tab_buttons(category_counts))
                .replace("{{TIMELINE_HTML}}", timeline_html)
                .replace("{{REPORT_DATA_JSON}}", json.dumps(report_data, ensure_ascii=False).replace("<", "\\u003c")))

    out_path = DAILY_NEWS_DIR / "index.html"
    out_path.write_text(html_out, encoding="utf-8")
    logger.info(f"[daily-news] written: {out_path}")

    json_path = DAILY_NEWS_DIR / "data.json"
    json_path.write_text(json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8")

    archive_path = ARCHIVE_DIR / f"{report_date}.html"
    archive_path.write_text(archive_page_html(html_out, report_date), encoding="utf-8")
    logger.info(f"[daily-news] archive: {archive_path}")

    return out_path
