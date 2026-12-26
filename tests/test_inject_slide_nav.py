import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from scripts import inject_slide_nav


def test_inject_distinguishes_changed_unchanged_and_skipped_no_body(tmp_path: Path) -> None:
    block = "<!-- slide-nav:start -->\n<nav>links</nav>\n<!-- slide-nav:end -->"
    injectable = tmp_path / "injectable.html"
    injectable.write_text("<html><body>slide</body></html>", encoding="utf-8")
    no_body = tmp_path / "no-body.html"
    no_body.write_text("<html><main>slide</main></html>", encoding="utf-8")

    assert inject_slide_nav.inject(injectable, block) == "changed"
    assert inject_slide_nav.inject(injectable, block) == "unchanged"
    assert inject_slide_nav.inject(no_body, block) == "skipped-no-body"
    assert no_body.read_text(encoding="utf-8") == "<html><main>slide</main></html>"


def test_main_reports_each_no_body_skip_and_summary(tmp_path: Path, monkeypatch, capsys) -> None:
    slides = tmp_path / "day_slides"
    slides.mkdir()
    (slides / "day_slide_2026_07_09.html").write_text(
        "<html><body>first</body></html>", encoding="utf-8"
    )
    no_body = slides / "day_slide_2026_07_10.html"
    no_body_contents = (
        "<html><main>missing body close</main>"
        "<!-- slide-nav:start --><nav>existing</nav><!-- slide-nav:end --></html>"
    )
    no_body.write_text(no_body_contents, encoding="utf-8")
    monkeypatch.setattr(inject_slide_nav, "SLIDES", slides)

    assert inject_slide_nav.main() == 0

    output = capsys.readouterr().out
    assert no_body.read_text(encoding="utf-8") == no_body_contents
    assert "day_slide_2026_07_10.html: skipped (no </body>)" in output
    assert "[inject_slide_nav] 2 files, 1 changed, 1 skipped" in output


def test_related_articles_are_prior_local_topics_and_skip_handpicked_links(tmp_path, monkeypatch):
    monkeypatch.setattr(inject_slide_nav, "SLIDES", tmp_path)
    rows = []
    for stamp, title in [
        ("09_04", "GPT-6 Astra"), ("09_05", "GPT-6 Astra Plus"),
        ("10_22", "Astra guide"), ("11_18", r"GPT-6.2 Astra <script> & \1"),
        ("11_21", "Mastra agent"), ("11_25", "Astra update"),
        ("12_01", "OpenAI update"), ("12_12", "GPT-6.3 Astra"), ("12_13", "Astra future"),
    ]:
        file = f"day_slide_2026_{stamp}.html"
        rows.append({"file": file, "title": title, "url": "javascript:bad()"})
        body = '<a href="day_slide_2026_11_25.html">手動</a>' if stamp == "12_12" else ""
        (tmp_path / file).write_text(f"<body>{body}</body>", encoding="utf8")
    rows.append({"file": "day_slide_2026_12_11.html", "title": "Astra missing deck"})
    (tmp_path / "meta_index.json").write_text(json.dumps({"issues": rows[::-1]}), encoding="utf8")

    def read(stamp):
        return (tmp_path / f"day_slide_2026_{stamp}.html").read_text(encoding="utf8")

    assert inject_slide_nav.main([]) == 0
    assert "<aside " not in read("10_22")  # prior to rollout
    assert "<aside " not in read("12_01")  # no topical match
    article = read("12_12")
    related = article.split("<aside ", 1)[1].split("</aside>", 1)[0]
    assert related.count("<a ") == 3
    assert related.index("11_18.html") < related.index("10_22.html") < related.index("09_05.html")
    assert "javascript:" not in related
    assert r"&lt;script&gt; &amp; \1" in related
    assert "← 前日" in article and "翌日 →" in article
    assert inject_slide_nav.main([]) == 0
    assert read("12_12") == article


def test_published_astra_links_back_to_its_previous_version():
    paths = sorted(inject_slide_nav.SLIDES.glob("day_slide_????_??_??.html"))
    related = inject_slide_nav.related_articles(paths)
    assert related["day_slide_2026_12_12.html"][0][0] == "day_slide_2026_11_18.html"


@pytest.mark.parametrize(("title", "expected"), [
    ("クルマとドローンとロボットが、同じAIから学ぶ｜WorldGPT｜VisionHub",
     "クルマとドローンとロボットが、同じAIから学ぶ｜WorldGPT"),
    ("誰の、どの仕分けをAIに任せる？ Cloudflare Clef | 2026-10-02 | VisionHub",
     "誰の、どの仕分けをAIに任せる？ Cloudflare Clef | 2026-10-02"),
    ("Gemini 4 Neon｜AI開発の速さ｜VisionHub 2026.11.19", "Gemini 4 Neon｜AI開発の速さ"),
    ("今日のAI｜AI Intelligence Hub", "今日のAI"),
    ("A &amp; B\n  | VisionHub ", "A & B"),
    ("VisionHub の使い方 | 2026-04-20", "VisionHub の使い方 | 2026-04-20"),
])
def test_share_title_drops_only_the_trailing_site_name(title: str, expected: str) -> None:
    assert inject_slide_nav.share_title(f"<head><title>{title}</title></head>") == expected


class _Anchors(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: dict[str, dict[str, str | None]] = {}

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "a" and attributes.get("data-cta"):
            self.links[attributes["data-cta"]] = attributes


def test_share_and_subscribe_links_carry_the_encoded_title_and_url(tmp_path: Path, monkeypatch, capsys) -> None:
    slide = tmp_path / "day_slide_2026_12_20.html"
    slide.write_text(
        "<html><head><title>C++ &amp; Rust #1 ?x=1 100%｜VisionHub</title></head><body>本文</body></html>",
        encoding="utf-8",
    )
    monkeypatch.setattr(inject_slide_nav, "SLIDES", tmp_path)

    assert inject_slide_nav.main([]) == 0
    html = slide.read_text(encoding="utf-8")
    block = html.split("<!-- slide-nav:start -->", 1)[1].split("<!-- slide-nav:end -->", 1)[0]
    parser = _Anchors()
    parser.feed(block)
    links = parser.links
    title = "C++ & Rust #1 ?x=1 100%"
    url = "https://visionhub.jp/presentations/day_slides/day_slide_2026_12_20.html"

    def query(cta: str) -> dict[str, list[str]]:
        return parse_qs(urlsplit(links[cta]["href"]).query)

    assert sorted(links) == [
        "slide-share-bluesky", "slide-share-hatena", "slide-share-line", "slide-share-x",
        "slide-subscribe-feedly", "slide-subscribe-rss",
    ]
    assert query("slide-share-x") == {"text": [title], "url": [url]}
    assert links["slide-share-hatena"]["href"] == (
        "https://b.hatena.ne.jp/entry/s/visionhub.jp/presentations/day_slides/day_slide_2026_12_20.html"
    )
    assert query("slide-share-line") == {"url": [url]}
    assert query("slide-share-bluesky") == {"text": [f"{title} {url}"]}
    assert links["slide-subscribe-feedly"]["href"] == (
        "https://feedly.com/i/subscription/feed%2Fhttps%3A%2F%2Fvisionhub.jp%2Ffeed.xml"
    )
    assert links["slide-subscribe-rss"]["href"] == "https://visionhub.jp/feed.xml"
    for cta, attributes in links.items():
        external = cta != "slide-subscribe-rss"
        assert (attributes.get("target"), attributes.get("rel")) == (
            ("_blank", "noopener") if external else (None, None)
        ), cta
    assert "この1枚を共有" in block and "毎朝受け取る" in block
    assert re.search(r'href="[^"]*&(?!amp;)', block) is None
    assert "1 files, 1 changed" in capsys.readouterr().out

    assert inject_slide_nav.main([]) == 0
    assert slide.read_text(encoding="utf-8") == html
    assert "1 files, 0 changed" in capsys.readouterr().out
