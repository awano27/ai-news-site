import json
from pathlib import Path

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
