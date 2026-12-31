"""Fill rows that arrive without a body from the publisher's own page.

This reads link-preview metadata with one bounded GET per row. Many sites return
the same slogan for every page, so a description counts only when it is about
the article.
"""

import logging
import re
import threading
import time
from contextlib import closing
from html.parser import HTMLParser
from ipaddress import ip_address
from typing import Dict, List, Optional
from urllib.parse import urljoin, urlsplit

from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

from ..quality import valid_article_url

logger = logging.getLogger(__name__)

TIMEOUT = 10
MAX_BYTES = 1_000_000
MAX_REDIRECTS = 3
MIN_BODY = 40
MIN_EXCERPT = 60
# Any site can be linked from HN. A shorter tagline does not say what happened.
MIN_LINKED_EXCERPT = 100

_PUBLIC_HOST = re.compile(r"(?:[\w-]+\.)+(?!local|internal)[a-z][a-z0-9-]*[a-z0-9]")
_NO_METADATA = ("x.com", "twitter.com", "reddit.com")
_BOILERPLATE = re.compile(
    r"https?://\S+|Contribute to \S+ development by creating an account on GitHub\.?"
    r"|A Blog post by .+? on Hugging Face", re.I)
_PUBLISHED = re.compile(r'"datePublished"\s*:\s*"([^"]+)"')
_SENTENCE = re.compile(r"""[.!?:。！？][)"'”’」』]*$""")

_CONTENT = {"article", "main"}
_SKIPPED = {"script", "style", "nav", "aside", "footer", "form", "figure", "button", "svg"}
_BLOCKS = _CONTENT | {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "pre", "table",
                      "section", "blockquote", "header", "footer", "nav", "aside", "figure", "form"}


def _words(text: str) -> set:
    latin = {word.removesuffix("s") for word in re.findall(r"[a-z0-9]+", text.casefold())
             if not word.isdigit() and (len(word) > 2 or re.search(r"\d", word))}
    return latin | set(re.findall(r"[ァ-ヺー]{2,}|[一-鿿]{2,}", text))


# Stop words, then the vocabulary that company slogans share with AI headlines,
# then vendors, whose slogans name them on every domain they own.
_COMMON = _words("""
    the and for from with that this these those into what when where which who why how are was were been
    has have had will would can could should may might not but you your our their its they them his her
    all any more most than then there here about over under after before between out off just now only
    also very through across without while every one two new first get gets use used uses using make makes made making let via per show
    introducing introduces announcing announces announced launches launch released release update updates
    artificial intelligence model models data open source science scientific research researcher safety
    safe system systems reliable company platform enterprise enterprises agent agents assistant assistants
    autonomous powerful build builds building built deploy customize tool tools developer developers world
    people future technology technologies learn learning machine language blog post news article team
    anthropic openai google microsoft meta nvidia mistral
    発表 公開 開発 研究 提供 開始 技術 企業 人工知能 サービス モデル システム ニュース ブログ
""")


class _Page(HTMLParser):
    def __init__(self, url: str, html: str):
        super().__init__()
        # An archive copy carries the original address inside its own.
        self.hosts = " ".join(re.findall(r"https?://([^/]+)", url))
        self.meta: Dict[str, str] = {}
        self.paragraphs: List[str] = []
        self._content = self._skipped = 0
        self._text: Optional[List[str]] = None
        self.feed(html)
        found = _PUBLISHED.search(html)
        self.published = self.meta.get("article:published_time") or (found[1] if found else "")

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            values = dict(attrs)
            key = values.get("property") or values.get("name")
            if key and values.get("content"):
                self.meta.setdefault(key.lower(), " ".join(values["content"].split()))
        if tag in _BLOCKS:
            self._end_paragraph()
        self._content += tag in _CONTENT
        self._skipped += tag in _SKIPPED
        if tag == "p" and self._content and not self._skipped:
            self._text = []

    def handle_endtag(self, tag):
        if tag in _BLOCKS:
            self._end_paragraph()
        self._content = max(0, self._content - (tag in _CONTENT))
        self._skipped = max(0, self._skipped - (tag in _SKIPPED))

    def handle_data(self, data):
        if self._text is not None and not self._skipped:
            self._text.append(data)

    def _end_paragraph(self):
        text = " ".join("".join(self._text or []).split())
        self._text = None
        # Bylines and labels are paragraphs too, but they are not sentences.
        if len(text) >= MIN_EXCERPT and _SENTENCE.search(text):
            self.paragraphs.append(text)


class _PublicPeer:
    """Drop a connection to a private address before any request byte is sent.

    Checking the connected socket, not the name, leaves DNS no chance to change its answer.
    """

    def _new_conn(self):
        sock = super()._new_conn()
        peer = ip_address(sock.getpeername()[0])
        if not (getattr(peer, "ipv4_mapped", None) or peer).is_global:
            sock.close()
            raise OSError(f"{self.host} resolves to a private address")
        return sock


class _PublicHTTPPool(HTTPConnectionPool):
    ConnectionCls = type("_PublicHTTP", (_PublicPeer, HTTPConnection), {})


class _PublicHTTPSPool(HTTPSConnectionPool):
    ConnectionCls = type("_PublicHTTPS", (_PublicPeer, HTTPSConnection), {})


class _PublicAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"http": _PublicHTTPPool, "https": _PublicHTTPSPool}


def single_attempt_pages(session, retried_urls):
    """Retry only our own feeds and APIs. An arbitrary article host gets one attempt and must be public."""
    for url in retried_urls:
        session.mount(url, session.get_adapter(url))
    for scheme in ("http://", "https://"):
        session.mount(scheme, _PublicAdapter())
    return session


def _readable(url: str) -> bool:
    if not valid_article_url(url):
        return False
    host = urlsplit(url).hostname
    return bool(_PUBLIC_HOST.fullmatch(host)) and not any(
        host == domain or host.endswith("." + domain) for domain in _NO_METADATA)


def read_page(session, url: str) -> Optional[_Page]:
    """The parsed page, or None. It never raises because an excerpt is optional.

    Socket timeouts restart with every byte, so a server that trickles its answer
    is abandoned on a daemon thread instead.
    """
    result: List[Optional[_Page]] = []
    worker = threading.Thread(target=lambda: result.append(_fetch(session, url)), daemon=True)
    worker.start()
    worker.join(2 * TIMEOUT)
    return result[0] if result else None


def _fetch(session, url: str) -> Optional[_Page]:
    deadline = time.monotonic() + TIMEOUT
    try:
        # Follow redirects here so that every hop passes the host check.
        for _ in range(MAX_REDIRECTS + 1):
            if not _readable(url):
                return None
            with closing(session.get(url, timeout=TIMEOUT, stream=True, allow_redirects=False,
                                     headers={"Accept": "text/html,application/xhtml+xml"})) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers["Location"])
                    continue
                response.raise_for_status()
                content_type = response.headers.get("Content-Type", "")
                if "html" not in content_type.lower():
                    return None
                body = b""
                for chunk in response.iter_content(65536):
                    body += chunk
                    if len(body) >= MAX_BYTES or time.monotonic() > deadline:
                        break
            charset = re.search(r"charset=[\"']?([\w-]+)", content_type + body[:2048].decode("latin-1"), re.I)
            return _Page(url, body[:MAX_BYTES].decode(charset[1] if charset else "utf-8", "replace"))
    except Exception as error:
        logger.debug("[Excerpt] %s: %s", url, type(error).__name__)
    return None


def _about(text: str, title: str, page: _Page) -> bool:
    site = f"{page.hosts} {page.meta.get('og:site_name', '')}".casefold()
    distinctive = {word for word in _words(title) - _COMMON if word not in site}
    words = _words(text)
    shared = sum(word in words if word.isascii() else word in text for word in distinctive)
    # A slogan names the site's field, so one shared word proves nothing.
    return shared >= min(2, max(1, len(distinctive)))


def excerpt(page: _Page, title: str, *, paragraphs: bool = False) -> str:
    """The publisher's description of this article, or "" when the page has none."""
    minimum = MIN_EXCERPT if paragraphs else MIN_LINKED_EXCERPT
    for key in ("og:description", "description", "twitter:description"):
        text = " ".join(_BOILERPLATE.sub(" ", page.meta.get(key, "")).split())
        if len(text.replace(title, "")) >= minimum and _about(text, title, page):
            return text
    return " ".join(page.paragraphs[:2]) if paragraphs else ""


def fill_excerpts(session, rows: List[Dict], *, paragraphs: bool = False) -> None:
    """`paragraphs` also accepts the opening of the article. Use it for configured feeds only."""
    for row in rows:
        title = " ".join(row["name"].split())
        body = " ".join((row.get("description") or row.get("tagline") or "").split())
        if len(body) >= MIN_BODY and body.casefold() != title.casefold():
            continue
        page = read_page(session, row["links"]["official"])
        text = excerpt(page, title, paragraphs=paragraphs) if page else ""
        if text:
            row.update(tagline=text[:200], description=text[:2000])
