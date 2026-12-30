"""Registry options: the AI filter, the sitemap source and link repair. No network."""
from datetime import date

import pytest

from src.auto_collect.collectors.jp_collector import AI_KEYWORD, JPCollector
from src.auto_collect.collectors.rss_collector import MAX_SITEMAP_PAGES, RSSAutoCollector
from src.auto_collect.config import EN_RSS_FEEDS, JP_RSS_FEEDS
from src.auto_collect.editorial import _publisher, primary_source
from tests.test_page_excerpt import ANTHROPIC_SLOGAN, OPENING, Page, Web

DAY = date(2026, 12, 23)
FEEDS = {feed["name"]: feed for feed in EN_RSS_FEEDS + JP_RSS_FEEDS}
SITE = "https://www.anthropic.com"


def served(xml):
    page = Page(xml)
    page.content = page.body
    return page


def fetch(name, xml, pages=(), day=DAY):
    collector = (JPCollector if FEEDS[name] in JP_RSS_FEEDS else RSSAutoCollector)()
    collector.REQUEST_DELAY = 0
    collector.session = Web({FEEDS[name]["url"]: served(xml), **dict(pages)})
    return collector._fetch_feed(FEEDS[name], day), collector.session.urls[1:]


def rss(*items):
    return "<rss><channel>" + "".join(
        f"<item><title>{title}</title><link>https://pub.example/{n}</link><description>{body}</description>"
        "<pubDate>Tue, 22 Dec 2026 10:00:00 GMT</pubDate></item>" for n, (title, body) in enumerate(items)) + "</channel></rss>"


INSECTS = ("Tiny trackers for insects", "Researchers follow moths across the Alps with very small radio tags.")
MODELS = ("A cheaper way to train", "The team trained a language model with half of the usual energy budget.")


@pytest.mark.parametrize("name", ["MIT Tech Review", "GitHub Changelog", "Publickey"])
def test_mixed_feeds_keep_only_ai_stories_in_every_edition(name):
    assert FEEDS[name]["ai_filter"]
    if name == "Publickey":
        entries = "".join(
            f'<entry><title>{title}</title><link rel="alternate" href="https://pub.example/{n}"/>'
            f"<updated>2026-12-22T10:00:00Z</updated><summary>{body}</summary></entry>"
            for n, (title, body) in enumerate((INSECTS, MODELS)))
        xml = f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'
    else:
        xml = rss(INSECTS, MODELS)
    rows, _ = fetch(name, xml)
    assert [row["name"] for row in rows] == [MODELS[0]]


@pytest.mark.parametrize("name", ["TechCrunch AI", "The Verge AI", "ITmedia AI+", "The Decoder"])
def test_ai_sections_are_not_filtered(name):
    chips = ("Export rules for chips tighten", "Officials will review every shipment of advanced processors next year.")
    rows, _ = fetch(name, rss(chips))
    assert [row["name"] for row in rows] == [chips[0]]


def sitemap(*entries):
    return ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(
        f"<url><loc>{SITE}{path}</loc><lastmod>{stamp}</lastmod></url>" for path, stamp in entries) + "</urlset>")


def article(title, published, description=ANTHROPIC_SLOGAN, body=""):
    return Page(f'<meta property="og:title" content="{title}"><meta property="og:description" content="{description}">'
                f'<script type="application/ld+json">{{"datePublished":"{published}"}}</script>{body}')


def test_sitemap_uses_the_publication_date_and_not_the_modification_date():
    fresh = "OSS Scanner finds vulnerabilities in open-source projects and suggests patches that maintainers can review."
    rows, opened = fetch("Anthropic", sitemap(
        ("/news/old", "2026-12-23T09:00:00.000Z"), ("/research/oss-scanner", "2026-12-23T01:00:00.000Z"),
        ("/engineering/undated", "2026-12-22T09:00:00.000Z"), ("/news/drafters", "2026-12-22T08:00:00.000Z"),
        ("/careers/engineer", "2026-12-23T10:00:00.000Z"), ("/news", "2026-12-23T10:00:00.000Z"),
    ), {
        SITE + "/news/old": article("Introducing the 2024 scanner", "2024-06-20T00:00:00.000Z", fresh),
        SITE + "/research/oss-scanner": article("OSS Scanner: Early results", "2026-12-22T00:00:00.000Z", fresh),
        SITE + "/engineering/undated": article("Undated scanner notes", "", fresh),
        SITE + "/news/drafters": article("Faster drafters", "2026-12-22T00:00:00.000Z",
                                         body=f"<article><p>{OPENING}</p></article>"),
    })
    assert opened == [SITE + path for path in
                      ("/news/old", "/research/oss-scanner", "/engineering/undated", "/news/drafters")]
    assert [(row["name"], row["description"]) for row in rows] == [
        ("OSS Scanner: Early results", fresh), ("Faster drafters", OPENING)]
    assert rows[0]["published_at"].startswith("2026-12-22T00:00:00") and rows[0]["rss_source"] == "Anthropic"
    assert rows[0]["source_rank"] == 1


def test_sitemap_opens_a_bounded_number_of_pages():
    _, opened = fetch("Anthropic", sitemap(*((f"/news/{n}", f"2026-12-{n:02d}T00:00:00Z") for n in range(1, 21))),
                      {f"{SITE}/news/{n}": Page(status=404) for n in range(1, 21)})
    assert opened == [f"{SITE}/news/{n}" for n in range(20, 20 - MAX_SITEMAP_PAGES, -1)]


def test_site_relative_feed_links_become_absolute():
    rows, _ = fetch("Sakana AI", '<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>防衛分野のAI</title>'
                    '<link href="/defense/"/><updated>2026-12-23T00:00:00+09:00</updated>'
                    f"<content>{OPENING}</content></entry></feed>")
    assert rows[0]["links"]["official"] == "https://sakana.ai/defense/"


@pytest.mark.parametrize("text,matches", [
    ("生成AIで資料を作る", True), ("新型AIモデルが登場", True), ("ＯＳＳのLLMs比較", True), ("「GPT-5」を発表", True),
    ("ChatGPTの新機能", True), ("xAIが資金調達", True), ("画像生成の新手法", True),
    ("遠隔操作ツール「TailRemote」が登場", False), ("airportの新ターミナル", False), ("Mumbaiの新空港", False), ("Fairphoneの修理", False),
])
def test_latin_keywords_match_whole_words_next_to_japanese(text, matches):
    assert bool(AI_KEYWORD.search(text)) is matches


def test_new_publishers_are_placed_and_grouped_by_their_own_domain():
    for url in ("https://github.blog/changelog/a", "https://blog.github.com/changelog/a", "https://sakana.ai/a"):
        assert primary_source(url)
    # A repository is not an announcement by GitHub.
    assert not primary_source("https://github.com/acme/tool")
    assert _publisher({"url": "https://www.publickey1.jp/blog/26/a.html", "source": "Publickey"}) == "publickey1.jp"
    assert _publisher({"url": "https://the-decoder.com/a", "source": "The Decoder"}) == "the-decoder.com"
    assert not primary_source("https://arstechnica.com/ai/a")
