from __future__ import annotations

import json
import os
import re
from html.parser import HTMLParser
import shutil
import subprocess
from pathlib import Path

import pytest
from bs4 import BeautifulSoup


ROOT = Path(__file__).resolve().parents[1]


def test_oct11_decision_slide_preserves_qualified_claims_and_accessible_diagrams():
    article = BeautifulSoup((ROOT / "presentations/day_slides/day_slide_2026_10_11.html").read_text(encoding="utf-8"), "html.parser")
    headline = article.h1.get_text("", strip=True)
    assert headline == "Microsoft、問い合わせの仕分けに使える「判断専用AI」を公開"
    text = article.get_text(" ", strip=True)
    for qualification in ("中央値", "自社試験", "業務全体", "未検証"):
        assert qualification in text
    sources = {link.get("href") for link in article.select("#sources a")}
    assert "https://commandline.microsoft.com/microsoft-decision-1-model-foundry/" in sources
    assert "https://learn.microsoft.com/en-us/azure/foundry/foundry-models/how-to/use-foundry-models-microsoft-decision" in sources
    ids = [element["id"] for element in article.select("[id]")]
    assert len(ids) == len(set(ids))
    for anchor in article.select('a[href^="#"]'):
        assert anchor["href"][1:] in ids
    assert article.select_one("dialog#board-dialog") is not None
    assert article.select_one("button#open-board") is not None
    assert article.select_one("#brief-art") is not None
    assert article.select_one("#open-board")["aria-controls"] == "board-dialog"
    assert article.select_one("#brief-art")["aria-labelledby"] == "brief-title brief-desc"


def test_oct11_decision_slide_has_publication_metadata_and_preserved_discovery():
    path = "presentations/day_slides/day_slide_2026_10_11.html"
    article = BeautifulSoup((ROOT / path).read_text(encoding="utf-8"), "html.parser")
    canonical = article.select_one('link[rel="canonical"]')
    assert canonical is not None
    assert canonical["href"] == "https://visionhub.jp/" + path
    assert article.select_one('meta[property="og:image"]')["content"] == "https://visionhub.jp/presentations/day_slides/images/1011/cover.jpg"
    assert (ROOT / "presentations/day_slides/images/1011/cover.jpg").is_file()
    assert article.select_one('script[src="/assets/js/analytics.js"]') is None
    assert article.select_one('meta[name="visionhub-analytics"]')["content"] == "off"
    description = article.select_one('meta[name="description"]')["content"]
    assert article.select_one('meta[property="og:description"]')["content"] == description
    assert article.select_one('meta[name="twitter:description"]')["content"] == description
    homepage = BeautifulSoup((ROOT / "index.html").read_text(encoding="utf-8"), "html.parser")
    assert homepage.select_one("#sitrepUpdate").get_text() == homepage.select_one("#heroTwist").get_text()
    assert homepage.select_one("#sitrepDesk").get_text() == homepage.select_one("#heroWhy").get_text()
    assert "AMIE" not in homepage.select_one(".sitrep")["aria-label"]
    metadata = json.loads((ROOT / "presentations/day_slides/meta_index.json").read_text(encoding="utf-8"))
    assert any(issue["date"] == "2026-10-11" and issue["file"] == "day_slide_2026_10_11.html" for issue in metadata["issues"])
    curated = BeautifulSoup((ROOT / "presentations/day_slides_index.html").read_text(encoding="utf-8"), "html.parser")
    assert curated.select_one('a.slide-card[href="day_slides/day_slide_2026_10_11.html"]') is not None


class Homepage(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.elements = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))

    def by_id(self, elem_id):
        matches = [(tag, attrs) for tag, attrs in self.elements if attrs.get("id") == elem_id]
        assert len(matches) == 1, f"Expected unique #{elem_id}"
        return matches[0]


def assert_archive_at_page_end(html):
    page = BeautifulSoup(html, "html.parser")
    main = page.find("main", id="main")
    archive = page.find("section", id="archive")
    assert archive is not None and archive.parent is main
    assert main.find_all(recursive=False)[-1] is archive
    assert archive.find_previous_sibling("section").get("id") == "resources"
    assert main.find_next_sibling().name == "footer"
    assert len(page.select("#archive")) == 1
    assert archive.find("h2").get_text(strip=True) == "過去のすべてのAIニュースを、ここから。"
    assert {a["href"] for a in archive.find_all("a")} == {
        "presentations/news_archive.html", "presentations/day_slides_index.html",
        "presentations/daily_reports_archive.html", "presentations/ai_ranking_report_latest.html",
    }
    assert all(a.get_text(strip=True) for a in archive.find_all("a"))
    for elem_id in ("statSlides", "statItems", "statUpdated"):
        assert len(page.select("#" + elem_id)) == 1
    search = main.select_one(".home-search")
    assert search.find("h2", id="searchHeading") is not None
    assert {a["href"] for a in search.find_all("a")} == {"daily-news/", "presentations/news_archive.html"}
    assert list(main.children).index(search) < list(main.children).index(archive)


def test_archive_is_last_main_content_with_accessible_search_links():
    assert_archive_at_page_end((ROOT / "index.html").read_text(encoding="utf-8"))


def assert_comparison_promo_removed(html):
    page = BeautifulSoup(html, "html.parser")
    assert page.select_one("#newsComparisonCard") is None
    assert page.select_one(".news-comparison-feature") is None
    assert page.select_one("#news-comparison-title") is None
    assert "news-comparison-card" not in html


def test_comparison_promo_is_removed_without_an_empty_section():
    assert_comparison_promo_removed((ROOT / "index.html").read_text(encoding="utf-8"))


HERO_IDENTITY = "AIの発表を、一次資料で確かめて毎朝1枚に。"
BRAND_SUFFIX = re.compile(r"[｜|]\s*(?:VisionHub|AI Intelligence Hub)\s*$")


def assert_home_layout(html):
    """One screen says what the site is and shows today's slide once."""
    page = BeautifulSoup(html, "html.parser")
    headings = page.find_all("h1")
    assert [h.get("id") for h in headings] == ["heroIdentity"]
    assert headings[0].get_text(strip=True) == HERO_IDENTITY
    hero = page.select_one("main#main > section.hero")
    for elem_id in ("heroTwist", "heroWhy", "todaySlideDate", "heroSlideBtn"):
        found = page.select("#" + elem_id)
        assert len(found) == 1 and hero in found[0].parents, elem_id
    for removed in ("featured-reports", "ranking", "categories", "heroEdition", "heroDescription"):
        assert page.select_one("#" + removed) is None, removed
    assert "影響対象は未確認" not in html
    titles = [page.select_one("#heroTwist")] + page.select("#weekGrid .week-title")
    assert not [t.get_text() for t in titles if BRAND_SUFFIX.search(t.get_text(strip=True))]
    main = page.find("main", id="main")
    order = [el.get("id") or el.get("class")[-1] for el in main.find_all(["section", "aside"], recursive=False)]
    assert order == ["hero", "sitrep", "this-week", "subscribe", "daily-briefing",
                     "home-search", "home-guides", "resources", "archive"]
    subscribe = main.find("section", id="subscribe", recursive=False)
    assert subscribe.get("aria-labelledby") == "subscribeHeading" and subscribe.find(id="subscribeHeading")
    readers = subscribe.find_all("a")
    assert "feed.xml" in [a.get("href") for a in readers]
    assert all(a.get("data-cta") for a in readers)
    for link in readers:
        if link["href"].startswith("http"):
            assert link.get("target") == "_blank" and "noopener" in link.get("rel", [])
    assert hero.select_one('a[href="#subscribe"][data-cta="hero-subscribe"]') is not None
    ids = {element["id"] for element in page.select("[id]")}
    assert [a["href"] for a in page.select('a[href^="#"]') if a["href"][1:] not in ids] == []


def test_homepage_layout_shows_identity_and_todays_slide_once():
    assert_home_layout((ROOT / "index.html").read_text(encoding="utf-8"))


def test_homepage_uses_one_brand_and_matching_share_copy():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    page = BeautifulSoup(html, "html.parser")
    assert "AI Intelligence Hub" not in html
    title = page.title.get_text()
    assert title == "VisionHub｜AIの発表を一次資料で確かめる、毎朝1枚の図解"

    def meta(attr, key):
        return page.select_one(f'meta[{attr}="{key}"]')["content"]

    assert meta("property", "og:title") == meta("name", "twitter:title") == title
    assert meta("property", "og:site_name") == "VisionHub"
    description = meta("name", "description")
    assert description.startswith("AIの新しい発表を毎朝1本選び、一次資料で確かめて")
    assert meta("property", "og:description") == meta("name", "twitter:description") == description
    assert json.loads(page.select_one('script[type="application/ld+json"]').string)["name"] == "VisionHub"
    for selector in (".brand-text", ".hero-sitename", ".footer-brand span:last-child"):
        assert page.select_one(selector).get_text(strip=True) == "VisionHub", selector


def test_oct7_comparison_article_is_removed():
    article_path = "presentations/ai-news-comparison-2026-10-07.html"
    assert not (ROOT / article_path).exists()


def test_oct7_comparison_has_no_remaining_published_links_or_indexes():
    article_name = "ai-news-comparison-2026-10-07.html"
    published = [ROOT / "index.html", ROOT / "sitemap.xml"]
    for directory in ("presentations", "public-pages", "daily-news", "news", "articles"):
        published.extend(path for path in (ROOT / directory).rglob("*")
                         if path.suffix in {".html", ".json", ".xml"})
    references = [path.relative_to(ROOT).as_posix() for path in published
                  if article_name.encode("ascii") in path.read_bytes()]
    assert references == []


def test_other_comparison_and_coding_guide_remain_published():
    sitemap = (ROOT / "sitemap.xml").read_text(encoding="utf-8")
    for article_path in ("presentations/ai-news-comparison-2026-10-03.html",
                         "presentations/ai_coding_agents_guide.html"):
        article = BeautifulSoup((ROOT / article_path).read_text(encoding="utf-8"), "html.parser")
        assert article.find("h1") is not None
        assert "https://visionhub.jp/" + article_path in sitemap


def test_sitemap_regeneration_does_not_restore_oct7_comparison():
    from scripts.build_sitemap import collect_urls

    urls = {entry["loc"] for entry in collect_urls()}
    assert "https://visionhub.jp/presentations/ai-news-comparison-2026-10-07.html" not in urls
    assert "https://visionhub.jp/presentations/ai-news-comparison-2026-10-03.html" in urls
    assert "https://visionhub.jp/presentations/ai_coding_agents_guide.html" in urls


def assert_entry_contract(html):
    assert_comparison_promo_removed(html)
    guide = BeautifulSoup(html, "html.parser").select_one(".home-guides")
    assert [title.get_text(strip=True) for title in guide.select("h3")] == ["知る", "理解する", "試す", "検証する"]
    assert {a['href'] for a in guide.select("a")} >= {
        "articles/claim-evidence-design.html#reproduce", "presentations/visionhub-publishing.html#dates-title",
        "presentations/visionhub-publishing.html#copy-title",
        "presentations/my_tools.html#kimeru", "presentations/my_tools.html#kaizenlog", "presentations/my_tools.html#dayloop",
        "presentations/ai-task-guide.html#tasks", "presentations/hubs/ai-model-comparison-2026.html",
        "presentations/ai-coding-workflow-guide.html#prompt", "presentations/ai-meeting-notes-guide.html#template",
    }
    assert_archive_at_page_end(html)
    page = Homepage(html)
    assert_home_layout(html)
    for elem_id, destination in {
        "heroNewsBtn": "daily-news/",
        "comparisonCard": "presentations/ai_coding_agents_guide.html",
    }.items():
        tag, attrs = page.by_id(elem_id)
        assert tag == "a"
        assert attrs.get("href") == destination
    today_tag, today_attrs = page.by_id("heroTodayBtn")
    assert today_tag == "a"
    assert today_attrs.get("href", "").startswith("presentations/day_slides/day_slide_")
    assert "btn-primary" in today_attrs.get("class", "").split()
    assert not [a for t, a in page.elements if a.get("id") == "heroArticleBtn"]
    assert "btn-ghost" in page.by_id("heroNewsBtn")[1].get("class", "").split()
    ids = [attrs.get("id") for tag, attrs in page.elements if tag == "a"]
    assert ids.index("heroTodayBtn") < ids.index("dailyReportLink") < ids.index("heroNewsBtn")
    assert page.by_id("heroTwist")[0] == "h3"
    assert page.by_id("heroWhy")[0] == "p"
    return page


def test_build_homepage_accepts_marked_latest_slide_fallbacks(tmp_path: Path) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is required for the homepage build integration test")

    script = tmp_path / "scripts" / "build-homepage-latest.js"
    script.parent.mkdir(parents=True)
    shutil.copy2(ROOT / "scripts" / "build-homepage-latest.js", script)
    shutil.copy2(ROOT / "index.html", tmp_path / "index.html")

    newest_slide = max((ROOT / "presentations" / "day_slides").glob("day_slide_????_??_??.html"))
    slide_dir = tmp_path / "presentations" / "day_slides"
    slide_dir.mkdir(parents=True)
    shutil.copy2(newest_slide, slide_dir / newest_slide.name)
    stale_api = tmp_path / "public-pages" / "api" / "auto_daily_report"
    stale_api.mkdir(parents=True)
    (stale_api / "latest.json").write_text(
        json.dumps({"date": "2026-09-04", "headlines": [{"title": "古い入力"}]}),
        encoding="utf-8",
    )

    result = subprocess.run(
        [node, str(script)],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    updated = (tmp_path / "index.html").read_text(encoding="utf-8")
    source = (ROOT / "index.html").read_text(encoding="utf-8")
    assert_entry_contract(updated)
    # A no-JS fallback must close its own card before leaving noscript.
    for fragment in re.findall(r"<noscript>(.*?)</noscript>", updated, re.S):
        tags = re.findall(r"</?div\b[^>]*>", fragment)
        depth = 0
        for tag in tags:
            depth += -1 if tag.startswith("</") else 1
            assert depth >= 0
        assert depth == 0, "Unclosed div in noscript fallback"

    # Daily data updates only the trends card fields, while the stable entry
    # point and purpose-specific cards remain intact after regeneration.
    assert 'id="heroTwist"' in updated
    assert 'id="heroWhy"' in updated
    assert 'id="heroSlideBtn"' in updated
    assert 'id="todaySlideDate"' in updated
    assert 'href="presentations/day_slides/' + newest_slide.name + '"' in updated
    assert source.split('id="heroIdentity"', 1)[1].split("</h1>", 1)[0] in updated
    generated = json.loads((tmp_path / "news" / "latest.json").read_text(encoding="utf-8"))
    assert generated["generated_at"] == generated["news_date"]
    assert generated["highlight"]["sources"][0]["url"].endswith(newest_slide.name)


def test_build_homepage_does_not_fabricate_output_without_a_slide(tmp_path: Path) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is required for the homepage build integration test")

    script = tmp_path / "scripts" / "build-homepage-latest.js"
    script.parent.mkdir(parents=True)
    shutil.copy2(ROOT / "scripts" / "build-homepage-latest.js", script)
    index = tmp_path / "index.html"
    shutil.copy2(ROOT / "index.html", index)
    (tmp_path / "presentations" / "day_slides").mkdir(parents=True)
    news = tmp_path / "news"
    news.mkdir()
    stale = '{"generated_at":"2026-09-04T09:00:00.000000+09:00"}'
    (news / "latest.json").write_text(stale, encoding="utf-8")

    result = subprocess.run(
        [node, str(script)],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    updated = index.read_text(encoding="utf-8")
    assert 'href="presentations/day_slides_index.html"' in updated
    assert 'day_slide_2026_09_05.html' not in updated
    assert "公開スライドはまだありません" in updated
    assert "公開スライドなし" in updated
    assert "スライド一覧" in updated
    assert "今日のスライドはありません" in updated
    assert (news / "latest.json").read_text(encoding="utf-8") == stale


def test_build_homepage_recovers_empty_state_when_a_slide_returns(tmp_path: Path) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is required for the homepage build integration test")

    script = tmp_path / "scripts" / "build-homepage-latest.js"
    script.parent.mkdir(parents=True)
    shutil.copy2(ROOT / "scripts" / "build-homepage-latest.js", script)
    index = tmp_path / "index.html"
    shutil.copy2(ROOT / "index.html", index)
    slide_dir = tmp_path / "presentations" / "day_slides"
    slide_dir.mkdir(parents=True)

    empty = subprocess.run([node, str(script)], cwd=tmp_path, capture_output=True, text=True, check=False)
    assert empty.returncode == 0, empty.stdout + empty.stderr
    assert "公開スライドはまだありません" in index.read_text(encoding="utf-8")

    (slide_dir / "day_slide_2026_09_05.html").write_text(
        '<meta name="description" content="復帰後の要点です。">'
        "<title>復帰テスト | 2026-09-05</title>"
        "<h1>復帰した日次見出し</h1>",
        encoding="utf-8",
    )
    restored = subprocess.run([node, str(script)], cwd=tmp_path, capture_output=True, text=True, check=False)
    assert restored.returncode == 0, restored.stdout + restored.stderr
    updated = index.read_text(encoding="utf-8")
    assert_entry_contract(updated)
    assert "復帰した日次見出し</h3>" in updated
    assert "復帰後の要点です。</p>" in updated
    assert "公開スライドなし" not in updated
    assert "最新スライドを読む" in updated
    # 2026-09-05 is older than the real clock, so the CTA must say 最新 rather than 今日.
    assert "最新のスライドを読む" in updated
    assert "今日のスライドを読む" not in updated
    assert 'href="presentations/day_slides/day_slide_2026_09_05.html"' in updated
    assert 'href="daily-news/"' in updated
    assert 'href="articles/claim-evidence-design.html#reproduce"' in updated


@pytest.mark.parametrize("old,new", [
    ('id="heroIdentity"', 'id="missingIdentity"'),
    ('id="heroNewsBtn" class="btn btn-ghost" href="daily-news/"', 'id="heroNewsBtn" class="btn btn-ghost" href="#resources"'),
    ('id="heroTodayBtn"', 'id="missingTodayBtn"'),
])
def test_entry_contract_rejects_broken_heading_or_primary_link(old, new):
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    with pytest.raises(AssertionError):
        assert_entry_contract(html.replace(old, new, 1))


@pytest.mark.parametrize("suffix", ["｜VisionHub", " | VisionHub", "｜AI Intelligence Hub"])
def test_build_drops_brand_suffix_and_unknown_audience(tmp_path, suffix):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is required for the homepage build integration test")
    script = tmp_path / "scripts/build-homepage-latest.js"
    script.parent.mkdir(parents=True)
    shutil.copy2(ROOT / "scripts/build-homepage-latest.js", script)
    shutil.copy2(ROOT / "index.html", tmp_path / "index.html")
    slide_dir = tmp_path / "presentations/day_slides"
    slide_dir.mkdir(parents=True)
    (slide_dir / "day_slide_2026_10_06.html").write_text(f"<title>見出しだけの回{suffix}</title>", encoding="utf-8")
    api = tmp_path / "public-pages/api/auto_daily_report/latest.json"
    api.parent.mkdir(parents=True)
    from tests.node_clock import fixed_node_clock
    api.write_text(json.dumps({"date": "2026-10-06", "headlines": [
        {"title": "English only", "tldr": "No Japanese copy", "impact": "", "score": 3, "url": "https://example.org/en"},
        {"title": "別の日本語記事", "tldr": "変更点の補足です。", "impact": "", "score": 2, "url": "https://example.org/other"},
        {"title": "日本語の記事", "tldr": "変更点です。", "impact": "開発者に関係します。", "score": 1, "url": "https://example.org/jp"},
    ]}), encoding="utf-8")
    env = {**os.environ, 'NODE_OPTIONS': fixed_node_clock(tmp_path, '2026-10-06T03:00:00Z')}
    result = subprocess.run([node, str(script)], cwd=tmp_path, capture_output=True, text=True, check=False, env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    page = BeautifulSoup(html, "html.parser")
    assert page.select_one("#heroTwist").get_text(strip=True) == "見出しだけの回"
    assert page.select_one("#weekGrid .is-today .week-title").get_text(strip=True) == "見出しだけの回"
    brief = page.select_one("#dailyHeadlines")
    assert [title.get_text(strip=True) for title in brief.select("h3")] == ["別の日本語記事", "日本語の記事"]
    assert [p.get_text(strip=True) for p in brief.find_all("p") if "誰に関係するか" in p.get_text()] == ["誰に関係するか開発者に関係します。"]
    assert "影響対象は未確認" not in html
    assert_home_layout(html)


def test_daily_briefing_independent_dates_and_regeneration(tmp_path):
    from tests.node_clock import fixed_node_clock
    script = tmp_path / "scripts/build-homepage-latest.js"
    script.parent.mkdir(parents=True)
    shutil.copy2(ROOT / "scripts/build-homepage-latest.js", script)
    shutil.copy2(ROOT / "index.html", tmp_path / "index.html")
    api = tmp_path / "public-pages/api/auto_daily_report/latest.json"
    api.parent.mkdir(parents=True)
    report_dir = tmp_path / "presentations/daily_reports"
    report_dir.mkdir(parents=True)
    (report_dir / "auto_daily_report_2026_10_07.html").write_text("report")
    slide_dir = tmp_path / "presentations/day_slides"
    slide_dir.mkdir()
    (slide_dir / "day_slide_2026_10_06.html").write_text("<title>図解</title><h1>図解</h1>", encoding="utf-8")
    for date in ["2026-10-07", "2026-10-08"]:
        api.write_text(json.dumps({"date": date, "headlines": [
            {"title": f"AIニュース{i}<script>", "score": i, "url": f"https://example.org/{i}", "tldr": "変更点です。", "impact": "開発者に関係します。"} for i in range(4)]}), encoding="utf-8")
        env = {**os.environ, 'NODE_OPTIONS': fixed_node_clock(tmp_path, date + 'T08:00:00Z')}
        result = subprocess.run([shutil.which("node"), str(script)], capture_output=True, text=True, env=env)
        assert result.returncode == 0, result.stderr
        html = (tmp_path / "index.html").read_text(encoding="utf-8")
        fragment = html.split('id="dailyHeadlines"', 1)[1].split('</ol>', 1)[0]
        assert fragment.count('<li>') == 3
        assert '何が変わったか' in fragment and '誰に関係するか' in fragment
        assert '&lt;script&gt;' in fragment and '<script>' not in fragment
        assert f'id="dailyReportDate">{date}' in html
        assert re.search(r'id="todaySlideDate"[^>]*>2026-10-06<', html)
    api.write_text('{}')
    subprocess.run([shutil.which("node"), str(script)], check=True, capture_output=True)
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert '主要ニュースは更新待ち' in html
    assert 'id="dailyReportDate">未確認' in html


def test_explicit_analytics_opt_out_survives_injection_without_changing_other_pages(tmp_path):
    import sys
    # Exercise the real injector, including --force, on an isolated fixture.
    no_analytics = tmp_path / "private.html"
    normal = tmp_path / "normal.html"
    opted = '<html><head><meta content="off" name="visionhub-analytics"></head><body>offline prompt</body></html>'
    no_analytics.write_text(opted, encoding="utf-8")
    normal.write_text('<html><head></head><body>normal</body></html>', encoding="utf-8")
    for force in ([], ["--force"]):
        result = subprocess.run([sys.executable, str(ROOT / "scripts/inject_analytics.py"), str(tmp_path), *force], capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr
        assert no_analytics.read_text(encoding="utf-8") == opted
        assert '/assets/js/analytics.js' in normal.read_text(encoding="utf-8")
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        from check_analytics_coverage import excluded
        assert excluded(no_analytics, opted)
        assert not excluded(normal, normal.read_text(encoding="utf-8"))
    finally:
        sys.path.pop(0)


def test_slide_seo_respects_only_explicit_analytics_opt_out(tmp_path):
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        from check_slide_seo import check_file
        source = ROOT / "presentations/day_slides/day_slide_2026_10_11.html"
        assert check_file(source) == ([], [])
        ordinary = tmp_path / source.name
        text = source.read_text(encoding="utf-8").replace('<meta name="visionhub-analytics" content="off">', '')
        ordinary.write_text(text, encoding="utf-8")
        errors, _ = check_file(ordinary)
        assert errors == ["missing /assets/js/analytics.js"]
        ordinary.write_text(text.replace('</head>', '<script src="/assets/js/analytics.js"></script></head>'), encoding="utf-8")
        assert check_file(ordinary)[0] == ["analytics.js script is not defer"]
        ordinary.write_text(text.replace('</head>', '<script src="/assets/js/analytics.js" defer></script></head>'), encoding="utf-8")
        assert check_file(ordinary) == ([], [])
    finally:
        sys.path.pop(0)
