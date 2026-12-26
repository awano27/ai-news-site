"""Tool labels must never claim more use than the published records show."""
import datetime as dt
import json
import re
from html import unescape
from pathlib import Path

import pytest

from scripts import build_tool_reviews as reviews

ROOT = Path(__file__).resolve().parents[1]
TODAY = dt.date(2026, 12, 26)
SOURCE = {"label": "架空の記録"}


def use(*days: str) -> dict:
    when = {"date": days[0]} if len(days) == 1 else {"period": list(days)}
    return {**when, "text": "架空の作業", "source": SOURCE}


def decision(status: str, date: str) -> dict:
    return {"status": status, "date": date, "reason": "架空の理由", "source": SOURCE}


def tool(*uses: dict, decided: dict | None = None, evidence: str = "usage-log") -> dict:
    return {"id": "sample", "name": "架空ツール", "evidence": evidence, "uses": list(uses), "purpose": [],
            "tasks": [], "trouble": [], "cost": [], "decision": decided}


KEEP = decision("continue", "2026-12-20")


@pytest.mark.parametrize("record, kind, is_review", [
    (tool(evidence="official-info"), "public-info", False),
    (tool(use("2026-11-01")), "short-use", False),
    (tool(use("2026-11-01"), use("2026-11-30"), decided=KEEP), "short-use", False),
    (tool(use("2026-11-01"), use("2026-12-01"), decided=KEEP), "ongoing-use", True),
    (tool(use("2026-11-01"), use("2026-12-01")), "ongoing-use", False),
    (tool(use("2026-11-01"), use("2026-12-01"), decided=decision("stop", "2026-12-02")), "ongoing-use", True),
    (tool(use("2026-11-01"), decided=decision("stop", "2026-11-05")), "short-use", False),
    (tool(use("2026-11-01"), use("2026-12-10"), decided=decision("continue", "2026-11-05")), "ongoing-use", False),
    (tool(use("2026-10-01", "2026-10-31"), use("2026-11-05", "2026-11-20"), decided=KEEP), "short-use", False),
    (tool(use("2026-09-01", "2026-09-10"), use("2026-11-05", "2026-11-20"), decided=KEEP), "ongoing-use", False),
], ids=["no use", "one use", "29 days", "30 days", "no decision", "stopped after 30 days", "stopped early",
        "decided too early", "periods may be 5 days apart", "no exact last use"])
def test_label_follows_the_records(record, kind, is_review):
    verdict = reviews.judge(record, TODAY)
    assert (verdict.kind, verdict.is_review) == (kind, is_review)
    html = reviews.render_record(record, verdict)
    assert (reviews.REVIEW_LABEL in html) is is_review
    assert ("利用を中止" in html) is bool(record["decision"] and record["decision"]["status"] == "stop")


def test_elapsed_time_alone_does_not_age_a_record_into_a_review():
    record = tool(use("2026-11-01"), decided=KEEP)
    assert reviews.judge(record, dt.date(2030, 1, 1)).kind == "short-use"


def test_period_without_a_day_shows_no_last_use_date():
    html = reviews.render_record(record := tool(use("2026-10-01", "2026-10-11")), reviews.judge(record, TODAY))
    row = re.search(r"<dt>最終利用日</dt><dd>(.*?)</dd>", html)[1]
    assert "記録なし" in row
    assert not re.search(r"\d", row)


def test_missing_items_are_shown_as_missing():
    html = reviews.render_record(record := tool(use("2026-11-01")), reviews.judge(record, TODAY))
    for name in ("導入目的", "困った点", "費用の条件", "継続・中止の判断と理由"):
        assert re.search(rf"<dt>{name}</dt><dd><span class=\"record-none\">記録なし</span></dd>", html), name


@pytest.mark.parametrize("record", [
    tool(use("2026-12-27")),
    tool(use("2026-12-20", "2026-12-27")),
    tool(use("2026-11-01"), use("2026-12-01"), decided=decision("continue", "2026-12-27")),
    tool(use("2026-11-01"), use("2026-12-10"), decided=decision("stop", "2026-12-05")),
    tool(use("2026-11-01"), evidence="official-info"),
    tool(),
    tool(decided=KEEP, evidence="official-info"),
], ids=["future use", "period ends in the future", "future decision", "used after stopping", "use without evidence",
        "evidence without use", "decision without use"])
def test_contradictory_records_are_rejected(record):
    with pytest.raises(reviews.RecordError):
        reviews.judge(record, TODAY)


@pytest.fixture
def site(tmp_path):
    data, page = tmp_path / "tools.json", tmp_path / "index.html"
    data.write_bytes(reviews.DATA.read_bytes())
    page.write_bytes(reviews.PAGE.read_bytes())

    def run(*extra: str) -> int:
        return reviews.main(["--data", str(data), "--page", str(page), "--today", "2026-12-26", *extra])
    return data, page, run


def test_published_page_matches_its_records_and_rebuilds_identically(site):
    _, page, run = site
    before = page.read_bytes()
    assert run("--check") == 0
    assert run() == 0 and run() == 0
    assert page.read_bytes() == before


def test_changed_record_reaches_the_page(site):
    data, page, run = site
    tools = json.loads(data.read_text(encoding="utf-8"))
    tools["tools"][0]["trouble"] = [{"text": "<架空>の不具合", "source": SOURCE}]
    data.write_text(json.dumps(tools, ensure_ascii=False), encoding="utf-8")
    before = page.read_bytes()
    assert run("--check") == 1
    assert page.read_bytes() == before
    assert run() == 0
    assert "&lt;架空&gt;の不具合" in page.read_text(encoding="utf-8")


def _mutate(change):
    def apply(text: str) -> str:
        value = json.loads(text)
        change(value["tools"])
        return json.dumps(value, ensure_ascii=False)
    return apply


@pytest.mark.parametrize("change", [
    lambda text: text[:-20],
    lambda text: "{}",
    _mutate(lambda tools: tools.pop()),
    _mutate(lambda tools: tools[0].pop("trouble")),
    _mutate(lambda tools: tools[0].update(rating=5)),
    _mutate(lambda tools: tools[0]["uses"][0].update(date="2026-02-30")),
    _mutate(lambda tools: tools[0]["uses"][0].update(date="2027-01-01")),
    _mutate(lambda tools: tools[0]["uses"][0].pop("source")),
    _mutate(lambda tools: tools[0]["uses"][0]["source"].update(url="javascript:alert(1)")),
    _mutate(lambda tools: tools[2].update(name="別のツール")),
], ids=["broken json", "no tools", "card without record", "missing field", "unknown field", "impossible date",
        "future date", "no source", "unsafe url", "name mismatch"])
def test_bad_input_keeps_the_previous_page(site, change, capsys):
    data, page, run = site
    data.write_text(change(data.read_text(encoding="utf-8")), encoding="utf-8")
    before = page.read_bytes()
    assert run() == 1
    assert page.read_bytes() == before
    assert "left as it was" in capsys.readouterr().err


def test_page_labels_only_qualified_tools_and_keeps_homepage_counts():
    tools = reviews.load(reviews.DATA)
    page = reviews.PAGE.read_text(encoding="utf-8")
    qualified = [t["name"] for t in tools if reviews.judge(t, TODAY).is_review]
    assert page.count(reviews.REVIEW_LABEL) == len(qualified)
    # build-homepage-latest.js counts these attributes for the top page.
    assert len(re.findall(r'data-evidence="official-info"', page)) == sum(t["evidence"] == "official-info" for t in tools)
    assert len(re.findall(r'data-evidence="(?:usage-log|notes)"', page)) == sum(bool(t["uses"]) for t in tools)


def test_dated_uses_with_a_page_are_stated_on_that_page():
    checked = 0
    for record in reviews.load(reviews.DATA):
        for item in record["uses"]:
            url = item["source"].get("url", "")
            if "date" not in item or not url.startswith("/"):
                continue
            page = (ROOT / url.lstrip("/")).read_text(encoding="utf-8")
            text = " ".join(unescape(re.sub(r"<[^>]+>", " ", page)).split())
            day = dt.date.fromisoformat(item["date"])
            assert f"作成日: {day.year}年{day.month}月{day.day}日" in text, url
            assert f"Generated with {record['name']}" in text, url
            checked += 1
    assert checked == 2


def test_template_example_is_valid(tmp_path):
    text = (ROOT / "docs/tool-review-template.md").read_text(encoding="utf-8")
    example = json.loads(re.search(r"```json\n(.*?)```", text, re.S)[1])
    path = tmp_path / "tools.json"
    path.write_text(json.dumps({"version": 1, "tools": [example]}, ensure_ascii=False), encoding="utf-8")
    record, = reviews.load(path)
    verdict = reviews.judge(record, TODAY)
    assert verdict.is_review and verdict.last_used == dt.date(2026, 2, 10)
