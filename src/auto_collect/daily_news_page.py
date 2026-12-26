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
from .quality import public_quality, narrative_title
from .editorial import can_feature
from .editorial_markup import SELECTION_NOTE, story_attributes, story_badge, story_details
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
    # Keep a dated article and its digest in the same edition.
    stamp = date.fromisoformat(report_date).strftime("%Y_%m_%d")
    html = html.replace('href="/presentations/auto_daily_report.html"',
                        f'href="/presentations/daily_reports/auto_daily_report_{stamp}.html"')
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
            **{k: a[k] for k in ("editorial", "copy_check") if a.get(k)},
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


def _render_news_card(item: Dict, coverage=(), *, require_editorial=False) -> str:
    title = _esc(item["title"])
    url = _esc(item["url"])
    cat = _esc(item["category"])
    source = _esc(item["source"])
    score = item["score"]
    summary = _esc(item.get("summary") or "")
    correction_note = _esc(item.get("correction_note", ""))
    claim_evidence_html = render_evidence(item.get("claim_evidence"), subject=item)
    tldr = _esc(item.get("tldr") or "")
    if summary.startswith(tldr):
        tldr = ""
    label = item.get("evidence_label", "")
    label_html = (
        f'<span class="label-pill {_label_class(label)}">{_esc(label)}</span>'
        if label else ""
    )
    feature = can_feature(item, require_editorial=require_editorial) and narrative_title(item)
    high_class = " high" if score >= 80 and feature else ""
    score_class = " s" if high_class else ""
    score_html = f'<span class="score{score_class}">重要度 {score}</span>' if feature else ""
    title_html = f'<a href="{url}" target="_blank" rel="noopener">{title}</a>' if url else title
    open_link = f'<a class="open" href="{url}" target="_blank" rel="noopener">開く ↗</a>' if url else ""
    search_text = (item["title"] + " " + (item.get("summary") or "") + " " + source).lower()
    reports = []
    listed_urls = {item.get("url"), *(ref["url"] for ref in coverage)}
    for ref in coverage:
        search_text += " " + " ".join(str(ref.get(k) or "") for k in ("title", "summary", "source")).lower()
        reports.append(
            f'<div class="secondary-coverage"><p class="source">{_esc(ref["source"])} {story_badge(ref)}</p>'
            f'<h3 class="card-title"><a href="{_esc(ref["url"])}" target="_blank" rel="noopener noreferrer">'
            f'{_esc(ref["title"])}</a></h3><p class="card-body">{_esc(ref["summary"])}</p>'
            + (f'<p class="card-correction">訂正: {_esc(ref["correction_note"])}</p>' if ref.get("correction_note") else "")
            + render_evidence(ref.get("claim_evidence"), subject=ref)
            + story_details(ref, listed_urls=listed_urls) + '</div>')
    related = (f'<details class="story-notes"><summary>同じ発表を扱ったほかの記事（{len(reports)}件）</summary>'
               + "".join(reports) + "</details>") if reports else ""

    return f'''<article class="card{high_class}" data-cat="{cat}" data-search="{_esc(search_text)}"{story_attributes(item)}>
  <div class="card-meta">
    <span class="cat-pill">{cat}</span>
    <span class="source">{source}</span>
    {story_badge(item)}
    {score_html}
  </div>
  <h2 class="card-title">{title_html}</h2>
  {f'<div class="card-tldr">{tldr}</div>' if tldr else ''}
  {f'<div class="card-body">{summary}</div>' if summary else ''}
  {f'<div class="card-correction">訂正: {correction_note}</div>' if correction_note else ''}
  {claim_evidence_html}
  {story_details(item, listed_urls=listed_urls)}
  {related}
  <div class="card-foot">
    {label_html}
    {open_link}
  </div>
</article>'''


def _render_x_card(item: Dict) -> str:
    title = _esc(item["title"])
    body = _esc(item.get("body") or "")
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


def _render_timeline(items: List[Dict], coverage=None) -> str:
    cards = []
    reviewed = any("editorial" in item for item in items)
    groups = {"ニュース": [], "GitHub・Hugging Faceのトレンド": [], "X投稿": []}
    for item in items:
        key = "X投稿" if item["type"] == "x" else "ニュース" if narrative_title(item) else "GitHub・Hugging Faceのトレンド"
        groups[key].append(item)
    for name, group in groups.items():
        if not group:
            continue
        heading = f'<h2 class="timeline-heading">{name}</h2>' if len(group) != len(items) or name != "ニュース" else ""
        entries = "".join(_render_x_card(it) if it["type"] == "x" else
                          _render_news_card(it, (coverage or {}).get((it.get("editorial") or {}).get("story_id"), []),
                                            require_editorial=reviewed)
                          for it in group)
        cards.append(f'<section class="timeline-group">{heading}{entries}</section>')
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


def timeline_data(timeline: list[dict], today: date, generated: datetime) -> dict:
    """Use the same section order and counters for a live run and a corrected archive."""
    timeline = sorted(timeline, key=lambda i: i.get("bookmark_date", ""), reverse=True)
    reviewed = any("editorial" in item for item in timeline)
    timeline.sort(key=lambda i: (2 if i["type"] == "x" else 1 if not narrative_title(i) else 0,
                                 not can_feature(i, require_editorial=reviewed), -int(i.get("score", 0) or 0)))
    x_count = sum(i["type"] == "x" for i in timeline)
    return {
        "date": today.isoformat(), "generated_iso": generated.isoformat(),
        "total": len(timeline), "news_count": len(timeline) - x_count, "x_count": x_count,
        "high_count": sum(i["type"] == "news" and narrative_title(i) and can_feature(i, require_editorial=reviewed)
                          and i.get("score", 0) >= 80 for i in timeline),
        "categories": dict(Counter(i["category"] for i in timeline)),
        "sources": dict(Counter(i["source"] for i in timeline if i.get("source")).most_common()),
        "items": timeline,
    }


def generate_daily_news(
    today: date,
    articles: List[Dict],
    github_articles: Optional[List[Dict]] = None,
    benchmark_articles: Optional[List[Dict]] = None,
    funding_articles: Optional[List[Dict]] = None,
    x_articles: Optional[List[Dict]] = None,
    quality: Optional[Dict] = None,
    x_authoritative: bool = False,
    generated_at: Optional[datetime] = None,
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

    report_date = today.isoformat()
    generated = generated_at or datetime.now(timezone(timedelta(hours=9)))
    report_data = timeline_data(timeline, today, generated)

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

    html_out = render_daily_page(report_data)
    out_path = DAILY_NEWS_DIR / "index.html"
    out_path.write_text(html_out, encoding="utf-8", newline="\n")
    logger.info(f"[daily-news] written: {out_path}")
    existing_path.write_text(json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
    archive_path = ARCHIVE_DIR / f"{report_date}.html"
    archive_path.write_text(archive_page_html(html_out, report_date), encoding="utf-8", newline="\n")
    logger.info(f"[daily-news] archive: {archive_path}")
    return out_path


def _chart_counts(counts) -> str:
    """The accessible list also supplies the values for the optional JS charts."""
    return "".join(f'<div><dt>{_esc(name)}</dt><dd>{count}</dd></div>'
                   for name, count in Counter(counts).most_common())


def render_daily_page(report_data: dict) -> str:
    """Re-render retained editions without changing dates or re-reading bookmarks."""
    report_date = report_data["date"]
    generated = datetime.fromisoformat(report_data["generated_iso"])
    inventory = report_data["items"]
    timeline, coverage = [], {}
    for item in inventory:
        e = item.get("editorial") or {}
        if e.get("story_id") and "same_day_duplicate" in e.get("issues", []):
            coverage.setdefault(e["story_id"], []).append(item)
        else:
            timeline.append(item)
    total, news_count, x_count = (report_data[k] for k in ("total", "news_count", "x_count"))
    high_count, category_counts = report_data["high_count"], report_data["categories"]
    source_counts = Counter(item.get("source") or "出典未記載" for item in timeline)
    template = with_publication_status(TEMPLATE_PATH.read_text(encoding="utf-8"),
                                       "/daily-news/", generated, report_data.get("edition"))
    lead = "AIニュースと運営者が選んだX投稿" if x_count else "AIニュース"
    lead += "を出典と日本語の要約付きで掲載しています。"
    if coverage:
        lead += f"同じ発表を扱う記事{total-len(timeline)}件は、関連記事としてまとめました。"
        category_counts = Counter(i["category"] for i in timeline)
    breakdown = f" (X {x_count}件 / 記事 {news_count}件)" if x_count else ""
    if x_count:
        distribution = (("記事", news_count), ("X投稿", x_count))
    else:
        distribution = (("情報源", len(source_counts)),)
    metrics = "".join(
        f'<div class="metric"><div class="metric-num">{count}</div><div class="metric-label">{name}</div></div>'
        for name, count in distribution
    )
    timeline_html = _render_timeline(timeline, coverage) or '<div class="empty">掲載項目はありません</div>'

    html_out = (template
                .replace("{{EDITORIAL_METHOD}}", SELECTION_NOTE if any(i.get("editorial") for i in timeline) else "")
                .replace("{{REPORT_DATE}}", report_date)
                .replace("{{TOTAL}}", str(total))
                .replace("{{VISIBLE_TOTAL}}", str(len(timeline)))
                .replace("{{FEED_LEAD}}", lead)
                .replace("{{FEED_BREAKDOWN}}", breakdown)
                .replace("{{FEED_METRICS}}", metrics)
                .replace("{{HIGH_COUNT}}", str(high_count))
                .replace("{{TAB_BUTTONS}}", _build_tab_buttons(category_counts))
                .replace("{{CATEGORY_COUNTS}}", _chart_counts(category_counts))
                .replace("{{SOURCE_COUNTS}}", _chart_counts(source_counts))
                .replace("{{TIMELINE_HTML}}", timeline_html)
                .replace("{{REPORT_DATA_JSON}}", json.dumps(report_data, ensure_ascii=False).replace("<", "\\u003c")))

    # Optional sections can leave indentation on an otherwise empty line.
    return "\n".join(line.rstrip(" \t") for line in html_out.split("\n"))
