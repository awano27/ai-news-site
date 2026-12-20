#!/usr/bin/env python3
"""Rename the retired "AI Intelligence Hub" brand to VisionHub. Idempotent.

With no arguments it rewrites every day slide page, dated or variant. Pass
file paths to rewrite other pages the same way. Files are written only when
they change, byte for byte otherwise (line endings and any BOM are kept).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SLIDES = ROOT / "presentations" / "day_slides"

# Applied in order. The specific forms come first so the plain rename at the
# end never produces a doubled name such as "VisionHub / VisionHub".
RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    # Both brands side by side: keep the VisionHub token in its own casing.
    (re.compile(r"(VisionHub)\s*/\s*AI Intelligence Hub|AI Intelligence Hub\s*/\s*(VisionHub)", re.I),
     r"\1\2"),
    # Old name as the tagline under a VisionHub wordmark.
    (re.compile(r"(VisionHub)(<(small|span)>)AI Intelligence Hub(</\3>)", re.I),
     r"\1\2DAILY AI INSIGHTS\4"),
    (re.compile(r"<b>AI</b>\s*Intelligence Hub"), "<b>VisionHub</b>"),
    (re.compile(r"(<em>VisionHub</em>)\s*·\s*Intelligence Hub"), r"\1"),
    (re.compile(r"AI Intelligence Hub"), "VisionHub"),
    (re.compile(r"AI INTELLIGENCE HUB"), "VISIONHUB"),
    # Header wordmark next to an "AI" logo mark.
    (re.compile(r"(>AI</span>\s*(?:<span\b[^>]*>)?)(?:INTELLIGENCE HUB|Intelligence Hub)"),
     r"\1VisionHub"),
)


def rebrand(text: str) -> str:
    for pattern, replacement in RULES:
        text = pattern.sub(replacement, text)
    return text


def rebrand_file(path: Path) -> bool:
    text = path.read_bytes().decode("utf-8")
    updated = rebrand(text)
    if updated == text:
        return False
    path.write_bytes(updated.encode("utf-8"))
    return True


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    paths = [Path(arg) for arg in args] or sorted(SLIDES.glob("day_slide_*.html"))
    changed = sum(rebrand_file(path) for path in paths)
    print(f"[rebrand_slides] {len(paths)} files, {changed} changed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
