"""
html_report_renderer.py — Render structured report data to HTML.

Extracted from html_report.py; the orchestrator imports from here.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Dict

from .ogp_generator import render as _ogp_render
from . import trend_tracker
from . import dedup as _dedup
from . import report_dashboard as _dash
from .claim_evidence import render_evidence, require_valid_evidence
from .model_facts import summary_covers_metrics
from .reviewed_summaries import apply_reviewed_summary, load_reviewed_summaries
from .publication_status import with_publication_status

TEMPLATE_PATH = Path(__file__).parent / "report_template.html"


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _esc(text: str) -> str:
    """HTML escape."""
    return (
        (text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _cat_class(cat: str) -> str:
    c = cat.lower()
    if "model" in c:
        return "c-model"
    if "business" in c or "biz" in c:
        return "c-biz"
    if "product" in c:
        return "c-product"
    if "research" in c:
        return "c-research"
    if "hardware" in c or "hw" in c:
        return "c-hw"
    return "c-other"


def _score_class(score: int) -> str:
    if score >= 85:
        return "s-s"
    if score >= 70:
        return "s-a"
    if score >= 50:
        return "s-b"
    return "s-c"


def _label_class(label: str) -> str:
    l = (label or "").strip().lower()
    if l.startswith("fact"):
        return "lbl-fact"
    if l.startswith("claim"):
        return "lbl-claim"
    if l.startswith("rumor") or l.startswith("rumour"):
        return "lbl-rumor"
    return ""


def _render_top3(headlines: List[Dict], themes: List[str]) -> str:
    if not headlines:
        return ""
    # Best item per theme first, so three same-story rows cannot fill the slot.
    ranked = sorted(enumerate(headlines, 1), key=lambda p: p[1].get("score", 0), reverse=True)
    top, seen = [], set()
    for n, h in ranked:
        if themes[n - 1] not in seen:
            top.append((n, h))
            seen.add(themes[n - 1])
    top = (top + [p for p in ranked if p not in top])[:3]
    cards = []
    for i, (n, h) in enumerate(top, 1):
        title = _esc(h.get("title", ""))
        tldr = h.get("tldr") or h.get("summary", "")
        tldr_short = tldr[:90] + ("…" if len(tldr) > 90 else "")
        score = h.get("score", 0)
        source = _esc(h.get("source", ""))
        cat = _esc(_dash.theme_label(themes[n - 1]))
        cards.append(
            f"""<a class="top3-card" href="#sig-{n:02d}">
  <div class="top3-rank">{i:02d}</div>
  <div class="top3-title">{title}</div>
  <div class="top3-tldr">{_esc(tldr_short)}</div>
  <div class="top3-foot">
    <span class="top3-score">{score}</span>
    <span>·</span><span>{cat}</span>
    <span>·</span><span>{source}</span>
  </div>
</a>"""
        )
    return f"""<section class="top3" id="top3">
  <div class="top3-h">まず読む3本 <small>テーマ別の最上位</small></div>
  <div class="top3-grid">
    {"".join(cards)}
  </div>
</section>"""


def _render_news_row(rank: int, item: Dict, trend: str = None, theme: str = None) -> str:
    score = item.get("score", 0)
    cat = item.get("category", "")
    label = item.get("evidence_label") or (item.get("evidence", {}) or {}).get("evidence_label", "")
    label_html = ""
    if label:
        cls = _label_class(label)
        if cls:
            label_html = f'<span class="row-label {cls}">{_esc(label[:6])}</span>'

    trend_html = ""
    if trend == "new":
        trend_html = '<span class="row-trend trend-new">🆕 NEW</span>'
    elif trend == "continuing":
        trend_html = '<span class="row-trend trend-cont">🔁 継続</span>'

    tldr = item.get("tldr") or ""
    if not tldr and item.get("summary"):
        s = item["summary"]
        m = re.split(r"[。！？.!?]\s*", s, maxsplit=1)
        tldr = (m[0] if m else s).strip()[:90]
    tldr_html = f'<div class="row-tldr">{_esc(tldr)}</div>' if tldr else ""
    correction_note = item.get("correction_note", "")
    correction_html = (
        f'<div class="d-correction">訂正: {_esc(correction_note)}</div>'
        if correction_note else ""
    )
    claim_evidence_html = render_evidence(item.get("claim_evidence"), subject=item)

    ev_rows = ""
    has_ev = any(
        [item.get("metrics"), item.get("competitors"), item.get("impact"), item.get("actionable")]
    )
    if has_ev:
        if item.get("metrics"):
            ev_rows += f'<div class="d-ev-r"><span class="d-ev-k">DATA</span><span class="d-ev-v">{_esc("; ".join(item["metrics"]))}</span></div>'
        if item.get("competitors"):
            ev_rows += f'<div class="d-ev-r"><span class="d-ev-k">VS</span><span class="d-ev-v">{_esc(", ".join(item["competitors"]))}</span></div>'
        if item.get("impact"):
            ev_rows += f'<div class="d-ev-r"><span class="d-ev-k">IMPACT</span><span class="d-ev-v">{_esc(item["impact"])}</span></div>'
        if item.get("actionable"):
            ev_rows += f'<div class="d-ev-r"><span class="d-ev-k">ACTION</span><span class="d-ev-v"><code>{_esc(item["actionable"])}</code></span></div>'

    points_html = ""
    if item.get("points"):
        lis = "".join(f"<li>{_esc(p.lstrip('・- '))}</li>" for p in item["points"][:5])
        points_html = f'<ul class="d-points">{lis}</ul>'

    url_html = ""
    if item.get("url"):
        short = item["url"].replace("https://", "").replace("http://", "")[:70]
        url_html = f'<div class="d-url"><a href="{_esc(item["url"])}" target="_blank">{_esc(short)}</a></div>'

    row_attrs = f' id="sig-{rank:02d}" data-theme="{theme}"' if theme else ""
    theme_html = f'<span class="row-theme t-{theme}">{_esc(_dash.theme_label(theme))}</span>' if theme else ""
    return f"""<div class="row"{row_attrs}>
  <div class="row-head">
    <span class="row-n">{rank:02d}</span>
    <span class="row-title">{_esc(item.get("title",""))}</span>
    {theme_html}
    {trend_html}
    {label_html}
    <span class="row-cat {_cat_class(cat)}">{_esc(cat)}</span>
    <span class="row-src">{_esc(item.get("source",""))}</span>
    <span class="row-score {_score_class(score)}">{score}</span>
    <span class="row-arr">&#9660;</span>
  </div>
  {tldr_html}
  {claim_evidence_html}
  <div class="row-detail">
    <div class="d-summary">{_esc(item.get("summary",""))}</div>
    {correction_html}
    {points_html}
    {f'<div class="d-ev">{ev_rows}</div>' if ev_rows else ""}
    {url_html}
  </div>
</div>"""


def _render_github_row(rank: int, item: Dict) -> str:
    stats = " / ".join(item.get("metrics", []))
    return f"""<div class="gh">
  <span class="gh-n">{rank:02d}</span>
  <div class="gh-info">
    <div class="gh-name"><a href="{_esc(item.get('url',''))}" target="_blank">{_esc(item.get("title",""))}</a></div>
    <div class="gh-desc">{_esc(item.get("summary",""))}</div>
    {f'<span class="gh-cmd">{_esc(item.get("actionable",""))}</span>' if item.get("actionable") else ""}
  </div>
  <span class="gh-stars">{_esc(stats)}</span>
</div>"""


def _render_model_row(rank: int, item: Dict) -> str:
    metrics = "" if summary_covers_metrics(item) else " / ".join(item.get("metrics", []))
    return f"""<div class="mdl">
  <span class="gh-n">{rank:02d}</span>
  <div class="gh-info">
    <div class="gh-name"><a href="{_esc(item.get('url',''))}" target="_blank">{_esc(item.get("title",""))}</a></div>
    <div class="gh-desc mdl-summary">{_esc(item.get("summary", ""))}</div>
    {f'<div class="gh-desc">{_esc(metrics)}</div>' if metrics else ""}
    {f'<span class="gh-cmd">{_esc(item.get("actionable",""))}</span>' if item.get("actionable") else ""}
  </div>
</div>"""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_html(data: Dict, archive_dir: Path, default_og_image: str, canonical_url: str | None = None) -> tuple:
    """Generate HTML from template + data.  Returns (html_str, report_data_dict)."""
    from .html_report_parser import build_report_data

    generated = datetime.now(timezone(timedelta(hours=9)))
    report_date = data["date"] or generated.date().isoformat()
    headlines = data["headlines"]
    funding = data["funding"]
    # Filter GitHub section to only include github.com URLs
    github = [g for g in data["github"] if "github.com" in g.get("url", "")]
    models = data["models"]

    for items in (headlines, funding, github, models):
        for item in items:
            if item.get("claim_evidence") is not None:
                require_valid_evidence(item["claim_evidence"], item)

    # Defensive cross-section dedup
    headlines, funding, models, github = _dedup.dedup_across_sections(
        headlines=headlines, funding=funding, models=models, github=github,
    )

    # Keep dedup/ranking based on source records, then share the same reviewed
    # wording between visible rows, Top 3 cards and both JSON report mirrors.
    reviewed_summaries = load_reviewed_summaries()
    headlines, funding, github, models = (
        [apply_reviewed_summary(item, reviewed_summaries) for item in items]
        for items in (headlines, funding, github, models)
    )

    themes = [_dash.classify_theme(item) for item in headlines]

    total = len(headlines) + len(funding) + len(github) + len(models)
    high_score = len([h for h in headlines if h.get("score", 0) >= 80])
    categories: Dict[str, int] = {}
    for h in headlines:
        cat = h.get("category", "Other")
        categories[cat] = categories.get(cat, 0) + 1

    # Trend tag classification (new vs continuing)
    trend_map = trend_tracker.classify(
        [h.get("title", "") for h in headlines],
        today_iso=report_date,
    )

    dashboard = _dash.build_dashboard(
        report_date, headlines, themes, trend_map, tools_count=len(github) + len(models),
    )

    # Read template
    edition = data.get("edition")
    model = data.get("model")
    template = with_publication_status(TEMPLATE_PATH.read_text(encoding="utf-8"),
                                       "/presentations/auto_daily_report.html", generated, edition)

    now = generated.strftime("%Y-%m-%d %H:%M JST")

    cat_tags = _dash.render_theme_tags(dashboard)

    headlines_html = "\n".join(
        _render_news_row(i, item, trend=trend_map.get(item.get("title", "")), theme=themes[i - 1])
        for i, item in enumerate(headlines, 1)
    )
    funding_html = "\n".join(_render_news_row(i, item) for i, item in enumerate(funding, 1))
    github_html = "\n".join(_render_github_row(i, item) for i, item in enumerate(github, 1))
    models_html = "\n".join(_render_model_row(i, item) for i, item in enumerate(models, 1))

    funding_section = (
        f"""<section class="sec" id="funding">
    <div class="sec-actions">
      <div class="sec-h"><em>&#9650;</em> マーケット・資金動向</div>
      <button class="expand-btn" data-target="funding">すべて開く</button>
    </div>
    {funding_html}
  </section>"""
        if funding
        else ""
    )

    github_section = (
        f"""<section class="sec" id="github">
    <div class="sec-h"><em>&#9679;</em> GitHub トレンド</div>
    {github_html}
  </section>"""
        if github
        else ""
    )

    models_section = (
        f"""<section class="sec" id="models">
    <div class="sec-h"><em>&#9670;</em> 注目モデル</div>
    {models_html}
  </section>"""
        if models
        else ""
    )

    top3_html = _render_top3(headlines, themes)
    report_data = build_report_data(
        report_date, headlines, funding, github, models, categories, total
    )
    report_data["dashboard"] = dashboard
    # Strip heavy content from the in-page script — only chart-relevant fields.
    chart_payload = {
        "date": report_data["date"],
        "total": report_data["total"],
        "categories": report_data["categories"],
        "score_buckets": report_data["score_buckets"],
        "trend": report_data["trend"],
        "dashboard": dashboard,
    }
    if edition is not None:
        report_data.update(edition=edition, model=model)
        chart_payload.update(edition=edition, model=model)

    outlets = dict.fromkeys(item["source"] for group in (headlines, funding, github, models)
                            for item in group if item.get("source"))
    credits = "出典　" + " / ".join(_esc(source) for source in outlets) if outlets else ""
    if edition and model:
        model_label = "追加分の要約モデル" if edition == "extended" else "要約モデル"
        credits += f"<br>{model_label}　{_esc(model)}"

    # Replace placeholders in template
    html = template
    if not canonical_url:
        canonical_url = "https://visionhub.jp/presentations/auto_daily_report.html"
    html = html.replace("{{CANONICAL_URL}}", canonical_url)
    html = html.replace("{{REPORT_DATE}}", _esc(report_date))
    html = html.replace("{{TOTAL}}", str(total))
    html = html.replace("{{HIGH}}", str(high_score))
    html = html.replace("{{GH_COUNT}}", str(len(github)))
    html = html.replace("{{MDL_COUNT}}", str(len(models)))
    html = html.replace("{{CAT_TAGS}}", cat_tags)
    html = html.replace("{{HEADLINES}}", headlines_html)
    html = html.replace("{{NOW}}", now)
    html = html.replace("{{REPORT_CREDITS}}", credits)
    html = html.replace("{{NAV_FUNDING}}", '<a href="#funding">マーケット</a>' if funding else "")
    html = html.replace("{{NAV_GITHUB}}", '<a href="#github">GitHub</a>' if github else "")
    html = html.replace("{{NAV_MODELS}}", '<a href="#models">モデル</a>' if models else "")
    html = html.replace("{{FUNDING_SECTION}}", funding_section)
    html = html.replace("{{GITHUB_SECTION}}", github_section)
    html = html.replace("{{MODELS_SECTION}}", models_section)
    html = html.replace("{{TOP3_SECTION}}", top3_html)
    html = html.replace("{{HL_COUNT}}", str(len(headlines)))
    watch = None if edition == "basic" else _dash.load_watch(report_date)
    html = html.replace("{{NAV_WATCH}}", '<a href="#model-watch">モデル監視</a>' if watch else "")
    html = html.replace("{{DASHBOARD}}", _dash.render_dashboard(dashboard, watch))
    html = html.replace("{{BRIEF}}", _esc(_dash.brief_sentence(dashboard, watch)))
    html = html.replace(
        "{{REPORT_DATA_JSON}}",
        json.dumps(chart_payload, ensure_ascii=False).replace("</", "<\\/"),
    )
    # OGP image: per-day file if present, else default.
    og_filename = f"og/{report_date.replace('-', '_')}.png"
    og_path = archive_dir / og_filename
    if og_path.exists():
        html = html.replace(
            "{{OG_IMAGE}}",
            f"https://visionhub.jp/presentations/daily_reports/{og_filename}",
        )
    else:
        html = html.replace("{{OG_IMAGE}}", default_og_image)

    return html, report_data

