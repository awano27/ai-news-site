"""
Generate presentations/ai_ranking_input_latest.txt from the last 30 days of
news archives.

Per-day source priority (root news/*.json stopped being written on
2026-06-14, which starved the 30-day window and broke the cron on 07-14):
  1. news/YYYY-MM-DD.json                                   (legacy schema)
  2. presentations/daily_reports/auto_daily_report_YYYY_MM_DD.html
     — parsed via the stable ".row" card markup (title / cat / src /
     score / full summary), score 0-100 mapped to stars 1-5.

The output format mirrors the markdown-like structure that
RankingReportGenerator.parse_ranking_data() expects:

  直近1ヶ月（YYYY年M月D日からYYYY年M月D日）
  集計対象日数: N

  **キー points:**
  - ...

  **ランキング概要**
  1. **NAME**: DESCRIPTION. Eng Tool: X, Biz Eff: Y, 合計: Z. BENEFITS.
  ...

  | セクター | 代表技術 | 件数 | 平均スコア | 活用例 |
  ...

Source data shape (news/YYYY-MM-DD.json):
  {
    "highlight": {title, stars, summary, sources:[{name,url}], category},
    "sections": {category: [{title, blurb, stars, source:{name,url}}, ...]}
  }
"""
from __future__ import annotations

import argparse
from bs4 import BeautifulSoup
import json
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.generators.ranking_data_parser import JST, safe_related_sources, safe_source_url
from src.auto_collect.copy_quality import check_copy, complete_sentence, text_issues
from src.auto_collect.dedup import _norm_title, canonical_url, merge_sources, same_story
from src.auto_collect.quality import narrative_title
from src.auto_collect.reviewed_summaries import (
    INDIRECT_REVIEWS, apply_reviewed_summary, load_reviewed_summaries, normalize_source_url,
)

NEWS_DIR = REPO_ROOT / "news"
DAILY_REPORT_DIR = REPO_ROOT / "presentations" / "daily_reports"
OUTPUT = REPO_ROOT / "presentations" / "ai_ranking_input_latest.txt"

WINDOW_DAYS = 30
TOP_N = 30

# Append-only keyword lists for is_ai_relevant(). Short Latin tokens use
# lookaround so "brain" / "retailers" / "email" do not count as AI.
AI_RELEVANT_SHORT_TOKENS = (
    "AI", "AIs", "LLM", "LLMs", "GPT", "AGI", "NLP", "MoE", "HBM",
    "GPU", "GPUs", "RAG", "MCP", "NVIDIA", "Codex",
)
AI_RELEVANT_KEYWORDS = (
    "ChatGPT", "OpenAI", "Anthropic", "DeepSeek", "Gemini", "Claude", "Grok",
    "Cerebras", "Taalas", "Copilot", "Midjourney", "DeepMind", "Gemma",
    "Hugging Face", "HuggingFace", "LLaMA", "Llama", "Qwen", "Mistral", "xAI",
    "transformer",
    "人工知能", "生成AI", "機械学習", "大規模言語", "深層学習", "言語モデル",
    "生成モデル", "ディープラーニング", "推論", "超知能", "エージェント",
    "プロンプト", "ファインチューニング", "ベンチマーク",
    "データセンター", "半導体", "AIモデル", "基盤モデル", "オープンモデル",
)

# Short Latin tokens: not embedded in an English word. Allows 常時稼働AI同僚
# and AIデータセンター, but rejects brain / retailers / email / available.
_SHORT_AI_RE = re.compile(
    r"(?<![A-Za-z])(?:" + "|".join(re.escape(t) for t in AI_RELEVANT_SHORT_TOKENS) + r")(?![A-Za-z])",
    re.IGNORECASE,
)

# Longer Latin / product names — substring, case-insensitive.
_AI_NAME_RE = re.compile(
    r"(?:ChatGPT|OpenAI|Anthropic|DeepSeek|Gemini|Claude|Grok|"
    r"Cerebras|Taalas|Copilot|Midjourney|DeepMind|Gemma|"
    r"Hugging\s*Face|HuggingFace|LLaMA|Llama|Qwen|Mistral|xAI|transformer)",
    re.IGNORECASE,
)

_INFERENCE_RE = re.compile(r"(?<![A-Za-z])inference(?![A-Za-z])", re.IGNORECASE)
_AGENT_RE = re.compile(r"(?<![A-Za-z])agents?(?![A-Za-z])", re.IGNORECASE)
# "モデル" but not Moderna (モデルナ).
_MODEL_RE = re.compile(r"モデル(?!ナ)")

# JP multi-char (and mixed) phrases as substring.
_AI_JP_PHRASES = tuple(
    kw for kw in AI_RELEVANT_KEYWORDS if any(ord(ch) > 127 for ch in kw)
)

# Title denylist — overrides a positive category (熊本 was mislabeled AI Model/95)
# and a positive AI token (キオクシア earnings leaked via 「AI需要」).
_DENY_SUBSTRINGS = (
    "地震",
    "電力小売",
    "eo光",
    "DNA検査",
    "東日本大震災",
    "NFCキー",
    "Writing by hand",
    "海底光ファイバー",
    "宇宙レーザー",
    "キオクシア",
    "Kioxia",
)

# Daily-report categories that are clearly AI. "tech" alone is not enough.
_AI_CATEGORY_RE = re.compile(
    r"(?:^|[\s/_])ai(?:\s|$|[\s/_])",
    re.IGNORECASE,
)

def parse_output_date(value: str | None) -> date:
    """Parse YYYYMMDD or YYYY-MM-DD. Use JST on the UTC cron runner."""
    if not value:
        return datetime.now(JST).date()
    raw = value.strip()
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"invalid --output-date: {value!r} (use YYYYMMDD)")


def _text_has_ai_signal(text: str) -> bool:
    """True when text contains at least one AI keyword. Fail closed on short Latin."""
    if not text:
        return False
    if _SHORT_AI_RE.search(text):
        return True
    if _AI_NAME_RE.search(text):
        return True
    if _INFERENCE_RE.search(text):
        return True
    if _AGENT_RE.search(text):
        return True
    if _MODEL_RE.search(text):
        return True
    for phrase in _AI_JP_PHRASES:
        if phrase in text:
            return True
    return False


def title_has_ai_signal(title: str) -> bool:
    """True when the title itself is AI-relevant. Fail closed.

    Short tokens use Latin lookaround (not raw substring ``ai``).
    """
    return _text_has_ai_signal(title)


def is_ai_relevant(title: str, blurb: str) -> bool:
    """Rule-based AI gate. True if title or blurb has at least one keyword."""
    return _text_has_ai_signal(title) or _text_has_ai_signal(blurb)


def is_denied_title(title: str) -> bool:
    """Denylist wins over category (and over a positive AI token)."""
    t = title or ""
    low = t.lower()
    for needle in _DENY_SUBSTRINGS:
        if needle.isascii():
            if needle.lower() in low:
                return True
        elif needle in t:
            return True
    if re.search(r"Accel", t, re.IGNORECASE) and (
        "インド" in t or re.search(r"\bIndia\b", t, re.IGNORECASE)
    ):
        return True
    return False


def category_is_clearly_ai(cat: str) -> bool:
    """Daily-report cats like 'AI Model' / 'AI Technology' count as positive."""
    c = (cat or "").strip()
    if not c:
        return False
    return bool(_AI_CATEGORY_RE.search(c))


def is_thin_blurb(title: str, blurb: str) -> bool:
    """Empty, very short, or title-echo blurbs are thin."""
    b = (blurb or "").strip()
    if len(b) < 24:
        return True
    nt, nb = _norm_title(title or ""), _norm_title(b)
    return bool(nt and nb and nt == nb)


def is_ai_relevant_item(item: dict) -> bool:
    """Fail-closed keep decision for one ranking candidate."""
    title = item.get("title") or ""
    blurb = item.get("blurb") or ""
    if is_denied_title(title):
        return False
    if title_has_ai_signal(title):
        return True
    if is_thin_blurb(title, blurb):
        return False
    # Category may count only when the blurb also has an AI signal.
    # Category-alone let 熊本-class mislabels through (denylist is the backstop).
    raw = item.get("raw_category") or item.get("category") or ""
    return (category_is_clearly_ai(raw) or bool(item.get("reviewed"))) and title_has_ai_signal(blurb)


def _dedupe_priority(item: dict) -> tuple[str, int]:
    # A later follow-up should supersede an older version even at a lower score.
    return (item.get("report_date") or "", int(item.get("stars") or 0))


def _news_reference(item: dict) -> dict:
    source = item.get("source") or {}
    return {
        "title": item.get("title"), "summary": item.get("blurb"),
        "url": source.get("url"), "source": source.get("name"),
        "related_sources": item.get("related_sources", []),
    }


def fuzzy_dedupe_items(items: list[dict]) -> tuple[list[dict], list[dict]]:
    """Prefer explicit article identity, with headline matching for old files."""
    if not items:
        return [], []
    ranked = sorted(items, key=_dedupe_priority, reverse=True)
    survivors: list[dict] = []
    dropped: list[dict] = []
    seen_urls: dict[str, dict] = {}
    seen_stories: dict[str, dict] = {}
    references = []
    for original in ranked:
        it = dict(original)
        reference = _news_reference(it)
        url = canonical_url(reference["url"])
        story = it.get("story_id")
        hit = seen_urls.get(url) or seen_stories.get(story)
        if hit is None:
            # Distinct IDs can still cover the same announcement across outlets.
            hit = next((s for s, other in references if same_story(reference, other)), None)
        if url:
            seen_urls[url] = hit or it
        if story:
            seen_stories[story] = hit or it
        if hit is None:
            survivors.append(it)
            references.append((it, reference))
        else:
            dropped.append({**it, "dropped_as": "duplicate", "kept_title": hit.get("title")})
            merged = merge_sources(_news_reference(hit), reference)
            hit["related_sources"] = merged.get("related_sources", [])
    return survivors, dropped


def _loses_qualification(item: dict) -> bool:
    """An old headline must not turn its own lead's forecast or claim into a fact.

    This is a one-way consistency check only. A summary can never verify a fact.
    Later sentences about future plans need not qualify an earlier announcement.
    """
    if item.get("daily_score") is not None or item.get("reviewed"):
        return False
    lead = complete_sentence(item["blurb"])
    issues = check_copy("", lead, item["title"], lead)
    return bool({"lost_uncertainty", "lost_attribution"}.intersection(issues))


def apply_quality_gate(items: list[dict]) -> tuple[list[dict], list[dict]]:
    """AI filter then fuzzy dedupe. Returns (kept, dropped)."""
    dropped: list[dict] = []
    relevant: list[dict] = []
    for it in items:
        source = it.get("source") or {}
        source_name = re.sub(r"(?i)hugging\s+face", "HuggingFace", source.get("name") or "")
        if str(it.get("editorial_eligible", True)).strip().lower() not in {"true", "1"}:
            reason = "ineligible"
        elif it.get("story_status") in {"repeat", "repost"}:
            reason = "repeat"
        elif (not narrative_title({"source": source_name})
              or str(it.get("raw_category") or "").lower() in {"repo", "repository", "trending"}):
            reason = "trend"
        elif "url" in source and not safe_source_url(source["url"]):
            reason = "missing_source"
        elif it.get("stars") not in range(1, 6):
            reason = "missing_rating"
        elif not is_ai_relevant_item(it):
            reason = "denylist" if is_denied_title(it.get("title") or "") else "not_ai"
        elif text_issues(it.get("title"), headline=True) or text_issues(it.get("blurb")):
            reason = "copy_quality"
        elif _loses_qualification(it):
            reason = "headline_qualification"
        else:
            relevant.append(it)
            continue
        dropped.append({**it, "dropped_as": reason})
    kept, dupes = fuzzy_dedupe_items(relevant)
    dropped.extend(dupes)
    return kept, dropped


def _safe_text(s: str) -> str:
    """Keep names, sentence endings and decimals intact in the one-line format."""
    return " ".join((s or "").split())


def _category_jp(cat: str) -> str:
    table = {
        "tech": "技術",
        "biz": "ビジネス",
        "business": "ビジネス",
        "research": "研究",
        "tool": "ツール",
        "tools": "ツール",
        "sns": "SNS",
        "policy": "政策",
        "company": "企業",
        "posts": "投稿",
        "hardware": "ハードウェア",
    }
    return table.get((cat or "").lower(), cat or "その他")


def _scores_for(stars: int, category: str) -> tuple[int, int]:
    """Map stars (1-5) and category to (eng_tool, biz_eff).

    Tech-leaning items skew toward eng_tool; business/policy toward biz_eff.
    """
    s = max(1, min(5, int(stars or 0)))
    c = (category or "").lower()
    # hardware and clearly-AI daily cats use the same tech-leaning split
    # so they are not dumped into the tied その他 bucket.
    if (
        c in {"tech", "research", "tool", "tools", "hardware"}
        or c.startswith("ai")
        or "ai " in c
    ):
        eng = s
        biz = max(1, s - 1)
    elif c in {"biz", "business", "company", "policy"} or c.startswith("business"):
        eng = max(1, s - 1)
        biz = s
    else:
        # AI ranking default: tech-leaning, not a tied その他 dump.
        eng = s
        biz = max(1, s - 1)
    return eng, biz


def _rating(score: object, fallback: object = None) -> int:
    """Retain the published five-star scale. Missing scores are ineligible."""
    if type(score) is int and 0 <= score <= 100:
        return max(1, min(5, (score + 10) // 20))
    value = str(fallback).strip()
    return int(value) if value in {"1", "2", "3", "4", "5"} else 0


def _collect_archive_files(as_of: date | None = None) -> list[Path]:
    """Per day, prefer the legacy news JSON, else the daily report HTML."""
    today = as_of or datetime.now(JST).date()
    files: list[Path] = []
    for delta in range(WINDOW_DAYS):
        d = today - timedelta(days=delta)
        p = NEWS_DIR / f"{d.isoformat()}.json"
        if p.exists():
            files.append(p)
            continue
        rp = DAILY_REPORT_DIR / f"auto_daily_report_{d.strftime('%Y_%m_%d')}.html"
        if rp.exists():
            files.append(rp)
    return files


_CATEGORY_NORM = {
    "ai model": "tech",
    "model": "tech",
    "business": "biz",
    "funding": "biz",
    "research": "research",
    "paper": "research",
    "repo": "tool",
    "repository": "tool",
    "product": "tool",
    "regulation": "policy",
}


def _items_from_report_html(path: Path) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8")
    except Exception as e:
        print(f"skip {path.name}: {e}")
        return []
    items: list[dict] = []
    day = path.stem.removeprefix("auto_daily_report_").replace("_", "-")
    for row in BeautifulSoup(text, "html.parser").select(".row"):
        def field(selector: str) -> str:
            node = row.select_one(selector)
            return node.get_text(" ", strip=True) if node else ""

        title, raw_cat, score = field(".row-title"), field(".row-cat"), field(".row-score")
        if not title or not score.isdecimal() or len(score) > 3 or int(score) > 100:
            continue
        link = row.select_one(".d-url a[href], a.d-url[href], a.row-title[href], .row-title a[href]")
        related = [{"url": a["href"], "source": a.get_text(strip=True)}
                   for a in row.select(".related-sources a[href]")]
        items.append({
            "title": title,
            "blurb": field(".d-summary") or field(".row-tldr"),
            "editorial_eligible": (not row.select_one(".claim-evidence-warning")
                                   and row.get("data-editorial-eligible", "true")),
            "story_status": row.get("data-story-status", ""),
            "story_id": row.get("data-story-id", ""),
            "daily_score": int(score) if row.has_attr("data-editorial-eligible") else None,
            "kind": field(".story-label").partition(" · ")[2],
            "delta": field("p.story-delta"),
            "scope": field(".story-notes details p.story-scope"),
            "reasons": field(".story-notes details p:not(.story-scope)"),
            "has_evidence": bool(row.select_one(".claim-evidence, .claim-evidence-warning")),
            "correction_note": re.sub(r"^訂正[：:]\s*", "", field(".d-correction")),
            "related_sources": related,
            "stars": _rating(int(score)),
            "category": _CATEGORY_NORM.get(raw_cat.lower(), raw_cat.lower()),
            "raw_category": raw_cat,
            "report_date": day,
            "source": {"name": field(".row-src") or "—",
                       "url": safe_source_url(link["href"]) if link else ""},
        })
    return items


def _archive_metadata(row: dict) -> dict:
    editorial = row.get("editorial") or {}
    if not isinstance(editorial, dict):
        editorial = {"eligible": False}
    check = row.get("copy_check") or {}
    valid = (isinstance(check, dict) and not check.get("issues")
             and check.get("scope") not in INDIRECT_REVIEWS
             and row.get("integrity_status") != "pending_fact_check"
             and row.get("processing_status") not in ("fallback", "unverified"))
    return {
        "editorial_eligible": valid and editorial.get("eligible", row.get("editorial_eligible", True)),
        "copy_check": check if valid else {},
        "story_status": editorial.get("status", row.get("story_status", "")),
        "story_id": editorial.get("story_id", row.get("story_id", "")),
        "delta": editorial.get("delta", ""),
        "kind": editorial.get("kind", ""),
        "daily_score": editorial.get("score"),
        "stars": _rating(editorial.get("score"), row.get("stars")),
        "has_evidence": row.get("claim_evidence") is not None,
        "correction_note": row.get("correction_note", ""),
        "related_sources": editorial.get("related_sources", row.get("related_sources", [])),
    }


def _load_items(files: list[Path]) -> list[dict]:
    items: list[dict] = []
    for f in files:
        if f.suffix == ".html":
            items.extend(_items_from_report_html(f))
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"skip {f.name}: {e}")
            continue

        hl = data.get("highlight") or {}
        if hl.get("title"):
            raw_cat = hl.get("category") or "highlight"
            items.append({
                "title": hl.get("title", ""),
                **_archive_metadata(hl),
                "blurb": hl.get("summary") or hl.get("blurb") or "",
                "category": str(raw_cat).lower(),
                "raw_category": raw_cat,
                "report_date": f.stem,
                "source": (hl.get("sources") or [{}])[0],
            })

        for cat, lst in (data.get("sections") or {}).items():
            for raw in lst or []:
                if not raw or not raw.get("title"):
                    continue
                raw_cat = raw.get("category") or cat or ""
                items.append({
                    "title": raw.get("title", ""),
                    **_archive_metadata(raw),
                    "blurb": raw.get("summary") or raw.get("blurb") or "",
                    "category": str(raw_cat).lower(),
                    "raw_category": raw_cat,
                    "report_date": f.stem,
                    "source": raw.get("source") or {},
                })
    reviewed = load_reviewed_summaries()
    for it in items:
        source = it.get("source")
        if not isinstance(source, dict):
            source = {}
        url = safe_source_url(source.get("url"))
        # These desks use different feeds but belong to the same publisher.
        name = _safe_text(source.get("name") or "")
        if name in {"TechCrunch AI", "TechCrunch Venture"}:
            name = "TechCrunch"
        it["source"] = {"name": name, "url": url}
        it["related_sources"] = safe_related_sources(it.get("related_sources"), url)
        # A curated report has already checked its title, summary and
        # eligibility together. Do not replace them using only a URL.
        if not url or it["has_evidence"] or it.get("daily_score") is not None:
            continue
        copy = apply_reviewed_summary({"url": url, "copy_check": it.get("copy_check")}, reviewed)
        if copy.get("reviewed_summary"):
            it.update(title=copy["title"], blurb=copy["summary"], reviewed=True)
            record = reviewed[normalize_source_url(url)]
            if copy.get("correction_note"):
                it["correction_note"] = copy["correction_note"]
            if copy.get("category"):
                category = copy["category"].lower()
                it.update(category=_CATEGORY_NORM.get(category, category), raw_category=copy["category"])
            if record.get("kind"):
                it["kind"] = record["kind"]
            if record["review_method"] in INDIRECT_REVIEWS:
                it["editorial_eligible"] = False
            method = {"ai_document_review": "出典本文", "ai_primary_source_review": "発表元資料",
                      "feed_excerpt_review": "配信見出し・抜粋",
                      "ai_feed_excerpt_review": "配信見出し・抜粋"}.get(record["review_method"])
            if method:
                it["scope"] = f'要約の照合範囲　{method}と照合（{record["reviewed_at"]}）'
    return items


def _build_ranking_section(items: list[dict]) -> tuple[str, list[dict]]:
    enriched = []
    # Within each score take the newest article from each publisher first,
    # then the second-newest, etc. This breaks no ties by inventing points.
    seen = Counter()
    for it in sorted(items, key=lambda x: x.get("report_date") or "", reverse=True):
        eng, biz = _scores_for(it["stars"], it["category"])
        key = (eng + biz, (it.get("source") or {}).get("name") or "")
        enriched.append({
            **it, "eng_tool": eng, "biz_eff": biz, "total": eng + biz,
            "outlet_index": seen[key],
        })
        seen[key] += 1
    enriched.sort(key=lambda x: (-x["total"], x["outlet_index"]))
    top = enriched[:TOP_N]
    top.sort(key=lambda x: (x["total"], x.get("report_date") or ""), reverse=True)

    lines = ["**ランキング概要**"]
    for i, it in enumerate(top, 1):
        name = _safe_text(it["title"])
        desc = _safe_text(it["blurb"]) or name
        src_name = _safe_text((it.get("source") or {}).get("name") or "—")
        cat_jp = _safe_text(_category_jp(it["category"]))
        benefits = f"分類: {cat_jp}。出典: {src_name}"
        # A tab-separated extension keeps the original score line readable.
        metadata = {
            "url": safe_source_url((it.get("source") or {}).get("url")),
            "date": it.get("report_date", ""),
            "stars": max(1, min(5, int(it["stars"] or 0))),
            "publisher": src_name,
            "category": cat_jp,
        }
        related = safe_related_sources(it.get("related_sources"), metadata["url"])
        if related:
            metadata["related_sources"] = related
        if it.get("daily_score") is not None:
            metadata["daily_score"] = it["daily_score"]
        for field in ("correction_note", "delta", "scope", "reasons", "kind"):
            if isinstance(it.get(field), str) and it[field].strip():
                metadata[field] = _safe_text(it[field])
        lines.append(
            f"{i}. **{name}**: {desc}. "
            f"Eng Tool: {it['eng_tool']}, Biz Eff: {it['biz_eff']}, 合計: {it['total']}. "
            f"{benefits}.\t{json.dumps(metadata, ensure_ascii=False)}"
        )
    return "\n".join(lines), top


def _build_key_points(top: list[dict]) -> list[str]:
    if not top:
        return ["対象期間内の集計データが見つかりませんでした。"]
    cat_counts = Counter(_category_jp(it["category"]) for it in top)
    top_cats = ", ".join(f"{c}: {n}件" for c, n in cat_counts.most_common(3))
    avg = sum(it["total"] for it in top) / len(top)
    return [
        f"トップカテゴリ: {top_cats}",
        f"平均スコア(Eng+Biz): {avg:.1f}",
        f"掲載件数: {len(top)}（重複を整理した候補から最大{TOP_N}件を抽出）",
    ]


def _build_sectors(top: list[dict]) -> str:
    """Produce the 3-row sector table the parser expects (>=6 pipes per row)."""
    buckets = {"モデル・LLM": [], "ツール・SDK": [], "ビジネス活用": []}

    def _bucket_of(it: dict) -> str:
        title = (it["title"] or "").lower()
        cat = it["category"]
        if any(k in title for k in ["gpt", "claude", "llm", "model", "gemini", "grok", "llama"]):
            return "モデル・LLM"
        if cat in {"tool", "tools", "tech", "research", "hardware"}:
            return "ツール・SDK"
        return "ビジネス活用"

    for it in top:
        buckets[_bucket_of(it)].append(it)

    examples = {
        "モデル・LLM": ("LLM/生成モデル", "生成/要約/対話"),
        "ツール・SDK": ("開発・運用", "開発効率/自動化"),
        "ビジネス活用": ("業務適用", "業務効率/導入効果"),
    }

    rows = ["| セクター | 代表技術 | 件数 | 平均スコア | 活用例 |", "|---|---|---:|---:|---|"]
    for name, lst in buckets.items():
        rep, use = examples[name]
        count = len(lst)
        avg = (sum(x["total"] for x in lst) / count) if count else 0.0
        rows.append(f"| {name} | {rep} | {count} | {avg:.1f} | {use} |")
    return "\n".join(rows)


def _log_dropped(dropped: list[dict]) -> None:
    if not dropped:
        print("quality-gate: dropped 0 items")
        return
    print(f"quality-gate: dropped {len(dropped)} items")
    for it in dropped:
        reason = it.get("dropped_as") or "?"
        extra = f" → kept {it['kept_title']}" if it.get("kept_title") else ""
        print(f"  - [{reason}] {it.get('title', '')}{extra}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate ranking input from archives")
    parser.add_argument(
        "--output-date",
        default=None,
        help="Pin today as YYYYMMDD (keeps dated output on 20260813 across UTC midnight)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print kept/dropped and do not write the output file",
    )
    args = parser.parse_args(argv)

    today = parse_output_date(args.output_date)
    files = _collect_archive_files(today)
    if not files:
        print(f"No archives found under {NEWS_DIR} for the last {WINDOW_DAYS} days.")
        return 1

    items = _load_items(files)
    if not items:
        print("No items collected from archives.")
        return 2

    archive_days = len({it["report_date"] for it in items})
    kept, dropped = apply_quality_gate(items)
    _log_dropped(dropped)
    if not kept:
        print("No items survived the ranking quality gate.")
        return 3

    ranking_block, top = _build_ranking_section(kept)
    key_points = _build_key_points(top)
    sectors_block = _build_sectors(top)

    start_d = today - timedelta(days=WINDOW_DAYS - 1)
    period = (
        f"{start_d.year}年{start_d.month}月{start_d.day}日から"
        f"{today.year}年{today.month}月{today.day}日"
    )

    out_lines = [
        f"直近1ヶ月（{period}）",
        f"集計対象日数: {archive_days}",
        "",
        "**キー points:**",
        *(f"- {kp}" for kp in key_points),
        "",
        ranking_block,
        "",
        sectors_block,
        "",
    ]

    print(f"quality-gate: kept {len(kept)} (top {len(top)}), archives_scanned={len(files)}")
    if args.dry_run:
        print("--- kept titles ---")
        for it in top:
            print(f"  * {it.get('title')}")
        print(f"dry-run: not writing {OUTPUT}")
        return 0

    OUTPUT.write_text("\n".join(out_lines), encoding="utf-8", newline="\n")
    print(f"Wrote: {OUTPUT}  (items={len(top)}, archives_scanned={len(files)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
