"""Figure readings and earlier coverage on the homepage lead cards."""
import json
from hashlib import sha256
import re

import pytest

from src.auto_collect.story_threads import story_anchor
from tests.test_homepage_sync import fixture, run

URL = "https://example.com/neon"


def prepare(tmp_path, *, archived=True, url=URL):
    root = fixture(tmp_path)
    copy = {"summary": "苦情は22.1％減りました。", "title": "モデルを比較", "tldr": "比較結果です。"}
    story = {**copy, "url": url, "source": "例の媒体", "score": 80, "editorial": {
        "status": "new", "eligible": True, "story_id": "s", "issues": [], "conditions": "一部の利用者",
        "copy_hash": sha256(json.dumps(copy, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()}}
    (root / "public-pages/api/auto_daily_report/latest.json").write_text(
        json.dumps({"date": "2026-10-12", "headlines": [story]}), encoding="utf-8")
    (root / "daily-news/archive").mkdir(parents=True)
    if archived:
        (root / "daily-news/archive/2026-10-12.html").write_text(
            f'<article id="{story_anchor(url)}">性能の数字？</article>', encoding="utf-8")
    (root / "public-pages/news").mkdir(parents=True, exist_ok=True)
    (root / "public-pages/news/story_threads.json").write_text(json.dumps({"readings": [
        {"date": "2026-10-12", "url": url, "href": f"/daily-news/archive/2026-10-12.html#{story_anchor(url)}",
         "question": "性能の数字？", "publisher": "開発元", "shows": "苦情が減った", "limits": "品質は<不明>"}], "threads": [{"entries": [
        {"date": "2026-10-01", "url": "https://example.com/old", "title": "前の発表",
         "href": "/daily-news/archive/2026-10-01.html#story-000000000000"},
        {"date": "2026-10-12", "url": url, "title": "モデルを比較", "href": "/x"}]}]}), encoding="utf-8")
    result = run(root)
    assert result.returncode == 0, result.stderr
    return re.search(r'<ol id="dailyHeadlines">.*?</ol>', (root / "index.html").read_text(encoding="utf-8"), re.S)[0]


def test_lead_card_folds_the_reading_and_links_the_earlier_story(tmp_path):
    card = prepare(tmp_path)
    assert '<details class="number-reading"><summary>数字の読み方　性能の数字？</summary>' in card
    assert "品質は&lt;不明&gt;" in card
    assert f'href="daily-news/archive/2026-10-12.html#{story_anchor(URL)}"' in card
    assert '<a href="daily-news/archive/2026-10-01.html#story-000000000000">前回の記事 · 前の発表 →</a>' in card


@pytest.mark.parametrize("url", ["https://www.example.com/neon", "https://example.com/neon?utm_source=rss",
                                 "https://example.com/neon/?b=2&a=1"])
def test_reading_is_found_for_every_form_of_article_address(tmp_path, url):
    assert f'href="daily-news/archive/2026-10-12.html#{story_anchor(url)}"' in prepare(tmp_path, url=url)


def test_reading_waits_until_its_full_record_is_published(tmp_path):
    assert "number-reading" not in prepare(tmp_path, archived=False)


def follow_ups(root):
    page = (root / "index.html").read_text(encoding="utf-8")
    return re.search(r"<!-- homepage:follow-ups -->(.*?)<!-- homepage:follow-ups:end -->", page, re.S)[1]


def digest(kind, name, end, status="final"):
    return {"kind": kind, "id": name, "title": name, "headline": name + "の要点", "status": status,
            "url": f"presentations/digests/{name}.html", "period_end": end}


def write_digests(root, rows):
    folder = root / "presentations/digests"
    folder.mkdir(exist_ok=True)
    for row in rows:
        (root / row["url"]).write_text("x", encoding="utf-8")
    (folder / "index.json").write_text(json.dumps({"schema_version": 1, "digests": rows}), encoding="utf-8")


def write_changes(root, rows):
    (root / "presentations/service-changes.html").write_text(
        "".join(f'<p id="{row["id"]}">' for row in rows), encoding="utf-8")
    (root / "public-pages/service_changes.json").write_text(json.dumps({"schema_version": 1, "items": [
        {"first_day_jst": row["effective_on"], "last_day_jst": row["effective_on"], "product": "例の製品",
         "title": row["id"] + "の変更", **row, "url": f"presentations/service-changes.html#{row['id']}"}
        for row in rows]}), encoding="utf-8")


def test_block_is_omitted_when_there_is_nothing_to_read(tmp_path):
    root = fixture(tmp_path)
    assert run(root).returncode == 0
    assert follow_ups(root) == ""


def test_newest_finished_digest_is_offered_and_kept(tmp_path):
    root = fixture(tmp_path)
    write_digests(root, [digest("weekly", "w41", "2026-10-11"), digest("weekly", "w42", "2026-10-18"),
                         digest("weekly", "draft", "2026-10-10", "in_progress"),
                         digest("monthly", "2026-08", "2026-08-31"), digest("monthly", "2026-09", "2026-09-30"),
                         digest("monthly", "2026-10", "2026-10-31", "in_progress")])
    assert run(root).returncode == 0
    assert "digests/w41.html" in follow_ups(root) and "w42" not in follow_ups(root)
    page = (root / "index.html").read_text(encoding="utf-8")
    assert re.search(r'id="monthlyDigestCard"[^>]*href="presentations/digests/2026-09.html"', page)
    assert "月次まとめ 2026年9月" in page
    (root / "presentations/digests/index.json").write_text("{", encoding="utf-8")
    assert run(root).returncode == 0
    page = (root / "index.html").read_text(encoding="utf-8")
    assert 'href="presentations/digests/2026-09.html"' in page


def test_only_a_live_deadline_within_thirty_days_is_shown(tmp_path):
    root = fixture(tmp_path)
    late = {"id": "late", "status": "confirmed", "effective_on": "2026-11-12"}
    write_changes(root, [late, {"id": "past", "status": "confirmed", "effective_on": "2026-10-10", "last_day_jst": "2026-10-11"},
                         {"id": "off", "status": "withdrawn", "effective_on": "2026-10-13"},
                         {"id": "moved", "status": "postponed", "effective_on": "2026-10-13"},
                         {"id": "open", "status": "confirmed", "effective_on": None}])
    assert run(root).returncode == 0
    assert follow_ups(root) == ""
    write_changes(root, [late, {"id": "edge", "status": "confirmed", "effective_on": "2026-11-11"}])
    assert run(root).returncode == 0
    assert "11月11日　例の製品　edgeの変更" in follow_ups(root) and "lateの" not in follow_ups(root)


@pytest.mark.parametrize("broken", ["{", '{"digests": [null], "threads": [{"updated": "2026-10-11"}], "items": [null]}'])
def test_broken_supplements_keep_the_last_good_links(tmp_path, broken):
    root = fixture(tmp_path)
    write_digests(root, [digest("weekly", "w41", "2026-10-11")])
    write_changes(root, [{"id": "edge", "status": "confirmed", "effective_on": "2026-11-11"}])
    assert run(root).returncode == 0
    assert "w41の要点" in follow_ups(root) and "edgeの変更" in follow_ups(root)
    (root / "public-pages/news").mkdir(parents=True, exist_ok=True)
    for name in ("presentations/digests/index.json", "public-pages/service_changes.json", "public-pages/news/story_threads.json"):
        (root / name).write_text(broken, encoding="utf-8")
    result = run(root)
    assert result.returncode == 0, result.stderr
    assert "w41の要点" in follow_ups(root) and "edgeの変更" not in follow_ups(root)
