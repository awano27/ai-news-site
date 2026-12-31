"""An offline run from source selection through both same-day publications."""
from datetime import timedelta
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from scripts.check_daily_publication import PublicationError, Source, verify
from scripts.check_x_freshness import check as check_x
from src.auto_collect import daily_news_page, html_report, html_report_archive, llm_provider, main, report_dashboard
from src.auto_collect.editions import (
    BASIC_MODEL, MAX_BASIC_ARTICLES, basic_candidates, basic_plan, edition_day, inherited_headlines,
)
from src.auto_collect.processor import _supported_basic_copy
from src.auto_collect.quality import filter_publishable, public_quality

ROOT = Path(__file__).resolve().parents[1]
DAY = edition_day()
YESTERDAY = DAY - timedelta(days=1)
STORIES = {
    "voice": "音声モデルが新たに公開されました",
    "pricing": "画像生成の料金が改定されました",
    "benchmark": "評価指標の改定が発表されました",
    "capacity": "推論基盤の増強が発表されました",
    "satellite": "衛星写真から災害の範囲を推測する研究",
    "robotics": "ロボット制御の学習環境を整備",
}


def raw(key, rank=1, source=None, when=None):
    return {
        "name": key,
        "description": "An AI research organisation published information about " + key,
        "rss_source": source or f"Feed {rank}",
        "source_rank": rank,
        "links": {"official": f"https://example.org/news/{key}"},
        "published_at": when or f"{DAY}T03:00:00+09:00",
    }


def test_basic_candidates_have_a_bounded_jst_window_and_do_not_starve_smaller_feeds():
    rows = [raw(str(i)) for i in range(20)]
    rows += [
        raw("voice", 2, when=f"{YESTERDAY - timedelta(days=1)}T15:00:00Z"),
        raw("stale", when=f"{YESTERDAY - timedelta(days=1)}T14:59:59Z"),
        raw("future", when=f"{DAY}T15:00:00Z"), raw("bad", when="not-a-date"),
        dict(raw("empty"), description=""), dict(raw("unsafe"), links={"official": "javascript:void(0)"}),
        dict(raw("headline" * 10), description="headline" * 10),
        dict(raw("weather", 3, "GIGAZINE"), description="A general weather story with no technology topics."),
    ]
    selected = basic_candidates(rows + [rows[0]], DAY)
    assert len(selected) == MAX_BASIC_ARTICLES == len({row["name"] for row in selected})
    assert selected[1]["name"] == "voice"
    assert all(row["name"] == "voice" or row["name"].isdigit() for row in selected)


def test_basic_known_dates_and_invalid_metadata_fail_closed(tmp_path):
    data = tmp_path / "daily-news/data.json"
    data.parent.mkdir()
    assert basic_plan(tmp_path, DAY)
    for edition in ["extended", "basic", None]:
        data.write_text(json.dumps({"date": str(DAY), "edition": edition}))
        assert not basic_plan(tmp_path, DAY)
        assert not basic_plan(tmp_path, YESTERDAY)
        assert basic_plan(tmp_path, DAY + timedelta(days=1))
    data.write_text("{}")
    with pytest.raises(ValueError):
        basic_plan(tmp_path, DAY)


@pytest.mark.parametrize("feed", ["The Verge AI", "TechCrunch AI", "GIGAZINE", "MIT Tech Review"])
def test_broad_outlets_need_evidence_of_an_ai_topic_in_the_excerpt(feed):
    unrelated = dict(raw("phone reviews", source=feed), description="The new phone has a screen and a larger battery.")
    included = dict(raw("research", source=feed), description="A research team has released a language model for speech.")
    assert basic_candidates([unrelated, included], DAY) == [included]


@pytest.mark.parametrize("flags", [
    ["--provider", "llama_cpp"], ["--provider", "nvidia", "--edition", "basic"],
    ["--provider", "llama_cpp", "--edition", "extended"], ["--quality-only"],
])
def test_cli_cannot_route_a_basic_edition_or_preview_to_another_provider(monkeypatch, flags):
    monkeypatch.setattr(sys, "argv", ["main", *flags])
    with pytest.raises(SystemExit) as result:
        main.parse_args()
    assert result.value.code == 2


def test_basic_provider_has_a_fixed_local_endpoint_and_structured_output(monkeypatch):
    calls = []

    def post(url, json, **kwargs):
        calls.append((url, json))
        return SimpleNamespace(status_code=200, json=lambda: {
            "choices": [{"finish_reason": "stop", "message": {"content": "OK"}}]})

    monkeypatch.setattr(llm_provider.requests, "post", post)
    monkeypatch.setenv("OLLAMA_BASE_URL", "https://invalid.example")
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    provider = llm_provider.make_provider("llama_cpp")
    assert provider.available and provider.chat("public feed") == "OK"
    assert {url for url, _ in calls} == {"http://127.0.0.1:18089/v1/chat/completions"}
    assert "response_format" not in calls[0][1]
    assert calls[1][1]["model"] == BASIC_MODEL
    schema = calls[1][1]["response_format"]["json_schema"]
    assert schema["strict"] and set(schema["schema"]["required"]) == {"title_ja", "summary", "category", "score"}


@pytest.mark.parametrize("text,ok", [
    ("公開したと発表しました。", True), ("モデル３.５を発表しました。", True),
    ("3.5%向上しました。", False), ("利用者は900万人です。", False),
    ("<script>リンク</script>", False), ("紹介 https://invalid.example", False),
    ("業界内の競争 pressures が強まった。", False),
])
def test_basic_copy_cannot_introduce_figures_urls_or_markup(text, ok):
    assert _supported_basic_copy({"title_ja": "新モデル", "summary": text}, "release 3.5") is ok


def test_basic_copy_distinguishes_nationalization_from_internationalization():
    copy = {"title_ja": "AIの国際化", "summary": "検討しています。"}
    assert not _supported_basic_copy(copy, "U.S. officials are exploring soft nationalization of AI.")
    assert _supported_basic_copy(copy, "Internationalization of AI")
    assert _supported_basic_copy({**copy, "title_ja": "AIの国有化"}, "Nationalizing AI")


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    root = tmp_path
    for folder in ("input/day", "scripts", "public-pages/news", "presentations/day_slides"):
        (root / folder).mkdir(parents=True)
    for filename in ("scripts/build-homepage-latest.js", "index.html"):
        shutil.copyfile(ROOT / filename, root / filename)
    (root / f"presentations/day_slides/day_slide_{YESTERDAY:%Y_%m_%d}.html").write_text(
        "<title>前日のスライド</title><h1>前日の発表資料</h1>", encoding="utf-8")
    (root / "public-pages/news/archive_index.json").write_text("[]")
    (root / "public-pages/news/search_index.json").write_text("[]")
    archive = root / "presentations/daily_reports"
    for module, pairs in [
        (main, {"INPUT_DAY_DIR": root / "input/day", "PROJECT_ROOT": root, "LOG_DIR": root / "logs"}),
        (html_report, {"OUTPUT_PATH": root / "presentations/auto_daily_report.html",
                       "JSON_OUTPUT_PATH": root / "presentations/auto_daily_report.json",
                       "ARCHIVE_DIR": archive, "PUBLIC_API_DIR": root / "public-pages/api/auto_daily_report"}),
        (html_report_archive, {"ARCHIVE_DIR": archive, "ARCHIVE_INDEX_PATH": archive / "index.json",
                               "SEARCHABLE_INDEX_PATH": archive / "searchable.json"}),
        (daily_news_page, {"DAILY_NEWS_DIR": root / "daily-news", "ARCHIVE_DIR": root / "daily-news/archive"}),
    ]:
        for attr, path in pairs.items():
            monkeypatch.setattr(module, attr, path)

    def command(args, **opts):
        if args[0] == sys.executable:
            args[1] = str(ROOT / args[1])
        return subprocess.run(args, **opts)

    monkeypatch.setattr(main, "subprocess", SimpleNamespace(run=command))
    monkeypatch.setattr(main, "setup_logging", lambda: None)
    monkeypatch.setattr(main, "edition_day", lambda: DAY)
    monkeypatch.setattr(html_report.ogp_generator, "render", lambda **kw: None)
    monkeypatch.setattr(report_dashboard, "load_watch", lambda _: None)
    result = SimpleNamespace(root=root, source=Source(root), mode="basic", calls=[], extra=True, preview=False,
                             additions=["capacity"])
    monkeypatch.setattr(main, "parse_args", lambda: SimpleNamespace(
        edition=result.mode, provider="llama_cpp" if result.mode == "basic" else "ollama",
        date=DAY, quality_only=result.preview, force=True))

    def local_collector():
        if result.mode == "basic":
            pytest.fail("basic edition attempted local/auxiliary collection")
        return SimpleNamespace(collect=lambda day: [])

    for name in ("XBookmarksCollector", "HFPapersCollector", "HNAutoCollector", "GitHubTrendingCollector",
                 "BenchmarkCollector", "FundingCollector"):
        monkeypatch.setattr(main, name, local_collector)
    monkeypatch.setattr(main.model_watch, "collect", lambda _: local_collector())
    monkeypatch.setattr(main, "RSSAutoCollector", lambda: SimpleNamespace(collect=lambda day: [
        raw("voice"), raw("pricing"), raw("benchmark", rank=2)]))
    monkeypatch.setattr(main, "JPCollector", lambda: SimpleNamespace(
        collect=lambda day: [raw(key, rank=3) for key in result.additions]
        if result.mode == "extended" and result.extra else []))

    def chat(prompt):
        key = next(key for key in STORIES if key in prompt)
        result.calls.append(key)
        return json.dumps({"title_ja": STORIES[key], "summary": "開発元が新しい仕様の詳細を公開しました。",
                           "category": "Product", "score": 90 if key in result.additions else 75}, ensure_ascii=False)

    monkeypatch.setattr(main, "make_provider", lambda name: SimpleNamespace(
        name=name, available=True, chat=chat, config=SimpleNamespace(
            model=BASIC_MODEL if name == "llama_cpp" else "gemma3:4b")))
    return result


def test_preview_cannot_write_daily_outputs_or_use_private_inputs(pipeline):
    pipeline.preview = True
    main.main()
    assert sorted(pipeline.calls) == ["benchmark", "pricing", "voice"]
    assert not (pipeline.root / "daily-news/data.json").exists()
    assert not list((pipeline.root / "input/day").iterdir())
    assert pipeline.source.json(f"logs/daily_quality_{DAY}.json")["status"] == "passed"


def test_jst_rollover_stops_before_write(pipeline, monkeypatch):
    days = iter([DAY, DAY + timedelta(days=1)])
    monkeypatch.setattr(main, "edition_day", lambda: next(days))
    with pytest.raises(SystemExit, match="before rendering"):
        main.main()
    assert not list((pipeline.root / "input/day").iterdir())


def test_real_render_upgrade_and_late_cloud_noop(pipeline, capsys):
    main.main()
    source = pipeline.source
    assert "basic edition" in verify(source, str(DAY), True, require_archive=True, expected_edition="basic")
    with pytest.raises(PublicationError, match="expected extended"):
        verify(source, str(DAY), expected_edition="extended")
    daily = source.json("daily-news/data.json")
    assert daily["total"] == 3 and not daily["x_count"]
    assert check_x(pipeline.root, 0) == 0 and "::warning::" in capsys.readouterr().out
    originals = {item["url"]: item["summary"] for item in daily["items"]}
    pipeline.mode = "extended"
    pipeline.calls.clear()
    main.main()
    assert pipeline.calls == ["capacity"]
    assert "extended edition" in verify(source, str(DAY), True, require_archive=True)
    after = source.json("daily-news/data.json")
    inherited = {item["url"]: item["summary"] for item in after["items"] if item.get("summary_model")}
    assert inherited == originals and after["quality"]["inherited_count"] == 3
    assert after["total"] == 4 and not after["x_count"] and check_x(pipeline.root, 0) == 1
    for edition in ("extended", "basic"):
        pipeline.mode = edition
        main.main()
        assert "PUBLICATION_SUPERSEDED:" in capsys.readouterr().out
        assert source.json("daily-news/data.json") == after
        assert pipeline.calls == ["capacity"]


def test_extended_edition_can_run_first_and_protect_itself(pipeline):
    pipeline.mode = "extended"
    main.main()
    assert "extended edition" in verify(pipeline.source, str(DAY), True, require_archive=True)
    assert len(pipeline.calls) == 4 and not basic_plan(pipeline.root, DAY)


def test_upgrade_preserves_morning_urls_and_scores_additions_by_the_same_criteria(pipeline):
    main.main()
    before = pipeline.source.json("presentations/auto_daily_report.json")["headlines"]
    pipeline.additions = ["capacity", "satellite", "robotics"]
    pipeline.mode = "extended"
    main.main()
    after = pipeline.source.json("presentations/auto_daily_report.json")["headlines"]
    assert len(after) == 6
    assert sorted(row["editorial"]["model_score"] for row in after) == [75] * 3 + [90] * 3
    assert all(row["score"] == round(100 * sum(row["editorial"]["criteria"].values()) / 6) for row in after)
    assert {row["url"] for row in before} == {row["url"] for row in after if row["editorial"]["model_score"] == 75}
    assert "extended edition" in verify(pipeline.source, str(DAY), True, require_archive=True)


def test_high_scoring_additions_cannot_crowd_out_inherited_articles(tmp_path):
    from src.auto_collect.formatter import DayFileFormatter
    from src.auto_collect.html_report_parser import parse_daily_txt
    rows = [{"title": f"記事{i}", "score": i, "source": "Feed", "url": f"https://example.org/{i}",
             "summary": "開発者向けの機能が公開されました。", **({"summary_model": BASIC_MODEL} if i < 12 else {})}
            for i in range(30)]
    path = tmp_path / f"{DAY:%m%d}.txt"
    DayFileFormatter().write(rows, path, DAY)
    assert [row["url"] for row in parse_daily_txt(path)["headlines"]] == [
        rows[i]["url"] for i in [29, 28, 27, *reversed(range(12))]]


def test_rejected_bookmark_details_and_private_notes_never_enter_public_outputs(pipeline):
    kept = {"title": "モデル更新の報告", "url": "https://x.com/example/status/1", "rss_source": "X",
            "summary": "開発者向けの機能が公開されました。", "processing_status": "llm",
            "x_curated": True, "ai_related": True, "x_note": "never-publish-this-note"}
    denied = {**kept, "url": "https://x.com/private/status/2", "title": "非公開のタイトル", "ai_related": False}
    _, quality = filter_publishable([kept, denied])
    assert quality["excluded"][0]["url"] == denied["url"]
    expected = [{"index": 2, "errors": ["not AI-related"]}]
    assert public_quality(quality)["excluded"] == expected
    legacy = {"excluded": [{"index": 2, "url": denied["url"], "title": denied["title"],
                           "errors": ["not AI-related"]}]}
    assert public_quality(legacy)["excluded"] == expected
    daily_news_page.generate_daily_news(DAY, [], x_articles=[kept], quality=quality)
    for name in ("daily-news/data.json", "daily-news/index.html", f"daily-news/archive/{DAY}.html"):
        text = pipeline.source.text(name)
        assert kept["url"] in text and kept["x_note"] not in text
        assert denied["url"] not in text and denied["title"] not in text
    assert quality["excluded"][0]["url"] == denied["url"]


def test_no_new_articles_cannot_replace_a_good_basic_edition(pipeline):
    main.main()
    before = pipeline.source.read("daily-news/data.json")
    pipeline.mode = "extended"
    pipeline.extra = False
    with pytest.raises(SystemExit):
        main.main()
    assert pipeline.source.read("daily-news/data.json") == before


def test_incomplete_upgrade_fails_verification(pipeline):
    main.main()
    source = pipeline.source
    for name in ("daily-news/data.json", "presentations/auto_daily_report.json",
                 "public-pages/api/auto_daily_report/latest.json", f"public-pages/news/daily/{DAY}.json",
                 "news/latest.json", "daily-news/index.html", f"daily-news/archive/{DAY}.html",
                 "presentations/auto_daily_report.html",
                 f"presentations/daily_reports/auto_daily_report_{DAY:%Y_%m_%d}.html", "index.html"):
        path = pipeline.root / name
        text = path.read_text(encoding="utf-8")
        changed = text.replace("basic", "extended") if path.suffix == ".json" else text.replace("基本版", "拡張版")
        assert changed != text, name
        path.write_text(changed, encoding="utf-8")
        with pytest.raises(PublicationError, match="edition"):
            verify(source, str(DAY), True, require_archive=True)
        path.write_text(text, encoding="utf-8")
    for field, bad in [("processing_status", "fallback"), ("type", "x"), ("published_at", "2020-01-01"),
                       ("summary", "この機能は日本でも無料で利用できるようになりました。")]:
        data = source.json("daily-news/data.json")
        data["items"][0][field] = bad
        with pytest.raises(ValueError, match="Invalid inherited"):
            inherited_headlines(data, DAY)


def _feature_story(title, summary, slug, **extra):
    from src.auto_collect.copy_quality import check_record

    return {"title": title, "summary": summary, "url": f"https://example.org/{slug}",
            "source": "Feed", "processing_status": "llm", "published_at": DAY.isoformat(),
            "copy_check": check_record(title, summary, 1), **extra}


def _previous_feature(item):
    from src.auto_collect.dedup import canonical_url, story_signals
    from src.auto_collect.editorial import History, LOOKBACK

    entry = (YESTERDAY.isoformat(), item)
    return History(LOOKBACK, {canonical_url(item["url"]): entry}, {item["copy_check"]["title_hash"]: entry},
                   {name: [entry] for name in story_signals(item["title"])[1]})


@pytest.mark.parametrize("first,second", [
    ("会議要約", "在庫管理"),
    ("音声の文字起こし", "音声の話者分離"),
    ("注文履歴の一括保存", "注文履歴の一括削除"),
    ("ファイル追加", "ファイル公開"),
    ("ふりがな", "よみあげ"),
    ("meeting summaries", "inventory tracking"),
])
def test_distinct_features_of_one_service_are_not_the_same_release(first, second):
    from src.auto_collect.dedup import dedup_across_sections, deduplicate, same_story
    from src.auto_collect.editorial import curate

    def feature(name, phase, slug):
        title = f"Google、Geminiの{name}を{phase}公開"
        if name.isascii():
            title = f"Google launches {name} for Gemini"
        return _feature_story(title, f"GoogleはGeminiの{name}を{phase}公開しました。", slug)

    prior = feature(first, "プレビュー", "preview")
    current = feature(second, "一般", "release")
    other = feature(first, "一般", "other")
    assert not same_story(prior, current)
    raw_rows = [dict(name=r["title"], links={"official": r["url"]}) for r in (other, current)]
    assert len(deduplicate(raw_rows)) == 2
    assert len(dedup_across_sections(headlines=[other, current])[0]) == 2
    story = curate([current], _previous_feature(prior), {})[0]["editorial"]
    assert (story["status"], story["previous_date"], story["delta"]) == ("new", "", "")
    same_url = curate([dict(current, url=prior["url"])], _previous_feature(prior), {})[0]["editorial"]
    assert same_url["status"] == "repeat" and not same_url["delta"]


def test_matching_feature_keeps_its_sources_and_only_the_confirmed_transition():
    from src.auto_collect.dedup import dedup_across_sections
    from src.auto_collect.editorial import curate

    prior = _feature_story("Google、Geminiの会議要約機能をプレビュー公開",
                           "GoogleはGeminiの会議要約をプレビュー公開しました。", "preview")
    morning = _feature_story("Google、Geminiの会議要約を一般公開",
                             "GoogleはGeminiの会議要約を一般公開しました。", "morning", summary_model=BASIC_MODEL)
    outlet = _feature_story("GoogleがGeminiで会議要約機能の提供を開始",
                            "GoogleはGeminiの会議要約を一般公開しました。", "other", source="Other")
    merged = dedup_across_sections(headlines=[outlet, morning])[0]
    assert [r["url"] for r in merged] == [morning["url"]]
    row = curate(merged, _previous_feature(prior), {})[0]
    assert row["editorial"]["related_sources"] == [{"url": outlet["url"], "source": "Other"}]
    assert row["editorial"]["status"] == "followup"
    assert row["editorial"]["delta"] == "プレビューから一般公開に変わりました。"


def test_generic_release_titles_do_not_override_explicit_features_in_the_lead():
    from src.auto_collect.dedup import same_story
    from src.auto_collect.editorial import curate

    prior = _feature_story("Google、Geminiをプレビュー公開",
                           "GoogleはGeminiの会議要約をプレビュー公開しました。", "early")
    new = _feature_story("Google、Geminiを一般公開",
                         "GoogleはGeminiの在庫管理を一般公開しました。", "ga")
    assert not same_story(prior, new)
    story = curate([new], _previous_feature(prior), {})[0]["editorial"]
    assert story["status"] == "new" and not story["delta"]


def test_description_before_model_name_is_not_a_separate_feature_release():
    from src.auto_collect.dedup import same_story

    first = _feature_story("OpenAI、GPT-Live-1.2発表　多機能AIモデル",
                           "OpenAIが、視聴・発話・映像認識を同時処理するGPT-Live-1.2を発表。", "first")
    other = _feature_story("GPT-Live-1.2でフルデュプレックスビデオを実現",
                           "OpenAIはGPT-Live-1.2を発表。", "second")
    assert same_story(first, other)


def test_same_generic_headline_is_not_proof_of_the_same_feature_or_reviewed_event():
    from src.auto_collect.dedup import same_story
    from src.auto_collect.editorial import curate

    title = "Google、Geminiの機能を発表"
    old = _feature_story(title, "GoogleはGeminiの会議要約を一般公開しました。", "old")
    new = _feature_story(title, "GoogleはGeminiの在庫管理を一般公開しました。", "new")
    assert not same_story(old, new)
    assert curate([new], _previous_feature(old), {})[0]["editorial"]["status"] == "new"
    old["reviewed_summary"] = {"event": "earlier-event"}
    new.update(summary=old["summary"], reviewed_summary={"event": "another-event"})
    assert curate([new], _previous_feature(old), {})[0]["editorial"]["status"] == "new"


def _published_yesterday(root, *rows):
    folder = root / "public-pages/news/daily"
    folder.mkdir(parents=True, exist_ok=True)
    items = [{"type": "news", "title": f"前日に掲載した記事{n}", "source": "Feed", "summary": "", **row}
             for n, row in enumerate(rows)]
    (folder / f"{YESTERDAY}.json").write_text(
        json.dumps({"date": str(YESTERDAY), "items": items}, ensure_ascii=False), encoding="utf-8")


def _history(root, *keys):
    from src.auto_collect.editorial import load_history

    _published_yesterday(root, *({"url": raw(key)["links"]["official"] + "?utm_source=feed"} for key in keys))
    return load_history(root, DAY)


def test_basic_edition_uses_repeats_only_up_to_the_floor(tmp_path):
    old = [f"old{n}" for n in range(12)]
    history = _history(tmp_path, *old)
    repeats = [raw(key, 1) for key in old]

    def names(fresh):
        rows = [raw(f"new{n}", 2 + n % 2) for n in range(fresh)]
        return [row["name"] for row in basic_candidates(repeats + rows, DAY, history)]

    assert len(names(20)) == MAX_BASIC_ARTICLES and not any(name in old for name in names(20))
    assert sorted(names(11)) == sorted(f"new{n}" for n in range(11))
    quiet = names(2)
    assert quiet[:2] == ["new0", "new1"] and len(quiet) == 10 and set(quiet[2:]) <= set(old)
    assert len(names(0)) == 10


def test_a_repository_is_listed_once_while_news_repeats_expire_after_a_week(tmp_path):
    from src.auto_collect.editorial import load_history

    def published(back):
        root = tmp_path / str(back)
        path = root / f"public-pages/news/daily/{DAY - timedelta(days=back)}.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"date": path.stem, "items": [
            {"url": "https://github.com/acme/seen", "title": "acme/seen", "source": "GitHub Trending", "type": "news"},
            {"url": raw("voice")["links"]["official"], "title": STORIES["voice"], "source": "Official", "type": "news",
             "summary": "開発元が新しい仕様の詳細を公開しました。"}]}, ensure_ascii=False), encoding="utf-8")
        history = load_history(root, DAY)
        return history.published({"url": "https://github.com/acme/seen"}), history.published(raw("voice")), history.days

    assert published(7) == (True, True, 1)
    assert published(8) == published(30) == (True, False, 0)
    assert published(31) == (False, False, 0)


@pytest.mark.parametrize("fresh", [10, 20])
def test_one_busy_outlet_still_leaves_a_second_source_for_the_gate(tmp_path, fresh):
    history = _history(tmp_path, "same", "other")
    rows = [raw(f"new{n}", source="Busy") for n in range(fresh)]
    selected = basic_candidates(rows + [raw("same", source="Busy"), raw("other", source="Quiet")], DAY, history)
    assert {row["rss_source"] for row in selected} == {"Busy", "Quiet"}
    assert len(selected) == min(fresh + 1, MAX_BASIC_ARTICLES)


def test_a_merged_copy_of_a_published_story_is_a_repeat(tmp_path):
    history = _history(tmp_path, "voice")
    merged = dict(raw("capacity"), related_sources=[{"url": raw("voice")["links"]["official"], "source": "Other"}])
    assert history.published(merged) and not history.published(raw("capacity"))


def test_extended_edition_never_summarizes_a_repeat_and_retains_the_basic_ones(pipeline, monkeypatch, caplog):
    sample = {"name": "acme/seen", "url": "https://github.com/acme/seen", "tagline": "Seen", "stars": 90}
    _published_yesterday(
        pipeline.root, {"url": raw("voice")["links"]["official"]}, {"url": raw("satellite")["links"]["official"]},
        {"url": sample["url"], "title": "acme/seen", "source": "GitHub Trending"})
    main.main()
    # Three stories are below the floor, so the basic edition kept its repeat.
    basic_urls = {item["url"] for item in pipeline.source.json("daily-news/data.json")["items"]}
    assert raw("voice")["links"]["official"] in basic_urls and len(basic_urls) == 3
    pipeline.mode = "extended"
    pipeline.additions = ["capacity", "satellite"]
    pipeline.calls.clear()
    listed = []
    risers = [dict(sample, name=f"acme/{n}", url=f"https://github.com/acme/{n}") for n in range(9)]
    monkeypatch.setattr(main, "GitHubTrendingCollector",
                        lambda: SimpleNamespace(collect=lambda day: [sample, *risers]))
    monkeypatch.setattr(main.LLMProcessor, "process_github_repos", lambda self, rows: listed.extend(rows) or [])
    with caplog.at_level("INFO"):
        main.main()
    assert pipeline.calls == ["capacity"]
    # A listed repository gives its place to the next one.
    assert listed == risers[:8]
    after = {item["url"] for item in pipeline.source.json("daily-news/data.json")["items"]}
    assert after == basic_urls | {raw("capacity")["links"]["official"]}
    assert "Repeats: dropped 1 news, 1 GitHub, 0 funding" in caplog.text
