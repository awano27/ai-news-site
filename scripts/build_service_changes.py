#!/usr/bin/env python3
"""Build the AI service change calendar from config/service_changes.json.

Usage:
    python scripts/build_service_changes.py [--today YYYY-MM-DD]

The page carries only absolute dates, so its bytes do not depend on --today.
The script inside the page sorts entries into "within 30 days" and the other
groups from the reader's date in Japan. --today (JST) is used to reject data
dated in the future and to print which entries need a human check.

Every input error leaves the previous page and JSON untouched and exits 1.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config/service_changes.json"
OUT_HTML = ROOT / "presentations/service-changes.html"
OUT_JSON = ROOT / "public-pages/service_changes.json"
PAGE_PATH = "/presentations/service-changes.html"
JST = dt.timezone(dt.timedelta(hours=9))
SOON_DAYS = 30

STATUSES = {
    "confirmed": "確定",
    "planned": "予定",
    "postponed": "延期",
    "withdrawn": "撤回",
    "applied": "適用済み",
}
KINDS = {
    "api_end": "API・モデルの終了",
    "service_end": "サービスの終了",
    "support_end": "サポートの終了",
    "price": "料金・請求の変更",
    "free_tier": "無料枠の変更",
    "region": "提供地域の変更",
    "migration": "移行期限",
    "default_change": "既定の設定の変更",
}
METHODS = {
    "full": "公式ページの該当記事を全文読んだ",
    "section": "公式ページの該当箇所を読んだ",
}
TIMEZONES = {"PT": "太平洋時間", "UTC": "協定世界時（UTC）", "JST": "日本時間"}
OFFICIAL_HOSTS = {
    "Anthropic": {"platform.claude.com", "support.claude.com", "www.anthropic.com"},
    "OpenAI": {"developers.openai.com", "help.openai.com", "openai.com"},
    "Google": {"aistudio.google.com", "ai.google.dev", "docs.cloud.google.com", "cloud.google.com"},
    "GitHub": {"blog.github.com", "github.blog", "docs.github.com"},
    "Microsoft": {"learn.microsoft.com", "www.microsoft.com"},
    "AWS": {"docs.aws.amazon.com", "aws.amazon.com"},
    "Mistral AI": {"docs.mistral.ai", "mistral.ai"},
}
# Order on the page once the script has run.
GROUPS = {
    "soon": ("今後30日以内", "確定または予定の変更のうち、適用日を公式資料で確認できたものです。"),
    "later": ("31日以上先", ""),
    "undated": ("日付が決まっていない変更", "公式資料に適用日がないため、期限として数えていません。"),
    "postponed": ("延期", ""),
    "overdue": ("適用日を過ぎた変更（適用は未確認）", "予定日は過ぎましたが、実際に適用されたことを公式資料で確認できていません。"),
    "applied": ("適用済み", "公式資料で適用を確認できた変更です。利用者側の移行が終わったという意味ではありません。"),
    "withdrawn": ("撤回", ""),
}
TEXT_FIELDS = ("provider", "product", "plan", "title", "summary", "replacement", "check")
ITEM_FIELDS = {*TEXT_FIELDS, "id", "kind", "status", "announced_on", "effective_on", "effective_time", "timezone",
               "utc_offset", "effective_period", "previous_effective_on", "source", "applied_evidence",
               "checked_on", "method", "history"}


class InvalidData(ValueError):
    pass


def require(condition: object, message: str) -> None:
    if not condition:
        raise InvalidData(message)


def filled(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def parse_date(value: object, label: str) -> dt.date:
    require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", value), f"{label}: YYYY-MM-DD で書いてください")
    try:
        return dt.date.fromisoformat(value)
    except ValueError as error:
        raise InvalidData(f"{label}: {error}") from error


def jst_window(item: dict) -> tuple[dt.date, dt.date]:
    """First and last day in Japan on which the change may take effect.

    A known time gives one day. With a date alone, the day in a zone behind
    Japan (UTC, PT, or an unstated zone) runs into the next Japanese day, so
    the entry is not called past until that day is over.
    """
    day = dt.date.fromisoformat(item["effective_on"])
    if item["effective_time"]:
        offset = {"UTC": "+00:00", "JST": "+09:00"}.get(item["timezone"], item["utc_offset"])
        moment = dt.datetime.fromisoformat(f"{day}T{item['effective_time']}:00{offset}").astimezone(JST)
        return moment.date(), moment.date()
    return day, day if item["timezone"] == "JST" else day + dt.timedelta(days=1)


def group_of(item: dict, today: dt.date) -> str:
    """Python twin of groupOf() in SCRIPT; tests keep the two in step."""
    if item["status"] in ("withdrawn", "postponed", "applied"):
        return item["status"]
    if not item["effective_on"]:
        return "undated"
    first, last = jst_window(item)
    if today > last:
        return "overdue"
    return "soon" if (first - today).days <= SOON_DAYS else "later"


def check_item(item: object, today: dt.date) -> None:
    require(isinstance(item, dict), "items の要素がオブジェクトではありません")
    name = item.get("id")
    require(isinstance(name, str) and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name), f"id が不正です: {name!r}")
    missing, unknown = ITEM_FIELDS - item.keys(), item.keys() - ITEM_FIELDS
    require(not missing, f"{name}: 項目がありません: {', '.join(sorted(missing))}")
    require(not unknown, f"{name}: 知らない項目があります: {', '.join(sorted(unknown))}")
    for field in TEXT_FIELDS:
        require(filled(item[field]), f"{name}: {field} が空です")
    for field, table in (("status", STATUSES), ("kind", KINDS), ("method", METHODS), ("provider", OFFICIAL_HOSTS)):
        require(isinstance(item[field], str) and item[field] in table, f"{name}: {field} が不正です: {item[field]!r}")

    source = item["source"]
    require(isinstance(source, dict) and source.keys() == {"title", "url", "locator"}
            and all(filled(value) for value in source.values()), f"{name}: source には title、url、locator が必要です")
    url = urlsplit(source["url"])
    require(url.scheme == "https" and url.hostname in OFFICIAL_HOSTS[item["provider"]],
            f"{name}: {item['provider']} の公式資料のURLではありません: {source['url']}")

    checked = parse_date(item["checked_on"], f"{name}: checked_on")
    require(checked <= today, f"{name}: checked_on が今日より後です")
    if item["announced_on"] is not None:
        require(parse_date(item["announced_on"], f"{name}: announced_on") <= checked, f"{name}: 発表日が確認日より後です")
    history = item["history"]
    require(isinstance(history, list), f"{name}: history は配列にしてください")
    for entry in history:
        require(isinstance(entry, dict) and entry.keys() == {"on", "text"} and filled(entry["text"]),
                f"{name}: history には on と text が必要です")
    days = [parse_date(entry["on"], f"{name}: history") for entry in history]
    require(days == sorted(days) and all(day <= checked for day in days), f"{name}: history は確認日までの日付を古い順に並べてください")

    status, zone, time = item["status"], item["timezone"], item["effective_time"]
    require(zone is None or (isinstance(zone, str) and zone in TIMEZONES), f"{name}: timezone が不正です: {zone!r}")
    if item["effective_on"] is None:
        require(zone is None and time is None, f"{name}: 適用日がないのに時刻やタイムゾーンがあります")
        require(status == "withdrawn" or filled(item["effective_period"]), f"{name}: 適用日がない場合は effective_period が必要です")
    else:
        parse_date(item["effective_on"], f"{name}: effective_on")
        require(item["effective_period"] is None, f"{name}: effective_on と effective_period は同時に使えません")
    if time is None:
        require(item["utc_offset"] is None, f"{name}: 時刻がないのに utc_offset があります")
    else:
        require(isinstance(time, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time), f"{name}: effective_time は HH:MM で書いてください")
        require(zone, f"{name}: 時刻にはタイムゾーンが必要です")
        require(item["utc_offset"] in (("-08:00", "-07:00") if zone == "PT" else (None,)), f"{name}: utc_offset が不正です")

    if item["previous_effective_on"] is not None:
        parse_date(item["previous_effective_on"], f"{name}: previous_effective_on")
        require(item["previous_effective_on"] != item["effective_on"], f"{name}: 変更前と変更後の適用日が同じです")
    if status in ("postponed", "withdrawn"):
        require(item["previous_effective_on"] and history, f"{name}: 延期と撤回には previous_effective_on と history が必要です")
    require(status != "withdrawn" or item["effective_on"] is None, f"{name}: 撤回した変更に effective_on は付けられません")
    if status == "applied":
        require(item["effective_on"] and filled(item["applied_evidence"]), f"{name}: 適用済みには適用日と applied_evidence が必要です")
        require(jst_window(item)[0] <= checked, f"{name}: 適用日が確認日より後なのに適用済みになっています")
    else:
        require(item["applied_evidence"] is None, f"{name}: applied_evidence は適用済みだけに付けます")


def load(path: Path, today: dt.date) -> list[dict]:
    """Read and validate; dated entries come first, in date order."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise InvalidData(f"{path}: 読み込めません: {error}") from error
    require(isinstance(data, dict) and data.get("schema_version") == 1, "schema_version は 1 にしてください")
    items = data.get("items")
    require(isinstance(items, list) and items, "items が空です")
    for item in items:
        check_item(item, today)
    ids = [item["id"] for item in items]
    require(len(ids) == len(set(ids)), "id が重複しています")
    return sorted(items, key=lambda item: (item["effective_on"] or "9999", item["effective_time"] or "", item["id"]))


def jp(day: str | dt.date) -> str:
    day = day if isinstance(day, dt.date) else dt.date.fromisoformat(day)
    return f"{day.year}年{day.month}月{day.day}日"


def time_tag(day: str) -> str:
    return f'<time datetime="{day}">{jp(day)}</time>'


def zone_note(item: dict) -> str:
    if item["effective_on"] is None:
        return ""
    if item["effective_time"]:
        moment = f"{TIMEZONES[item['timezone']]} {item['effective_time']}"
        if item["timezone"] == "JST":
            return moment
        offset = item["utc_offset"] or "+00:00"
        local = dt.datetime.fromisoformat(f"{item['effective_on']}T{item['effective_time']}:00{offset}").astimezone(JST)
        return f"{moment}（日本時間 {local.month}月{local.day}日 {local:%H:%M}）"
    if item["timezone"]:
        return f"{TIMEZONES[item['timezone']]}の日付。時刻の記載なし"
    return "日付のみ。時刻とタイムゾーンの記載なし"


def render_item(item: dict) -> str:
    e = escape
    attributes = f' id="{item["id"]}" data-status="{item["status"]}" data-provider="{e(item["provider"])}"'
    if item["effective_on"]:
        first, last = jst_window(item)
        attributes += f' data-first="{first}" data-last="{last}"'
        day = dt.date.fromisoformat(item["effective_on"])
        when = f'<time datetime="{day}"><small>{day.year}年</small>{day.month}月{day.day}日</time>'
    elif item["status"] == "withdrawn":
        when = "<b>実施なし</b>"
    else:
        when = f'<b>{e(item["effective_period"])}</b>'
    note = zone_note(item)
    when += f"<span>{e(note)}</span>" if note else ""
    if item["previous_effective_on"]:
        when += f'<span>変更前の適用日 <del>{time_tag(item["previous_effective_on"])}</del></span>'
    source = item["source"]
    facts = [
        ("移行先・対応", e(item["replacement"])), ("確認すること", e(item["check"])),
        ("公式資料", e(source["title"])),
        ("発表日", time_tag(item["announced_on"]) if item["announced_on"] else "公式資料で確認できませんでした"),
        ("該当箇所", e(source["locator"])),
        ("確認", f'{time_tag(item["checked_on"])}　{METHODS[item["method"]]}'),
    ]
    if item["applied_evidence"]:
        facts.append(("適用の根拠", e(item["applied_evidence"])))
    if item["history"]:
        facts.append(("変更履歴", "<br>".join(f'{time_tag(entry["on"])}　{e(entry["text"])}' for entry in item["history"])))
    rows = "".join(f"<div><dt>{label}</dt><dd>{value}</dd></div>" for label, value in facts)
    return f"""<li{attributes}>
  <div class="when">{when}</div>
  <div class="what">
    <p class="tags"><span class="status">{STATUSES[item["status"]]}</span>{KINDS[item["kind"]]}</p>
    <h3>{e(item["title"])}</h3>
    <p class="target">{e(item["product"])}　{e(item["plan"])}</p>
    <p>{e(item["summary"])}</p>
    <p class="source"><a href="{e(source["url"])}">公式資料で条件を読む</a></p>
    <details><summary>移行先、確認すること、資料の該当箇所</summary><dl>{rows}</dl></details>
  </div>
</li>"""


def render_section(key: str, title: str, note: str, items: list[dict]) -> str:
    body = "\n".join(render_item(item) for item in items)
    paragraph = f"<p>{note}</p>" if note else ""
    hidden = "" if items else " hidden"
    return (f'<section id="group-{key}" aria-labelledby="title-{key}"{hidden}><h2 id="title-{key}">{title}'
            f'<span class="count"></span></h2>{paragraph}<ol>\n{body}\n</ol></section>')


def render(items: list[dict]) -> str:
    dated = [item for item in items if item["effective_on"]]
    sections = [render_section("dated", "適用日順の一覧", "", dated)]
    for key, (title, note) in GROUPS.items():
        waiting = [item for item in items if not item["effective_on"]
                   and key == (item["status"] if item["status"] in GROUPS else "undated")]
        sections.append(render_section(key, title, note, waiting))
    checked = sorted({item["checked_on"] for item in items})
    span = time_tag(checked[0]) + (f"から{time_tag(checked[-1])}" if len(checked) > 1 else "")
    values = {
        "SECTIONS": "\n".join(sections),
        "OPTIONS": "".join(f"<option>{escape(name)}</option>" for name in OFFICIAL_HOSTS
                           if any(item["provider"] == name for item in items)),
        "CHECKED": span,
        "SCRIPT": SCRIPT,
    }
    return re.sub(r"\{\{(\w+)\}\}", lambda match: values[match[1]], TEMPLATE)


def public_json(items: list[dict]) -> str:
    rows = []
    for item in items:
        first, last = jst_window(item) if item["effective_on"] else (None, None)
        rows.append({
            "id": item["id"],
            "product": item["product"],
            "plan": item["plan"],
            "kind": item["kind"],
            "title": item["title"],
            "summary": item["summary"],
            "effective_on": item["effective_on"],
            "effective_time": item["effective_time"],
            "timezone": item["timezone"],
            "effective_period": item["effective_period"],
            "first_day_jst": first and first.isoformat(),
            "last_day_jst": last and last.isoformat(),
            "status": item["status"],
            "checked_on": item["checked_on"],
            "source_url": item["source"]["url"],
            "url": f"{PAGE_PATH}#{item['id']}",
        })
    return json.dumps({"schema_version": 1, "items": rows}, ensure_ascii=False, indent=2) + "\n"


def write_all(outputs: dict[Path, str]) -> None:
    """Stage every file before replacing any, so a failed write keeps the old set."""
    staged = []
    try:
        for path, text in outputs.items():
            if path.exists() and path.read_bytes() == text.encode("utf-8"):
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(path.name + ".tmp")
            staged.append((temporary, path))
            temporary.write_text(text, encoding="utf-8", newline="\n")
        for temporary, path in staged:
            os.replace(temporary, path)
    finally:
        for temporary, _ in staged:
            temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--today", help="日本時間の日付（YYYY-MM-DD）。省略時は現在の日付")
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--out-html", type=Path, default=OUT_HTML)
    parser.add_argument("--out-json", type=Path, default=OUT_JSON)
    args = parser.parse_args(argv)
    try:
        today = parse_date(args.today, "--today") if args.today else dt.datetime.now(JST).date()
        items = load(args.config, today)
        write_all({args.out_html: render(items), args.out_json: public_json(items)})
    except (InvalidData, OSError) as error:
        print(f"service_changes: {error}（前回のページを残しました）", file=sys.stderr)
        return 1
    groups = [group_of(item, today) for item in items]
    print(f"service_changes: {len(items)}件、{today} 時点で30日以内 {groups.count('soon')}件")
    for item, group in zip(items, groups):
        if group == "overdue":
            print(f"  適用の確認が必要: {item['effective_on']} {item['id']}")
    return 0


SCRIPT = """
function groupOf(item, today) {
  if (['withdrawn', 'postponed', 'applied'].includes(item.status)) return item.status;
  if (!item.first) return 'undated';
  if (today > item.last) return 'overdue';
  return daysBetween(today, item.first) <= 30 ? 'soon' : 'later';
}
function daysBetween(from, to) {
  return Math.round((Date.parse(to) - Date.parse(from)) / 86400000);
}
function todayInJapan(now) {
  return new Date(now + 9 * 3600000).toISOString().slice(0, 10);
}
if (typeof document !== 'undefined') {
  const today = todayInJapan(Date.now());
  const entries = [...document.querySelectorAll('li[data-status]')];
  for (const entry of entries) {
    const group = groupOf(entry.dataset, today);
    document.querySelector('#group-' + group + ' ol').append(entry);
    if (group === 'soon' || group === 'overdue') {
      const note = document.createElement('strong');
      const days = daysBetween(today, entry.dataset.first);
      note.textContent = group === 'overdue' ? '適用日を過ぎました。適用の確認はまだです'
        : days > 0 ? 'あと' + days + '日' : '適用日を迎えました';
      entry.querySelector('.when').append(note);
    }
  }
  const provider = document.getElementById('provider');
  const update = () => {
    for (const entry of entries) entry.hidden = Boolean(provider.value) && entry.dataset.provider !== provider.value;
    for (const section of document.querySelectorAll('section[id^="group-"]')) {
      const count = section.querySelectorAll('li:not([hidden])').length;
      section.hidden = count === 0;
      section.querySelector('.count').textContent = count + '件';
    }
    document.getElementById('none').hidden = !document.getElementById('group-soon').hidden;
  };
  const [year, month, day] = today.split('-').map(Number);
  document.getElementById('as-of').textContent = year + '年' + month + '月' + day + '日';
  document.getElementById('controls').hidden = false;
  provider.addEventListener('change', update);
  update();
  const linked = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1)));
  if (linked) {
    linked.querySelector('details')?.setAttribute('open', '');
    linked.scrollIntoView();
  }
}
"""

TEMPLATE = """<!doctype html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>AIサービスの変更・終了カレンダー｜VisionHub</title>
  <meta name="description" content="AIのAPIやモデルの終了日、料金の切り替え日、移行先を公式資料で確かめ、適用日順にまとめています。延期と撤回も記録します。">
  <link rel="canonical" href="https://visionhub.jp/presentations/service-changes.html">
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="VisionHub">
  <meta property="og:locale" content="ja_JP">
  <meta property="og:title" content="AIサービスの変更・終了カレンダー">
  <meta property="og:description" content="AIのAPIやモデルの終了日、料金の切り替え日、移行先を公式資料で確かめ、適用日順にまとめています。延期と撤回も記録します。">
  <meta property="og:url" content="https://visionhub.jp/presentations/service-changes.html">
  <meta property="og:image" content="https://visionhub.jp/assets/og-image.png">
  <link rel="stylesheet" href="../assets/ntt-theme.css">
  <script src="../assets/js/analytics.js" defer></script>
  <style>
    * { box-sizing: border-box; }
    html { scroll-padding-top: 85px; }
    body { margin: 0; line-height: 1.85; }
    [hidden] { display: none !important; }
    main { width: min(920px, 100% - 2 * var(--ntt-pad-x)); margin: auto; padding: clamp(32px, 6vw, 68px) 0; overflow-wrap: anywhere; }
    h1, h2, h3, p, ol, dl, dd { margin: 0; }
    h1 { font-size: clamp(28px, 4.5vw, 48px); line-height: 1.4; text-wrap: balance; }
    h2 { font-size: clamp(21px, 3vw, 28px); line-height: 1.45; }
    h3 { font-size: 19px; line-height: 1.55; margin-top: 4px; }
    main p, dd, dt, summary { color: #c9d4e6; }
    main > p, section > p { margin-top: 12px; max-width: 46em; }
    section { margin-top: 44px; }
    .count { margin-left: 12px; font-size: 15px; font-weight: 500; color: #c9d4e6; }
    ol { list-style: none; padding: 0; margin-top: 18px; }
    li { display: grid; grid-template-columns: 168px minmax(0, 1fr); gap: 8px 28px; padding: 20px 0; border-top: 1px solid var(--ntt-line-2); }
    li:target { border-top: 2px solid var(--ntt-yellow); }
    .when > time, .when > b { display: block; font-size: 24px; font-weight: 700; line-height: 1.4; }
    .when > b { font-size: 18px; }
    .when small { display: block; font-size: 13px; font-weight: 500; color: #c9d4e6; }
    .when span { display: block; margin-top: 4px; font-size: 13px; line-height: 1.6; color: #a8b2c3; }
    .when strong { display: block; margin-top: 6px; font-size: 15px; line-height: 1.6; color: var(--ntt-yellow); }
    .tags { font-size: 13px; }
    .status { margin-right: 10px; padding: 2px 9px; border: 1px solid #637594; border-radius: 3px; color: #fff; }
    .what > p { margin-top: 8px; }
    .what > .tags { margin-top: 0; }
    main .target { margin-top: 2px; font-size: 14px; color: #a8b2c3; }
    dl > div { display: grid; grid-template-columns: 7.5em minmax(0, 1fr); gap: 0 12px; margin-top: 10px; font-size: 15px; }
    dt { font-weight: 700; color: #fff; }
    .source a { display: inline-block; padding: 6px 0; min-height: 44px; }
    summary { min-height: 44px; padding: 9px 0; cursor: pointer; font-size: 14px; }
    details dl { padding-bottom: 8px; }
    .controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; margin-top: 24px; }
    .controls span { font-size: 14px; color: #c9d4e6; }
    select { min-height: 44px; max-width: 100%; padding: 0 12px; font: inherit; color: #fff; background: var(--ntt-navy-3); border: 1px solid #637594; border-radius: 4px; }
    .ntt-page main a { color: var(--ntt-yellow); text-underline-offset: 4px; }
    a:focus-visible, summary:focus-visible, select:focus-visible { outline: 3px solid var(--ntt-yellow); outline-offset: 4px; }
    .skip { position: absolute; left: 12px; top: -100px; z-index: 101; background: var(--ntt-navy); padding: 8px; }
    .skip:focus { top: 8px; }
    @media (max-width: 680px) {
      li { grid-template-columns: minmax(0, 1fr); }
      .when small { display: inline; margin-right: 6px; }
      dl > div { grid-template-columns: minmax(0, 1fr); }
    }
  </style>
</head>
<body class="ntt-page">
  <a class="skip" href="#main">本文へ移動</a>
  <header class="ntt-header"><div class="ntt-header-row">
    <a class="ntt-brand" href="../index.html" aria-label="VisionHub トップ"><span class="ntt-brand-mark" aria-hidden="true">AI</span><span class="ntt-brand-text">VisionHub<small>DAILY AI INSIGHTS</small></span></a>
    <nav class="ntt-nav" aria-label="サイト内"><a class="ntt-cta" href="../daily-news/">今日のニュース</a></nav>
  </div></header>
  <main id="main" tabindex="-1">
    <h1>AIサービスの<wbr>変更・終了カレンダー</h1>
    <p>AIのAPIやモデルがいつ終わり、料金がいつ変わるかを、公式資料で確かめて適用日順に並べています。自分が使っている製品を探し、移行先と確認することを読んでください。</p>
    <p>各社の変更をすべて網羅した一覧ではありません。資料の確認と文章の作成にはAIを使っています。公式資料の確認日は{{CHECKED}}です。その後に日程が変わることがあるため、作業の前にリンク先の公式資料も確認してください。</p>
    <div class="controls" id="controls" hidden>
      <label for="provider">提供元で絞り込む</label>
      <select id="provider"><option value="">すべて</option>{{OPTIONS}}</select>
      <span>日本時間 <b id="as-of"></b> を基準に分けています</span>
    </div>
    <p id="none" hidden>今後30日以内に適用日を迎える変更は、この条件では載せていません。</p>
{{SECTIONS}}
    <section aria-labelledby="rules">
      <h2 id="rules">日付と状態の読み方</h2>
      <p>「確定」は提供元が適用日や時期を決めて告知したもの、「予定」は提供元が計画と説明しているものです。適用日を過ぎていても、公式資料で適用を確認できるまで「適用済み」とは書きません。</p>
      <p>公式資料に時刻やタイムゾーンがない場合は、日付だけを載せています。米国の日付は日本時間の翌日まで続くことがあるため、「適用日を過ぎた」と扱うのは翌日が終わってからです。</p>
    </section>
  </main>
  <footer class="ntt-footer"><div class="ntt-footer-row"><a class="ntt-footer-brand" href="../index.html">VisionHub</a><a href="story-updates.html">過去のニュースの続報を読む →</a></div></footer>
  <script>{{SCRIPT}}</script>
</body>
</html>
"""


if __name__ == "__main__":
    raise SystemExit(main())
