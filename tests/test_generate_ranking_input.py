from pathlib import Path

from bs4 import BeautifulSoup

from scripts import generate_ranking_input as ranking_input
from src.generators.ranking_data_parser import safe_source_url
from src.generators.ranking_report_generator import RankingReportGenerator
from scripts.generate_ranking_input import (
    _build_ranking_section,
    _items_from_report_html,
    apply_quality_gate,
    is_ai_relevant,
    is_ai_relevant_item,
    is_denied_title,
    title_has_ai_signal,
)


def _item(title, *, blurb="", stars=4, category="tech", raw_category=None):
    return {
        "title": title,
        "blurb": blurb,
        "stars": stars,
        "category": category,
        "raw_category": raw_category if raw_category is not None else category,
        "source": {"name": "test"},
    }


def test_taalas_triple_collapses():
    items = [
        _item(
            "AMD、Taalas買収によりシリコンへのモデル刻み込みで推論性能向上を目指す",
            blurb="AMDがTaalasを買収",
            stars=4,
            category="hardware",
        ),
        _item(
            "AMD、Taalas買収によりシリコンにモデルを刻み込み、推論性能向上を目指す",
            blurb="AMDがシリコンへのモデル刻み込み技術を持つTaalasを買収し、AI推論のパフォーマンス向上を図る。",
            stars=4,
            category="hardware",
        ),
        _item(
            "AMD、AIモデルの基盤を半導体に組み込むTaalas買収へ",
            blurb="AMDがAI推論特化チップ開発企業Taalasを買収。AIモデルの構造を半導体に直接組み込み、高速化を目指す。",
            stars=4,
            category="hardware",
        ),
    ]
    kept, dropped = apply_quality_gate(items)
    assert len(kept) == 1
    assert "Taalas" in kept[0]["title"]
    assert sum(1 for d in dropped if d.get("dropped_as") == "duplicate") == 2


def test_kumamoto_dropped_even_when_mislabeled_ai_model():
    item = _item(
        "熊本県で最大震度7の地震発生、M7．1と推定",
        blurb="熊本県宇城市を震源とするM7．1の地震が発生。宇城市・氷川町で震度7観測。",
        stars=5,
        category="tech",
        raw_category="AI Model",
    )
    assert is_denied_title(item["title"])
    assert not is_ai_relevant_item(item)
    kept, dropped = apply_quality_gate([item])
    assert kept == []
    assert dropped[0]["dropped_as"] == "denylist"


def test_writing_by_hand_dropped_brain_ai_substring():
    title = "Writing by hand is good for your brain"
    assert "ai" in title.lower()  # brain contains ai — must not count
    assert not title_has_ai_signal(title)
    item = _item(
        title,
        blurb="手書きが脳に与える認知的メリット。AIツール普及で手書き機会が激減する現代に逆張り。",
        stars=4,
        category="ai technology",
        raw_category="AI Technology",
    )
    assert not is_ai_relevant_item(item)
    kept, _ = apply_quality_gate([item])
    assert kept == []


def test_retailers_like_false_positive_dropped():
    title = "Local retailers report strong weekend sales"
    assert "ai" in title.lower()  # retailers contains ai — must not count
    assert not title_has_ai_signal(title)
    item = _item(title, blurb="Store traffic rose after a holiday campaign.", stars=3, category="biz")
    assert not is_ai_relevant_item(item)
    kept, dropped = apply_quality_gate([item])
    assert kept == []
    assert dropped[0]["dropped_as"] == "not_ai"


def test_grok_bot_kept():
    item = _item(
        "Grok Bot：専用クラウドPCを持つ常時稼働AI同僚——チャットから「チーム」へ",
        blurb="xAIがEarly beta公開。Botごとに持続するクラウドPCを持ち、仕事を完遂する常時稼働AI同僚。",
        stars=5,
        category="tech",
    )
    assert title_has_ai_signal(item["title"])
    assert is_ai_relevant_item(item)
    kept, dropped = apply_quality_gate([item])
    assert len(kept) == 1
    assert "Grok Bot" in kept[0]["title"]
    assert dropped == []


def test_is_ai_relevant_required_cases():
    assert title_has_ai_signal("Codexサンドボックスの紹介")
    assert not title_has_ai_signal("A codexhibit for local artists")
    assert is_ai_relevant("メラノーマ治療個別化ワクチン第III相臨床試験で良好な結果", "") is False
    assert is_ai_relevant(
        "モデルナとメルク、メラノーマ治療個別化ワクチン第III相臨床試験で良好な結果",
        "mRNAワクチンと免疫チェックポイント阻害剤の併用",
    ) is False
    assert is_ai_relevant("砂糖入り飲料の摂取量と胃がんリスク", "") is False
    assert is_ai_relevant("LFM2.5-DSparkで推論速度が最大3.2倍", "") is True
    assert is_ai_relevant("ChatGPT Workを活用し生産時間を68%短縮", "") is True
    assert is_ai_relevant("AIで創薬するがんワクチンの第III相", "医療ニュース") is True
    assert is_ai_relevant("Writing by hand is good for your brain", "") is False
    assert is_ai_relevant("Local retailers report strong weekend sales", "") is False
    assert is_ai_relevant("NVIDIAが次世代GPUを発表", "") is True
    assert is_ai_relevant("Claude Codeのエージェント機能", "") is True
    assert is_ai_relevant("『装甲騎兵ボトムズ 灰色の魔女』完全新作、2026年8月公開決定", "サンライズが劇場公開") is False
    assert is_ai_relevant("業務改善の話", "社内でRAGとMCPを試験導入した") is True


def test_kioxia_earnings_dropped_even_with_ai_demand_token():
    title = 'キオクシア、大幅増益 - AI需要拡大が牽引'
    assert title_has_ai_signal(title)  # AI token would otherwise keep it
    assert is_denied_title(title)
    assert is_denied_title("Kioxia posts record profit as AI demand surges")
    item = _item(
        title,
        blurb='キオクシアの業績が前年比4倍超で記録的大幅増益に。AIサーバ需要急増が主要因。',
        stars=5,
        category="biz",
        raw_category="Business",
    )
    assert not is_ai_relevant_item(item)
    kept, dropped = apply_quality_gate([item])
    assert kept == []
    assert dropped[0]["dropped_as"] == "denylist"



def _render(tmp_path, lines):
    source = tmp_path / "input.txt"
    source.write_text(lines, encoding="utf-8")
    generator = RankingReportGenerator(output_dir=tmp_path)
    report = generator.generate_ranking_report(str(source), output_date="20261211")
    assert Path(report).name == "ai_ranking_report_20261211.html"
    return BeautifulSoup(Path(report).read_text(encoding="utf-8"), "html.parser")


def test_equal_score_report_keeps_sources_in_their_own_rows(tmp_path):
    daily = tmp_path / "auto_daily_report_2026_12_09.html"
    daily.write_text("""
        <div class="row"><span class="row-title">AI &lt;em&gt;news&lt;/em&gt;</span>
        <span class="row-cat">AI Model</span><span class="row-src">Journal</span>
        <span class="row-score">84</span><div class="row-tldr">first</div></div>
        <div class="row"><span class="row-title">AI business</span>
        <span class="row-cat">Business</span><span class="row-src">News</span>
        <span class="row-score">70</span><div class="row-tldr">other</div>
        <div class="d-url"><a href="https://example.org/a?a=1&amp;b=2">source</a></div></div>
    """, encoding="utf-8")
    lines, _ = _build_ranking_section(_items_from_report_html(daily))
    page = _render(tmp_path, lines)
    assert "注目2件" in page.title.text and "同点" in page.text
    assert not page.select(".ranking-number")
    assert "即時導入推奨" not in page.text and "KPI" not in page.text
    first, second = page.select(".ranking-item")
    assert first.select_one("a") is None and not first.select("em")
    assert second.a["href"] == "https://example.org/a?a=1&b=2"
    assert first.time["datetime"] == second.time["datetime"] == "2026-12-09"
    assert "Eng 4" in first.text and "Biz 4" in second.text


def test_old_ranking_input_and_shared_ranks(tmp_path):
    page = _render(tmp_path, """
1. **A**: A. Eng Tool: 4, Biz Eff: 3, 合計: 7. first.
2. **B**: B. Eng Tool: 3, Biz Eff: 4, 合計: 7. second.
3. **C**: C. Eng Tool: 3, Biz Eff: 2, 合計: 5. third.
""")
    assert [n.text for n in page.select(".ranking-number")] == ["1", "1", "3"]
    assert not page.select(".source a, .source time")
    assert "旧資料" in page.text


def test_ranking_links_reject_unsafe_or_incomplete_urls():
    for invalid in ("javascript:alert(1)", "//example.org", "https://", "https://u@host",
                    "https://[bad", "https://x:bad", 'https://x/"hello', "https://x/ hi"):
        assert not safe_source_url(invalid)
    assert safe_source_url("http://example.org/") == "http://example.org/"


def test_archive_retains_model_version_and_full_sentences(tmp_path):
    daily = tmp_path / "auto_daily_report_2026_12_19.html"
    description = (
        "Microsoft Copilotに「GPT-6.3 Astra」が追加されました。"
        "比較時にはモデル名、試行回数、単位が一致しているか確認します。" * 3
    )
    title = "GPT-6.3 Astra と .NET 10.0 の検証 " + "環境別の条件を解説 " * 7
    daily.write_text(f"""
        <div class="row"><span class="row-title">{title}</span>
        <span class="row-cat">AI Model</span><span class="row-src">ITmedia AI+</span>
        <span class="row-score">85</span><div class="row-tldr">Microsoft Copilotに「GPT-6</div>
        <div class="d-summary">{description}</div>
        <div class="d-url"><a href="https://example.org/post">記事</a></div></div>
    """, encoding="utf-8")
    lines, _ = _build_ranking_section(_items_from_report_html(daily))
    page = _render(tmp_path, lines)
    assert page.select_one(".ranking-title").text == title.strip()
    assert page.select_one(".ranking-item p").text == description
    assert not page.select(".ranking-number")
    assert "同点" not in page.text  # one article cannot be a tie


def test_archive_honors_news_eligibility_and_story_ids(tmp_path):
    daily = tmp_path / "auto_daily_report_2026_12_20.html"

    def row(text, url, *, source="媒体", attrs=""):
        return f"""
        <div class="row" {attrs}><span class="row-title">{text}</span>
        <span class="row-cat">AI Model</span><span class="row-src">{source}</span>
        <span class="row-score">85</span><div class="row-tldr">掲載テストです。</div>
        <div class="d-url"><a href="{url}">記事</a></div></div>
        """

    daily.write_text("".join([
        row("AI開発環境を公開", "https://example.org/a", attrs='data-story-id="launch"'),
        row("会社がAIサービスを提供", "https://other.org/b", attrs='data-story-id="launch"'),
        row("新製品AIチップ発売", "https://example.org/a?utm_source=rss"),
        row("AI市場の分析", "https://example.org/c", attrs='data-editorial-eligible="false"'),
        row("AI研究の進展", "https://example.org/d", attrs='data-story-status="repeat"'),
        row("AI for image", "https://github.com/foo/bar", source="GitHub Trending"),
        row("AI code", "https://huggingface.co/foo/bar", source="HuggingFace Trending"),
        row("AI空調", "javascript:alert(1)"),
    ]), encoding="utf-8")
    kept, dropped = apply_quality_gate(_items_from_report_html(daily))
    assert [it["title"] for it in kept] == ["AI開発環境を公開"]
    assert len(dropped) == 7
    lines, _ = _build_ranking_section(kept)
    page = _render(tmp_path, lines)
    assert [a["href"] for a in page.select("article a")] == [
        "https://example.org/a", "https://other.org/b",
    ]


def test_archive_uses_recent_articles_per_outlet_and_chronological_ties(tmp_path):
    articles = []
    for day in range(1, 32):
        item = _item(f"AIニュース {day}")
        item.update(report_date=f"2026-10-{day:02d}", source={"name": "A"})
        articles.append(item)
    minority = _item("AI機器")
    minority.update(report_date="2026-10-01", source={"name": "B"})
    lines, picked = _build_ranking_section([*articles, minority])
    assert len(picked) == 30
    assert picked[0]["title"] == "AIニュース 31"
    assert picked[-1]["title"] == "AI機器"
    page = _render(tmp_path, lines)
    assert "掲載日の新しい順" in page.text
    assert "要約の文字数" not in page.text and "ランキング" not in page.h1.text
    assert not page.select(".ranking-number, [itemprop='position']")
    assert page.select_one("article h3").text == "AIニュース 31"


def test_archive_with_distinct_scores_preserves_shared_rank_and_names_order(tmp_path):
    lines, _ = _build_ranking_section([
        _item("AI業務", stars=3), _item("AI研究", stars=4), _item("AI開発", stars=4),
    ])
    page = _render(tmp_path, lines)
    assert [n.text for n in page.select(".ranking-number")] == ["1", "1", "3"]
    assert "掲載時" in page.h1.text and "注目3件" in page.h1.text
    assert page.h1.text == page.title.text == page.select_one("meta[property='og:title']")["content"]
    assert "製品の性能" in page.text


def test_archive_copy_filter_rejects_fragments_before_source_merging():
    mixed = _item("エMBEDディングでAI検索", blurb="AIモデルを公開。")
    broken = _item("新AI機能を追加", blurb="Microsoft Copilotに「GPT-6")
    filler = _item("新型AI端末を発表", blurb="今後の動向に注目が必要です。")
    old_feed = _item("AIモデル", blurb="モデル配布ページです。")
    old_feed["source"]["name"] = "hf_trending"
    kept, dropped = apply_quality_gate([mixed, broken, filler, old_feed])
    assert not kept
    assert [it["dropped_as"] for it in dropped] == ["copy_quality"] * 3 + ["trend"]


def test_archive_prefers_reviewed_copy_without_overwriting_evidence(tmp_path, monkeypatch):
    url = "https://example.org/model"
    reviewed = {
        "title": "新しいAIモデルを発表", "summary": "新しいAIモデルを公開しました。",
        "tldr": "新モデル", "impact": "導入条件を確認。",
        "source_url": url, "source_date": "2026-12-17",
        "reviewed_at": "2026-12-20", "review_method": "ai_document_review",
        "kind": "発表", "category": "Hardware", "correction_note": "型番を訂正しました。",
    }
    monkeypatch.setattr(ranking_input, "load_reviewed_summaries", lambda: {url: reviewed})
    path = tmp_path / "auto_daily_report_2026_12_17.html"
    row = f"""
        <div class="row"><span class="row-title">元のAI見出し</span>
        <span class="row-score">85</span><span class="row-src">例</span>
        <div class="d-summary">元の本文です。</div>
        <div class="d-url"><a href="{url}">記事</a></div>
        {{evidence}}</div>"""
    path.write_text(row.format(evidence="") + row.format(evidence='<aside class="claim-evidence"></aside>'),
                    encoding="utf-8")
    corrected, original = ranking_input._load_items([path])
    assert (corrected["title"], corrected["blurb"]) == (reviewed["title"], reviewed["summary"])
    assert corrected["category"] == "hardware" and corrected["kind"] == "発表"
    assert "2026-12-20" in corrected["scope"]
    assert corrected["correction_note"] == "型番を訂正しました。"
    assert (original["title"], original["blurb"]) == ("元のAI見出し", "元の本文です。")
    assert not original["correction_note"]
    # Source text at the same URL has changed since the previous review.
    path.write_text(row.format(evidence="").replace('class="row"', 'class="row" data-editorial-eligible="true"'),
                    encoding="utf-8")
    current, = ranking_input._load_items([path])
    assert current["title"] == "元のAI見出し" and current["blurb"] == "元の本文です。"
    raw = {"title": "AI開発の新しい制約", "summary": "提供範囲が変わりました。",
           "source": {"url": url, "name": "例"}, "copy_check": {"source_hash": "a" * 64}}
    export = tmp_path / "2026-12-17.json"
    import json
    export.write_text(json.dumps({"sections": {"tech": [raw, {**raw, "processing_status": "fallback"}]}}))
    latest, failed = ranking_input._load_items([export])
    assert latest["title"] == raw["title"] and not failed["editorial_eligible"]
    reviewed["review_method"] = "ai_index_excerpt_review"
    path.write_text(row.format(evidence=""), encoding="utf-8")
    indirect, = ranking_input._load_items([path])
    assert not indirect["editorial_eligible"]


def test_preview_generation_uses_local_coverage_and_keeps_source_link(tmp_path, monkeypatch):
    monkeypatch.setattr(ranking_input, "NEWS_DIR", tmp_path)
    monkeypatch.setattr(ranking_input, "DAILY_REPORT_DIR", tmp_path)
    monkeypatch.setattr(ranking_input, "OUTPUT", tmp_path / "preview.txt")
    for day, feed in [(18, "TechCrunch Venture"), (19, "TechCrunch AI")]:
        (tmp_path / f"auto_daily_report_2026_12_{day}.html").write_text(f"""
            <div class="row" data-story-id="announcement">
              <span class="row-title">AIツールの提供条件を改定</span>
              <span class="row-score">81</span><span class="row-src">{feed}</span>
              <div class="d-summary">開発者が利用できるAPIの上限を変更しました。</div>
              <div class="d-url"><a href="https://example.org/{day}">記事</a></div>
              <div class="related-sources"><a href="https://example.net/report">別の媒体</a></div>
            </div>""", encoding="utf-8")
    assert ranking_input.main(["--output-date", "20261221"]) == 0
    page = _render(tmp_path, ranking_input.OUTPUT.read_text(encoding="utf-8"))
    assert "集計対象 2日分" in page.text
    assert "出典 2媒体" in page.text
    assert page.select_one(".source a")["href"] == "https://example.org/19"
    assert [a["href"] for a in page.select(".related a")] == [
        "https://example.net/report", "https://example.org/18",
    ]
    assert "2026年11月22日" in page.text and "2026年12月21日" in page.text
    assert "集計基準日 2026年12月21日（JST）" in page.select_one("footer").get_text()
    assert "JST" in page.text


def test_same_model_integration_is_not_the_release():
    rows = [
        _item("GPT‑6.3 Astraの発表", blurb="新しいモデルを発表。"),
        _item("GPT-6.3 AstraがMicrosoft Copilotで利用可能に", blurb="Copilotで提供を開始。"),
        _item("GPT-6.4 AstraがMicrosoft Copilotで利用可能に", blurb="Copilotの次期モデルを公開。"),
    ]
    kept, dropped = apply_quality_gate(rows)
    assert len(kept) == 3 and not dropped


def test_correction_notes_and_related_sources_are_escaped(tmp_path):
    item = _item("新型AIモデル", blurb="新しいAIモデルです。")
    item.update(
        correction_note="名称を訂正しました。<b>訂正</b>",
        related_sources=[
            {"source": "媒体", "url": "https://example.org/second"},
            {"source": "危険", "url": "javascript:alert(0)"},
        ],
    )
    lines, _ = _build_ranking_section([item])
    assert "javascript:" not in lines
    page = _render(tmp_path, lines)
    assert page.select_one(".related a")["href"] == "https://example.org/second"
    assert "名称を訂正" in page.select_one(".correction").text
    assert not page.select(".correction b")


def test_modern_story_keeps_delta_scope_and_actual_score(tmp_path):
    daily = tmp_path / "auto_daily_report_2026_12_21.html"
    daily.write_text("""
        <div class="row" data-editorial-eligible="true" data-story-status="followup">
          <span class="row-title">AI開発ツールが正式公開</span>
          <span class="row-score">83</span><span class="row-src">公式ブログ</span>
          <div class="d-summary">開発者向けに提供を開始しました。</div>
          <span class="story-label">続報 · 発表</span>
          <p class="story-delta"><b>前回からの変更</b>　試験版から正式版になりました。</p>
          <div class="story-notes"><details><p>該当した項目　日本語対応</p>
          <p class="story-scope">配信元の抜粋と照合</p></details></div>
          <div class="d-url"><a href="https://example.org/release">原文</a></div>
        </div>""", encoding="utf-8")
    items, dropped = apply_quality_gate(_items_from_report_html(daily))
    assert len(items) == 1 and not dropped
    page = _render(tmp_path, _build_ranking_section(items)[0])
    assert "前回からの変更 試験版から正式版" in page.select_one(".story-delta").text
    assert "発表" in page.select_one(".source").text
    assert "日本語対応" in page.select_one(".rating-details").text
    assert "配信元の抜粋" in page.select_one(".rating-details").text
    assert "83点" in page.text and "★4" in page.text and "6項目" in page.text
    assert "Eng" not in page.text and "Biz" not in page.text


def test_json_archives_do_not_default_to_the_highest_rating(tmp_path):
    daily = tmp_path / "2026-12-21.json"
    daily.write_text("""
        {"highlight": {"title": "AI機能を追加", "summary": "新しい機能です。",
            "sources": [{"name":"例","url":"https://example.org/no-score"}]},
         "sections": {"tech": [
            {"title": "AIソフトを発売", "summary": "正式版を発売しました。",
             "editorial": {"eligible":true,"score":100,"status":"new"},
             "source": {"name":"例","url":"https://example.org/scored"}},
            {"title": "AIチップの開発", "summary": "新世代を開発しました。", "stars":5,
             "editorial": {"eligible":false,"score":100},
             "source": {"name":"例","url":"https://example.org/excluded"}}
         ]}}
    """, encoding="utf-8")
    kept, dropped = apply_quality_gate(ranking_input._load_items([daily]))
    assert [it["stars"] for it in kept] == [5]
    assert {it["dropped_as"] for it in dropped} == {"missing_rating", "ineligible"}


def test_legacy_lead_qualifies_only_its_own_headline():
    forecast = _item("AIデータセンターの増設で排出量が急増",
                     blurb="排出量が急増する可能性を研究者が指摘した。")
    announcement = _item("AIアプリを公開した",
                         blurb="本日正式版を公開した。今後、対象地域を拡大する予定だ。")
    kept, dropped = apply_quality_gate([forecast, announcement])
    assert [it["title"] for it in kept] == [announcement["title"]]
    assert [it["dropped_as"] for it in dropped] == ["headline_qualification"]
