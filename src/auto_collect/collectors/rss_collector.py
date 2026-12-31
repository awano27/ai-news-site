"""RSS Feed auto-collector for AI news."""

import logging
import re
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from typing import List, Dict, Optional
from urllib.parse import urljoin, urlsplit

from scripts.collectors.rss import RSSCollector, _in_daily_window
from ..config import AI_TOPIC, EN_RSS_FEEDS
from .page_excerpt import excerpt, fill_excerpts, read_page, single_attempt_pages

logger = logging.getLogger(__name__)

MAX_SITEMAP_PAGES = 20
# Other organizations post to this blog under their own name.
_HF_GUEST = re.compile(r"https://huggingface\.co/blog/(?!huggingface/)([\w.-]+)/[\w.-]+")
_SITEMAP = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


class RSSAutoCollector(RSSCollector):
    """Extended RSS collector with additional feeds for auto-collection."""

    FEEDS = EN_RSS_FEEDS

    def _create_session(self):
        return single_attempt_pages(super()._create_session(), [feed["url"] for feed in self.FEEDS])

    def _fetch_feed(self, feed_config: Dict, target_date: date) -> List[Dict]:
        if feed_config.get("kind") == "sitemap":
            items = self._fetch_sitemap(feed_config, target_date)
        else:
            items = super()._fetch_feed(feed_config, target_date)
            for item in items:
                # Sakana AI publishes site-relative links.
                if item["links"]["official"].startswith("/"):
                    item["links"]["official"] = urljoin(feed_config["url"], item["links"]["official"])
            fill_excerpts(self.session, items, paragraphs=True)
            for item in items:
                guest = _HF_GUEST.match(item["links"]["official"])
                if guest and item.get("description"):
                    # Without this the model credits Hugging Face with the guest's work.
                    item["description"] = f"Guest post by {guest[1]}. {item['description']}"
        if feed_config.get("ai_filter"):
            # A publisher's own name says nothing about the topic of its post.
            own_name = re.compile(re.escape(feed_config["name"]), re.I)
            items = [item for item in items if AI_TOPIC.search(own_name.sub(
                " ", item["name"] + " " + (item.get("description") or item["tagline"])))]
        return items

    def _fetch_sitemap(self, feed_config: Dict, target_date: date) -> List[Dict]:
        """Open the recently changed pages. lastmod also moves when an old article is
        edited, so the date that counts is the one on the page."""
        self._rate_limit()
        response = self.session.get(feed_config["url"], timeout=30, headers={"Accept": "application/xml"})
        response.raise_for_status()
        entries = [(node.findtext(_SITEMAP + "lastmod") or "", (node.findtext(_SITEMAP + "loc") or "").strip())
                   for node in ET.fromstring(response.content)]
        # lastmod is in UTC, so allow one more day than the publication window.
        oldest = (target_date - timedelta(days=2)).isoformat()
        entries = [entry for entry in entries
                   if entry[0] >= oldest and urlsplit(entry[1]).path.startswith(feed_config["paths"])]

        items = []
        for _, url in sorted(entries, reverse=True)[:MAX_SITEMAP_PAGES]:
            self._rate_limit()
            page = read_page(self.session, url)
            title = page.meta.get("og:title", "") if page else ""
            published = self._parse_date(page.published) if title else None
            if not published or not _in_daily_window(published, target_date):
                continue
            text = excerpt(page, title, paragraphs=True)
            item = self.create_tool_dict(
                name=title[:200], tagline=text, official_url=url, categories=[feed_config["category"]],
                source_rank=feed_config["priority"], description=text)
            item["rss_source"] = feed_config["name"]
            item["published_at"] = published.isoformat()
            items.append(item)
        return items

    def collect(self, target_date: Optional[date] = None) -> List[Dict]:
        """Collect from the English RSS feeds.

        JP_RSS_FEEDS are left to JPCollector: it applies the JP_AI_KEYWORDS
        filter to GIGAZINE, and an unfiltered copy fetched here would survive
        dedup and publish non-AI articles.
        """
        if target_date is None:
            target_date = date.today()

        all_items = []

        for feed_config in self.FEEDS:
            try:
                items = self._fetch_feed(feed_config, target_date)
                all_items.extend(items)
                logger.info(f"[RSS] {feed_config['name']}: {len(items)} articles")
            except Exception as e:
                logger.warning(f"[RSS] Failed {feed_config['name']}: {e}")

        logger.info(f"[RSS] Total: {len(all_items)} articles")
        return all_items
