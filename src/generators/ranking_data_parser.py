"""
ranking_data_parser.py — Pure data-parsing helpers for ranking reports.

Extracted from ranking_report_generator.py; the generator imports from here.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta, timezone
from urllib.parse import urlsplit
from collections import defaultdict
from typing import Dict, Any, List

JST = timezone(timedelta(hours=9), "JST")


def safe_source_url(value: object) -> str:
    """Only absolute HTTP(S) links without credentials or markup."""
    if not isinstance(value, str) or re.search(r"""[\s\x00-\x1f\x7f<>"'\\]""", value):
        return ""
    try:
        parsed = urlsplit(value)
        if parsed.scheme in {"https", "http"} and parsed.hostname and parsed.username is None:
            _ = parsed.port  # reject invalid or out-of-range ports
            return value
    except ValueError:
        pass
    return ""


def safe_related_sources(refs: object, primary: str) -> list[dict]:
    """Treat secondary URLs from old archives and preview input like primary links."""
    if not isinstance(refs, list):
        return []
    seen = {primary}
    result = []
    for ref in refs:
        url = safe_source_url(ref.get("url")) if isinstance(ref, dict) else ""
        if not url or url in seen:
            continue
        seen.add(url)
        name = ref.get("source")
        if not isinstance(name, str) or not name.strip():
            name = urlsplit(url).hostname
        result.append({"url": url, "source": " ".join(name.split())})
    return result


def _source_fields(raw: str) -> dict:
    if not raw:
        return {}
    try:
        metadata = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(metadata, dict):
        return {}
    try:
        report_date = date.fromisoformat(metadata.get("date", "")).isoformat()
    except (ValueError, TypeError):
        report_date = ""
    stars = metadata.get("stars")
    primary = safe_source_url(metadata.get("url"))
    daily_score = metadata.get("daily_score")
    return {
        "source_url": primary,
        "related_sources": safe_related_sources(metadata.get("related_sources"), primary),
        "daily_score": daily_score if type(daily_score) is int and 0 <= daily_score <= 100 else None,
        "report_date": report_date,
        "stars": stars if type(stars) is int and 1 <= stars <= 5 else None,
        **{key: metadata[key] for key in ("publisher", "category", "correction_note", "delta", "scope", "reasons", "kind")
           if isinstance(metadata.get(key), str)},
    }


def parse_ranking_data(file_path: str) -> Dict[str, Any]:
    """ランキングデータファイルを解析"""
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()

        ranking_items: List[Dict] = []

        # The delimiter is the full score suffix, not the first period in a
        # sentence, version number or proper noun. Never cross a row boundary.
        pattern = re.compile(
            r"(\d+)\.\s+\*\*(.+?)\*\*:\s+(.+)\.\s+Eng Tool:\s+(\d+),"
            r"\s+Biz Eff:\s+(\d+),\s+合計:\s+(\d+)\.\s+(.+)"
        )

        for line in content.splitlines():
            record, _, raw = line.partition("\t")
            match = pattern.fullmatch(record.strip())
            if not match:
                continue
            rank, name, description, eng_tool, biz_eff, total, benefits = match.groups()
            ranking_items.append(
                {
                    "rank": int(rank),
                    "name": name.strip(),
                    "description": description.strip(),
                    "eng_tool": int(eng_tool),
                    "biz_eff": int(biz_eff),
                    "total_score": int(total),
                    "benefits": benefits.strip().removesuffix("."),
                    **_source_fields(raw),
                }
            )

        period_match = re.search(r"直近1ヶ月（(.+?)から(.+?)）", content)
        coverage = re.search(r"^集計対象日数: (\d+)$", content, re.MULTILINE)
        period_start = period_match.group(1) if period_match else "期間不明"
        period_end = period_match.group(2) if period_match else "期間不明"

        key_points: List[str] = []
        if "**キー points:**" in content:
            key_section = content.split("**キー points:**")[1].split("**ランキング概要**")[0]
            for line in key_section.split("\n"):
                if line.strip().startswith("- "):
                    key_points.append(line.strip()[2:])

        sectors: List[Dict] = []
        if "| セクター |" in content:
            lines = content.split("| セクター |")[1].split("\n")
            for line in lines[1:]:
                if line.startswith("|") and line.count("|") >= 6:
                    parts = [p.strip() for p in line.split("|")[1:-1]]
                    if len(parts) >= 5:
                        sectors.append(
                            {
                                "name": parts[0],
                                "representative": parts[1],
                                "count": int(parts[2]) if parts[2].isdigit() else 0,
                                "avg_score": float(parts[3]) if parts[3].replace(".", "").isdigit() else 0.0,
                                "use_case": parts[4],
                            }
                        )

        return {
            "period_start": period_start,
            "period_end": period_end,
            "archive_days": int(coverage.group(1)) if coverage else None,
            "ranking_items": ranking_items,
            "key_points": key_points,
            "sectors": sectors,
            "total_items": len(ranking_items),
        }

    except Exception as e:
        print(f"Error parsing ranking data: {e}")
        return {}


def analyze_ranking_metrics(data: Dict[str, Any]) -> Dict[str, Any]:
    """ランキングデータの詳細分析"""
    items = data.get("ranking_items", [])

    if not items:
        return {}

    eng_scores = [item["eng_tool"] for item in items]
    biz_scores = [item["biz_eff"] for item in items]
    total_scores = [item["total_score"] for item in items]

    categories: Dict[str, List] = defaultdict(list)
    for item in items:
        name = item["name"].lower()
        if any(keyword in name for keyword in ["gpt", "claude", "llm", "model"]):
            categories["LLMモデル"].append(item)
        elif any(keyword in name for keyword in ["video", "image", "visual", "genie"]):
            categories["ビジュアル・メディア"].append(item)
        elif any(keyword in name for keyword in ["copilot", "excel", "pdf", "productivity"]):
            categories["生産性ツール"].append(item)
        else:
            categories["その他・特殊"].append(item)

    top_eng = sorted(items, key=lambda x: x["eng_tool"], reverse=True)[:5]
    top_biz = sorted(items, key=lambda x: x["biz_eff"], reverse=True)[:5]
    top_overall = sorted(items, key=lambda x: x["total_score"], reverse=True)[:10]

    high_impact = [item for item in items if item["total_score"] >= 8]
    medium_impact = [item for item in items if 6 <= item["total_score"] < 8]
    low_impact = [item for item in items if item["total_score"] < 6]

    return {
        "score_stats": {
            "avg_eng_score": round(sum(eng_scores) / len(eng_scores), 1),
            "avg_biz_score": round(sum(biz_scores) / len(biz_scores), 1),
            "avg_total_score": round(sum(total_scores) / len(total_scores), 1),
            "max_total_score": max(total_scores),
            "min_total_score": min(total_scores),
        },
        "categories": dict(categories),
        "top_performers": {
            "engineering": top_eng,
            "business": top_biz,
            "overall": top_overall,
        },
        "impact_distribution": {
            "high": high_impact,
            "medium": medium_impact,
            "low": low_impact,
        },
    }


def prepare_ranking_chart_data(data: Dict, analysis: Dict) -> Dict:
    """ランキング用チャートデータの準備"""
    items = data.get("ranking_items", [])

    score_ranges = {"8-9点": 0, "7点": 0, "6点": 0, "5点以下": 0}
    for item in items:
        score = item["total_score"]
        if score >= 8:
            score_ranges["8-9点"] += 1
        elif score == 7:
            score_ranges["7点"] += 1
        elif score == 6:
            score_ranges["6点"] += 1
        else:
            score_ranges["5点以下"] += 1

    categories = analysis.get("categories", {})
    category_data = {name: len(cat_items) for name, cat_items in categories.items()}

    top_10 = items[:10]
    eng_scores = [item["eng_tool"] for item in top_10]
    biz_scores = [item["biz_eff"] for item in top_10]
    item_names = [
        item["name"][:20] + "..." if len(item["name"]) > 20 else item["name"]
        for item in top_10
    ]

    return {
        "score_labels": json.dumps(list(score_ranges.keys())),
        "score_values": json.dumps(list(score_ranges.values())),
        "category_labels": json.dumps(list(category_data.keys())),
        "category_values": json.dumps(list(category_data.values())),
        "comparison_labels": json.dumps(item_names),
        "eng_scores": json.dumps(eng_scores),
        "biz_scores": json.dumps(biz_scores),
        "avg_total_score": analysis.get("score_stats", {}).get("avg_total_score", 0),
    }
