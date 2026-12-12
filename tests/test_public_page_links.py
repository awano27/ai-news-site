"""Check internal destinations on previously broken public pages."""
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import pytest
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = "/presentations/news_archive.html"
OCTOBER_2 = "/daily-news/archive/2026-10-02.html"


@pytest.mark.parametrize(("source", "expected"), [
    ("presentations/day_slides/day_slide_2026_04_13.html", "/presentations/day_slides_index.html"),
    ("presentations/day_slides/day_slide_2026_06_09.html", "/presentations/day_slides_index.html"),
    ("presentations/day_slides/day_slide_2026_09_15.html", "/"),
    ("presentations/daily_reports/auto_daily_report_2026_05_08.html", "/presentations/daily_reports_archive.html"),
    ("presentations/daily_reports/auto_daily_report_2026_05_12.html", "/presentations/daily_reports_archive.html"),
    ("presentations/ai_governance_guide.html", "/presentations/hubs/ai-model-comparison-2026.html"),
    ("presentations/day_slides/day_slide_2026_06_10.html", "/presentations/day_slides_index.html"),
    ("presentations/day_slides/day_slide_2026_09_14.html", "/"),
    ("presentations/ai_news_item.html", ARCHIVE),
    ("daily-news/news_detail.html", OCTOBER_2),
])
def test_public_links(source, expected):
    page = BeautifulSoup((ROOT / source).read_text(encoding="utf-8"), "html.parser")
    destinations = set()
    for element in page.select("a[href], [src]"):
        link = element.get("href") or element["src"]
        url = urlsplit(urljoin("https://visionhub.jp/" + source, link))
        if url.hostname != "visionhub.jp":
            continue
        target = ROOT / url.path.lstrip("/")
        if target.is_dir():
            target /= "index.html"
        assert target.is_file(), f"{source} links to missing {url.path}"
        destinations.add(url.path)
    assert expected in destinations
    if expected in (ARCHIVE, OCTOBER_2):
        assert {ARCHIVE, "/daily-news/"} <= destinations
        assert "noindex" in page.select_one('meta[name="robots"]')["content"]
        assert not page.select("script:not([src])")
