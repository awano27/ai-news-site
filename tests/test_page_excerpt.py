"""Link-preview excerpts: which descriptions count, and what a failure leaves behind. Loopback only."""
import socket
import threading
import time
from datetime import date, datetime, timezone

import pytest
import requests

from src.auto_collect.collectors import hn_collector, page_excerpt
from src.auto_collect.collectors.hn_collector import HNAutoCollector
from src.auto_collect.collectors.jp_collector import JPCollector
from src.auto_collect.collectors.page_excerpt import MAX_BYTES, excerpt, fill_excerpts, read_page
from src.auto_collect.collectors.rss_collector import RSSAutoCollector
from src.auto_collect.config import EN_RSS_FEEDS
from src.auto_collect.processor import LLMProcessor

HF_FEED = next(feed["url"] for feed in EN_RSS_FEEDS if feed["name"] == "Hugging Face")
HF_MISSION = ("We’re on a journey to advance and democratize artificial intelligence "
              "through open source and open science.")
MISTRAL_SLOGAN = ("The most powerful AI platform for enterprises. Customize, fine-tune, and deploy AI "
                  "assistants, autonomous agents, and multimodal AI with open models.")
ANTHROPIC_SLOGAN = ("Anthropic is an AI safety and research company that's working to build reliable, "
                    "interpretable, and steerable AI systems.")
OPENING = "Each drafter guesses several upcoming tokens, and the large target model then checks all of them."


class Page:
    """A streamed response that records how much of the body was read."""

    def __init__(self, html="", *, status=200, headers=None):
        self.body, self.status, self.read = html.encode(), status, 0
        self.headers = {"Content-Type": "text/html; charset=utf-8", **(headers or {})}
        self.is_redirect = "Location" in self.headers

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(str(self.status))

    def iter_content(self, size):
        for start in range(0, len(self.body), size):
            self.read += size
            yield self.body[start:start + size]

    def close(self):
        pass


class Web:
    def __init__(self, pages):
        self.pages, self.urls = pages, []

    def get(self, url, **_kwargs):
        self.urls.append(url)
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return page


def described(text, body="", site=""):
    return Page(f'<html><head><meta property="og:site_name" content="{site}">'
                f'<meta property="og:description" content="{text}"></head><body>{body}</body></html>')


def row(title, url, body=""):
    return {"name": title, "tagline": body or title, "description": body, "links": {"official": url}}


@pytest.mark.parametrize("title,url,slogan", [
    ("The finest open source science agents", "https://huggingface.co/blog/adapters", HF_MISSION),
    ("NVIDIA Nemotron on laptops", "https://huggingface.co/blog/nvidia/nemotron",
     "A Blog post by NVIDIA Nemotron research and engineering on Hugging Face"),
    ("Mistral 5. Nano and Flash for enterprise agents", "https://mistral.ai/news/mistral-5/", MISTRAL_SLOGAN),
    ("Anthropic expands AI safety research", "https://www.anthropic.com/news/safety", ANTHROPIC_SLOGAN),
    ("Anthropic ignores training opt-out if your account is flagged for safety review",
     "https://web.archive.org/web/2026/https://www.anthropic.com/legal", ANTHROPIC_SLOGAN),
    ("Anthropic ignores the opt-out", "https://claude.com/legal", ANTHROPIC_SLOGAN),
    ("Fastboard adds offline mode", "https://web.archive.org/web/2026/https://fastboard.example/news",
     "Fastboard gives busy teams one shared place for every note, every task and every single decision."),
    ("SmolSwarm: learning to collaborate through self-distillation", "https://huggingface.co/blog/smolswarm", HF_MISSION),
    ("Rust support in the Linux kernel reaches a milestone", "https://lwn.example/a",
     "A reader-supported news site dedicated to producing the best coverage from within the Linux and free software communities."),
    ("Why we rewrote our Python inference server", "https://acme.example/a",
     "The Acme engineering blog. Notes on Python, distributed infrastructure and running a growing company."),
    ("Claude Code can now run in the browser", "https://techsite.example/a",
     "TechSite covers Claude, ChatGPT, Gemini and every other chatbot with reviews, tips and opinion."),
    ("Why Fastboard is a bad company", "https://rant.example/a",
     "Fastboard: The Terrible, Horrible, No Good, Very Bad Company - It's time to leave"),
    ("Show HN: Fastboard", "https://github.com/acme/fastboard",
     "Contribute to acme/fastboard development by creating an account on GitHub. https://fastboard.example/docs/start"),
])
def test_site_wide_descriptions_are_not_a_body(title, url, slogan):
    article = row(title, url)
    before = dict(article)
    fill_excerpts(Web({url: described(slogan)}), [article])
    assert article == before


@pytest.mark.parametrize("title,url,text", [
    ("OSS Scanner: Early results and updates", "https://www.anthropic.com/research/oss-scanner",
     "OSS Scanner is our free, opt-in tool for finding vulnerabilities in open-source projects and suggesting patches."),
    ("大規模言語モデルの推論を高速化", "https://sakana.ai/fast/",
     "文章を生成するときの推論を高速化する新しい手法を紹介します。小さなモデルが候補を先に作り、大きなモデルがまとめて確認することで、待ち時間を短くします。"),
])
def test_a_description_of_the_article_becomes_the_body(title, url, text):
    article = row(title, url)
    fill_excerpts(Web({url: described(text)}), [article], paragraphs=True)
    assert article["description"] == text and article["tagline"] == text[:200]


def test_a_description_that_only_repeats_the_headline_is_rejected():
    title = "A small drafter speeds up the largest language models on ordinary laptops and phones"
    page = read_page(Web({"https://lab.example/a": described(title + " | Lab")}), "https://lab.example/a")
    assert excerpt(page, title) == ""


def test_rows_with_a_body_are_not_requested():
    url = "https://lab.example/a"
    web = Web({})
    fill_excerpts(web, [row("Drafters", url, "A small model guesses the next tokens for a larger one.")])
    assert web.urls == []


@pytest.mark.parametrize("url", [
    "https://x.com/lab/status/1", "https://mobile.twitter.com/lab/status/1", "https://www.reddit.com/r/llm/1",
    "http://127.0.0.1/a", "http://127.1/a", "http://[::1]/a", "http://localhost:8080/a", "http://foo.localhost/a",
    "http://2130706433/a", "http://intranet/a", "http://router.local/a", "file:///etc/hosts", "ftp://lab.example/a",
])
def test_unreadable_addresses_are_refused_without_a_request(url):
    web = Web({})
    assert read_page(web, url) is None and web.urls == []


def test_a_redirect_cannot_reach_a_private_host():
    start = "https://lab.example/a"
    web = Web({start: Page(headers={"Location": "http://127.0.0.1/admin"})})
    assert read_page(web, start) is None and web.urls == [start]
    moved = Web({start: Page(headers={"Location": "/b"}), "https://lab.example/b": described(OPENING)})
    assert read_page(moved, start).meta["og:description"] == OPENING


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_a_public_name_that_resolves_to_this_machine_receives_nothing(monkeypatch, scheme):
    received = []
    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(5)

        def serve():
            connection, _ = server.accept()
            with connection:
                connection.settimeout(5)
                received.append(connection.recv(1024))
                connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 1\r\n\r\nx")

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        port = server.getsockname()[1]
        monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))])
        assert read_page(HNAutoCollector().session, f"{scheme}://lab.example:{port}/admin") is None
        thread.join(5)
    assert received == [b""]


def test_a_server_that_never_finishes_cannot_hold_the_run(monkeypatch):
    release = threading.Event()

    class Stalled:
        def get(self, _url, **_kwargs):
            release.wait(5)
            return Page()

    monkeypatch.setattr(page_excerpt, "TIMEOUT", 0.1)
    started = time.monotonic()
    page = read_page(Stalled(), "https://lab.example/a")
    elapsed = time.monotonic() - started
    release.set()
    assert page is None and elapsed < 2


@pytest.mark.parametrize("answer", [
    requests.ConnectionError("down"), Page("denied", status=403),
    Page('<meta name="description" content="' + OPENING + '">', headers={"Content-Type": "application/pdf"}),
    Page(headers={"Location": "https://lab.example/a"}),
])
def test_a_failed_fetch_leaves_the_row_held(answer):
    article = row("Drafters guess several tokens", "https://lab.example/a")
    before = dict(article)
    fill_excerpts(Web({"https://lab.example/a": answer}), [article], paragraphs=True)
    assert article == before
    assert LLMProcessor(NeverCalled())._process_one(article)["processing_error"] == "source_context_missing"


def test_only_a_bounded_part_of_a_large_page_is_read():
    page = Page("<html>" + "x" * (3 * MAX_BYTES))
    read_page(Web({"https://lab.example/a": page}), "https://lab.example/a")
    assert page.read < 2 * MAX_BYTES


class NeverCalled:
    available = True
    name = "test"

    def chat(self, prompt):
        raise AssertionError("a headline-only row must not reach the model")


ARTICLE = f"""<main><p>Back to Articles
  <h1>Faster drafters</h1><p>Jane Doe, Software Engineer, and John Roe, Visiting Researcher, Example Research</p>
  <nav><p>Browse every other article that this large and busy site has ever published.</p></nav>
  <p>{OPENING}<p>We trained two drafters and measured them on laptops and on phones with the same prompts.</p>
  <p>This third paragraph is long enough to count, but two of them are already enough.</p></main>"""


def test_feed_rows_can_use_the_opening_paragraphs():
    url = "https://huggingface.co/blog/drafters"
    feed = Page(f"<rss><channel><item><title>Faster drafters</title><link>{url}</link>"
                "<pubDate>Mon, 21 Dec 2026 18:12:39 GMT</pubDate></item></channel></rss>")
    feed.content = feed.body
    collector = RSSAutoCollector()
    collector.REQUEST_DELAY = 0
    collector.session = Web({HF_FEED: feed, url: described(HF_MISSION, ARTICLE)})
    article, = collector.collect(date(2026, 12, 22))
    assert article["description"] == (
        OPENING + " We trained two drafters and measured them on laptops and on phones with the same prompts.")


def test_a_guest_post_names_the_organization_that_wrote_it():
    base = "https://huggingface.co/blog/"
    paths = ("acme-labs/drafters", "drafters", "huggingface/drafters")
    feed = Page("<rss><channel>" + "".join(
        f"<item><title>Faster drafters</title><link>{base}{path}</link>"
        "<pubDate>Mon, 21 Dec 2026 18:12:39 GMT</pubDate></item>" for path in paths) + "</channel></rss>")
    feed.content = feed.body
    collector = RSSAutoCollector()
    collector.REQUEST_DELAY = 0
    collector.session = Web({HF_FEED: feed, **{base + path: described(HF_MISSION, ARTICLE) for path in paths}})
    guest, own, team = (row["description"] for row in collector.collect(date(2026, 12, 22)))
    assert guest == "Guest post by acme-labs. " + own and own == team and own.startswith(OPENING)


def test_hn_rows_use_metadata_only_and_are_labelled(monkeypatch):
    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 21, 21, tzinfo=timezone.utc)

    monkeypatch.setattr(hn_collector, "datetime", Now)
    posted = Now(2026, 12, 21, 18, tzinfo=timezone.utc).timestamp()
    description = ("Small drafters let an LLM answer sooner on a laptop. We explain how the guesses are checked "
                   "and what they cost.")

    def story(url):
        answer = Page()
        answer.json = lambda: {"title": "Faster LLM drafters", "url": url, "score": 90, "time": posted}
        return answer

    listing = Page()
    listing.json = lambda: [1, 2]
    collector = HNAutoCollector()
    collector.REQUEST_DELAY = 0
    collector.session = Web({
        hn_collector.TOP_STORIES_URL: listing,
        hn_collector.ITEM_URL.format(id=1): story("https://lab.example/slogan"),
        hn_collector.ITEM_URL.format(id=2): story("https://lab.example/good"),
        "https://lab.example/slogan": described(HF_MISSION, ARTICLE),
        "https://lab.example/good": described(description),
    })
    held, filled = collector.collect(date(2026, 12, 22))
    assert filled["description"] == description
    result = LLMProcessor(NeverCalled())._process_one(held)
    assert result["processing_error"] == "source_context_missing"
    assert result["source"] == "Hacker News"


@pytest.mark.parametrize("collector,retried", [
    (RSSAutoCollector, EN_RSS_FEEDS[0]["url"]), (JPCollector, JPCollector.FEEDS[0]["url"]),
    (HNAutoCollector, hn_collector.TOP_STORIES_URL),
])
def test_article_hosts_get_one_attempt_while_our_feeds_keep_their_retries(collector, retried):
    session = collector().session
    assert session.get_adapter(retried).max_retries.total == 3
    assert session.get_adapter("https://lab.example/a").max_retries.total == 0
