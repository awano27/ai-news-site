"""Offline checks for deterministic summaries of public model statistics."""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from scripts.build_search_index import normalize_daily_payload
from scripts.check_daily_publication import PublicationError, Source, validate_quality, verify
from scripts.sync_daily_search import sync_daily_search
from src.auto_collect import daily_news_page, report_dashboard
from src.auto_collect.collectors.benchmark_collector import BenchmarkCollector
from src.auto_collect.formatter import DayFileFormatter
from src.auto_collect.html_report_parser import parse_daily_txt
from src.auto_collect.html_report_renderer import _render_model_row, generate_html
from src.auto_collect.model_facts import model_facts_for
from src.auto_collect.processor import LLMProcessor
from src.auto_collect.quality import article_errors, failure_reason, validate_articles


def candidate(**updates):
    row = dict(source="hf_trending", name="owner/Model-v1.5", url="https://huggingface.co/owner/Model-v1.5",
               pipeline_tag="text-generation", tagline="HuggingFace Trending Model (text-generation)",
               downloads=12345, likes=0)
    return dict(row, **updates)


def listing():
    raw = candidate()
    return dict(title=raw["name"], url=raw["url"], source="HuggingFace Trending",
                category="AI Model", **model_facts_for(raw))


def daily(row):
    return dict(edition="extended", items=[row], quality={
        "provider": "ollama", "model": "local", "status": "passed",
        "sources": [row["source"]], "article_count": 1, "japanese_count": 1,
    })


def test_summary_uses_current_source_values_without_guessing_the_reporting_period():
    row = listing()
    assert row["processing_status"] == "source_metrics"
    assert "テキスト生成" in row["summary"] and "12,345件" in row["summary"] and "いいねは0件" in row["summary"]
    assert article_errors(row) == []
    changed = model_facts_for(candidate(downloads=22222, likes=41))
    assert "22,222件" in changed["summary"] and "いいねは41件" in changed["summary"]


@pytest.mark.parametrize("tag,label", [
    ("image-to-3d", "画像からの3D生成"), ("audio-to-audio", "音声からの音声生成・変換"),
    ("text-to-speech", "音声合成"), ("video-to-video", "動画変換"), ("depth-estimation", "奥行き推定"),
    ("image-text-to-video", "画像とテキストからの動画生成"), ("mask-generation", "マスク生成"),
    ("", "取得データにタスクの記載はありません"),
])
def test_additional_or_empty_task_tags_retain_only_known_source_facts(tag, label):
    raw = candidate(pipeline_tag=tag, tagline=f"HuggingFace Trending Model ({tag})")
    row = dict(listing(), **model_facts_for(raw))
    assert label in row["summary"] and not article_errors(row)
    assert "downloads" not in _render_model_row(1, dict(row, metrics=["📥 12,345 downloads"]))


@pytest.mark.parametrize("change", [
    {"downloads": None}, {"likes": True}, {"likes": -1}, {"downloads": "10"}, {"likes": 1.1},
    {"downloads": 2**53}, {"tagline": "A substantive English description"}, {"description": "Details"},
    {"source": "GitHub Trending"}, {"x_curated": True}, {"type": "x"}, {"reviewed_summary": {"key": "copy"}},
    {"pipeline_tag": "unknown", "tagline": "HuggingFace Trending Model (unknown)"},
    {"pipeline_tag": None, "tagline": "HuggingFace Trending Model (None)"},
    {"url": "https://huggingface.co.example.com/owner/Model-v1.5"},
    {"url": "https://huggingface.co/other/Model-v1.5"},
])
def test_untrusted_or_nonstandard_listings_use_normal_processing(change):
    assert model_facts_for(candidate(**change)) is None


@pytest.mark.parametrize("name", ["a/../b", "a/b?x=1", "owner/id#tab", "org/x\ny", "org/<model>", "org/.git"])
def test_id_must_be_a_model_even_when_url_agrees(name):
    assert model_facts_for(candidate(name=name, url=f"https://huggingface.co/{name}")) is None


def test_collector_does_not_invent_zero_for_missing_counters(monkeypatch):
    class Feed:
        def raise_for_status(self):
            pass

        def json(self):
            raw = dict(id="owner/demo", pipeline_tag="text-generation", downloads=0)
            return [raw, dict(raw, likes=0)]

    monkeypatch.setattr("src.auto_collect.collectors.benchmark_collector.requests.get", lambda *a, **k: Feed())
    missing, measured = BenchmarkCollector().collect()
    assert model_facts_for(missing) is None
    assert model_facts_for(measured)["model_metrics"]["likes"] == 0


def test_counters_survive_public_json_html_and_archive_snapshot(tmp_path, monkeypatch):
    day = date(2026, 12, 13)
    row = listing()
    monkeypatch.setattr(daily_news_page, "DAILY_NEWS_DIR", tmp_path)
    monkeypatch.setattr(daily_news_page, "ARCHIVE_DIR", tmp_path / "archive")
    quality = dict(validate_articles([row]), provider="ollama", model="local", edition="extended")
    daily_news_page.generate_daily_news(day, [], benchmark_articles=[row], quality=quality)
    payload = json.loads((tmp_path / "data.json").read_text(encoding="utf-8"))
    validate_quality(payload)
    assert normalize_daily_payload(payload)["items"][0]["model_metrics"] == row["model_metrics"]
    for page in [tmp_path / "index.html", tmp_path / "archive/2026-12-13.html"]:
        assert row["summary"] in page.read_text(encoding="utf-8")


@pytest.mark.parametrize("change", [
    {"source": "Hugging Face Blog"}, {"source_attribution": "Other"}, {"category": "Business"},
    {"tag_group": "記事"}, {"claim_evidence": {"claims": []}},
    {"url": "https://example.org/owner/Model-v1.5"}, {"title": "other/name"}, {"x_curated": True},
    {"type": "x"}, {"summary_model": "irrelevant"}, {"processing_status": "llm"},
    {"summary": "見た目は日本語ですが数値が一致しない文です。"}, {"model_metrics": {}},
])
def test_generation_and_publication_reject_fabricated_or_repurposed_metrics(change):
    item = dict(listing(), type="news", tag_group="研究")
    item.update(change)
    assert article_errors(item)
    with pytest.raises(PublicationError):
        validate_quality(daily(item))


@pytest.mark.parametrize("key,value", [("model_id", "org/new"), ("pipeline_tag", "image-to-image"),
                                        ("downloads", 5), ("likes", False), ("extra", "private detail")])
def test_both_checks_bind_the_summary_to_its_exact_public_counters(key, value):
    item = dict(listing(), type="news", tag_group="研究")
    item["model_metrics"][key] = value
    assert article_errors(item)
    with pytest.raises(PublicationError):
        validate_quality(daily(item))


def test_metrics_cannot_bypass_basic_edition_or_headline_processing():
    bundle = daily(dict(listing(), type="news", tag_group="研究"))
    validate_quality(bundle)
    with pytest.raises(PublicationError):
        validate_quality(dict(bundle, edition="basic"))
    bundle["items"][0]["tag_group"] = "記事"
    with pytest.raises(PublicationError):
        validate_quality(bundle)


def test_verified_metrics_do_not_mask_retryable_errors():
    rows = [listing(), dict(processing_status="fallback", processing_error="http_503")]
    assert failure_reason(rows, {"excluded_count": 1}) == "transient_generation_failed"


def test_duplicate_counter_line_removed_only_for_an_exact_source_match():
    report = dict(listing(), metrics=["📥 12,345 downloads"])
    assert _render_model_row(1, report).count("12,345") == 1
    for change in ({"summary": "既存のモデル説明です。"}, {"source": "Another publisher"},
                   {"url": "https://example.org/demo"}, {"metrics": ["📥 12,346 downloads"]}):
        assert "downloads" in _render_model_row(1, dict(report, **change))


class Recorder:
    available = True
    name = "ollama"

    def __init__(self):
        self.calls = []

    def chat(self, prompt):
        self.calls.append(prompt)
        return '{"title_ja":"公開されたモデル", "summary":"英語で説明されている公開モデルの要約です。"}'


def test_mixed_batch_preserves_rank_and_sends_only_nonstandard_rows_to_translation(monkeypatch):
    reviewed = "https://huggingface.co/org/review"
    monkeypatch.setattr("src.auto_collect.processor.load_reviewed_summaries", lambda: {reviewed: {}})
    provider = Recorder()
    rows = LLMProcessor(provider).process_benchmarks([
        candidate(downloads=None), candidate(downloads=1234567),
        candidate(name="org/review", url=reviewed), candidate(tagline="Recent release with details"),
    ])
    assert len(provider.calls) == 3
    assert rows[0]["processing_status"] == "source_metrics" and rows[0]["score"] == 80
    assert all(r["processing_status"] == "llm" and "model_metrics" not in r for r in rows[1:])


def test_real_report_roundtrip_rejects_an_altered_model_summary_in_both_mirrors(tmp_path, monkeypatch):
    # The homepage drops the edition badge for stale feeds. Use today's JST day.
    day = datetime.now(timezone(timedelta(hours=9))).date()
    monkeypatch.setattr(report_dashboard, "load_watch", lambda _: None)
    root = Path(__file__).resolve().parents[1]
    for folder in ["scripts", "presentations/day_slides", "public-pages/api/auto_daily_report", "public-pages/news"]:
        (tmp_path / folder).mkdir(parents=True)
    script = tmp_path / "scripts/build-homepage-latest.js"
    shutil.copy2(root / "scripts/build-homepage-latest.js", script)
    shutil.copy2(root / "index.html", tmp_path / "index.html")
    (tmp_path / f"presentations/day_slides/day_slide_{day:%Y_%m_%d}.html").write_text(
        "<title>日次スライド</title><h1>独立したスライド</h1>", encoding="utf-8")
    (tmp_path / "public-pages/news/archive_index.json").write_text(json.dumps([{"date": str(day), "count": 1}]))
    (tmp_path / "public-pages/news/search_index.json").write_text("[]")
    headline = dict(title="新しい言語モデルが発表されました", url="https://example.org/announcement",
                    source="公式情報", category="Product", score=80, processing_status="llm",
                    summary="日本語の文章を生成する言語モデルが発表されました。")
    provider = Recorder()
    models = LLMProcessor(provider).process_benchmarks([
        candidate(), candidate(name="other/Voice", url="https://huggingface.co/other/Voice", likes=88,
                               pipeline_tag="automatic-speech-recognition",
                               tagline="HuggingFace Trending Model (automatic-speech-recognition)"),
    ])
    assert not provider.calls
    quality = dict(validate_articles([headline, *models], min_articles=3, min_sources=2), provider="ollama",
                   model="local", date=str(day), edition="extended")
    text = tmp_path / f"{day:%m%d}.txt"
    DayFileFormatter().write([headline], text, day, benchmark_articles=models)
    parsed = dict(parse_daily_txt(text), edition="extended", model="local")
    html, report = generate_html(parsed, tmp_path / "presentations/daily_reports", "https://example.org/og.png")
    report_path = tmp_path / "presentations/auto_daily_report.html"
    report_path.write_text(html, encoding="utf-8")
    mirrors = [tmp_path / "presentations/auto_daily_report.json", tmp_path / "public-pages/api/auto_daily_report/latest.json"]
    for path in mirrors:
        path.write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setattr(daily_news_page, "DAILY_NEWS_DIR", tmp_path / "daily-news")
    monkeypatch.setattr(daily_news_page, "ARCHIVE_DIR", tmp_path / "daily-news/archive")
    daily_news_page.generate_daily_news(day, [headline], benchmark_articles=models, quality=quality)
    sync_daily_search(tmp_path)
    subprocess.run(["node", str(script)], cwd=tmp_path, check=True, capture_output=True)
    site = Source(root=tmp_path)
    normalized = normalize_daily_payload(site.json("daily-news/data.json"))
    assert [r["processing_status"] for r in normalized["items"]].count("source_metrics") == 2
    assert "quality and content passed" in verify(site, str(day), expected_edition="extended")
    model = report["models"][0]
    assert model["metrics"] == ["📥 12,345 downloads"]
    rendered = _render_model_row(1, model)
    assert rendered in html and "downloads" not in rendered
    model["metrics"] = ["📥 12,346 downloads"]
    for path in mirrors:
        path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(PublicationError, match="report model counters differ from source metrics"):
        verify(site, str(day), expected_edition="extended")
    model["metrics"] = ["📥 12,345 downloads"]
    # Alter all report copies together. A check comparing only mirrors would miss this.
    before = model["summary"]
    after = before.replace("12,345", "12,346")
    assert before != after and before in html
    report_path.write_text(html.replace(before, after), encoding="utf-8")
    model["summary"] = after
    for path in mirrors:
        path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(PublicationError, match="report model summary differs from source metrics"):
        verify(site, str(day), expected_edition="extended")
