"""Selection from Hugging Face Daily Papers. No network."""
from datetime import date
from types import SimpleNamespace

from src.auto_collect.collectors.hf_papers_collector import HFPapersCollector
from src.auto_collect.main import within_publication_window

DAY = date(2026, 12, 30)


def entry(paper_id, upvotes, listed="2026-12-29T00:00:00.000Z", **changes):
    return {"paper": {"id": paper_id, "title": f"Paper\n {paper_id}", "summary": f"We study\n{paper_id}.",
                      "ai_summary": "Generated text.", "upvotes": upvotes, "submittedOnDailyAt": listed,
                      "publishedAt": "2026-12-20T00:00:00.000Z", **changes}}


def collect(entries):
    collector = HFPapersCollector()
    collector.REQUEST_DELAY = 0
    collector.session = SimpleNamespace(get=lambda *args, **kwargs: SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: entries))
    return collector.collect(DAY)


def test_five_most_upvoted_papers_listed_in_the_daily_window():
    rows = collect([entry("a", 10), entry("b", 9), entry("c", 80, "2026-12-30T00:00:00.000Z"),
                    entry("stale", 500, "2026-12-28T00:00:00.000Z"), entry("undated", 500, None),
                    {"paper": {"id": "broken"}}, {}, entry("unrated", None),
                    entry("d", 40), entry("e", 30), entry("f", 20), entry("g", 11)])
    assert [row["links"]["official"].rsplit("/", 1)[1] for row in rows] == ["c", "d", "e", "f", "g"]


def test_a_paper_row_links_to_arxiv_and_carries_the_abstract():
    row, = collect([entry("2612.01234", 12)])
    assert row["links"]["official"] == "https://arxiv.org/abs/2612.01234"
    assert (row["name"], row["description"]) == ("Paper 2612.01234", "We study 2612.01234.")
    assert row["rss_source"] == "Hugging Face Papers"
    # The arXiv date is older than the window and would drop the row later.
    assert row["published_at"].startswith("2026-12-29") and within_publication_window(row, DAY)
