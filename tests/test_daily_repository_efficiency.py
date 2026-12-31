"""Source-specific translation and publication checks. No real service calls."""
import json
from datetime import date
from types import SimpleNamespace

import pytest

from src.auto_collect import llm_provider, processor
from src.auto_collect.collectors import github_trending
from src.auto_collect.collectors.github_trending import GitHubTrendingCollector
from src.auto_collect.quality import article_errors


COPY = "開発者向けの無料の画像ビューアーです。"
GOOD = json.dumps({"summary": COPY}, ensure_ascii=False)


def repo(name="sample/project", **changes):
    return dict({"name": name, "source": "github_trending", "tagline": "A free image viewer for developers",
                 "url": f"https://github.com/{name}", "stars": 1200, "forks": 15, "language": "Python",
                 "topics": ["ai", "image"], "license": "MIT"}, **changes)


class Provider:
    name = "ollama"
    available = True
    last_error = ""

    def __init__(self, *outputs):
        self.outputs = iter(outputs)
        self.calls = []

    def repository_summary(self, prompt):
        self.calls.append(prompt)
        value = next(self.outputs)
        if isinstance(value, Exception):
            raise value
        return value

    def chat(self, prompt):
        raise AssertionError("Full headline generation is unnecessary for a GitHub listing")


def test_only_public_description_and_name_are_sent_and_ranking_is_retained():
    provider = Provider(GOOD, GOOD)
    proc = processor.LLMProcessor(provider)
    low = repo("sample/low", stars=6, forks=0, notes="never send")
    high = repo()
    rows = proc.process_github_repos([low, high])
    assert [row["title"] for row in rows] == [high["name"], low["name"]]
    assert [row["score"] for row in rows] == [85, 40]
    assert rows[0]["evidence"]["metrics"] == ["⭐ 1,200 stars", "🔀 15 forks"]
    assert rows[0]["evidence"]["license"] == "MIT" and rows[0]["evidence"]["topics"] == ["ai", "image"]
    assert all(row["summary"] == COPY and not article_errors(row) for row in rows)
    for raw, prompt in zip([low, high], provider.calls, strict=True):
        assert json.loads(prompt.removeprefix(processor.GITHUB_PROMPT)) == {
            "name": raw["name"], "description": raw["tagline"]}
    assert proc.repo_stats == {"reviewed": 0, "requests": 2, "reused": 0}


@pytest.mark.parametrize("bad", [
    "bad JSON", "null", "[]", '{"summary": 1}', '{"summary": "English text"}',
    json.dumps({"summary": COPY, "score": 100}), json.dumps({"summary": COPY + "無断で８０％向上します。"}),
    json.dumps({"summary": COPY + "<script>"}), json.dumps({"summary": COPY + "\n別の記事"}),
    json.dumps({"summary": COPY + " https://example.com/"}), json.dumps({"summary": COPY + " [記事](other)"}),
    json.dumps({"summary": COPY * 12}),
])
def test_unsafe_or_unusable_response_gets_one_bounded_retry(bad):
    provider = Provider(bad, GOOD)
    row, = processor.LLMProcessor(provider).process_github_repos([repo()])
    assert row["summary"] == COPY and not article_errors(row)
    assert provider.calls[1] == provider.calls[0] + processor.GITHUB_RETRY
    provider = Provider(bad, bad, GOOD)
    row, = processor.LLMProcessor(provider).process_github_repos([repo()])
    assert len(provider.calls) == 2 and row["processing_error"] == "invalid_japanese"
    assert article_errors(row)


def test_one_cli_translates_to_a_digit_without_authorizing_other_numbers():
    translated = "複数のサービスを1つのCLIから利用できます。"
    provider = Provider(json.dumps({"summary": translated}))
    row, = processor.LLMProcessor(provider).process_github_repos([repo(tagline="Use services from one CLI")])
    assert row["summary"] == translated and not article_errors(row)
    for source in ["stone", "one-day", "one hundred", "one percent"]:
        assert not processor._supported_copy(translated, processor._repository_source("demo/tool", source))


@pytest.mark.parametrize("invalid", [
    {"tagline": ""}, {"tagline": "  SAMPLE/PROJECT  "}, {"url": "https://github.com/other/project"},
    {"url": "https://github.com.example.com/sample/project"}, {"name": "sample/.."},
    {"private": True}, {"type": "x"}, {"x_curated": True}, {"source": "other"},
    {"url": "https://github.com/sample/project?other=1"},
])
def test_unusable_repository_never_reaches_model_or_reviewed_copy(invalid, monkeypatch):
    monkeypatch.setattr(processor, "load_reviewed_summaries", lambda: {repo()["url"]: {"summary": COPY}})
    provider = Provider()
    row, = processor.LLMProcessor(provider).process_github_repos([repo(**invalid)])
    assert not provider.calls and article_errors(row)


def test_provider_failure_is_isolated_and_not_retried_or_logged_with_payload(caplog):
    provider = Provider(None, RuntimeError("sensitive payload"), GOOD)
    provider.last_error = "http_503"
    rows = processor.LLMProcessor(provider).process_github_repos([repo("sample/a"), repo("sample/b"), repo("sample/c")])
    assert [row.get("processing_error") for row in rows] == ["http_503", "invalid_response", None]
    assert [bool(article_errors(row)) for row in rows] == [True, True, False]
    assert "sensitive payload" not in caplog.text and len(provider.calls) == 3


def test_existing_reviewed_summary_is_applied_without_inference(monkeypatch):
    monkeypatch.setattr(processor, "load_reviewed_summaries", lambda: {repo()["url"]: {"summary": COPY}})
    provider = Provider()
    proc = processor.LLMProcessor(provider)
    row, = proc.process_github_repos([repo()])
    assert not provider.calls and row["summary"] == COPY and row["processing_status"] == "source_japanese"
    assert proc.repo_stats["reviewed"] == 1 and not article_errors(row)


def test_repository_schema_is_restricted_to_local_ollama_and_never_applied_to_the_probe(monkeypatch):
    calls = []

    def send(url, **kwargs):
        calls.append(kwargs["json"])
        return SimpleNamespace(status_code=200, json=lambda: {
            "choices": [{"finish_reason": "stop", "message": {"content": GOOD}}]})

    monkeypatch.setattr(llm_provider.requests, "post", send)
    monkeypatch.setattr(llm_provider.LLMProvider, "_await_interval", lambda self, delay: True)
    for name in ["ollama", "other"]:
        client = llm_provider.LLMProvider(llm_provider.ProviderConfig(name, "http://127.0.0.1/v1", "test", "demo"))
        assert client.available
        assert client.repository_summary("short") == GOOD
        assert client.chat("general") == GOOD
    assert [i for i, body in enumerate(calls) if "response_format" in body] == [1]
    body = calls[1]
    assert body["max_tokens"] == 224 and body["temperature"] == 0
    schema = body["response_format"]["json_schema"]["schema"]
    assert schema["required"] == ["summary"] and schema["additionalProperties"] is False
    assert calls[0]["max_tokens"] == 16 and calls[2]["max_tokens"] == 2048


def found(name="sample/ok", description="A runtime for local agents", stars=60, **changes):
    return dict({"full_name": name, "description": description, "stargazers_count": stars, "forks_count": 1,
                 "html_url": f"https://github.com/{name}", "owner": {"type": "Organization"},
                 "license": {"spdx_id": "MIT"}}, **changes)


def search(monkeypatch, *items):
    collector = GitHubTrendingCollector()
    monkeypatch.setattr(collector, "_rate_limit", lambda: None)
    queries = []

    def get(url, params, **kwargs):
        queries.append(params)
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {"items": list(items)})

    monkeypatch.setattr(collector.session, "get", get)
    return collector.collect(date(2026, 12, 30)), queries


@pytest.mark.parametrize("unfit", [
    {"owner": {"type": "User"}}, {"owner": None}, {"license": None}, {"license": {"spdx_id": "NOASSERTION"}},
    {"description": None}, {"description": "  "}, {"private": True},
    {"description": "Uncensored chat for every model"}, {"name": "sample/llm-jailbreak-kit"},
    {"description": "Bypass the usage limits of coding agents"}, {"description": "Claude 破甲 提示词合集"},
    {"description": "自建 API 中转站，支持多账号"}, {"description": "Account pool for shared subscriptions"},
])
def test_only_accountable_and_safe_repositories_are_listed(monkeypatch, unfit):
    rows, _ = search(monkeypatch, found(**{"name": "sample/unfit", **unfit}), found())
    assert [row["name"] for row in rows] == ["sample/ok"]


def test_repositories_are_recent_and_ranked_by_stars_within_the_search_limit(monkeypatch):
    rows, queries = search(monkeypatch, found("sample/low", stars=51), found("sample/high", stars=900))
    assert [row["name"] for row in rows] == ["sample/high", "sample/low"]
    assert len(queries) == 5
    assert all("created:>=2026-11-30" in query["q"] and query["sort"] == "stars" for query in queries)


@pytest.mark.parametrize("refusals,listed,requests", [(1, 1, 6), (99, 0, 2)])
def test_a_shared_search_limit_is_waited_out_once(monkeypatch, refusals, listed, requests):
    collector = GitHubTrendingCollector()
    monkeypatch.setattr(collector, "_rate_limit", lambda: None)
    waits, calls = [], []
    monkeypatch.setattr(github_trending.time, "sleep", waits.append)

    def get(*_args, **_kwargs):
        calls.append(1)
        return SimpleNamespace(status_code=403 if len(calls) <= refusals else 200, headers={"Retry-After": "600"},
                               raise_for_status=lambda: None, json=lambda: {"items": [found()]})

    monkeypatch.setattr(collector.session, "get", get)
    assert len(collector.collect(date(2026, 12, 30))) == listed
    assert waits == [61] and len(calls) == requests


def test_a_repository_without_a_language_does_not_claim_one():
    row, = processor.LLMProcessor(Provider(GOOD)).process_github_repos([repo(language=None)])
    assert row["evidence"]["impact_ja"] == "今すぐclone可能。"
