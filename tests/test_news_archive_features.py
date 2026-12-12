from pathlib import Path
import re


ARCHIVE = Path(__file__).resolve().parents[1] / "presentations" / "news_archive.html"


def test_archive_feature_cards_describe_only_supported_behavior():
    html = ARCHIVE.read_text(encoding="utf-8")
    grid = re.search(
        r'<div class="features-grid"(?P<attrs>[^>]*)>(?P<body>.*?)</div>\s*\n\s*</div>\s*\n\s*<div class="related">',
        html,
        re.DOTALL,
    )

    assert grid is not None
    assert "hidden" not in grid.group("attrs")

    assert grid.group("body").count('<div class="feature-card">') == 6

    copy = re.sub(r"<[^>]+>", " ", grid.group("body"))
    required_phrases = (
        "キーワード検索",
        "カテゴリ絞り込み",
        "日付範囲指定",
        "条件の組み合わせ",
        "日次ニュースの集約",
        "50件ずつ追加表示",
    )
    for phrase in required_phrases:
        assert phrase in copy

    assert "日次ニュースデータをまとめて確認できます。" in copy

    unsupported_phrases = ("重要度", "リアルタイム", "07:00", "4カテゴリ", "新しい日付順")
    for phrase in unsupported_phrases:
        assert phrase not in copy


def test_archive_url_history_and_filter_restoration():
    """Use a fixed local corpus so daily ingestion cannot change assertions."""
    import pytest
    from urllib.parse import parse_qs, urlsplit

    pw = pytest.importorskip("playwright.sync_api")
    rows = [
        dict(title="Claude Code 入門", date="2026-10-03", category="Business", source="A", url="https://example.org/a"),
        dict(title="Claude-Code 新機能", date="2026-10-01", category="business", source="B", url="https://example.org/a"),
        dict(title="Ｃｌａｕｄｅ　Ｃｏｄｅ", date="2026-10-02", category="tools", source="C", url="https://example.org/b"),
        dict(title="Claude Code 図解", date="2026-10-02", category="スライド", source="D", url="/slide", type="slide"),
    ]
    origin = "https://archive.invalid"
    path = "/presentations/news_archive.html"

    def serve(route):
        url = urlsplit(route.request.url)
        if url.path == path:
            route.fulfill(path=ARCHIVE)
        elif url.path == "/assets/js/archive-answers.js":
            route.fulfill(path=ARCHIVE.parents[1] / "assets/js/archive-answers.js")
        elif url.path == "/public-pages/news/search_index.json":
            route.fulfill(json=rows)
        else:
            route.fulfill(status=204, body="")

    with pw.sync_playwright() as runtime:
        if not Path(runtime.chromium.executable_path).exists():
            pytest.skip("Chromium is not installed")
        browser = runtime.chromium.launch()
        page = browser.new_page(viewport={"width": 375, "height": 812})
        page.set_default_timeout(4000)
        page.route("**/*", serve)
        page.add_init_script("""
            document.addEventListener('archive:results', event => {
                window.hits = event.detail.rows.map(row => row.url);
            });
            Object.defineProperty(navigator, 'clipboard', {
                value: {writeText: async url => {window.copied = url;}}
            });
        """)
        page.goto(origin + path + "?q=Claude+Code")
        page.wait_for_function("window.hits?.length === 3")
        expected = page.evaluate("window.hits")
        for query in ("Claude　Code", "Ｃｌａｕｄｅ－Ｃｏｄｅ", "claude-code"):
            page.fill("#newsQuery", query)
            assert page.evaluate("window.hits") == expected
        page.click("#searchResults summary")
        pw.expect(page.locator("#searchResults details li")).to_have_count(2)
        page.select_option("#newsCategory", "Business")
        page.fill("#newsFrom", "2026-10-01")
        page.fill("#newsTo", "2026-10-02")
        page.click("#shareSearch")
        url = page.evaluate("window.copied")
        assert parse_qs(urlsplit(url).query) == {
            "q": ["claude-code"], "category": ["Business"], "from": ["2026-10-01"], "to": ["2026-10-02"]
        }
        page.reload()
        pw.expect(page.locator(".result-card a")).to_have_text("Claude-Code 新機能")
        assert page.locator("#searchResults details").count() == 0
        page.fill("#newsFrom", "2026-11-01")
        pw.expect(page.locator("#searchHint")).to_contain_text("終了日")
        page.click("#widenSearch")
        assert page.evaluate("window.hits") == expected
        page.click("#resetSearch")
        assert page.url == origin + path
        browser.close()


def test_question_answers_need_explicit_permission_and_valid_evidence():
    import pytest
    from urllib.parse import urlsplit

    pw = pytest.importorskip("playwright.sync_api")
    rows = [
        dict(title="Astraの持続モード", summary="Astraの持続モードは数時間動作します。",
             date="2026-12-12", category="AI Model", source="Original", url="https://example.org/source"),
        dict(title="Astraの持続モード", summary="不正なURLの例", date="2026-12-11",
             category="AI Model", source="Other", url="javascript:alert(1)"),
    ]
    requests = []

    def serve(route):
        requests.append(route.request.url)
        path = urlsplit(route.request.url).path
        if path == "/presentations/news_archive.html":
            route.fulfill(path=ARCHIVE)
        elif path == "/assets/js/archive-answers.js":
            route.fulfill(path=ARCHIVE.parents[1] / "assets/js/archive-answers.js")
        elif path == "/public-pages/news/search_index.json":
            route.fulfill(json=rows)
        else:
            route.fulfill(status=204, body="")

    with pw.sync_playwright() as runtime:
        if not Path(runtime.chromium.executable_path).exists():
            pytest.skip("Chromium is not installed")
        browser = runtime.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(4000)
        page.route("**/*", serve)
        page.add_init_script("""
            window.created = 0;
            window.destroyed = 0;
            window.availability = 'downloadable';
            window.response = {source:1, quote:'Astraの持続モードは数時間動作します。', answer:'Astraは数時間動作します。'};
            Object.defineProperty(window, 'LanguageModel', { value: {
              availability: async () => window.availability,
              create: async () => {
                window.created++;
                return {
                  prompt: async () => JSON.stringify([window.response]),
                  destroy: () => {window.destroyed++;}
                };
              }
            } });
        """)
        page.goto("https://archive.invalid/presentations/news_archive.html")
        page.click("#searchAssist summary")
        initial = list(requests)
        page.fill("#answerQuestion", "Astraの持続モードとは？")
        page.click("#answerForm button")
        pw.expect(page.locator("#answerEvidence li")).to_have_count(1)
        pw.expect(page.locator("#answerEvidence")).to_contain_text("2026-12-12")
        pw.expect(page.locator("#summarizeEvidence")).to_be_hidden()
        assert page.evaluate("created") == 0
        page.evaluate("window.availability = 'available'")
        page.click("#answerForm button")
        pw.expect(page.locator("#summarizeEvidence")).to_be_visible()
        assert page.evaluate("created") == 0
        page.click("#summarizeEvidence")
        pw.expect(page.locator("#answerSummary a")).to_have_attribute("href", rows[0]["url"])
        pw.expect(page.locator("#answerSummary")).to_contain_text("Astraは数時間動作します。")
        assert page.evaluate("destroyed") == 1
        for value in ({"source": 2}, {"answer": "Astraは99時間動作します。"},
                      {"quote": "存在しない出典からの引用です。"}, {"answer": "<img src=x onerror=alert(1)>"}):
            page.evaluate("""patch => {
              window.response = {source:1, quote:'Astraの持続モードは数時間動作します。',
                                 answer:'Astraは数時間動作します。', ...patch};
            }""", value)
            page.click("#answerForm button")
            page.click("#summarizeEvidence")
            pw.expect(page.locator("#answerState")).to_contain_text("抜粋のみ")
            pw.expect(page.locator("#answerSummary")).to_be_hidden()
            pw.expect(page.locator("#answerEvidence a")).to_have_count(1)
        page.fill("#answerQuestion", "架空製品XYZの価格は？")
        page.click("#answerForm button")
        pw.expect(page.locator("#answerEvidence li")).to_have_count(0)
        pw.expect(page.locator("#summarizeEvidence")).to_be_hidden()
        assert requests == initial
        browser.close()
