#!/usr/bin/env python3
"""Rename the retired "AI Intelligence Hub" brand to VisionHub. Idempotent.

With no arguments it rewrites every day slide page, dated or variant. Pass file paths to
rewrite other pages the same way. Files are written only when they change,
byte for byte otherwise (line endings and any BOM are kept).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SLIDES = ROOT / "presentations" / "day_slides"
OLD, NEW = "AI Intelligence Hub", "VisionHub"
# A few pages named both brands side by side; a plain rename would print
# "VisionHub / VisionHub".
PAIR_RE = re.compile(rf"{NEW}\s*/\s*{OLD}|{OLD}\s*/\s*{NEW}")


def rebrand(text: str) -> str:
    return PAIR_RE.sub(NEW, text).replace(OLD, NEW)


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
