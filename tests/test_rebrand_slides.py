from pathlib import Path

from scripts import rebrand_slides

SLIDE = (
    '<head>\r\n<meta property="og:site_name" content="AI Intelligence Hub">\r\n'
    '<script type="application/ld+json">{"publisher": {"@type": "Organization", '
    '"name": "AI Intelligence Hub"}}</script>\r\n</head>\r\n'
    "<body><footer>Day Slide — AI Intelligence Hub / VisionHub 系フォーマット</footer>"
    "<p>VisionHub / AI Intelligence Hub · About</p></body>\r\n"
)


def test_rebrands_every_slide_page_once_and_reruns_as_no_op(tmp_path: Path, monkeypatch, capsys) -> None:
    slide = tmp_path / "day_slide_2026_08_07.html"
    slide.write_bytes(SLIDE.encode("utf-8"))
    variant = tmp_path / "day_slide_2025_09_14_simple.html"
    variant.write_bytes("© 2025 AI Intelligence Hub".encode("utf-8"))
    unrelated = tmp_path / "day_slides_notes.html"
    unrelated.write_bytes("AI Intelligence Hub".encode("utf-8"))
    monkeypatch.setattr(rebrand_slides, "SLIDES", tmp_path)

    assert rebrand_slides.main([]) == 0
    first = slide.read_bytes()
    text = first.decode("utf-8")
    assert "AI Intelligence Hub" not in text
    assert "VisionHub / VisionHub" not in text
    assert '<meta property="og:site_name" content="VisionHub">\r\n' in text
    assert '"name": "VisionHub"' in text
    assert "Day Slide — VisionHub 系フォーマット" in text
    assert "<p>VisionHub · About</p>" in text
    assert variant.read_bytes() == "© 2025 VisionHub".encode("utf-8")
    assert unrelated.read_bytes() == b"AI Intelligence Hub"
    assert "[rebrand_slides] 2 files, 2 changed" in capsys.readouterr().out

    assert rebrand_slides.main([]) == 0
    assert slide.read_bytes() == first
    assert "[rebrand_slides] 2 files, 0 changed" in capsys.readouterr().out


def test_explicit_paths_rebrand_other_pages(tmp_path: Path) -> None:
    page = tmp_path / "about.html"
    page.write_bytes("<title>このサイトについて | AI Intelligence Hub</title>".encode("utf-8"))

    assert rebrand_slides.main([str(page)]) == 0
    assert page.read_bytes().decode("utf-8") == "<title>このサイトについて | VisionHub</title>"
