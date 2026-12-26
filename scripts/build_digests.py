#!/usr/bin/env python3
"""Build the weekly and monthly digests, their list page and index.json.

Input is the daily snapshots. The choice of changes and the wording come from
config/digests/<id>.json, which a person reviewed against the sources. An ID is
2026-10 for a month and 2026-W51 for an ISO week. Periods are days in Japan.

Any invalid or missing input stops the run with exit code 1 before a file is
written, so the last valid pages and index stay in place.

    python scripts/build_digests.py
    python scripts/build_digests.py --today 2026-12-26
    python scripts/build_digests.py --candidates 2026-W52
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from build_monthly_digest import BASE_URL, LAST_MONTH, page_shell, render_months_nav  # noqa: E402
from src.auto_collect.claim_evidence import safe_http_url  # noqa: E402
from src.auto_collect.dedup import canonical_url  # noqa: E402
from src.auto_collect.story_threads import (  # noqa: E402
    CHECK_LABELS, Node, Threads, load_threads, story_anchor, story_href)

JST = timezone(timedelta(hours=9))
MAX_CHANGES = {"weekly": 3, "monthly": 5}
SOURCE_CHECKS = {**CHECK_LABELS, "unread": "本文を読めず未確認"}
OUT = "presentations/digests"
WEEKDAYS = "月火水木金土日"
esc = html.escape


# ---------------------------------------------------------------- periods

@dataclass(frozen=True)
class Period:
    kind: str
    id: str
    start: date
    end: date

    @classmethod
    def parse(cls, value: str) -> "Period":
        if match := re.fullmatch(r"(\d{4})-W(\d{2})", value):
            start = date.fromisocalendar(int(match[1]), int(match[2]), 1)
            return cls("weekly", value, start, start + timedelta(days=6))
        if re.fullmatch(r"\d{4}-\d{2}", value):
            start = date.fromisoformat(value + "-01")
            return cls("monthly", value, start, (start + timedelta(days=31)).replace(day=1) - timedelta(days=1))
        raise ValueError(f"{value}: not a digest ID")

    def days(self) -> list[str]:
        return [(self.start + timedelta(days=n)).isoformat() for n in range((self.end - self.start).days + 1)]

    def status(self, today: date) -> str:
        if today < self.start:
            raise ValueError(f"{self.id}: the period has not started on {today}")
        return "final" if self.end < today else "in_progress"

    def label(self) -> str:
        if self.kind == "monthly":
            return f"{self.start.year}年{self.start.month}月"
        end = f"{self.end.day}日"
        if self.end.month != self.start.month:
            end = f"{self.end.month}月{end}"
        if self.end.year != self.start.year:
            end = f"{self.end.year}年{end}"
        return f"{jp(self.start.isoformat())}〜{end}"

    def title(self) -> str:
        return self.label() + ("のAIニュース週間まとめ" if self.kind == "weekly" else "のAIニュースまとめ")


def jp(day: str, *, year: bool = True) -> str:
    value = date.fromisoformat(day)
    return (f"{value.year}年" if year else "") + f"{value.month}月{value.day}日"


def jst_day(timestamp: str) -> str:
    """The calendar day in Japan. A timestamp without an offset is already Japanese time."""
    if not timestamp:
        return ""
    value = datetime.fromisoformat(timestamp)
    return (value.astimezone(JST) if value.tzinfo else value).date().isoformat()


def day_ranges(days: list[str]) -> str:
    runs: list[list[str]] = []
    for day in days:
        if runs and date.fromisoformat(day) - date.fromisoformat(runs[-1][-1]) == timedelta(days=1):
            runs[-1].append(day)
        else:
            runs.append([day])
    return "、".join(jp(run[0], year=False) + (f"〜{jp(run[-1], year=False)}" if len(run) > 1 else "") for run in runs)


# ---------------------------------------------------------------- daily input

@dataclass(frozen=True)
class Item:
    day: str
    url: str
    key: str
    title: str
    source: str
    published: str
    event: str
    score: int


def _in_scope(source: str) -> bool:
    return not source.startswith("X (") and "Trending" not in source


def _from_snapshot(path: Path) -> list[Item]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("date") != path.stem or not isinstance(data.get("items"), list):
        raise ValueError(f"{path.name}: edition date or items are invalid")
    return [Item(path.stem, row["url"], canonical_url(row["url"]), row["title"], row["source"],
                 jst_day(row.get("published_at") or ""), (row.get("reviewed_summary") or {}).get("event") or "",
                 int(row.get("score") or 0))
            for row in data["items"] if row["type"] != "x" and row.get("url") and _in_scope(row["source"])]


CARD_RE = re.compile(r'<article class="card.*?</article>', re.S)
CARD_LINK_RE = re.compile(r'card-title"><a href="([^"]+)"[^>]*>(.*?)</a>', re.S)


def _from_archive_page(path: Path) -> list[Item]:
    """Days before the snapshots began have only the published page."""
    items = []
    for card in CARD_RE.findall(path.read_text(encoding="utf-8")):
        link, source = CARD_LINK_RE.search(card), re.search(r'class="source">(.*?)<', card)
        score = re.search(r"score (\d+)", card)
        if link and source and _in_scope(html.unescape(source[1])):
            url = html.unescape(link[1])
            items.append(Item(path.stem, url, canonical_url(url), html.unescape(link[2]),
                              html.unescape(source[1]), "", "", int(score[1]) if score else 0))
    if not items:
        raise ValueError(f"{path.name}: no articles found on the archived page")
    return items


@dataclass(frozen=True)
class DailyInput:
    days: dict[str, list[Item]]
    from_pages: tuple[str, ...]
    missing: tuple[str, ...]


def load_days(root: Path, period: Period, today: date) -> DailyInput:
    days, pages, missing = {}, [], []
    for day in period.days():
        if day > today.isoformat():
            break
        snapshot = root / f"public-pages/news/daily/{day}.json"
        page = root / f"daily-news/archive/{day}.html"
        if snapshot.exists():
            days[day] = _from_snapshot(snapshot)
        elif page.exists():
            days[day] = _from_archive_page(page)
            pages.append(day)
        elif day < today.isoformat():
            missing.append(day)
    if not days:
        raise ValueError(f"{period.id}: no daily input")
    return DailyInput(days, tuple(pages), tuple(missing))


# ---------------------------------------------------------------- reviewed text

@dataclass(frozen=True)
class Source:
    publisher: str
    url: str
    published_on: str
    checked: str
    confirmed: str
    note: str
    primary: bool


@dataclass(frozen=True)
class Later:
    checked_on: str
    text: str
    url: str
    link_text: str


@dataclass(frozen=True)
class Entry:
    """One announcement: every article about it in the period, whichever outlet wrote it."""
    event: str
    title: str
    coverage: tuple[Item, ...]


@dataclass(frozen=True)
class Change(Entry):
    announced_on: str
    announced_note: str
    effective_on: str
    before: str
    now: str
    readers: tuple[str, ...]
    action: str
    reason: str
    open_question: str
    sources: tuple[Source, ...]
    later: Later | None


@dataclass(frozen=True)
class Detail(Entry):
    category: str
    note: str


@dataclass(frozen=True)
class Editorial:
    headline: str
    reviewed_on: str
    changes: tuple[Change, ...]
    details: tuple[Detail, ...]


class Record:
    """Reads one JSON object and names the field that is wrong."""

    def __init__(self, data: object, where: str):
        if not isinstance(data, dict):
            raise ValueError(f"{where}: expected an object")
        self.data, self.where = data, where

    def text(self, key: str, *, required: bool = True) -> str:
        value = self.data.get(key) or ""
        if not isinstance(value, str) or (required and not value.strip()):
            raise ValueError(f"{self.where}: {key} is missing")
        return value.strip()

    def day(self, key: str, *, required: bool = True) -> str:
        value = self.text(key, required=required)
        if value and date.fromisoformat(value).isoformat() != value:
            raise ValueError(f"{self.where}: {key} must be YYYY-MM-DD")
        return value

    def items(self, key: str) -> list:
        value = self.data.get(key)
        if not isinstance(value, list) or not value:
            raise ValueError(f"{self.where}: {key} is empty")
        return value

    def url(self, key: str) -> str:
        value = self.text(key)
        if not safe_http_url(value):
            raise ValueError(f"{self.where}: {key} is not a public URL")
        return value


def _source(data: object, where: str, period: Period) -> Source:
    record = Record(data, where)
    checked, published, note = record.text("checked"), record.day("published_on", required=False), record.text("note", required=False)
    if checked not in SOURCE_CHECKS:
        raise ValueError(f"{where}: unknown check {checked}")
    if published > period.end.isoformat():
        raise ValueError(f"{where}: published after the period. Use after_period for later facts")
    if not published and not note:
        raise ValueError(f"{where}: an undated source needs a note")
    return Source(record.text("publisher"), record.url("url"), published, checked,
                  record.text("confirmed", required=checked != "unread"), note, bool(record.data.get("primary")))


def _change(record: Record, entry: Entry, period: Period) -> Change:
    announced = record.day("announced_on")
    if not period.start.isoformat() <= announced <= period.end.isoformat():
        raise ValueError(f"{record.where}: announced on {announced}, outside the period")
    sources = tuple(_source(row, f"{record.where} source {n}", period) for n, row in enumerate(record.items("sources"), 1))
    if all(source.checked == "unread" for source in sources):
        raise ValueError(f"{record.where}: no source was read")
    later = None
    if "after_period" in record.data:
        after = Record(record.data["after_period"], f"{record.where} after_period")
        later = Later(after.day("checked_on"), after.text("text"), after.url("url"), after.text("link_text"))
        if later.checked_on <= period.end.isoformat():
            raise ValueError(f"{after.where}: checked_on is inside the period")
    return Change(entry.event, entry.title, entry.coverage, announced, record.text("announced_note", required=False),
                  record.day("effective_on", required=False), record.text("before"), record.text("now"),
                  tuple(record.items("readers")), record.text("action"), record.text("reason"),
                  record.text("open_question", required=False), sources, later)


def load_editorial(path: Path, period: Period, daily: DailyInput) -> Editorial:
    record = Record(json.loads(path.read_text(encoding="utf-8")), path.name)
    if record.data.get("schema_version") != 1 or record.text("id") != period.id:
        raise ValueError(f"{path.name}: unsupported version or wrong ID")
    by_key: dict[str, list[Item]] = {}
    for items in daily.days.values():
        for item in items:
            by_key.setdefault(item.key, []).append(item)
    owner: dict[str, str] = {}

    def entry(data: object, where: str) -> tuple[Record, Entry]:
        row = Record(data, where)
        event = row.text("event")
        row.where = f"{path.name} {event}"
        if event in owner.values():
            raise ValueError(f"{row.where}: the event is listed twice")
        coverage = []
        for url in row.items("urls"):
            key = canonical_url(url)
            if key not in by_key:
                raise ValueError(f"{row.where}: {url} is not in the daily input of the period")
            if key in owner:
                raise ValueError(f"{row.where}: {url} already belongs to {owner[key]}")
            owner[key] = event
            item = by_key[key][0]
            if item.published and not period.start.isoformat() <= item.published <= period.end.isoformat():
                raise ValueError(f"{row.where}: {url} was published on {item.published}, outside the period")
            coverage.append(item)
        return row, Entry(event, row.text("title"), tuple(coverage))

    changes = tuple(_change(*entry(row, f"{path.name} change {n}"), period)
                    for n, row in enumerate(record.items("changes"), 1))
    if len(changes) > MAX_CHANGES[period.kind]:
        raise ValueError(f"{path.name}: at most {MAX_CHANGES[period.kind]} changes")
    details = []
    for n, data in enumerate(record.data.get("details") or [], 1):
        row, base = entry(data, f"{path.name} detail {n}")
        details.append(Detail(base.event, base.title, base.coverage, row.text("category"), row.text("note", required=False)))
    return Editorial(record.text("headline"), record.day("reviewed_on"), changes, tuple(details))


# ---------------------------------------------------------------- one digest

@dataclass(frozen=True)
class Digest:
    period: Period
    status: str
    daily: DailyInput
    editorial: Editorial
    slides: dict[str, tuple[str, str]]

    @property
    def adopted(self) -> int:
        return len(self.editorial.changes) + len(self.editorial.details)

    def counts(self) -> dict[str, int]:
        """Same URL again, and other articles about an event we recognised."""
        items = [item for rows in self.daily.days.values() for item in rows]
        event = {item.key: item.event for item in items if item.event}
        event |= {item.key: entry.event for entry in (*self.editorial.changes, *self.editorial.details)
                  for item in entry.coverage}
        keys = {item.key for item in items}
        groups = Counter(event[key] for key in keys if key in event)
        return {"articles": len(items), "unique_urls": len(keys), "repeated_urls": len(items) - len(keys),
                "same_event_articles": sum(size - 1 for size in groups.values())}

    def index_entry(self) -> dict:
        return {"kind": self.period.kind, "id": self.period.id, "title": self.period.title(),
                "url": f"{OUT}/{self.period.id}.html", "period_start": self.period.start.isoformat(),
                "period_end": self.period.end.isoformat(), "status": self.status, "headline": self.editorial.headline,
                "input_days": len(self.daily.days), "missing_days": list(self.daily.missing),
                "input_basis": "daily_records", "adopted": self.adopted, **self.counts()}


def load_slides(root: Path) -> dict[str, tuple[str, str]]:
    path = root / "presentations/day_slides/meta_index.json"
    if not path.exists():
        return {}
    slides = {}
    for issue in json.loads(path.read_text(encoding="utf-8"))["issues"]:
        if (root / "presentations/day_slides" / issue["file"]).exists():
            title = re.sub(r"\s*[|｜]\s*VisionHub.*$", "", issue["title"])
            slides[issue["date"]] = (f"/presentations/day_slides/{issue['file']}", title)
    return slides


# ---------------------------------------------------------------- HTML

CSS = """    main a{text-decoration:underline;text-underline-offset:3px}main a.btn{text-decoration:none}
    a:focus-visible,summary:focus-visible,[tabindex]:focus-visible{outline:3px solid var(--accent);outline-offset:3px}
    h1,h2,h3,p,li,dd,td{overflow-wrap:anywhere}
    h1{word-break:auto-phrase;text-wrap:balance}
    .badge{display:inline-block;padding:3px 12px;border-radius:999px;background:var(--accent);color:#111;font-size:13px;font-weight:800;letter-spacing:0}
    .scope{margin:0 0 8px;padding:14px 18px;background:var(--panel);border:1px solid var(--line);border-radius:12px;display:grid;grid-template-columns:max-content 1fr;gap:4px 18px;font-size:14px;color:var(--mute2)}
    .scope dt{color:var(--mute)}.scope dd{margin:0}
    .change{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:22px 22px 8px;margin:18px 0}
    .change h3{font-size:20px;margin:0 0 4px}
    .when{margin:0 0 14px;color:var(--mute);font-size:13px}
    .shift{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:0 0 16px}
    .shift>div{padding:14px 16px;border-radius:10px;background:var(--panel2);border-top:3px solid var(--line)}
    .shift>.now{border-top-color:var(--accent)}
    .label{margin:0 0 4px;color:var(--mute);font-size:13px;font-weight:700}
    .shift p,.change dd,.later p{margin:0;font-size:15px;color:var(--ink)}
    .shift .label,.later .label{color:var(--mute);font-size:13px}.shift>.now .label{color:var(--accent)}
    .change dl{margin:0 0 12px;display:grid;grid-template-columns:9em 1fr;gap:10px 16px}
    .change dt{color:var(--mute);font-size:13px;font-weight:700;padding-top:2px}
    .later{margin:0 0 14px;padding:12px 16px;border:1px dashed rgba(255,255,255,.28);border-radius:10px}
    details{border-top:1px solid var(--line)}
    summary{min-height:44px;padding:10px 0;cursor:pointer;color:var(--mute2);font-size:14px;font-weight:700}
    details ul{margin:0 0 16px;padding-left:1.3em;font-size:14px;color:var(--mute2)}details li{margin:0 0 8px}
    .list h3{font-size:16px;margin:26px 0 4px;color:var(--mute2)}
    .list ul{list-style:none;margin:0;padding:0}.list li{padding:12px 0;border-bottom:1px solid var(--line)}
    .list li>a{display:inline-block;padding:8px 0;font-weight:700}
    .sub{display:block;color:var(--mute);font-size:13px;line-height:2}.sub a{padding:6px 0}
    .note{color:var(--mute2);font-size:14px}
    .table{margin:0 0 16px;overflow-x:auto;border:1px solid var(--line);border-radius:12px}
    table{border-collapse:collapse;width:100%;min-width:560px;font-size:14px}
    th,td{padding:4px 14px;text-align:left;border-bottom:1px solid var(--line);vertical-align:middle}
    th{color:var(--mute);font-size:13px}td{color:var(--mute2)}td a{display:inline-block;padding:9px 0}
    td:not(:last-child),th{white-space:nowrap}
    .months a,.months span,.nav a{min-height:44px;display:inline-flex;align-items:center}
    @media(max-width:640px){.shift,.change dl,.scope{grid-template-columns:1fr}.change dl{gap:2px}.change dd{margin:0 0 10px}.scope{gap:0}.scope dd{margin:0 0 8px}.change{padding:18px 16px 6px}.nav a{margin:0 16px 0 0}}
"""


def public_url(url: str) -> str:
    """Snapshots before November dropped www. and the final slash, and ITmedia then shows its home page."""
    match = re.fullmatch(r"https://itmedia\.co\.jp(/.+?)/?", url)
    return f"https://www.itmedia.co.jp{match[1]}" + ("" if match[1].endswith(".html") else "/") if match else url


def outside(url: str, text: str) -> str:
    return f'<a href="{esc(public_url(url))}" target="_blank" rel="noopener noreferrer">{esc(text)}</a>'


class Site:
    """Answers which of our own pages and anchors exist, so that no link is dead."""

    def __init__(self, root: Path):
        self.root, self._pages = root, {}

    def daily_page(self, day: str) -> str:
        path = self.root / f"daily-news/archive/{day}.html"
        if day not in self._pages:
            self._pages[day] = path.read_text(encoding="utf-8") if path.exists() else ""
        return self._pages[day]

    def has_story(self, item: Item) -> bool:
        return f'id="{story_anchor(item.url)}"' in self.daily_page(item.day)

    def story_link(self, item: Item) -> str:
        if not self.daily_page(item.day):
            return f"{jp(item.day, year=False)}掲載"
        exact = self.has_story(item)
        href = story_href(Node(item.day, item.key), item.url) if exact else f"/daily-news/archive/{item.day}.html"
        text = f"{jp(item.day, year=False)}の記事" if exact else f"{jp(item.day, year=False)}のニュース一覧"
        return f'<a href="{esc(href)}">{text}</a>'


def _coverage(entry: Entry, site: Site) -> str:
    """One link a day, to the article itself when the daily page has an anchor for it."""
    best: dict[str, Item] = {}
    for item in sorted(entry.coverage, key=lambda item: (item.day, item.url)):
        if item.day not in best or (site.has_story(item) and not site.has_story(best[item.day])):
            best[item.day] = item
    return "、".join(site.story_link(item) for item in best.values())


def _source_row(source: Source) -> str:
    kind = "発表元" if source.primary else "報道"
    when = jp(source.published_on) if source.published_on else "日付の記載なし"
    parts = [f"{outside(source.url, source.publisher)}（{kind}、{when}、{SOURCE_CHECKS[source.checked]}）"]
    parts += [esc(text) for text in (source.confirmed, source.note) if text]
    return "<li>" + "<br>".join(parts) + "</li>"


def _thread_rows(change: Change, period: Period, threads: Threads, site: Site) -> tuple[str, str]:
    """Earlier and later coverage of the same event, split at the end of the period."""
    own, inside, after = {(item.day, item.key) for item in change.coverage}, {}, {}
    for item in change.coverage:
        node = Node(item.day, item.key)
        for link in (*threads.origins(node), *threads.updates(node)):
            for other in (link.before, link.after):
                if (other.day, other.key) not in own:
                    (inside if other.day <= period.end.isoformat() else after)[other] = None

    def rows(nodes: dict) -> str:
        found = []
        for node in sorted(nodes):
            row = threads.items[node]
            item = Item(node.day, row["url"], node.key, row["title"], "", "", "", 0)
            found.append(f"<li>{esc(row['title'])}（{site.story_link(item)}）</li>")
        return "".join(found)
    return rows(inside), rows(after)


def render_change(number: int, change: Change, period: Period, threads: Threads, site: Site) -> str:
    when = f"発表 {jp(change.announced_on)}" + (f"（{change.announced_note}）" if change.announced_note else "")
    if change.effective_on:
        when += f" ／ 適用 {jp(change.effective_on)}"
    rows = [("関係する読者", "、".join(change.readers)), ("次に取る行動", change.action), ("その理由", change.reason)]
    if change.open_question:
        rows.append(("まだ分からないこと", change.open_question))
    earlier, later_rows = _thread_rows(change, period, threads, site)
    later = ""
    if change.later or later_rows:
        text = (f"<p>{esc(change.later.text)}</p><p>{outside(change.later.url, change.later.link_text)}"
                f"（{jp(change.later.checked_on)}確認）</p>") if change.later else ""
        later = ('<div class="later"><p class="label">期間が終わったあとに確認したこと（上の判断には使っていません）</p>'
                 + text + (f"<ul>{later_rows}</ul>" if later_rows else "") + "</div>")
    return (f'<article class="change" id="{esc(change.event)}"><h3>{number}. {esc(change.title)}</h3><p class="when">{esc(when)}</p>'
            f'<div class="shift"><div><p class="label">前の状態</p><p>{esc(change.before)}</p></div>'
            f'<div class="now"><p class="label">今の状態</p><p>{esc(change.now)}</p></div></div>'
            "<dl>" + "".join(f"<dt>{label}</dt><dd>{esc(text)}</dd>" for label, text in rows) + "</dl>" + later
            + "<details><summary>何を読んで確かめたかを見る</summary><ul>" + "".join(map(_source_row, change.sources))
            + (f"<li>この話題のこれまで<ul>{earlier}</ul></li>" if earlier else "")
            + f"<li>VisionHubでの掲載　{_coverage(change, site)}</li></ul></details></article>")


def render_detail(detail: Detail, site: Site) -> str:
    first, *others = detail.coverage
    sub = f"{esc(first.source)}"
    if others:
        sub += "、同じ発表の別記事 " + "、".join(outside(item.url, item.source) for item in others)
    note = f'<span class="sub">{esc(detail.note)}</span>' if detail.note else ""
    return (f"<li>{outside(first.url, detail.title)}{note}"
            f'<span class="sub">{sub} ／ {_coverage(detail, site)}</span></li>')


def render_scope(digest: Digest, today: date) -> str:
    period, daily, counts = digest.period, digest.daily, digest.counts()
    total = len(period.days())
    span = f"{jp(period.start.isoformat())}〜{jp(period.end.isoformat())}（日本時間）"
    if digest.status == "in_progress":
        span += f"。{jp(today.isoformat())}時点の途中経過"
    missing = f"{day_ranges(list(daily.missing))}（{len(daily.missing)}日）。記事が0件だったのではなく、記録がありません" if daily.missing else "なし"
    rows = [("対象期間", span), ("日次記録", f"{total}日のうち{len(daily.days)}日"), ("記録がない日", missing),
            ("採用", f"{digest.adopted}件（重要な変更{len(digest.editorial.changes)}件、そのほか{len(digest.editorial.details)}件）"),
            ("重複", f"同じURLの再掲{counts['repeated_urls']}件、同じ発表と確認した別記事{counts['same_event_articles']}件をまとめました")]
    return '<dl class="scope">' + "".join(f"<dt>{label}</dt><dd>{text}</dd>" for label, text in rows) + "</dl>"


def render_days(digest: Digest, site: Site) -> str:
    rows = []
    for day in digest.period.days():
        slide = digest.slides.get(day)
        slide_cell = f'<a href="{esc(slide[0])}">{esc(slide[1])}</a>' if slide else "なし"
        if day in digest.daily.days:
            count = f"{len(digest.daily.days[day])}件"
            page = f'<a href="/daily-news/archive/{day}.html">ニュース一覧</a>' if site.daily_page(day) else "ページなし"
        elif day in digest.daily.missing:
            count, page = "記録なし", "ページなし"
        else:
            continue
        weekday = WEEKDAYS[date.fromisoformat(day).weekday()]
        rows.append(f"<tr><td>{jp(day, year=False)}（{weekday}）</td><td>{count}</td><td>{page}</td><td>{slide_cell}</td></tr>")
    return ('<div class="table" role="region" aria-label="日ごとの記録" tabindex="0"><table><thead><tr><th scope="col">日付</th>'
            '<th scope="col">記事</th><th scope="col">日次ページ</th><th scope="col">日次スライドの題目</th></tr></thead>'
            f"<tbody>{''.join(rows)}</tbody></table></div>")


def render_digest(digest: Digest, today: date, threads: Threads, site: Site, months: set[str]) -> str:
    period, editorial, counts = digest.period, digest.editorial, digest.counts()
    weekly = period.kind == "weekly"
    canonical = f"{BASE_URL}/{OUT}/{period.id}.html"
    title = f"{period.title()}｜判断が変わったこと"
    if digest.status == "in_progress":
        title = f"【途中経過】{title}"
    desc = f"{editorial.headline}前の状態と今の状態、次に取る行動、根拠の確認方法をまとめています。"
    jsonld = json.dumps({
        "@context": "https://schema.org", "@type": "CollectionPage", "name": title, "url": canonical, "inLanguage": "ja",
        "datePublished": editorial.reviewed_on, "temporalCoverage": f"{period.start}/{period.end}",
        "author": {"@type": "Person", "name": "awano27", "url": f"{BASE_URL}/about.html"},
        "publisher": {"@type": "Organization", "name": "VisionHub", "url": f"{BASE_URL}/"}}, ensure_ascii=False, indent=2)
    badge = '<span class="badge">途中経過</span>' if digest.status == "in_progress" else ""
    changes = "\n".join(render_change(n, change, period, threads, site) for n, change in enumerate(editorial.changes, 1))
    groups = dict.fromkeys(detail.category for detail in editorial.details)
    details = "".join(
        f"<h3>{esc(group)}</h3><ul>" + "".join(render_detail(d, site) for d in editorial.details if d.category == group) + "</ul>\n"
        for group in groups)
    pages = (f"{day_ranges(list(digest.daily.from_pages))}は構造化した記録がないため、公開済みの日次ページから記事名とURLを読み取りました。"
             if digest.daily.from_pages else "")
    slides = ("記録がない日は、日次スライドの題目だけを載せています。重要な変更の選定には使っていません。" if digest.daily.missing else "")
    body = f"""    <article class="container">
      <div class="eyebrow"><span class="dot"></span><span>{'WEEKLY' if weekly else 'MONTHLY'} DIGEST</span>{badge}</div>
      <h1>{esc(period.label())} <span class="accent">AIニュース{'週間' if weekly else ''}まとめ</span></h1>
      <p class="lede">{esc(editorial.headline)}</p>
      {render_scope(digest, today)}

      <section><h2>判断が変わったこと</h2>
{changes}
      </section>

      <section class="list"><h2>そのほかの主なニュース</h2>
      <p class="note">出典ページの見出しと要約だけを確認した一覧です。本文まで確認したものは、その旨を書いています。数字や条件は、リンク先で確かめてください。</p>
{details}      </section>

      <section><h2>日ごとの記録</h2>
      <p class="note">集計の対象は、X投稿とGitHub・Hugging Faceの人気一覧を除く記事{counts['articles']}件です。重複を除くと{counts['unique_urls']}件でした。{pages}{slides}</p>
      <details><summary>日ごとの件数とスライドの題目を見る</summary>{render_days(digest, site)}</details>
      </section>

      <section><h2>このまとめの作り方</h2>
      <p class="note">重要な変更は最大{MAX_CHANGES[period.kind]}件です。候補の選定、出典との照合、文章の作成にはAIを使っています。「次に取る行動」と「その理由」はVisionHubの見解です。期間が終わったあとの情報は、別の枠に分けています。編集データの最終確認は{jp(editorial.reviewed_on)}です。</p>
      </section>

      {render_months_nav(period.id, months)}

      <div class="cta-row">
        <a class="btn" href="/daily-news/">今日のニュースを読む</a>
        <a class="btn ghost" href="/presentations/digests/">ほかの週・月のまとめを探す</a>
      </div>
    </article>
"""
    return page_shell(title, desc, canonical, jsonld, body, "Digest generated by scripts/build_digests.py", CSS)


# ---------------------------------------------------------------- list page and index

LEGACY_ITEM_RE = re.compile(r'<article class="digest-item">.*?class="date">([\d-]+)<.*?<h3>(.*?)</h3>', re.S)


def legacy_entry(path: Path) -> dict:
    """Pages up to 2026-09 record no input days, and some also list items from other months."""
    period = Period.parse(path.stem)
    items = LEGACY_ITEM_RE.findall(path.read_text(encoding="utf-8"))
    if not items:
        raise ValueError(f"{path.name}: no dated items")
    inside = [(day, title) for day, title in items if day in period.days()]
    shown = {day for day, _ in inside}
    return {"kind": "monthly", "id": period.id, "title": period.title(), "url": f"{OUT}/{path.name}",
            "period_start": period.start.isoformat(), "period_end": period.end.isoformat(), "status": "final",
            "headline": html.unescape(inside[0][1]).strip() if inside else "", "input_days": len(shown),
            "missing_days": [day for day in period.days() if day not in shown], "input_basis": "dates_on_page",
            "adopted": len(inside), "outside_period": len(items) - len(inside)}


def render_list(entries: list[dict], months: set[str]) -> str:
    title = "AIニュースの週刊・月刊まとめ｜判断が変わったことから読む"
    desc = "AIニュースを週ごと、月ごとにまとめた一覧です。対象期間、日次記録がそろっている日数、冒頭の重要な変更を確認して選べます。"
    canonical = f"{BASE_URL}/{OUT}/"
    jsonld = json.dumps({"@context": "https://schema.org", "@type": "CollectionPage", "name": title, "url": canonical,
                         "inLanguage": "ja"}, ensure_ascii=False, indent=2)

    def row(entry: dict) -> str:
        badge = ' <span class="badge">途中経過</span>' if entry["status"] == "in_progress" else ""
        total = len(Period.parse(entry["id"]).days())
        basis = "日次記録" if entry["input_basis"] == "daily_records" else "掲載がある日"
        facts = f"{basis} {entry['input_days']}/{total}日 ／ 掲載 {entry['adopted']}件"
        if entry.get("outside_period"):
            facts += f" ／ ほかの月の記事 {entry['outside_period']}件"
        headline = f'<span class="sub">{esc(entry["headline"])}</span>' if entry["headline"] else ""
        return (f'<li><a href="/{entry["url"]}">{esc(entry["title"])}</a>{badge}{headline}'
                f'<span class="sub">{facts}</span></li>')

    def section(kind: str, heading: str, note: str) -> str:
        rows = "".join(row(entry) for entry in entries if entry["kind"] == kind)
        return f'<section class="list"><h2>{heading}</h2><p class="note">{note}</p><ul>{rows}</ul></section>\n' if rows else ""

    body = f"""    <article class="container">
      <div class="eyebrow"><span class="dot"></span><span>DIGESTS</span></div>
      <h1>週刊・月刊まとめ</h1>
      <p class="lede">前と比べて何が変わり、次に何をすればよいかを先に読めます。期間は日本時間で区切っています。</p>
{section("weekly", "週刊", "月曜から日曜までの7日間です。重要な変更を最大3件選びます。")}\
{section("monthly", "月刊", "重要な変更を最大5件選びます。2026年9月までは旧形式です。話題をカテゴリ別に並べており、入力の日数は記録していません。")}\
      <div class="cta-row">
        <a class="btn" href="/daily-news/">今日のニュースを読む</a>
        <a class="btn ghost" href="/presentations/daily_reports_archive.html">日ごとのレポートを探す</a>
      </div>
    </article>
"""
    return page_shell(title, desc, canonical, jsonld, body, "Digest list generated by scripts/build_digests.py", CSS)


NAV_RE = re.compile(r'<nav class="months".*?</nav>', re.S)


def build(root: Path, today: date) -> dict[str, str]:
    """Return every file to write. Nothing is written here."""
    configs = sorted((root / "config/digests").glob("*.json"))
    if not configs:
        raise ValueError("config/digests is empty")
    out = root / OUT
    index_path = out / "index.json"
    previous = {row["id"]: row for row in json.loads(index_path.read_text(encoding="utf-8"))["digests"]} if index_path.exists() else {}
    slides, threads, site = load_slides(root), load_threads(root), Site(root)
    digests = []
    for path in configs:
        period = Period.parse(path.stem)
        status = period.status(today)
        daily = load_days(root, period, today)
        known = previous.get(period.id, {}).get("input_days", 0)
        if len(daily.days) < known:
            raise ValueError(f"{period.id}: input fell from {known} to {len(daily.days)} days")
        digests.append(Digest(period, status, daily, load_editorial(path, period, daily), slides))
    legacy = [path for path in sorted(out.glob("????-??.html")) if path.stem <= LAST_MONTH]
    months = {path.stem for path in legacy} | {d.period.id for d in digests if d.period.kind == "monthly"}
    entries = [digest.index_entry() for digest in digests] + [legacy_entry(path) for path in legacy]
    lost = previous.keys() - {entry["id"] for entry in entries}
    if lost:
        raise ValueError(f"already published, but the input is gone: {', '.join(sorted(lost))}")
    entries.sort(key=lambda entry: (entry["period_end"], entry["id"]), reverse=True)

    files = {f"{OUT}/{d.period.id}.html": render_digest(d, today, threads, site, months) for d in digests}
    for path in legacy:
        nav = render_months_nav(path.stem, months)
        files[f"{OUT}/{path.name}"] = NAV_RE.sub(lambda _: nav, path.read_text(encoding="utf-8"))
    files[f"{OUT}/index.html"] = render_list(entries, months)
    files[f"{OUT}/index.json"] = json.dumps(
        {"schema_version": 1, "timezone": "Asia/Tokyo", "digests": entries}, ensure_ascii=False, indent=2) + "\n"
    return files


def write(root: Path, files: dict[str, str]) -> list[str]:
    """Replace changed files one by one. index.json is last, so it never names a missing page."""
    changed = []
    for name, text in files.items():
        path, data = root / name, text.encode("utf-8")
        if path.exists() and path.read_bytes() == data:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_bytes(data)
        os.replace(temporary, path)
        changed.append(name)
    return changed


def candidates(root: Path, period: Period, today: date, limit: int = 60) -> list[dict]:
    """A starting point for the editor. Titles here are unverified."""
    groups: dict[str, list[Item]] = {}
    for items in load_days(root, period, today).days.values():
        for item in items:
            groups.setdefault(item.event or item.key, []).append(item)
    ranked = sorted(groups.values(), key=lambda rows: (-max(item.score for item in rows), rows[0].day, rows[0].key))
    return [{"score": max(item.score for item in rows), "title": rows[0].title,
             "urls": list(dict.fromkeys(public_url(item.url) for item in rows)),
             "days": sorted({item.day for item in rows})} for rows in ranked[:limit]]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--today", type=date.fromisoformat, default=datetime.now(JST).date(), help="day in Japan, YYYY-MM-DD")
    parser.add_argument("--candidates", metavar="ID", help="print stories to choose from and write nothing")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    try:
        if args.candidates:
            print(json.dumps(candidates(args.root, Period.parse(args.candidates), args.today), ensure_ascii=False, indent=1))
            return 0
        changed = write(args.root, build(args.root, args.today))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"[build_digests] stopped, existing pages kept: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"[build_digests] {len(changed)} files changed" + "".join(f"\n  {name}" for name in changed))
    return 0


if __name__ == "__main__":
    sys.exit(main())
