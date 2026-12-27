"""Follow-up links between editions, and figure readings placed on them."""
import json
import re
from pathlib import Path

import pytest

from scripts import annotate_news
from src.auto_collect.claim_evidence import claim_fingerprint
from src.auto_collect.dedup import canonical_url
from src.auto_collect.news_notes import annotate_page, as_published
from src.auto_collect.number_readings import load_readings, primary_checked, render_reading, validate_reading
from src.auto_collect.story_threads import Node, load_threads, story_anchor, story_href

ROOT = Path(__file__).resolve().parents[1]
STOP = "https://example.com/stop"
BACK = "https://example.com/back"


def item(url, title, *, event=None, previous=None, delta=None, editorial=None):
    row = {"type": "news", "url": url, "title": title, "summary": title + "の要約", "source": "例の媒体"}
    if event:
        row["reviewed_summary"] = {"event": event, **({"previous_event": previous, "delta": delta} if previous else {})}
    if editorial:
        row["editorial"] = editorial
    return row


def card(row):
    return f'''<article class="card" data-cat="Product">
  <h2 class="card-title"><a href="{row["url"]}">{row["title"]}</a></h2>
  <div class="card-body">{row["summary"]}</div>
  <div class="card-foot"><a href="{row["url"]}">開く</a></div>
</article>'''


def site(root, editions, *, links=None, readings=None):
    daily, archive = root / "public-pages/news/daily", root / "daily-news/archive"
    for folder in (daily, archive, root / "config", root / "presentations"):
        folder.mkdir(parents=True, exist_ok=True)
    for day, rows in editions.items():
        (daily / f"{day}.json").write_text(json.dumps({"date": day, "items": rows}), encoding="utf-8")
        (archive / f"{day}.html").write_text(
            "<html><head></head><body>" + "".join(map(card, rows)) + "</body></html>", encoding="utf-8")
    if links is not None:
        (root / "config/story_threads.json").write_text(json.dumps({"version": 1, "links": links}), encoding="utf-8")
    if readings is not None:
        (root / "config/number_readings.json").write_text(
            json.dumps({"version": 1, "readings": readings}), encoding="utf-8")
    return root


def link(before, after, **extra):
    return {"from": {"date": before[0], "url": before[1]}, "to": {"date": after[0], "url": after[1]},
            "change": "停止していたサービスが再開した。", "checked_on": "2026-12-26",
            "sources": [{"publisher": "例の会社", "url": "https://example.com/notice", "checked": "full_text"}], **extra}


def page(root, day):
    return (root / f"daily-news/archive/{day}.html").read_text(encoding="utf-8")


def recovery(root):
    return site(root, {
        "2026-12-22": [item(STOP, "停止", event="stop")],
        "2026-12-23": [item(BACK, "再開", event="back", previous="stop", delta="復旧した。影響は調査中。")]})


def test_reader_can_move_both_ways_and_original_text_stays(tmp_path):
    root = recovery(tmp_path)
    before = {day: page(root, day) for day in ("2026-12-22", "2026-12-23")}
    assert annotate_news.main(["--root", str(root)]) == 0
    old, new = page(root, "2026-12-22"), page(root, "2026-12-23")
    assert f'href="/daily-news/archive/2026-12-23.html#{story_anchor(BACK)}"' in old
    assert "復旧した。影響は調査中。" in old and "その後の更新" in old
    assert f'href="/daily-news/archive/2026-12-22.html#{story_anchor(STOP)}"' in new and "これまでの経緯" in new
    assert f'<article id="{story_anchor(STOP)}"' in old and f'<article id="{story_anchor(BACK)}"' in new
    assert as_published(old) == before["2026-12-22"] and as_published(new) == before["2026-12-23"]


def test_second_run_changes_nothing(tmp_path):
    root = recovery(tmp_path)
    annotate_news.main(["--root", str(root)])
    first = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert annotate_news.main(["--root", str(root)]) == 0
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == first
    assert page(root, "2026-12-22").count("<aside") == 1


@pytest.mark.parametrize("rows", [
    pytest.param([item(BACK, "停止", event="other")], id="same title, another event"),
    pytest.param([item(BACK, "停止", event="stop")], id="another outlet, same event, no stated change"),
    pytest.param([item(BACK, "停止した製品の新機能")], id="same product only"),
    pytest.param([item(BACK, "再開", event="back", previous="unknown", delta="復旧した。")], id="unknown earlier event"),
    pytest.param([item(BACK, "再開", editorial={"status": "followup", "delta": "変化", "previous_date": "2026-12-22",
                                               "story_id": "missing"})], id="story id changed or missing"),
])
def test_ambiguous_coverage_is_not_joined(tmp_path, rows):
    root = site(tmp_path, {"2026-12-22": [item(STOP, "停止", event="stop")], "2026-12-23": rows})
    assert load_threads(root).links == []


def test_daily_followup_uses_its_recorded_previous_edition(tmp_path):
    root = site(tmp_path, {
        "2026-12-16": [item(STOP, "Mac版", editorial={"status": "new", "story_id": "s"})],
        "2026-12-20": [item(BACK, "Windows版", editorial={
            "status": "followup", "delta": "Windowsに対応した。", "previous_date": "2026-12-16", "story_id": "s"})]})
    assert [(x.before.day, x.after.day, x.change) for x in load_threads(root).links] == [
        ("2026-12-16", "2026-12-20", "Windowsに対応した。")]


def test_reviewed_links_reach_beyond_seven_days_and_chain(tmp_path):
    third = "https://example.com/report"
    root = site(tmp_path, {
        "2026-10-01": [item(STOP, "停止")], "2026-12-23": [item(BACK, "再開")], "2026-12-25": [item(third, "調査結果")]},
        links=[link(("2026-10-01", STOP), ("2026-12-23", BACK), occurred_on="2026-12-22", occurred_note="5時24分"),
               link(("2026-12-23", BACK), ("2026-12-25", third), change="調査結果が公表された。")])
    threads = load_threads(root)
    first = Node("2026-10-01", STOP)
    assert [x.after.day for x in threads.updates(first)] == ["2026-12-25", "2026-12-23"]
    assert len(threads.chains()) == 1
    assert annotate_news.main(["--root", str(root)]) == 0
    text = page(root, "2026-10-01")
    assert "発生 2026年12月22日" in text and "掲載 2026年12月23日" in text
    assert "情報の確認 2026年12月26日" in text
    public = json.loads((root / "public-pages/news/story_threads.json").read_text(encoding="utf-8"))
    assert [e["date"] for e in public["threads"][0]["entries"]] == ["2026-10-01", "2026-12-23", "2026-12-25"]


def test_updated_article_at_the_same_url_is_two_appearances(tmp_path):
    root = site(tmp_path, {"2026-12-22": [item(STOP, "停止")], "2026-12-25": [item(STOP + "?utm_source=x", "再開")]},
                links=[link(("2026-12-22", STOP), ("2026-12-25", STOP))])
    assert annotate_news.main(["--root", str(root)]) == 0
    assert "2026-12-25.html#" in page(root, "2026-12-22") and "2026-12-22.html#" in page(root, "2026-12-25")


@pytest.mark.parametrize("change", [
    {"from": {"date": "2026-12-22", "url": "https://example.com/absent"}},
    {"from": {"date": "2026-12-23", "url": BACK}, "to": {"date": "2026-12-22", "url": STOP}},
    {"change": " "}, {"sources": []}, {"checked_on": "2026-12-22"}, {"occurred_on": "12月22日"},
    {"sources": [{"publisher": "x", "url": "javascript:alert(1)", "checked": "full_text"}]},
])
def test_unusable_record_leaves_every_page_alone(tmp_path, change):
    record = {**link(("2026-12-22", STOP), ("2026-12-23", BACK)), **change}
    root = site(tmp_path, {"2026-12-22": [item(STOP, "停止")], "2026-12-23": [item(BACK, "再開")]}, links=[record])
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert annotate_news.main(["--root", str(root)]) == 1
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


def test_lost_registry_stops_instead_of_stripping_notes(tmp_path):
    root = site(tmp_path, {"2026-10-01": [item(STOP, "停止")], "2026-12-23": [item(BACK, "再開")]},
                links=[link(("2026-10-01", STOP), ("2026-12-23", BACK))])
    assert annotate_news.main(["--root", str(root)]) == 0
    noted = page(root, "2026-10-01")
    (root / "config/story_threads.json").rename(root / "moved.json")
    assert annotate_news.main(["--root", str(root)]) == 1
    assert "その後の更新" in noted and page(root, "2026-10-01") == noted


def test_notes_come_off_after_a_line_ending_change():
    markup = "<html><head></head><body>" + card(item(BACK, "再開")) + "</body></html>"
    noted = annotate_page(markup, {canonical_url(BACK): "<aside>続報</aside>"}, daily=True)
    assert as_published(noted.replace("\n", "\r\n")) == markup.replace("\n", "\r\n")


def test_unreadable_edition_keeps_existing_notes(tmp_path):
    root = recovery(tmp_path)
    annotate_news.main(["--root", str(root)])
    before = page(root, "2026-12-22")
    (root / "public-pages/news/daily/2026-12-23.json").write_text("{", encoding="utf-8")
    assert annotate_news.main(["--root", str(root)]) == 1
    assert page(root, "2026-12-22") == before


def test_coverage_folded_into_another_card_is_reachable():
    folded = '<div class="secondary-coverage"><h3 class="card-title"><a href="' + BACK + '">別記事</a></h3></div>'
    markup = "<head></head>" + card(item(STOP, "停止")).replace('  <div class="card-foot">', folded + '  <div class="card-foot">')
    result = annotate_page(markup, {BACK: "<aside>続報</aside>"}, daily=True)
    assert f'<span id="{story_anchor(BACK)}"></span><aside>続報</aside>' in result


def test_real_notta_pages_link_to_each_other(tmp_path):
    """The accepted example, on the published files."""
    threads = load_threads(ROOT)
    pair = [x for x in threads.links if "Notta" in threads.items[x.before]["title"] and x.before.day == "2026-12-22"
            and x.after.day == "2026-12-23"]
    assert len(pair) == 1
    for here, there in ((pair[0].before, pair[0].after), (pair[0].after, pair[0].before)):
        href = story_href(there, threads.items[there]["url"])
        assert f'href="{href}"' in page(ROOT, here.day)
        assert f'id="{href.split("#")[1]}"' in page(ROOT, there.day)


def test_published_files_match_the_records():
    assert annotate_news.main(["--check"]) == 0


def reading(**changes):
    sources = [{"id": "a", "publisher": "発表者", "title": "原文", "url": "https://example.com/p", "role": "primary",
                "access": "full_text"}]
    claim = {"id": "c", "statement": "苦情が減った。", "basis": "vendor_claim", "status": "matched", "conditions": ["一部"],
             "source_refs": [{"source_id": "a", "section": "結果", "supports": "減少率"}]}
    record = {"article_url": STOP, "question": "性能が上がった？", "publisher": "開発元", "shows": "苦情が減った",
              "limits": "品質は分からない", "next_step": "自社で比べる",
              "evidence": {"version": 1, "sources": sources, "claims": [claim]}}
    for source in sources:
        source.update(changes)
    claim["verification"] = {"checked_at": "2026-12-26", "method": "ai_document_review",
                             "fingerprint": claim_fingerprint(claim, sources)}
    return record


def test_reading_separates_a_link_from_a_checked_passage():
    assert validate_reading(reading()) == [] and primary_checked(reading())
    assert any("passage that was read" in e for e in validate_reading(reading(access="excerpt")))
    assert any("unread source" in e for e in validate_reading(reading(access="unavailable", access_note="503")))
    assert any("explain why" in e for e in validate_reading(reading(access="unavailable")))
    edited = reading()
    edited["evidence"]["claims"][0]["statement"] = "性能が上がった。"
    assert any("fingerprint" in e for e in validate_reading(edited))


def test_reading_is_folded_and_escaped():
    record = reading()
    record["limits"] = "<script>"
    text = render_reading(record)
    assert text.startswith("<details") and " open" not in text[:60] and "<script>" not in text


def test_reading_appears_once_on_its_own_card(tmp_path):
    root = site(tmp_path, {"2026-12-26": [item(STOP, "停止"), item(BACK, "再開")]}, readings=[reading()])
    assert annotate_news.main(["--root", str(root)]) == 0
    first, second = re.findall(r"<article.*?</article>", page(root, "2026-12-26"), re.S)
    assert first.count("number-reading") == 1 and "number-reading" not in second


def test_checked_readings_name_what_each_figure_cannot_show():
    readings = load_readings(ROOT)
    neon = next(r for k, r in readings.items() if "neon-vs" in k)
    cite = next(r for k, r in readings.items() if "credit-citations" in k)
    assert primary_checked(neon) and not primary_checked(cite)
    assert {c["basis"] for c in neon["evidence"]["claims"]} == {"vendor_claim"}
    assert {c["basis"] for c in cite["evidence"]["claims"]} == {"research_estimate"}
    assert "提出済みのプルリクエスト" in neon["shows"] and "数えた数ではありません" in cite["limits"]


def test_labelled_pairs_have_no_false_or_missing_links():
    """Pairs judged by reading the coverage. Unlabelled misses can still exist."""
    pairs = json.loads((ROOT / "tests/fixtures/story_thread_labels.json").read_text(encoding="utf-8"))
    direct = {(x.before, x.after) for x in load_threads(ROOT).links}
    ends = [(p, tuple(Node(p[k]["date"], canonical_url(p[k]["url"])) for k in "ab")) for p in pairs]
    assert [p for p, pair in ends if p["link"] and pair not in direct] == []
    assert [p for p, pair in ends if not p["link"] and (pair in direct or pair[::-1] in direct)] == []


def test_note_does_not_call_a_corrected_story_unchanged(tmp_path):
    root = site(tmp_path, {"2026-12-22": [dict(item(STOP, "停止"), correction_note="停止日を直しました。")],
                           "2026-12-23": [item(BACK, "再開")]},
                links=[link(("2026-12-22", STOP), ("2026-12-23", BACK))])
    assert annotate_news.main(["--root", str(root)]) == 0
    assert "上の本文は訂正後のもの" in page(root, "2026-12-22")
    assert "上の本文と新着・続報の表示は掲載時のまま" not in page(root, "2026-12-22")


def test_later_fact_is_marked_as_outside_the_editions(tmp_path):
    later = {"date": "2026-12-24", "text": "調査は続いています。", "publisher": "例の会社", "url": "https://example.com/n"}
    root = site(tmp_path, {"2026-12-22": [item(STOP, "停止")], "2026-12-23": [item(BACK, "再開")]},
                links=[link(("2026-12-22", STOP), ("2026-12-23", BACK), later=[later])])
    assert annotate_news.main(["--root", str(root)]) == 0
    for day in ("2026-12-22", "2026-12-23"):
        assert "日報の掲載後に確認したこと（2026年12月24日）　調査は続いています。" in page(root, day)
