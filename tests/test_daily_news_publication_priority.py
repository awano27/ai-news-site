import json
from datetime import date

import pytest

from scripts.sync_daily_search import sync_daily_search
from src.auto_collect import daily_news_page as page
from src.auto_collect.publication_priority import prefer_existing, should_publish
from tests.test_publish_daily_report import create_repo, git, run_publisher, REPORT_DATE


def report(day, x_count, **extra):
    payload = {"date": day, "items": [{"type": "x"}] * x_count}
    payload.update(extra)
    return payload


@pytest.mark.parametrize("existing,candidate,expected", [
    (report("2026-10-02", 15), report("2026-10-02", 0), True),
    (report("2026-10-02", 15), report("2026-10-03", 0), False),
    (report("2026-10-03", 0), report("2026-10-02", 15), True),
    (report("2026-10-02", 0), report("2026-10-02", 15), False),
])
def test_priority(existing, candidate, expected):
    assert prefer_existing(existing, candidate) is expected


@pytest.mark.parametrize("existing,edition,allowed", [
    (None, "basic", True),
    (report("2026-10-01", 25, edition="extended"), "basic", True),
    (report("2026-10-03", 0, edition="basic"), "extended", False),
    (report("2026-10-02", 0, edition="basic"), "basic", False),
    (report("2026-10-02", 0, edition="basic"), "extended", True),
    (report("2026-10-02", 0, edition="extended"), "basic", False),
    (report("2026-10-02", 0, edition="extended"), "extended", False),
    (report("2026-10-02", 0), "basic", False),
    (report("2026-10-02", 0), "extended", False),
    (report("2026-10-02", 0, edition="reviewed"), "extended", False),
])
def test_edition_priority_is_independent_of_x_count(existing, edition, allowed):
    candidate = report("2026-10-02", 0, edition=edition, x_authoritative=True)
    assert should_publish(existing, candidate) is allowed


def test_edition_priority_rejects_invalid_identity():
    with pytest.raises(ValueError):
        should_publish(None, report("2026-10-02", 0, edition="future"))
    with pytest.raises(ValueError):
        should_publish(report("bad day", 1), report("2026-10-02", 0, edition="basic"))


@pytest.mark.parametrize("old,new,keep", [
    ("extended", "basic", True),
    ("basic", "extended", False),
    ("basic", "basic", False),
    ("extended", "extended", False),
])
def test_sync_allows_corrections_but_not_downgrades_when_no_x(old, new, keep):
    existing = report("2026-10-12", 0, edition=old)
    candidate = report("2026-10-12", 0, edition=new, x_authoritative=True)
    assert prefer_existing(existing, candidate) is keep
    assert not prefer_existing(existing, dict(candidate, date="2026-10-13"))


def test_snapshot_and_search_preserve_extended_without_x_and_allow_same_edition_edits(tmp_path):
    daily = tmp_path / "daily-news/data.json"
    daily.parent.mkdir()
    snapshot = tmp_path / "public-pages/news/daily/2026-10-12.json"
    search = tmp_path / "public-pages/news/search_index.json"
    for edition, title, expected in [
        ("basic", "最初の見出し", "最初の見出し"),
        ("extended", "更新後の見出し", "更新後の見出し"),
        ("basic", "遅れた旧版", "更新後の見出し"),
        ("extended", "訂正した見出し", "訂正した見出し"),
    ]:
        data = report("2026-10-12", 0, edition=edition)
        data["items"] = [{"type": "news", "title": title, "url": "https://example.org/story"}]
        daily.write_text(json.dumps(data), encoding="utf-8")
        sync_daily_search(tmp_path)
        capture = json.loads(snapshot.read_text(encoding="utf-8"))
        assert capture["edition"] == ("basic" if expected == "最初の見出し" else "extended")
        assert capture["items"][0]["title"] == expected
        assert [row["title"] for row in json.loads(search.read_text(encoding="utf-8"))] == [expected]


def test_same_day_quality_filter_replaces_a_richer_x_bundle_and_a_missing_vault_does_not():
    richer = report("2026-10-12", 6)
    filtered = report("2026-10-12", 2, x_authoritative=True)
    missing_vault = report("2026-10-12", 0)
    assert prefer_existing(richer, filtered) is False
    assert prefer_existing(richer, missing_vault) is True
    # A newer published day still wins over an older authoritative candidate.
    assert prefer_existing(report("2026-10-13", 0), filtered) is True


def test_authoritative_x_filter_replaces_same_day_bundle(monkeypatch, tmp_path):
    monkeypatch.setattr(page, "DAILY_NEWS_DIR", tmp_path)
    monkeypatch.setattr(page, "ARCHIVE_DIR", tmp_path / "archive")
    day = date(2026, 10, 12)
    news = {
        "title": "新しいモデルを公開",
        "summary": "新しい言語モデルを公開しました。開発者は公式資料を確認できます。",
        "url": "https://example.com/news",
        "source": "Official",
        "processing_status": "llm",
    }
    raw = [
        {"name": "raw one", "url": "https://x.com/a/status/1"},
        {"name": "raw two", "url": "https://x.com/a/status/2"},
    ]
    stale_quality = {
        "status": "passed", "article_count": 1, "japanese_count": 1,
        "sources": ["Official"], "provider": "test", "model": "old",
    }
    page.generate_daily_news(day, [news], x_articles=raw, quality=stale_quality)
    kept = {
        "title": "新しいモデルの発表",
        "name": "raw one",
        "url": "https://x.com/a/status/1",
        "summary": "新しい言語モデルの発表を紹介しています。研究者は公式資料を確認できます。",
        "processing_status": "llm",
        "rss_source": "X (@a)",
        "ai_related": True,
    }
    judged = {
        "status": "passed", "article_count": 2, "japanese_count": 2,
        "sources": ["Official", "X (@a)"], "provider": "ollama", "model": "gemma",
    }
    page.generate_daily_news(day, [news], x_articles=[kept], quality=judged, x_authoritative=True)
    data = json.loads((tmp_path / "data.json").read_text(encoding="utf-8"))
    assert data["x_authoritative"] is True
    assert [item["url"] for item in data["items"] if item.get("type") == "x"] == ["https://x.com/a/status/1"]
    assert data["quality"]["article_count"] == len(data["items"])
    page.generate_daily_news(day, [news], x_articles=[], quality=judged)
    preserved = json.loads((tmp_path / "data.json").read_text(encoding="utf-8"))
    assert [item["url"] for item in preserved["items"] if item.get("type") == "x"] == ["https://x.com/a/status/1"]


def test_delayed_cloud_preserves_bundle_then_next_day_updates(monkeypatch, tmp_path):
    monkeypatch.setattr(page, "DAILY_NEWS_DIR", tmp_path)
    monkeypatch.setattr(page, "ARCHIVE_DIR", tmp_path / "archive")
    day = date(2026, 10, 2)
    page.generate_daily_news(day, [], x_articles=[{"name": "curated", "url": "https://x.com/example/status/1"}])
    paths = [tmp_path / "index.html", tmp_path / "data.json", tmp_path / "archive/2026-10-02.html"]
    before = [path.read_bytes() for path in paths]
    page.generate_daily_news(day, [])
    assert [path.read_bytes() for path in paths] == before
    page.generate_daily_news(date(2026, 10, 3), [])
    assert json.loads(paths[1].read_text(encoding="utf-8"))["date"] == "2026-10-03"
    assert paths[2].read_bytes() == before[2]


@pytest.mark.parametrize("local_x,remote_x,local_day,other_change", [
    (0, 15, REPORT_DATE.isoformat(), True),
    (15, 0, REPORT_DATE.isoformat(), True),
    (0, 15, "2026-07-19", True),
    (0, 15, REPORT_DATE.isoformat(), False),
])
def test_competing_push_preserves_priority_bundle(tmp_path, local_x, remote_x, local_day, other_change):
    repo, _ = create_repo(tmp_path)
    origin = tmp_path / "origin.git"
    writer = tmp_path / "writer"
    git(tmp_path, "init", "--bare", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "origin", "HEAD:main")
    git(tmp_path, "clone", "--branch", "main", str(origin), str(writer))
    git(writer, "config", "user.name", "Writer")
    git(writer, "config", "user.email", "writer@example.com")
    archive = f"daily-news/archive/{REPORT_DATE.isoformat()}.html"
    for target, label, day, count in [(writer, "remote", REPORT_DATE.isoformat(), remote_x), (repo, "local", local_day, local_x)]:
        (target / "daily-news/data.json").write_text(json.dumps(report(day, count)), encoding="utf-8")
        for path in ["daily-news/index.html", archive]:
            (target / path).write_text(label, encoding="utf-8")
    git(writer, "add", "daily-news")
    git(writer, "commit", "-m", "remote publication")
    git(writer, "push", "origin", "HEAD:main")
    # A losing timeline must not sneak through a partial update to the transport.
    if other_change:
        (repo / "input/day/0718.txt").write_text("other report", encoding="utf-8")
    result = run_publisher(repo, push=True)
    assert result.returncode == 0, result.stderr
    expected = "remote" if local_day == REPORT_DATE.isoformat() and remote_x > local_x else "local"
    if expected == "remote":
        assert "PUBLICATION_SUPERSEDED" in result.stdout
        assert git(origin, "rev-parse", "main").stdout == git(writer, "rev-parse", "HEAD").stdout
    for path in ["daily-news/index.html", archive]:
        assert git(tmp_path, "--git-dir", str(origin), "show", f"main:{path}").stdout == expected
    data = json.loads(git(tmp_path, "--git-dir", str(origin), "show", "main:daily-news/data.json").stdout)
    assert data == report(REPORT_DATE.isoformat(), remote_x) if expected == "remote" else data == report(local_day, local_x)
