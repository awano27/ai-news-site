#!/usr/bin/env python3
"""Write the usage-record blocks of the recommended tools page.

Reads config/tool_reviews.json and rewrites only the regions between
``<!-- tool-record:ID:start -->`` and ``<!-- tool-record:ID:end -->``.
``judge`` alone decides what each tool may be called.

Usage:
    python scripts/build_tool_reviews.py
    python scripts/build_tool_reviews.py --check   # exit 1 when the page is out of date
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass
from html import escape, unescape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "config" / "tool_reviews.json"
PAGE = ROOT / "presentations" / "recommended_tools" / "index.html"
JST = dt.timezone(dt.timedelta(hours=9))

REVIEW_DAYS = 30
REVIEW_LABEL = "30日後レビュー"
NO_RECORD = "記録なし"

# id: (label, filled marks out of three, definition)
KINDS = {
    "public-info": ("公開情報による紹介", 1, "公式ページなどを読んで紹介しています。公開済みの記録に、運営者が使った例は見つかっていません。"),
    "short-use": ("短期間の試用・利用", 2, f"使った記録はありますが、確認できる範囲が{REVIEW_DAYS}日未満です。"),
    "ongoing-use": ("継続利用", 3, f"{REVIEW_DAYS}日以上離れた日付に、使った記録があります。毎日使ったという意味ではありません。"),
}
DECISIONS = {"continue": "継続", "stop": "中止"}
TOOL_KEYS = {"id", "name", "evidence", "uses", "purpose", "tasks", "trouble", "cost", "decision"}


class RecordError(ValueError):
    """The records or the page cannot be turned into a trustworthy display."""


@dataclass(frozen=True)
class Verdict:
    kind: str
    first_used: dt.date | None
    last_used: dt.date | None
    days: int
    is_review: bool
    missing: tuple[str, ...]


def _date(value: object, where: str) -> dt.date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise RecordError(f"{where}: date must be YYYY-MM-DD: {value!r}")
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise RecordError(f"{where}: {exc}") from exc


def use_range(use: dict, where: str = "use") -> tuple[dt.date, dt.date]:
    if ("date" in use) == ("period" in use):
        raise RecordError(f"{where}: give either date or period")
    if "date" in use:
        day = _date(use["date"], where)
        return day, day
    period = use["period"]
    if not isinstance(period, list) or len(period) != 2:
        raise RecordError(f"{where}: period must be [from, to]")
    start, end = (_date(value, where) for value in period)
    if start >= end:
        raise RecordError(f"{where}: period must end after it starts")
    return start, end


def judge(tool: dict, today: dt.date) -> Verdict:
    """Decide the record kind and whether the tool may be labelled a 30-day review.

    A period says the tool was used on some unknown day inside it, so only the
    gap that holds for every possible day counts towards the elapsed days.
    """
    where = tool["id"]
    ranges = [use_range(use, where) for use in tool["uses"]]
    decision = tool["decision"]
    decided = _date(decision["date"], where) if decision else None
    for day in [end for _, end in ranges] + ([decided] if decided else []):
        if day > today:
            raise RecordError(f"{where}: {day} is in the future")
    if (tool["evidence"] == "official-info") == bool(ranges):
        raise RecordError(f"{where}: evidence {tool['evidence']} contradicts {len(ranges)} use record(s)")
    if not ranges:
        if decision:
            raise RecordError(f"{where}: a decision needs a use record")
        return Verdict("public-info", None, None, 0, False, ("利用記録",))

    exact = [start for start, end in ranges if start == end]
    last_used = max(exact, default=None)
    earliest = min(end for _, end in ranges)
    days = max(0, (max(start for start, _ in ranges) - earliest).days)
    if decision and decision["status"] == "stop" and decided < max(start for start, _ in ranges):
        raise RecordError(f"{where}: used after the tool was stopped")

    missing = []
    if days < REVIEW_DAYS:
        missing.append(f"{REVIEW_DAYS}日以上離れた利用記録")
    if last_used is None:
        missing.append("最終利用日")
    if not decision:
        missing.append("継続・中止の判断と理由")
    elif (decided - earliest).days < REVIEW_DAYS:
        missing.append(f"{REVIEW_DAYS}日経過後の判断")
    return Verdict(
        kind="ongoing-use" if days >= REVIEW_DAYS else "short-use",
        first_used=min(exact, default=None),
        last_used=last_used,
        days=days,
        is_review=not missing,
        missing=tuple(missing),
    )


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RecordError(f"{where}: text is empty")
    return value


def _source(item: dict, where: str) -> dict:
    source = item.get("source")
    if not isinstance(source, dict) or not set(source) <= {"label", "url"}:
        raise RecordError(f"{where}: source needs a label and an optional url")
    _text(source.get("label"), where)
    if "url" in source and not re.match(r"(?:https://|/(?!/))\S+$", str(source["url"])):
        raise RecordError(f"{where}: url must be https or start with /")
    return source


def load(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RecordError(f"cannot read {path.name}: {exc}") from exc
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("tools"), list) or not data["tools"]:
        raise RecordError("expected version 1 and at least one tool")
    for tool in data["tools"]:
        if not isinstance(tool, dict) or set(tool) != TOOL_KEYS:
            raise RecordError(f"tool keys must be exactly {sorted(TOOL_KEYS)}: {tool!r:.120}")
        where = _text(tool["id"], "id")
        if not re.fullmatch(r"[a-z0-9-]+", where):
            raise RecordError(f"{where}: id must use a-z, 0-9 and -")
        _text(tool["name"], where)
        if tool["evidence"] not in {"official-info", "usage-log", "notes"}:
            raise RecordError(f"{where}: unknown evidence {tool['evidence']!r}")
        for key, extra in {"uses": {"date", "period"}, "purpose": set(), "tasks": set(), "trouble": set(), "cost": set()}.items():
            if not isinstance(tool[key], list):
                raise RecordError(f"{where}.{key}: must be a list")
            for item in tool[key]:
                if not isinstance(item, dict) or not set(item) <= {"text", "source"} | extra:
                    raise RecordError(f"{where}.{key}: unexpected item {item!r:.120}")
                _text(item.get("text"), f"{where}.{key}")
                _source(item, f"{where}.{key}")
        decision = tool["decision"]
        if decision is not None:
            if not isinstance(decision, dict) or set(decision) != {"status", "date", "reason", "source"}:
                raise RecordError(f"{where}.decision: needs status, date, reason and source")
            if decision["status"] not in DECISIONS:
                raise RecordError(f"{where}.decision: status must be one of {sorted(DECISIONS)}")
            _text(decision["reason"], f"{where}.decision")
            _source(decision, f"{where}.decision")
    ids = [tool["id"] for tool in data["tools"]]
    if len(ids) != len(set(ids)) or "summary" in ids:
        raise RecordError("tool ids must be unique and must not be 'summary'")
    return data["tools"]


def _day(day: dt.date) -> str:
    return f"{day.year}年{day.month}月{day.day}日"


def _period(start: dt.date, end: dt.date) -> str:
    if start == end:
        return _day(start)
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.year}年{start.month}月{start.day}〜{end.day}日の間"
    return f"{_day(start)}〜{_day(end)}の間"


def _items(items: list[tuple[str, dict]]) -> str:
    if not items:
        return f'<span class="record-none">{NO_RECORD}</span>'
    rendered = []
    for text, source in items:
        label = escape(source["label"])
        url = source.get("url")
        if url:
            attrs = ' target="_blank" rel="noopener"' if url.startswith("https://") else ""
            label = f'<a href="{escape(url)}"{attrs}>{label}</a>'
        rendered.append(f'<li>{escape(text)}<span class="record-source">{label}</span></li>')
    return f"<ul>{''.join(rendered)}</ul>"


def _badge(kind: str) -> str:
    label, filled, _ = KINDS[kind]
    marks = '<i class="on"></i>' * filled + "<i></i>" * (3 - filled)
    return f'<span class="record-marks" aria-hidden="true">{marks}</span><strong>{label}</strong>'


def render_record(tool: dict, verdict: Verdict) -> str:
    if verdict.kind == "public-info":
        return (f'<div class="tool-record" data-record="{verdict.kind}">'
                f'<p class="record-kind">{_badge(verdict.kind)}<span>使った記録: なし</span></p></div>')
    decision = tool["decision"]
    labels = "".join(
        f'<span class="record-label">{text}</span>'
        for text in ([REVIEW_LABEL] if verdict.is_review else []) + (["利用を中止"] if decision and decision["status"] == "stop" else [])
    )
    uses = sorted(tool["uses"], key=lambda use: use_range(use))
    tasks = [(f"{_period(*use_range(use))}: {use['text']}", use["source"]) for use in uses]
    tasks += [(item["text"], item["source"]) for item in tool["tasks"]]
    if verdict.last_used:
        last = f"{_day(verdict.last_used)}<span class=\"record-source\">掲載した記録で確認できる最後の日</span>"
    else:
        last = f'<span class="record-none">{NO_RECORD}</span><span class="record-source">日付まで特定できる記録がありません</span>'
    verdict_items = []
    if decision:
        day = _day(_date(decision["date"], tool["id"]))
        verdict_items = [(f"{DECISIONS[decision['status']]}（{day}に判断）。理由: {decision['reason']}", decision["source"])]
    rows = [
        ("導入目的", _items([(i["text"], i["source"]) for i in tool["purpose"]])),
        ("任せた仕事", _items(tasks)),
        ("困った点", _items([(i["text"], i["source"]) for i in tool["trouble"]])),
        ("費用の条件", _items([(i["text"], i["source"]) for i in tool["cost"]])),
        ("最終利用日", last),
        ("継続・中止の判断と理由", _items(verdict_items)),
    ]
    body = "\n".join(f"            <div><dt>{name}</dt><dd>{value}</dd></div>" for name, value in rows)
    return (f'<div class="tool-record" data-record="{verdict.kind}">\n'
            f'          <p class="record-kind">{_badge(verdict.kind)}{labels}<span>使った記録: {len(uses)}件</span></p>\n'
            f'          <dl class="record-list">\n{body}\n          </dl>\n        </div>')


def render_summary(verdicts: list[Verdict]) -> str:
    counts = Counter(verdict.kind for verdict in verdicts)
    rows = "\n".join(
        f'        <li data-record="{kind}"><p class="record-kind">{_badge(kind)}<span>{counts[kind]}種類</span></p><p>{definition}</p></li>'
        for kind, (_, _, definition) in KINDS.items()
    )
    status = "" if any(verdict.is_review for verdict in verdicts) else (
        '\n      <p class="record-status">使い続けた結果の評価は、まだ載せていません。続けるか、やめるかの判断と理由が記録された時点で載せます。</p>')
    return f'<ul class="record-guide">\n{rows}\n      </ul>{status}'


def _replace(page: str, name: str, body: str) -> str:
    start, end = f"<!-- tool-record:{name}:start -->", f"<!-- tool-record:{name}:end -->"
    if page.count(start) != 1 or page.count(end) != 1 or page.index(start) > page.index(end):
        raise RecordError(f"page needs exactly one {name} region")
    head, rest = page.split(start)
    return head + start + body + end + rest.split(end)[1]


def _check_cards(page: str, tools: list[dict]) -> None:
    cards = {}
    for evidence, body in re.findall(r'<article\b[^>]*\bdata-evidence="([^"]+)"[^>]*>(.*?)</article>', page, re.S):
        marker = re.search(r"<!-- tool-record:([a-z0-9-]+):start -->", body)
        name = re.search(r"<h3>(.*?)</h3>", body, re.S)
        if not marker or not name:
            raise RecordError(f"a {evidence} card has no record region or name")
        cards[marker[1]] = (unescape(name[1]).strip(), evidence)
    expected = {tool["id"]: (tool["name"], tool["evidence"]) for tool in tools}
    if cards != expected:
        raise RecordError(f"cards and records disagree: {sorted(set(cards.items()) ^ set(expected.items()))}")


def build(page: str, tools: list[dict], today: dt.date) -> str:
    _check_cards(page, tools)
    verdicts = [judge(tool, today) for tool in tools]
    for tool, verdict in zip(tools, verdicts):
        page = _replace(page, tool["id"], render_record(tool, verdict))
    return _replace(page, "summary", render_summary(verdicts))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--page", type=Path, default=PAGE)
    parser.add_argument("--today", type=dt.date.fromisoformat, default=None, help="JST date used to reject future records")
    parser.add_argument("--check", action="store_true", help="report without writing")
    args = parser.parse_args(argv)
    today = args.today or dt.datetime.now(JST).date()
    try:
        tools = load(args.data)
        before = args.page.read_bytes().decode("utf-8")
        after = build(before, tools, today)
    except (RecordError, OSError, UnicodeDecodeError) as exc:
        print(f"tool reviews: {exc}. The page was left as it was.", file=sys.stderr)
        return 1
    for tool in tools:
        verdict = judge(tool, today)
        note = REVIEW_LABEL if verdict.is_review else "不足: " + "、".join(verdict.missing)
        print(f"{tool['id']}: {KINDS[verdict.kind][0]} / {note}")
    if after == before:
        return 0
    if args.check:
        print("tool reviews: the page is out of date", file=sys.stderr)
        return 1
    temporary = args.page.with_name(args.page.name + ".tmp")
    temporary.write_bytes(after.encode("utf-8"))
    os.replace(temporary, args.page)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
