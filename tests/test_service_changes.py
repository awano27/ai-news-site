"""Calendar entries must reach the right group on the right day, and bad data must not reach the page."""
import copy
import datetime as dt
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

from scripts import build_service_changes as calendar

ROOT = Path(__file__).resolve().parents[1]
TODAY = dt.date(2026, 12, 26)
ENTRY = {
    "id": "sample", "provider": "OpenAI", "product": "架空のAPI", "plan": "全プラン", "kind": "api_end",
    "title": "架空のモデルが終了する", "summary": "テスト用の架空の例です。", "announced_on": "2026-12-01",
    "effective_on": "2027-01-10", "effective_time": None, "timezone": None, "utc_offset": None,
    "effective_period": None, "previous_effective_on": None, "status": "confirmed", "replacement": "架空の後継モデル",
    "check": "モデル名を探します。",
    "source": {"title": "架空の資料", "url": "https://developers.openai.com/example", "locator": "表の1行目"},
    "applied_evidence": None, "checked_on": "2026-12-26", "method": "section", "history": [],
}
POSTPONED = {"status": "postponed", "previous_effective_on": "2026-12-01", "history": [{"on": "2026-11-03", "text": "延期を発表。"}]}
WITHDRAWN = {**POSTPONED, "status": "withdrawn", "effective_on": None}
APPLIED = {"status": "applied", "effective_on": "2026-12-20", "applied_evidence": "公式の終了済み一覧に載った。"}
UNDATED = {"effective_on": None, "effective_period": "時期は未発表"}


def entry(**changes) -> dict:
    return {**copy.deepcopy(ENTRY), **copy.deepcopy(changes)}


def on(day: str, **changes) -> dict:
    return entry(effective_on=day, **changes)


# (entry, day in Japan, expected group). The Python and in-page versions must both agree.
GROUP_CASES = {
    "applies today": (on("2026-12-26"), "2026-12-26", "soon"),
    "30 days ahead": (on("2027-01-25"), "2026-12-26", "soon"),
    "31 days ahead": (on("2027-01-26"), "2026-12-26", "later"),
    "planned counts": (on("2027-01-25", status="planned"), "2026-12-26", "soon"),
    "postponed with a new date": (on("2027-01-10", **POSTPONED), "2026-12-26", "postponed"),
    "postponed without a date": (entry(**POSTPONED, **UNDATED), "2026-12-26", "postponed"),
    "withdrawn": (entry(**WITHDRAWN), "2026-12-26", "withdrawn"),
    "applied": (entry(**APPLIED), "2026-12-26", "applied"),
    "no date": (entry(**UNDATED), "2026-12-26", "undated"),
    "unstated zone, next Japanese day": (on("2026-12-25"), "2026-12-26", "soon"),
    "unstated zone, two days later": (on("2026-12-24"), "2026-12-26", "overdue"),
    "Pacific date still running in Japan": (on("2026-12-25", timezone="PT"), "2026-12-26", "soon"),
    "Japanese date is over the next day": (on("2026-12-25", timezone="JST"), "2026-12-26", "overdue"),
    # 10:00 PT on the 25th is 03:00 on the 26th in Japan.
    "Pacific time crosses midnight": (on("2026-12-25", timezone="PT", effective_time="10:00", utc_offset="-08:00"), "2026-12-26", "soon"),
    "Pacific time, day after": (on("2026-12-25", timezone="PT", effective_time="10:00", utc_offset="-08:00"), "2026-12-27", "overdue"),
    # 10:00 PT on the 25th is 31 days after the 26th once it is counted in Japan.
    "Pacific time pushes out of 30 days": (on("2027-01-25", timezone="PT", effective_time="10:00", utc_offset="-08:00"), "2026-12-26", "later"),
    "UTC evening is tomorrow in Japan": (on("2026-12-24", timezone="UTC", effective_time="15:00"), "2026-12-25", "soon"),
    "UTC afternoon stays the same day": (on("2026-12-24", timezone="UTC", effective_time="14:59"), "2026-12-25", "overdue"),
}


class Page(HTMLParser):
    """Collect the entries of each section and the attributes the script reads."""

    def __init__(self, text: str):
        super().__init__()
        self.sections, self.entries, self.current = {}, {}, None
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "section":
            self.current = self.sections.setdefault(attrs.get("id"), [])
        elif tag == "li" and "data-status" in attrs:
            self.current.append(attrs["id"])
            self.entries[attrs["id"]] = {key[5:]: value for key, value in attrs.items() if key.startswith("data-")}


@pytest.fixture
def build(tmp_path):
    def run(items, today="2026-12-26", raw=None):
        config = tmp_path / "config.json"
        text = raw if raw is not None else json.dumps({"schema_version": 1, "items": items}, ensure_ascii=False)
        config.write_text(text, encoding="utf-8")
        return calendar.main(["--today", today, "--config", str(config),
                              "--out-html", str(tmp_path / "page.html"), "--out-json", str(tmp_path / "public.json")])
    run.page, run.public = tmp_path / "page.html", tmp_path / "public.json"
    return run


@pytest.mark.parametrize("case", GROUP_CASES.values(), ids=GROUP_CASES)
def test_python_group(case):
    item, today, expected = case
    calendar.check_item(item, TODAY)
    assert calendar.group_of(item, dt.date.fromisoformat(today)) == expected


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_page_script_groups(build):
    cases = [(name, {**item, "id": f"case-{index}"}, today, expected)
             for index, (name, (item, today, expected)) in enumerate(GROUP_CASES.items())]
    assert build([item for _, item, _, _ in cases]) == 0
    text = build.page.read_text(encoding="utf-8")
    script = re.findall(r"<script>(.*?)</script>", text, re.S)[-1]
    entries = Page(text).entries
    inputs = [[entries[item["id"]], today] for _, item, today, _ in cases]
    # The last two clock readings are one second apart, on either side of midnight in Japan.
    script += f"""
console.log(JSON.stringify({{
  groups: {json.dumps(inputs)}.map(([item, today]) => groupOf(item, today)),
  days: ['2026-12-26T14:59:59Z', '2026-12-26T15:00:00Z'].map(text => todayInJapan(Date.parse(text))),
}}));"""
    done = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, encoding="utf-8", check=True)
    result = json.loads(done.stdout)
    assert dict(zip(GROUP_CASES, result["groups"])) == {name: expected for name, _, _, expected in cases}
    assert result["days"] == ["2026-12-26", "2026-12-27"]


def test_without_script_every_entry_is_readable_in_date_order(build):
    items = [on("2027-03-01", id="march"), entry(id="undated", **UNDATED), entry(id="withdrawn", **WITHDRAWN),
             entry(id="applied", **APPLIED), entry(id="postponed", **POSTPONED, **UNDATED), on("2027-01-10", id="january")]
    assert build(items) == 0
    sections = Page(build.page.read_text(encoding="utf-8")).sections
    assert {key: ids for key, ids in sections.items() if ids} == {
        "group-dated": ["applied", "january", "march"], "group-undated": ["undated"],
        "group-postponed": ["postponed"], "group-withdrawn": ["withdrawn"]}


def test_unknown_time_is_stated_and_known_time_is_converted(build):
    assert build([entry(id="date-only")]) == 0
    page = build.page.read_text(encoding="utf-8")
    assert "日付のみ。時刻とタイムゾーンの記載なし" in page
    assert build([on("2026-12-31", timezone="PT", effective_time="23:59", utc_offset="-08:00")]) == 0
    assert "太平洋時間 23:59（日本時間 1月1日 16:59）" in build.page.read_text(encoding="utf-8")


def test_same_input_gives_the_same_bytes_on_any_day(build):
    items = [entry(), entry(id="undated", **UNDATED)]
    assert build(items) == 0
    first = build.page.read_bytes(), build.public.read_bytes()
    assert build(items, today="2027-06-01") == 0
    assert (build.page.read_bytes(), build.public.read_bytes()) == first
    assert b"\r" not in first[0] + first[1]


INVALID = {
    "empty title": {"title": " "},
    "missing replacement": {"replacement": None},
    "unknown status": {"status": "done"},
    "impossible date": {"effective_on": "2027-02-30"},
    "no date and no reason": {"effective_on": None},
    "time without a zone": {"effective_time": "10:00"},
    "Pacific time without an offset": {"effective_time": "10:00", "timezone": "PT"},
    "checked in the future": {"checked_on": "2026-12-27"},
    "announced after the check": {"announced_on": "2026-12-27", "checked_on": "2026-12-26"},
    "unofficial source": {"source": {**ENTRY["source"], "url": "https://example.com/news"}},
    "source of another vendor": {"source": {**ENTRY["source"], "url": "https://docs.github.com/x"}},
    "script link": {"source": {**ENTRY["source"], "url": "javascript:alert(1)"}},
    "no locator": {"source": {**ENTRY["source"], "locator": ""}},
    "applied without evidence": {**APPLIED, "applied_evidence": None},
    "applied before the date": {**APPLIED, "effective_on": "2027-01-10"},
    "postponed without the old date": {**POSTPONED, "previous_effective_on": None},
    "withdrawn but still dated": {**WITHDRAWN, "effective_on": "2027-01-10"},
    "unknown field": {"efective_on": "2027-01-10"},
}


@pytest.mark.parametrize("changes", INVALID.values(), ids=INVALID)
def test_invalid_entry_keeps_the_previous_page(build, capsys, changes):
    assert build([entry()]) == 0
    before = build.page.read_bytes(), build.public.read_bytes()
    assert build([entry(id="good"), entry(**changes)]) == 1
    assert (build.page.read_bytes(), build.public.read_bytes()) == before
    assert "sample" in capsys.readouterr().err


@pytest.mark.parametrize("raw", ["", "{", "[]", '{"schema_version": 1, "items": []}', '{"schema_version": 2, "items": [{}]}',
                                 '{"schema_version": 1, "items": ["x"]}'])
def test_unusable_file_keeps_the_previous_page(build, raw):
    assert build([entry()]) == 0
    before = build.page.read_bytes(), build.public.read_bytes()
    assert build(None, raw=raw) == 1
    assert (build.page.read_bytes(), build.public.read_bytes()) == before


def test_missing_field_duplicate_id_and_bad_today_are_rejected(build):
    assert build([entry()]) == 0
    before = build.page.read_bytes()
    incomplete = entry()
    del incomplete["checked_on"]
    assert build([incomplete]) == 1
    assert build([entry(), entry()]) == 1
    assert build([entry(title="変更後")], today="2026-13-01") == 1
    assert build.page.read_bytes() == before


def test_failed_write_keeps_both_files(build, monkeypatch):
    assert build([entry()]) == 0
    before = build.page.read_bytes(), build.public.read_bytes()
    original = Path.write_text

    def fail_on_json(self, *args, **kwargs):
        if self.name.startswith("public.json"):
            raise OSError("disk full")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_on_json)
    with pytest.raises(OSError):
        calendar.write_all({build.page: "new page", build.public: "new json"})
    assert (build.page.read_bytes(), build.public.read_bytes()) == before
    assert not list(build.page.parent.glob("*.tmp"))


def test_text_is_escaped(build):
    assert build([entry(title="<img src=x onerror=alert(1)>", summary="{{SCRIPT}}")]) == 0
    page = build.page.read_text(encoding="utf-8")
    assert "<img" not in page and "{{SCRIPT}}" in page


def test_public_json_carries_what_the_home_page_needs(build):
    assert build([on("2026-12-31", timezone="PT"), entry(id="undated", **UNDATED)]) == 0
    data = json.loads(build.public.read_text(encoding="utf-8"))
    dated, undated = data["items"]
    assert data["schema_version"] == 1
    assert {key: dated[key] for key in ("id", "effective_on", "timezone", "first_day_jst", "last_day_jst", "status", "checked_on", "url")} == {
        "id": "sample", "effective_on": "2026-12-31", "timezone": "PT", "first_day_jst": "2026-12-31",
        "last_day_jst": "2027-01-01", "status": "confirmed", "checked_on": "2026-12-26",
        "url": "/presentations/service-changes.html#sample"}
    assert dated["product"] and dated["summary"]
    assert undated["effective_on"] is undated["first_day_jst"] is None


def test_published_files_match_the_config():
    items = calendar.load(calendar.CONFIG, dt.date.max)
    page = calendar.OUT_HTML.read_text(encoding="utf-8")
    assert page == calendar.render(items), "run scripts/build_service_changes.py"
    assert calendar.OUT_JSON.read_text(encoding="utf-8") == calendar.public_json(items)
    assert Page(page).entries.keys() == {item["id"] for item in items}
