"""Weekly and monthly digests: period edges, input gaps, and keeping the last valid output."""
from __future__ import annotations

import html
import json
import re
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import build_digests as digests  # noqa: E402
import build_monthly_digest as monthly  # noqa: E402

NAV = re.compile(r'<nav class="months".*?</nav>', re.S)


def news(slug: str, published: str = "", event: str = "", **extra) -> dict:
    row = {"type": "news", "url": f"https://example.com/{slug}", "title": f"見出し {slug}", "source": "Example",
           "score": 50, "published_at": published, **extra}
    if event:
        row["reviewed_summary"] = {"event": event}
    return row


def snapshot(root: Path, day: str, *rows: dict) -> None:
    path = root / f"public-pages/news/daily/{day}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"date": day, "items": list(rows)}, ensure_ascii=False), encoding="utf-8")


def change(slug: str, announced: str, **extra) -> dict:
    return {"event": f"event-{slug}", "title": f"変更 {slug}", "announced_on": announced, "before": "前の内容",
            "now": "今の内容", "readers": ["開発者"], "action": "確かめる", "reason": "条件が変わったため",
            "urls": [f"https://example.com/{slug}"],
            "sources": [{"publisher": "Example", "url": f"https://example.com/{slug}", "published_on": announced,
                         "checked": "full_text", "confirmed": "条件を確認しました。"}], **extra}


def editorial(root: Path, ident: str, *changes: dict, details: tuple = ()) -> None:
    path = root / f"config/digests/{ident}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema_version": 1, "id": ident, "reviewed_on": "2026-12-26", "headline": "条件が変わりました。",
                                "changes": list(changes), "details": list(details)}, ensure_ascii=False), encoding="utf-8")


def fill(root: Path, ident: str, *, skip: tuple = ()) -> None:
    for day in digests.Period.parse(ident).days():
        if day not in skip:
            snapshot(root, day, news(f"a-{day}", f"{day}T09:00:00+09:00"))


@pytest.fixture
def week(tmp_path: Path) -> Path:
    fill(tmp_path, "2026-W51")
    editorial(tmp_path, "2026-W51", change("a-2026-12-15", "2026-12-15"))
    return tmp_path


def run(root: Path, today: str) -> int:
    return digests.main(["--root", str(root), "--today", today])


def index(root: Path) -> dict[str, dict]:
    return {row["id"]: row for row in json.loads((root / digests.OUT / "index.json").read_text(encoding="utf-8"))["digests"]}


def page(root: Path, ident: str) -> str:
    return (root / digests.OUT / f"{ident}.html").read_text(encoding="utf-8")


def tree(root: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in (root / digests.OUT).glob("*")}


@pytest.mark.parametrize("ident, start, end, title", [
    ("2026-W51", "2026-12-14", "2026-12-20", "2026年12月14日〜20日のAIニュース週間まとめ"),
    ("2026-W49", "2026-11-30", "2026-12-06", "2026年11月30日〜12月6日のAIニュース週間まとめ"),
    ("2026-W53", "2026-12-28", "2027-01-03", "2026年12月28日〜2027年1月3日のAIニュース週間まとめ"),
    ("2026-12", "2026-12-01", "2026-12-31", "2026年12月のAIニュースまとめ"),
    ("2028-02", "2028-02-01", "2028-02-29", "2028年2月のAIニュースまとめ"),
])
def test_period_edges_cross_months_and_years(ident, start, end, title):
    period = digests.Period.parse(ident)
    assert (period.start.isoformat(), period.end.isoformat(), period.title()) == (start, end, title)


@pytest.mark.parametrize("ident", ["2026-13", "2027-W53", "2026", "2026-12-14"])
def test_unknown_period_is_rejected(ident):
    with pytest.raises(ValueError):
        digests.Period.parse(ident)


@pytest.mark.parametrize("timestamp, day", [
    ("2026-12-13T14:59:59+00:00", "2026-12-13"),
    ("2026-12-13T15:00:00+00:00", "2026-12-14"),
    ("2026-12-31T15:00:00+00:00", "2027-01-01"),
    ("2026-12-20T23:59:00+09:00", "2026-12-20"),
    ("2026-12-20T23:59:00", "2026-12-20"),
])
def test_publication_day_is_the_day_in_japan(timestamp, day):
    assert digests.jst_day(timestamp) == day


def test_period_becomes_final_only_after_its_last_day(week):
    assert run(week, "2026-12-20") == 0
    assert index(week)["2026-W51"]["status"] == "in_progress"
    assert "途中経過" in page(week, "2026-W51") and "2026年12月20日時点" in page(week, "2026-W51")
    assert run(week, "2026-12-21") == 0
    assert index(week)["2026-W51"]["status"] == "final"
    assert "途中経過" not in page(week, "2026-W51")


def test_days_that_have_not_come_are_not_missing(tmp_path):
    fill(tmp_path, "2026-W51", skip=("2026-12-16", "2026-12-18", "2026-12-19", "2026-12-20"))
    editorial(tmp_path, "2026-W51", change("a-2026-12-15", "2026-12-15"))
    assert run(tmp_path, "2026-12-18") == 0
    row = index(tmp_path)["2026-W51"]
    assert (row["input_days"], row["missing_days"]) == (3, ["2026-12-16"])


def test_future_period_is_rejected(week):
    assert run(week, "2026-12-13") == 1
    assert not (week / digests.OUT).exists()


def test_a_missing_day_is_not_shown_as_a_day_without_articles(tmp_path):
    fill(tmp_path, "2026-W51", skip=("2026-12-16", "2026-12-17"))
    snapshot(tmp_path, "2026-12-18")
    editorial(tmp_path, "2026-W51", change("a-2026-12-15", "2026-12-15"))
    assert run(tmp_path, "2026-12-26") == 0
    row, text = index(tmp_path)["2026-W51"], page(tmp_path, "2026-W51")
    assert (row["input_days"], row["missing_days"]) == (5, ["2026-12-16", "2026-12-17"])
    assert "12月16日〜12月17日（2日）" in text and "7日のうち5日" in text
    assert "<td>12月16日（水）</td><td>記録なし</td>" in text
    assert "<td>12月18日（金）</td><td>0件</td>" in text


def test_days_before_the_snapshots_are_read_from_the_published_page(tmp_path):
    archive = tmp_path / "daily-news/archive/2026-10-02.html"
    archive.parent.mkdir(parents=True)
    card = ('<article class="card x"><span class="source">{}</span><span>score 70</span>'
            '<h3 class="card-title"><a href="https://example.com/{}">A &amp; B</a></h3></article>')
    archive.write_text(card.format("Example", "old") + card.format("X (@name)", "post"), encoding="utf-8")
    daily = digests.load_days(tmp_path, digests.Period.parse("2026-10"), date(2026, 11, 1))
    assert [(item.title, item.score) for item in daily.days["2026-10-02"]] == [("A & B", 70)]
    assert daily.from_pages == ("2026-10-02",) and len(daily.missing) == 30


def test_repeats_and_other_articles_on_one_announcement_are_counted_once(tmp_path):
    fill(tmp_path, "2026-W51")
    snapshot(tmp_path, "2026-12-14", news("a", event="launch"), news("b", event="launch"), news("c"))
    snapshot(tmp_path, "2026-12-15", news("a", event="launch"), news("a/?utm_source=x"), news("d"))
    editorial(tmp_path, "2026-W51", change("c", "2026-12-14", urls=["https://example.com/c", "https://www.example.com/d/"]))
    assert run(tmp_path, "2026-12-26") == 0
    row = index(tmp_path)["2026-W51"]
    assert row["articles"] == 11 and row["unique_urls"] == 9
    assert row["repeated_urls"] == 2 and row["same_event_articles"] == 2


def rejected(root: Path, *changes: dict, details: tuple = (), ident: str = "2026-W51") -> bool:
    editorial(root, ident, *changes, details=details)
    before = tree(root)
    return run(root, "2026-12-26") == 1 and tree(root) == before


def test_facts_from_outside_the_period_cannot_enter_the_judgement(week):
    assert run(week, "2026-12-26") == 0
    good = change("a-2026-12-15", "2026-12-15")
    late = {**good["sources"][0], "published_on": "2026-12-21"}
    assert rejected(week, {**good, "announced_on": "2026-12-21"})
    assert rejected(week, {**good, "announced_on": "2026-12-13"})
    assert rejected(week, {**good, "sources": [late]})
    assert rejected(week, {**good, "sources": [{**late, "published_on": ""}]})
    assert rejected(week, {**good, "urls": ["https://example.com/not-in-input"]})
    assert rejected(week, {**good, "after_period": {"checked_on": "2026-12-20", "text": "x", "url": "https://example.com/x", "link_text": "x"}})
    snapshot(week, "2026-12-14", news("early", "2026-12-13T14:00:00+00:00"))
    assert rejected(week, change("early", "2026-12-14"))


def test_later_facts_are_kept_apart_from_the_judgement(week):
    editorial(week, "2026-W51", change("a-2026-12-15", "2026-12-15", after_period={
        "checked_on": "2026-12-26", "text": "あとで変わりました。", "url": "https://example.com/later", "link_text": "変更を読む"}))
    assert run(week, "2026-12-26") == 0
    text = page(week, "2026-W51")
    assert text.count("あとで変わりました。") == 1
    assert "あとで変わりました。" in text.split('class="later"', 1)[1].split("</div>", 1)[0]


def test_limits_on_changes_and_sources_are_enforced(week):
    assert run(week, "2026-12-26") == 0
    days = digests.Period.parse("2026-W51").days()
    good = change("a-2026-12-15", "2026-12-15")
    assert rejected(week, *(change(f"a-{day}", day) for day in days[:4]))
    assert rejected(week, good, details=({"event": "other", "title": "x", "category": "y", "urls": good["urls"]},))
    assert rejected(week, good, {**change("a-2026-12-16", "2026-12-16"), "event": good["event"]})
    assert rejected(week, {**good, "sources": [{**good["sources"][0], "checked": "unread"}]})
    assert rejected(week, {**good, "sources": [{**good["sources"][0], "url": "javascript:alert(1)"}]})
    assert rejected(week)
    editorial(week, "2026-W51", *(change(f"a-{day}", day) for day in days[:3]))
    assert run(week, "2026-12-26") == 0


def test_broken_or_shrunken_input_keeps_the_published_pages(week, capsys):
    assert run(week, "2026-12-26") == 0
    before = tree(week)
    daily = week / "public-pages/news/daily"
    original = (daily / "2026-12-16.json").read_text(encoding="utf-8")

    (daily / "2026-12-16.json").write_text("{", encoding="utf-8")
    assert run(week, "2026-12-26") == 1 and tree(week) == before
    (daily / "2026-12-16.json").write_text(original.replace('"date": "2026-12-16"', '"date": "2026-12-15"'), encoding="utf-8")
    assert run(week, "2026-12-26") == 1 and tree(week) == before
    (daily / "2026-12-16.json").rename(daily / "moved.txt")
    assert run(week, "2026-12-26") == 1 and tree(week) == before
    assert "input fell from 7 to 6 days" in capsys.readouterr().err


def test_one_bad_digest_blocks_every_page(week):
    assert run(week, "2026-12-26") == 0
    before = tree(week)
    editorial(week, "2026-W51", change("a-2026-12-16", "2026-12-16"))
    editorial(week, "2026-W52", change("nothing", "2026-12-22"))
    assert run(week, "2026-12-26") == 1 and tree(week) == before


def test_a_published_digest_cannot_drop_out_of_the_index(week):
    fill(week, "2026-W50")
    editorial(week, "2026-W50", change("a-2026-12-08", "2026-12-08"))
    assert run(week, "2026-12-26") == 0
    before = tree(week)
    (week / "config/digests/2026-W50.json").rename(week / "moved.json")
    assert run(week, "2026-12-26") == 1 and tree(week) == before


def test_second_run_changes_nothing(week):
    assert run(week, "2026-12-26") == 0
    before = tree(week)
    assert digests.write(week, digests.build(week, date(2027, 1, 5))) == []
    assert tree(week) == before


def test_input_text_is_escaped(week):
    editorial(week, "2026-W51", change("a-2026-12-15", "2026-12-15", title='<script>alert("x")</script>'))
    assert run(week, "2026-12-26") == 0
    assert '<script>alert("x")' not in page(week, "2026-W51")


def test_story_anchor_is_linked_only_when_it_exists(week):
    archive = week / "daily-news/archive/2026-12-15.html"
    archive.parent.mkdir(parents=True)
    url = "https://example.com/a-2026-12-15"
    archive.write_text("<main></main>", encoding="utf-8")
    assert run(week, "2026-12-26") == 0
    assert "2026-12-15.html#" not in page(week, "2026-W51")
    archive.write_text(f'<article id="{digests.story_anchor(url)}"></article>', encoding="utf-8")
    assert run(week, "2026-12-26") == 0
    assert f'2026-12-15.html#{digests.story_anchor(url)}"' in page(week, "2026-W51")


def test_itmedia_links_from_old_snapshots_reach_the_article():
    assert digests.public_url("https://itmedia.co.jp/news/article/2610/08/2000002112") == \
        "https://www.itmedia.co.jp/news/article/2610/08/2000002112/"
    assert digests.public_url("https://atmarkit.itmedia.co.jp/a/news004.html") == "https://atmarkit.itmedia.co.jp/a/news004.html"


# --- the published files -------------------------------------------------------

def published() -> list[dict]:
    return json.loads((ROOT / digests.OUT / "index.json").read_text(encoding="utf-8"))["digests"]


def test_published_digests_carry_the_reviewed_text():
    """Links to later coverage may change with each daily edition, so whole pages are not compared."""
    files = digests.build(ROOT, date(2099, 1, 1))
    rebuilt = {row["id"]: row for row in json.loads(files[f"{digests.OUT}/index.json"])["digests"]}
    for row in published():
        if row["status"] == "final":
            assert row == rebuilt[row["id"]]
    for path in (ROOT / "config/digests").glob("*.json"):
        text = html.unescape(page(ROOT, path.stem))
        data = json.loads(path.read_text(encoding="utf-8"))
        for item in data["changes"]:
            assert all(item[key] in text for key in ("title", "before", "now", "action", "reason")), item["event"]


def test_published_index_lists_every_page_newest_first():
    rows = published()
    pages = {path.stem for path in (ROOT / digests.OUT).glob("*.html")} - {"index"}
    assert {row["id"] for row in rows} == pages
    assert [row["period_end"] for row in rows] == sorted((row["period_end"] for row in rows), reverse=True)
    for row in rows:
        assert (ROOT / row["url"]).is_file()
        assert row["input_days"] + len(row["missing_days"]) == len(digests.Period.parse(row["id"]).days())


def test_published_digests_link_only_to_pages_and_anchors_that_exist():
    broken = []
    for row in published():
        if row["input_basis"] == "daily_records":
            for href in set(re.findall(r'href="(/[^"]*)"', (ROOT / row["url"]).read_text(encoding="utf-8"))):
                path, _, anchor = html.unescape(href).partition("#")
                target = ROOT / path.lstrip("/")
                target = target / "index.html" if path.endswith("/") else target
                if not target.is_file() or (anchor and f'id="{anchor}"' not in target.read_text(encoding="utf-8")):
                    broken.append((row["id"], href))
    assert broken == []


def test_legacy_generator_reproduces_the_published_pages():
    for ident, files in monthly.collect_months().items():
        if ident <= monthly.LAST_MONTH:
            rebuilt = monthly.build_html(ident, *monthly.gather_month_items(files), "2026-10-07")
            current = (ROOT / digests.OUT / f"{ident}.html").read_text(encoding="utf-8")
            assert NAV.sub("", rebuilt) == NAV.sub("", current), ident


def test_legacy_generator_never_builds_a_month_from_the_new_input(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(monthly, "OUT_DIR", tmp_path)
    monkeypatch.setattr(sys, "argv", ["build_monthly_digest.py", "--month", "2026-11"])
    assert monthly.main() == 2
    assert list(tmp_path.iterdir()) == []
