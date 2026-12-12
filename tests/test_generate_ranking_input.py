from pathlib import Path

from bs4 import BeautifulSoup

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
