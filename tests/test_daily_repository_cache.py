"""Only synthetic descriptions in these tests. No daemon and no real summaries."""
import json
from types import SimpleNamespace

import pytest

from src.auto_collect import repository_cache as rc
from src.auto_collect import processor
from tests.test_daily_repository_efficiency import Provider, GOOD, COPY, repo


def test_cache_opt_in_rejects_nonlocal_modes(monkeypatch):
    from src.auto_collect import main
    import sys

    for args in (["--edition", "basic", "--provider", "llama_cpp"],
                 ["--edition", "extended", "--provider", "nvidia"], []):
        monkeypatch.setattr(sys, "argv", ["main", *args, "--reuse-repository-summaries"])
        with pytest.raises(SystemExit):
            main.parse_args()
    monkeypatch.setattr(sys, "argv", ["main", "--edition", "extended"])
    assert not main.parse_args().reuse_repository_summaries


def test_daily_run_persists_only_public_github_after_required_verification(monkeypatch, tmp_path):
    from src.auto_collect import main
    from tests.test_auto_collect_main import (
        StaticCollector, XAwareProvider, X_SUMMARY, bookmark, headline, install_deterministic_pipeline,
    )

    headlines = [headline("New voice tool", "https://example.org/voice", "Official"),
                 headline("New pricing model", "https://example.org/pricing", "Publication")]
    install_deterministic_pipeline(monkeypatch, tmp_path, headlines=headlines, github=[repo(notes="memo-private")])
    monkeypatch.setattr(main, "parse_args", lambda: SimpleNamespace(
        provider="ollama", edition="extended", force=True, reuse_repository_summaries=True))
    private = bookmark("AI model launch", "https://x.com/example/status/998", "AI model launch details", "lab")
    monkeypatch.setattr(main, "XBookmarksCollector", lambda: StaticCollector([private]))
    provider = XAwareProvider()
    provider.repository_summary = lambda prompt: GOOD
    monkeypatch.setattr(main, "make_provider", lambda name: provider)
    path = tmp_path / "logs/github_summaries.json"
    monkeypatch.setattr(rc, "open_local_cache", lambda *args: rc.RepositoryCache(path, "demo", "b" * 64))
    monkeypatch.setattr(main, "generate_html_report", lambda *args, **kwargs: tmp_path / "report.html")
    monkeypatch.setattr(main, "generate_daily_news", lambda *args, **kwargs: tmp_path / "news.html")

    def stop_check(command, **kwargs):
        if command[1].endswith("check_daily_publication.py"):
            raise RuntimeError("validation stopped")
    monkeypatch.setattr(main.subprocess, "run", stop_check)
    with pytest.raises(RuntimeError, match="validation stopped"):
        main.main()
    assert not path.exists()
    monkeypatch.setattr(main.subprocess, "run", lambda *args, **kwargs: None)
    main.main()
    stored = path.read_text(encoding="utf8")
    assert len(json.loads(stored)) == 1 and COPY in stored
    for token in ("memo-private", "example.org", "AI model launch", X_SUMMARY, private["url"], repo()["name"]):
        assert token not in stored


def test_shortened_text_only_reuses_when_the_full_description_matches(tmp_path, monkeypatch):
    from src.auto_collect.collectors.github_trending import GitHubTrendingCollector
    src = GitHubTrendingCollector()
    monkeypatch.setattr(src, "_rate_limit", lambda: None)
    base = dict(full_name="demo/tool", html_url="https://github.com/demo/tool", stargazers_count=11,
                forks_count=2, description="a" * 300 + "before",
                owner={"type": "Organization"}, license={"spdx_id": "MIT"})
    feed = SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {"items": [
        dict(base, full_name="demo/private", private=True), dict(base, full_name="demo/internal", visibility="internal"),
        base]})
    monkeypatch.setattr(src.session, "get", lambda *args, **kwargs: feed)
    first, = src.collect()
    base["description"] = "a" * 300 + "after"
    second, = src.collect()
    assert first["tagline"] == second["tagline"] and first["description_digest"] != second["description_digest"]
    path = tmp_path / "github_summaries.json"
    cache = rc.RepositoryCache(path, "demo", "c" * 64)
    rows = processor.LLMProcessor(Provider(GOOD), repository_cache=cache).process_github_repos([first])
    cache.flush(rows)
    proc = processor.LLMProcessor(Provider(GOOD, GOOD), repository_cache=rc.RepositoryCache(path, "demo", "c" * 64))
    proc.process_github_repos([first, second, dict(first, description_digest=None)])
    assert proc.repo_stats == {"reused": 1, "requests": 2, "reviewed": 0}


def test_expiry_pruning_works_without_provider_or_network(tmp_path, monkeypatch):
    path = tmp_path / "github_summaries.json"
    cache = rc.RepositoryCache(path, "demo", "a" * 64, lambda: 1700000000)
    rows = processor.LLMProcessor(Provider(GOOD), repository_cache=cache).process_github_repos([repo()])
    cache.flush(rows)
    assert len(json.loads(path.read_bytes())) == 1
    monkeypatch.setattr(rc.requests.Session, "get", lambda *a, **k: pytest.fail("prune should be offline"))
    rc.prune_local_cache(tmp_path)
    assert json.loads(path.read_bytes()) == {}


def test_lookup_never_forwards_daemon_queries_or_uses_an_unidentified_model(tmp_path, monkeypatch):
    provider = SimpleNamespace(name="ollama", available=True, config=SimpleNamespace(model="demo",
                               base_url="http://127.0.0.1:11434/v1"))
    calls = []
    answer = [{"name": "demo", "digest": "a" * 64}]

    def local(session, url, **kwargs):
        assert not session.trust_env
        assert url == "http://127.0.0.1:11434/api/tags"
        assert kwargs == {"timeout": 2, "allow_redirects": False}
        calls.append(1)
        return SimpleNamespace(status_code=200, json=lambda: {"models": answer})

    monkeypatch.setattr(rc.requests.Session, "get", local)
    assert rc.open_local_cache(provider, tmp_path) is not None
    for bad in [[], [None], [{"name": "demo", "digest": "invalid"}],
                [{"name": "other", "digest": "a" * 64}], answer * 2]:
        answer = bad
        assert rc.open_local_cache(provider, tmp_path) is None
    before = len(calls)
    for name in ["nvidia", "llama_cpp"]:
        provider.name = name
        assert rc.open_local_cache(provider, tmp_path) is None
    provider.name = "ollama"
    provider.config.base_url = "https://example.org/v1"
    assert rc.open_local_cache(provider, tmp_path) is None
    assert len(calls) == before and not list(tmp_path.iterdir())


def test_same_source_reuses_only_translation_and_invalidates_every_material_input(tmp_path, monkeypatch):
    path = tmp_path / "github_summaries.json"
    now = 1700000000

    def load(digest="a" * 64, model="demo"):
        return rc.RepositoryCache(path, model, digest, lambda: now)

    cache = load()
    raw = repo()
    result = processor.LLMProcessor(Provider(GOOD), repository_cache=cache).process_github_repos([raw])
    assert not path.exists()
    cache.flush(result)
    stored = path.read_text(encoding="utf8")
    assert COPY in stored and all(token not in stored for token in [raw["url"], raw["name"], raw["tagline"], "demo"])
    now += rc.MAX_AGE - 1
    cache = load()
    proc = processor.LLMProcessor(Provider(), repository_cache=cache)
    rows = proc.process_github_repos([repo(stars=17, forks=2)])
    assert rows[0]["summary"] == COPY and rows[0]["score"] == 40
    assert rows[0]["evidence"]["metrics"] == ["⭐ 17 stars", "🔀 2 forks"]
    assert proc.repo_stats == {"reviewed": 0, "requests": 0, "reused": 1}
    cache.flush(rows)
    assert path.read_text(encoding="utf8") == stored

    def must_generate(cache, source):
        proc = processor.LLMProcessor(Provider(GOOD), repository_cache=cache)
        assert proc.process_github_repos([source])[0]["summary"] == COPY
        assert proc.repo_stats["requests"] == 1

    must_generate(load(), repo(tagline="Different source"))
    must_generate(load(), repo("sample/renamed"))
    must_generate(load("b" * 64), raw)
    must_generate(load(model="other"), raw)
    for name in ["GITHUB_PROMPT", "GITHUB_RETRY"]:
        with monkeypatch.context() as m:
            m.setattr(processor, name, "change " + getattr(processor, name))
            must_generate(load(), raw)
    with monkeypatch.context() as m:
        m.setitem(rc.REPOSITORY_OPTIONS, "max_tokens", 128)
        must_generate(load(), raw)
    now += 1
    must_generate(cache, raw)
    cache = load()
    cache.flush([])
    assert json.loads(path.read_bytes()) == {}


def test_only_validated_public_listings_persist_and_editorial_copy_takes_priority(tmp_path, monkeypatch):
    path = tmp_path / "github_summaries.json"
    cache = rc.RepositoryCache(path, "demo", "b" * 64)
    provider = Provider(GOOD, GOOD, GOOD)
    rows = processor.LLMProcessor(provider, repository_cache=cache).process_github_repos([
        repo(), repo("sample/hold"), repo("sample/missing", source=None), repo("sample/private", private=True),
        repo("sample/notnews", type="x"), repo("sample/unlisted", source="other"),
    ])
    cache.flush(rows[:1])
    assert len(json.loads(path.read_bytes())) == 1
    assert len(provider.calls) == 2
    again = rc.RepositoryCache(path, "demo", "b" * 64)
    monkeypatch.setattr(processor, "load_reviewed_summaries", lambda: {repo()["url"]: {"summary": "編集者が確認した新しい日本語の原稿です。"}})
    proc = processor.LLMProcessor(Provider(), repository_cache=again)
    result = proc.process_github_repos([repo()])
    assert result[0]["summary"].startswith("編集者") and proc.repo_stats["reviewed"] == 1
    assert proc.repo_stats["reused"] == 0


@pytest.mark.parametrize("corrupt", ["invalid", "edited", "future", "overflow", "wrong_number", "oversize_row"])
def test_corrupt_invalid_or_unsupported_copy_is_regenerated(tmp_path, corrupt):
    path = tmp_path / "github_summaries.json"
    cache = rc.RepositoryCache(path, "demo", "f" * 64)
    rows = processor.LLMProcessor(Provider(GOOD), repository_cache=cache).process_github_repos([repo()])
    cache.flush(rows)
    data = json.loads(path.read_bytes())
    key, row = next(iter(data.items()))
    if corrupt == "edited":
        row["summary"] = "別のリポジトリについての日本語の説明です。"
    if corrupt in {"future", "overflow", "wrong_number", "oversize_row"}:
        if corrupt == "future":
            row["created"] += 86400
        elif corrupt == "overflow":
            row["created"] = 10**350
        else:
            row["summary"] = COPY + ("40倍です。" if corrupt == "wrong_number" else "追加" * 160)
        row["checksum"] = rc._hash(key, row["created"], row["summary"])
    path.write_text("bad JSON" if corrupt == "invalid" else json.dumps(data))
    fresh = rc.RepositoryCache(path, "demo", "f" * 64)
    proc = processor.LLMProcessor(Provider(GOOD), repository_cache=fresh)
    assert proc.process_github_repos([repo()])[0]["summary"] == COPY
    assert proc.repo_stats["requests"] == 1


def test_bounded_growth_and_failed_writes_keep_validated_data(tmp_path, monkeypatch):
    path = tmp_path / "github_summaries.json"
    monkeypatch.setattr(rc, "MAX_ROWS", 2)
    now = 1700000000
    cache = rc.RepositoryCache(path, "demo", "a" * 64, lambda: now)
    provider = Provider(GOOD, GOOD, GOOD)
    saved = []
    for i in range(3):
        now += 1
        saved.extend(processor.LLMProcessor(provider, repository_cache=cache).process_github_repos([repo(f"demo/tool{i}")]))
    cache.flush(saved)
    before = path.read_bytes()
    assert sorted(row["created"] for row in json.loads(before).values()) == [now - 1, now]
    def full(*args):
        raise OSError("simulated failure")
    monkeypatch.setattr(rc, "atomic_write", full)
    cache.flush(saved)
    assert path.read_bytes() == before
