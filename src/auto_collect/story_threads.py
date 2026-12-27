"""Connect an archived story to later, checked coverage of the same event.

Daily NEW/followup decisions stay in editorial.py and only look back 7 days.
This module reads the finished editions and never changes them. A link comes
from a record that states what changed, not from a shared product name.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
from html import escape
from pathlib import Path

from .claim_evidence import safe_http_url
from .dedup import canonical_url

THREADS_PATH = "config/story_threads.json"
ANCHOR_PREFIX = "story-"
CHECK_LABELS = {"full_text": "本文を確認", "passage": "該当箇所を確認", "excerpt": "見出し・抜粋のみ確認"}


@dataclass(frozen=True, order=True)
class Node:
    """One appearance of a story: the edition date and the article URL."""
    day: str
    key: str


@dataclass(frozen=True)
class Link:
    before: Node
    after: Node
    change: str
    checked_on: str
    thread: str = ""
    label: str = ""
    occurred_on: str = ""
    occurred_note: str = ""
    effective_on: str = ""
    open_question: str = ""
    sources: tuple = ()
    later: tuple = ()  # (date, text, publisher, url) facts no edition covered


@dataclass
class Threads:
    items: dict
    links: list = field(default_factory=list)

    def _walk(self, node: Node, forward: bool) -> list[Link]:
        found, queue, seen = [], [node], {node}
        while queue:
            current = queue.pop()
            for link in self.links:
                near, far = (link.before, link.after) if forward else (link.after, link.before)
                if near == current and far not in seen:
                    seen.add(far)
                    found.append(link)
                    queue.append(far)
        return found

    def updates(self, node: Node) -> list[Link]:
        """Everything that followed, newest first."""
        return sorted(self._walk(node, True), key=lambda link: link.after, reverse=True)

    def origins(self, node: Node) -> list[Link]:
        """Everything that led here, newest first."""
        return sorted(self._walk(node, False), key=lambda link: link.before, reverse=True)

    def nodes(self) -> set[Node]:
        return {node for link in self.links for node in (link.before, link.after)}

    def chains(self) -> list[list[Node]]:
        """Group connected appearances. Order chains by their latest update."""
        groups: list[set[Node]] = []
        for link in self.links:
            joined = {link.before, link.after}
            rest = []
            for group in groups:
                if group & joined:
                    joined |= group
                else:
                    rest.append(group)
            groups = rest + [joined]
        return sorted((sorted(group) for group in groups), key=lambda nodes: nodes[-1], reverse=True)


def story_anchor(url: str) -> str:
    """Independent of story_id, which can change when an event is reviewed."""
    return ANCHOR_PREFIX + sha256(canonical_url(url).encode("utf-8")).hexdigest()[:12]


def story_href(node: Node, url: str) -> str:
    return f"/daily-news/archive/{node.day}.html#{story_anchor(url)}"


def load_editions(root: Path) -> dict[str, list[dict]]:
    """An unreadable edition stops the run, so existing notes are not dropped."""
    editions = {}
    for path in sorted((root / "public-pages/news/daily").glob("????-??-??.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("date") != path.stem or not isinstance(data.get("items"), list):
            raise ValueError(f"{path.name}: edition date or items are invalid")
        editions[path.stem] = [item for item in data["items"] if item.get("type") != "x" and item.get("url")]
    return editions


def _day(value, label: str, *, required: bool = False) -> str:
    if not value and not required:
        return ""
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError(f"story threads: {label} must be YYYY-MM-DD")
    return value


def _reviewed(record: dict, items: dict) -> Link:
    ends = []
    for side in ("from", "to"):
        node = Node(_day(record[side]["date"], side, required=True), canonical_url(record[side]["url"]))
        if node not in items:
            raise ValueError(f"story threads: {node.day} does not contain {record[side]['url']}")
        ends.append(node)
    if ends[0].day >= ends[1].day:
        raise ValueError("story threads: a follow-up must appear in a later edition")
    if not str(record.get("change") or "").strip():
        raise ValueError("story threads: state what changed")
    sources = record.get("sources") or []
    if not sources or any(not safe_http_url(s.get("url")) or not s.get("publisher")
                          or s.get("checked") not in CHECK_LABELS for s in sources):
        raise ValueError("story threads: each link needs a source and how it was checked")
    later = record.get("later") or []
    if any(not safe_http_url(row.get("url")) or not row.get("publisher") or not row.get("text") for row in later):
        raise ValueError("story threads: a later fact needs its text, publisher and URL")
    checked_on = _day(record.get("checked_on"), "checked_on", required=True)
    if checked_on < ends[1].day:
        raise ValueError("story threads: checked_on precedes the follow-up")
    return Link(*ends, record["change"].strip(), checked_on, record.get("thread") or "", record.get("label") or "",
                _day(record.get("occurred_on"), "occurred_on"), record.get("occurred_note") or "",
                _day(record.get("effective_on"), "effective_on"), record.get("open_question") or "",
                tuple((s["publisher"], s["url"], s["checked"]) for s in sources),
                tuple((_day(row.get("date"), "later date", required=True), row["text"], row["publisher"], row["url"])
                      for row in later))


def _representative(rows: list[dict]) -> dict | None:
    """The card shown in the edition, not the coverage folded underneath it."""
    shown = [r for r in rows if "same_day_duplicate" not in (r.get("editorial") or {}).get("issues", [])]
    return (shown or rows or [None])[0]


def _recorded(editions: dict) -> list[tuple[str, dict, str, dict, str]]:
    """Follow-ups that the reviewed registry or the daily rule already stated."""
    events: dict[str, dict[str, list]] = {}
    for day, rows in editions.items():
        for row in rows:
            event = (row.get("reviewed_summary") or {}).get("event")
            if event:
                events.setdefault(event, {}).setdefault(day, []).append(row)
    pairs = []
    for event, days in events.items():
        first = min(days)
        row = _representative(days[first])
        review = row["reviewed_summary"]
        prior = events.get(review.get("previous_event"), {})
        earlier = [day for day in prior if day < first]
        if earlier and review.get("delta"):
            day = max(earlier)
            pairs.append((day, _representative(prior[day]), first, row, review["delta"]))
    for day, rows in editions.items():
        for row in rows:
            e = row.get("editorial") or {}
            if (e.get("status") != "followup" or not e.get("delta")
                    or (row.get("reviewed_summary") or {}).get("event")):
                continue
            prior = _representative([old for old in editions.get(e.get("previous_date"), [])
                                     if (old.get("editorial") or {}).get("story_id") == e.get("story_id")])
            if prior and e["previous_date"] < day:
                pairs.append((e["previous_date"], prior, day, row, e["delta"]))
    return pairs


def load_threads(root: Path) -> Threads:
    editions = load_editions(root)
    items = {}
    for day, rows in editions.items():
        for row in rows:
            items.setdefault(Node(day, canonical_url(row["url"])), row)
    links: dict[tuple[Node, Node], Link] = {}
    for day, old, later, row, change in _recorded(editions):
        before, after = Node(day, canonical_url(old["url"])), Node(later, canonical_url(row["url"]))
        check = row.get("copy_check") or {}
        checked = {"ai_document_review": "full_text", "ai_primary_source_review": "full_text"}.get(check.get("scope"), "excerpt")
        links[before, after] = Link(before, after, change, check.get("reviewed_at") or later,
                                    sources=((row.get("source") or "出典", row["url"], checked),))
    path = root / THREADS_PATH
    if path.exists():
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("version") != 1 or not isinstance(payload.get("links"), list):
            raise ValueError("story threads: unsupported registry")
        for record in payload["links"]:
            link = _reviewed(record, items)
            links[link.before, link.after] = link
    return Threads(items, sorted(links.values(), key=lambda link: (link.before, link.after)))


def _date_label(value: str) -> str:
    day = date.fromisoformat(value)
    return f"{day.year}年{day.month}月{day.day}日"


def _facts(link: Link) -> str:
    facts = [f"掲載 {_date_label(link.after.day)}"]
    if link.occurred_on:
        facts.append(f"発生 {_date_label(link.occurred_on)}")
    if link.effective_on:
        facts.append(f"適用 {_date_label(link.effective_on)}")
    facts.append(f"情報の確認 {_date_label(link.checked_on)}")
    return " ／ ".join(facts)


def render_sources(link: Link) -> str:
    return "、".join(f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(publisher)}</a>'
                    f"（{CHECK_LABELS[checked]}）" for publisher, url, checked in link.sources)


def render_later(link: Link) -> str:
    return "".join(
        f'<p>日報の掲載後に確認したこと（{_date_label(day)}）　{escape(text)} '
        f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(publisher)}</a></p>'
        for day, text, publisher, url in link.later)


def render_change(link: Link) -> str:
    question = f"<p>まだ分からないこと　{escape(link.open_question)}</p>" if link.open_question else ""
    note = f"<br>日付の補足　{escape(link.occurred_note)}" if link.occurred_note else ""
    return (f"<p>{escape(link.change)}</p>{render_later(link)}{question}"
            f'<p class="st-meta">{_facts(link)}{note}<br>出典　{render_sources(link)}</p>')


def render_thread(threads: Threads, node: Node) -> str:
    """The original judgment stays above. Later facts appear only in this note."""
    updates, origins = threads.updates(node), threads.origins(node)
    parts = []
    if updates:
        state = ("上の本文は訂正後のもので、新着・続報の表示は掲載時のままです。" if threads.items[node].get("correction_note")
                 else "上の本文と新着・続報の表示は掲載時のままです。")
        # The newest entry carries its sources. Its own page has the rest.
        entries = "".join(
            f'<li><a href="{story_href(link.after, threads.items[link.after]["url"])}">'
            f'{escape(threads.items[link.after]["title"])}</a>'
            + (render_change(link) if link is updates[0] else
               f'<p>{escape(link.change)}</p><p class="st-meta">{_facts(link)}</p>') + "</li>" for link in updates)
        parts.append(f'<p class="st-title">その後の更新</p><ul>{entries}</ul>'
                     f'<p class="st-meta">掲載後に追記しました。{state}</p>')
    if origins:
        entries = "".join(
            f'<li><a href="{story_href(link.before, threads.items[link.before]["url"])}">'
            f'{escape(threads.items[link.before]["title"])}</a>（{_date_label(link.before.day)}掲載）</li>' for link in origins)
        parts.append(f'<p class="st-title">これまでの経緯</p><ol>{entries}</ol>')
        if not updates:
            parts.append("".join(render_later(link) for link in threads.links if link.after == node))
    return f'<aside class="story-thread" aria-label="この出来事の経過">{"".join(parts)}</aside>' if parts else ""
