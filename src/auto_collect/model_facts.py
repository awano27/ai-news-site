"""Render and validate the public counters behind Hugging Face's model listings."""
from __future__ import annotations

import re


_TASKS = {
    "any-to-any": "複数形式のデータを扱う入出力",
    "audio-to-audio": "音声からの音声生成・変換",
    "automatic-speech-recognition": "音声認識",
    "depth-estimation": "奥行き推定",
    "feature-extraction": "特徴抽出",
    "image-text-to-text": "画像とテキストからの文章生成",
    "image-text-to-video": "画像とテキストからの動画生成",
    "image-to-3d": "画像からの3D生成",
    "image-to-image": "画像変換",
    "image-to-video": "画像からの動画生成",
    "mask-generation": "マスク生成",
    "text-generation": "テキスト生成",
    "text-to-audio": "テキストからの音声生成",
    "text-to-image": "テキストからの画像生成",
    "text-to-speech": "音声合成",
    "text-to-video": "テキストからの動画生成",
    "video-to-video": "動画変換",
}
_ID_PART = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9_.-]{0,94}[A-Za-z0-9_])?")
_FIELDS = {"model_id", "pipeline_tag", "downloads", "likes"}


def _summary(metrics: dict, name: str, url: str) -> str | None:
    if not isinstance(metrics, dict) or metrics.keys() != _FIELDS:
        return None
    if (not isinstance(name, str) or name != metrics["model_id"] or name.count("/") != 1
            or ".." in name or "--" in name or name.endswith(".git")
            or not all(_ID_PART.fullmatch(part) for part in name.split("/"))
            or url != f"https://huggingface.co/{name}"):
        return None
    tag = metrics["pipeline_tag"]
    if not isinstance(tag, str) or (tag and tag not in _TASKS):
        return None
    downloads, likes = metrics["downloads"], metrics["likes"]
    # Keep true zeroes distinct from missing values, booleans and rounded JS integers.
    if not all(type(n) is int and 0 <= n < 2**53 for n in (downloads, likes)):
        return None
    category = (f"Hugging Faceの分類は「{_TASKS[tag]}」です。" if tag
                else "Hugging Faceの取得データにタスクの記載はありません。")
    return f"{category}取得時のダウンロード数は{downloads:,}件、いいねは{likes:,}件です。"


def model_facts_for(item: dict) -> dict | None:
    """Only replace the collector's synthetic tagline. Free text still needs review or translation."""
    tag = item.get("pipeline_tag")
    if (item.get("source") != "hf_trending" or item.get("description")
            or item.get("tagline") != f"HuggingFace Trending Model ({tag})"
            or item.get("reviewed_summary") or item.get("claim_evidence") is not None
            or item.get("type", "news") != "news" or item.get("x_curated")):
        return None
    metrics = {"model_id": item.get("name"), "pipeline_tag": tag,
               "downloads": item.get("downloads"), "likes": item.get("likes")}
    summary = _summary(metrics, metrics["model_id"], item.get("url"))
    if not summary:
        return None
    return {"processing_status": "source_metrics", "model_metrics": metrics, "summary": summary}


def valid_model_facts(row: dict) -> bool:
    """Check the generated text against the raw counters again, including on the public site."""
    if (row.get("processing_status") != "source_metrics" or row.get("type", "news") != "news"
            or row.get("source") != "HuggingFace Trending" or row.get("category") != "AI Model"
            or row.get("tag_group", "研究") != "研究" or row.get("claim_evidence") is not None
            or row.get("x_curated") or row.get("summary_model") or row.get("processing_error")
            or row.get("source_attribution") or row.get("rss_source") or row.get("reviewed_summary")):
        return False
    text = _summary(row.get("model_metrics"), row.get("title"), row.get("url"))
    return bool(text and text == row.get("summary"))


def report_metrics(metrics: dict) -> list[str]:
    """The day-file format puts both nonzero counters on one line in the report API."""
    downloads, likes = metrics["downloads"], metrics["likes"]
    parts = []
    if downloads:
        parts.append(f"📥 {downloads:,} downloads")
    if likes:
        parts.append(f"❤️ {likes:,} likes")
    return [" / ".join(parts)] if parts else []


def summary_covers_metrics(item: dict) -> bool:
    """The text transport omits processing_status. Hide only an exact duplicate, never legacy copy."""
    if item.get("source") != "HuggingFace Trending" or not item.get("metrics"):
        return False
    text = item.get("summary") or ""
    counts = re.findall(r"([0-9][0-9,]{0,20})件", text)
    if len(counts) != 2:
        return False
    downloads, likes = (int(count.replace(",", "")) for count in counts)
    tag = next((k for k, v in _TASKS.items() if f"「{v}」" in text), "")
    metrics = {"model_id": item.get("title"), "pipeline_tag": tag, "downloads": downloads, "likes": likes}
    return (text == _summary(metrics, item.get("title"), item.get("url"))
            and item["metrics"] == report_metrics(metrics))
