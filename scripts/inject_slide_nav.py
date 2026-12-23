#!/usr/bin/env python3
"""Inject idempotent navigation into every dated day slide."""
from __future__ import annotations

import json
import re
import sys
from html import escape, unescape
from pathlib import Path
from typing import Literal
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
SLIDES = ROOT / "presentations" / "day_slides"
SITE = "https://visionhub.jp"
START, END = "<!-- slide-nav:start -->", "<!-- slide-nav:end -->"
BLOCK_RE = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)
DATE_RE = re.compile(r"day_slide_(\d{4})_(\d{2})_(\d{2})\.html$")
TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.I | re.S)
# The share card already names the site, so drop the trailing site name (and
# the date some titles append after it) from the shared text.
BRAND_TAIL_RE = re.compile(r"\s*[｜|]\s*(?:VisionHub|AI Intelligence Hub)(?:\s+[\d./-]+)?\s*$", re.I)
SUBSCRIBE = (
    ("slide-subscribe-feedly", "Feedly",
     "https://feedly.com/i/subscription/feed%2Fhttps%3A%2F%2Fvisionhub.jp%2Ffeed.xml"),
    ("slide-subscribe-rss", "RSS", f"{SITE}/feed.xml"),
)
# Matches the nav pills; colors come from the panel through currentColor.
PILL_STYLE = (
    "display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding:8px 14px;"
    "border:1px solid currentColor;border-color:color-mix(in srgb,currentColor 35%,transparent);"
    "border-radius:999px;color:inherit;text-decoration:none;font:600 14px/1.2 sans-serif;white-space:nowrap"
)
NEW_TAB = ' target="_blank" rel="noopener"'
InjectionStatus = Literal["changed", "unchanged", "skipped-no-body"]


# Fixed rollout date: new publications never remove links from yesterday's archive.
RELATED_SINCE = "day_slide_2026_11_13.html"
# Require a specific series or shared subject in the headline. A vendor name or
# a broad metadata category alone is not evidence that two stories are related.
TOPICS = tuple(re.compile(pattern, re.I) for pattern in (
    r"(?<![a-z])Astra(?![a-z])",
    r"Gemini\s*4(?!\d)", r"Gemini\s*agent", r"Claude\s*Code", r"Claude\s*Duet|OpenDuet",
    r"Claude\s*Fable", r"(?<![a-z])Codex(?![a-z])", r"DeepSeek", r"MiniMax",
    r"(?<![a-z])dots(?![a-z])", r"Hermes\s*(?:Enterprise|Agent)", r"SynthID|電子透かし",
    r"(?<![a-z])Stitch(?![a-z])", r"GitHub\s*Copilot|Visual Studio Copilot",
    r"事前学習|速度制限", r"リーマン予想|ポアンカレ予想", r"耐量子暗号",
))


def related_articles(slides: list[Path]) -> dict[str, list[tuple[str, str]]]:
    """Use only dated local files; never trust metadata URLs as link targets."""
    meta = SLIDES / "meta_index.json"
    if not meta.is_file():
        return {}
    issues = json.loads(meta.read_text(encoding="utf-8"))["issues"]
    titles = {row["file"]: row["title"] for row in issues}
    history: list[tuple[str, str, set[int]]] = []
    related = {}
    for path in sorted(slides):
        title = titles.get(path.name)
        if not title or not DATE_RE.fullmatch(path.name) or not path.is_file():
            continue
        topics = {i for i, pattern in enumerate(TOPICS) if pattern.search(title)}
        if not topics:
            continue
        if path.name >= RELATED_SINCE:
            candidates = [(name, headline) for name, headline, tags in reversed(history)
                          if topics & tags]
            if candidates:
                # Don't repeat hand-picked links; an earlier generated block must
                # not affect the next run's choices.
                article = BLOCK_RE.sub("", path.read_text(encoding="utf-8"))
                linked = set(re.findall(r"""href\s*=\s*["'][^"']*?(day_slide_\d{4}_\d{2}_\d{2}\.html)""",
                                        article, re.I))
                related[path.name] = [entry for entry in candidates if entry[0] not in linked][:3]
        history.append((path.name, title, topics))
    return related


def render_related(entries: list[tuple[str, str]] | None) -> str:
    if not entries:
        return ""
    items = []
    for name, title in entries:
        match = DATE_RE.fullmatch(name)
        if not match:
            continue
        stamp = "-".join(match.groups())
        items.append(
            '<li style="margin:0;list-style:none;border-top:1px solid #ccdbd4">'
            f'<a href="{name}" style="display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 16px;'
            'padding:12px 0;color:#164d40;text-decoration:underline;text-underline-offset:3px">'
            f'<time datetime="{stamp}" style="font-size:14px">{stamp.replace("-", "/")}</time>'
            f'<span style="flex:1 1 24em;overflow-wrap:anywhere">{escape(title)}</span></a></li>'
        )
    if not items:
        return ""
    return (
        '<aside aria-label="同じテーマの過去記事" style="box-sizing:border-box;width:min(100% - 28px,1100px);'
        'margin:24px auto;padding:18px 22px 8px;border:1px solid #ccdbd4;border-radius:14px;'
        'background:#fffdf8;color:#17392f;text-align:left;font:500 16px/1.6 system-ui,sans-serif">'
        '<h2 style="margin:0 0 10px;font:700 19px/1.5 system-ui,sans-serif;color:#17392f">同じテーマの過去記事</h2>'
        f'<ul style="margin:0;padding:0">{"".join(items)}</ul></aside>\n'
    )


def share_title(html: str) -> str:
    match = TITLE_RE.search(html)
    title = " ".join(unescape(match.group(1)).split()) if match else ""
    return BRAND_TAIL_RE.sub("", title)


def share_targets(name: str, title: str) -> tuple[tuple[str, str, str], ...]:
    url = f"{SITE}/presentations/day_slides/{name}"
    return (
        ("slide-share-x", "X",
         f"https://x.com/intent/post?text={quote(title, safe='')}&url={quote(url, safe='')}"),
        ("slide-share-hatena", "はてなブックマーク",
         f"https://b.hatena.ne.jp/entry/s/visionhub.jp/presentations/day_slides/{name}"),
        ("slide-share-line", "LINE",
         f"https://social-plugins.line.me/lineit/share?url={quote(url, safe='')}"),
        ("slide-share-bluesky", "Bluesky",
         f"https://bsky.app/intent/compose?text={quote(f'{title} {url}', safe='')}"),
    )


def render_link_group(label: str, links: tuple[tuple[str, str, str], ...]) -> str:
    anchors = "".join(
        f'<a href="{escape(href)}" data-cta="{cta}"'
        f'{"" if href.startswith(SITE) else NEW_TAB}'
        f' style="{PILL_STYLE}">{escape(text)}</a>'
        for cta, text, href in links
    )
    return (
        f'<div role="group" aria-label="{label}" style="display:flex;flex-wrap:wrap;align-items:center;'
        f'justify-content:center;gap:8px"><span style="padding:0 4px;font:700 14px/1.2 sans-serif">{label}</span>'
        f"{anchors}</div>"
    )


def render_share(name: str, title: str) -> str:
    return (
        '<section aria-label="共有と購読" style="box-sizing:border-box;width:min(100% - 24px,1100px);'
        'margin:24px auto 0;padding:12px;background:rgba(5,12,25,.88);border:1px solid rgba(255,255,255,.22);'
        'border-radius:14px;color:#fff;display:flex;flex-wrap:wrap;justify-content:center;gap:12px 32px;'
        'overflow:hidden">'
        f'{render_link_group("この1枚を共有", share_targets(name, title))}'
        f'{render_link_group("毎朝受け取る", SUBSCRIBE)}</section>\n'
    )


def build_block(path: Path, previous: Path | None, following: Path | None,
                related: list[tuple[str, str]] | None = None) -> str:
    match = DATE_RE.search(path.name)
    assert match
    iso = "-".join(match.groups())
    stamp = "_".join(match.groups())
    links = []
    if previous:
        links.append((previous.name, "← 前日"))
    links.extend((("../day_slides_index.html", "一覧"), ("/", "ホーム")))
    report = ROOT / "presentations" / "daily_reports" / f"auto_daily_report_{stamp}.html"
    news = ROOT / "daily-news" / "archive" / f"{iso}.html"
    if report.exists():
        links.append((f"../daily_reports/{report.name}", "同日のレポート"))
    if news.exists():
        links.append((f"../../daily-news/archive/{news.name}", "同日のニュース"))
    links.append((following.name, "翌日 →") if following else ("../day_slides_index.html", "一覧へ"))
    anchors = "".join(
        f'<a href="{href}" style="display:inline-flex;align-items:center;justify-content:center;min-height:44px;padding:8px 14px;border:1px solid rgba(255,255,255,.35);border-radius:999px;color:#fff;text-decoration:none;font:600 14px/1.2 sans-serif;white-space:nowrap">{label}</a>'
        for href, label in links
    )
    share = render_share(path.name, share_title(path.read_text(encoding="utf-8")))
    return f'{START}\n{render_related(related)}{share}<nav aria-label="スライド相互ナビゲーション" style="box-sizing:border-box;width:min(100% - 24px,1100px);margin:24px auto;padding:12px;background:rgba(5,12,25,.88);border:1px solid rgba(255,255,255,.22);border-radius:14px;display:flex;flex-wrap:wrap;justify-content:center;gap:8px;overflow:hidden">{anchors}</nav>\n{END}'


def inject(path: Path, block: str, dry_run: bool = False) -> InjectionStatus:
    text = path.read_text(encoding="utf-8")
    if not re.search(r"</body>", text, flags=re.I):
        return "skipped-no-body"
    if START in text:
        updated = BLOCK_RE.sub(lambda _: block, text, count=1)
    else:
        updated = re.sub(r"</body>", lambda _: block + "\n</body>", text, count=1, flags=re.I)
    if updated == text:
        return "unchanged"
    if dry_run:
        return "changed"
    path.write_text(updated, encoding="utf-8", newline="\n")
    return "changed"


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    dry_run = "--dry-run" in args
    slides = sorted(SLIDES.glob("day_slide_????_??_??.html"))
    related = related_articles(slides)
    changed = 0
    skipped = 0
    for i, path in enumerate(slides):
        status = inject(
            path,
            build_block(
                path,
                slides[i - 1] if i else None,
                slides[i + 1] if i + 1 < len(slides) else None,
                related.get(path.name),
            ),
            dry_run=dry_run,
        )
        if status == "changed":
            changed += 1
        elif status == "skipped-no-body":
            skipped += 1
            print(f"[inject_slide_nav] {path}: skipped (no </body>)")
    print(f"[inject_slide_nav] {len(slides)} files, {changed} changed, {skipped} skipped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
