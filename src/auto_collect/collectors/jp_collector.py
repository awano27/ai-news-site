"""Japanese AI news collector (JP_RSS_FEEDS)."""

import logging
import re
from datetime import date
from typing import List, Dict, Optional

from ..config import JP_RSS_FEEDS, JP_AI_KEYWORDS
from .rss_collector import RSSAutoCollector

logger = logging.getLogger(__name__)

# "ai" must not match TailRemote or airport. Japanese text may touch the word on
# either side, so \b does not work here.
AI_KEYWORD = re.compile("|".join(
    rf"(?<![a-z]){re.escape(kw)}s?(?![a-z])" if kw.isascii() else re.escape(kw)
    for kw in JP_AI_KEYWORDS), re.I)


class JPCollector(RSSAutoCollector):
    """Collector for Japanese AI news sources."""

    FEEDS = JP_RSS_FEEDS

    @property
    def source_name(self) -> str:
        return "jp_news"

    def collect(self, target_date: Optional[date] = None) -> List[Dict]:
        """Collect AI-related Japanese news."""
        if target_date is None:
            target_date = date.today()

        all_items = []

        for feed_config in self.FEEDS:
            try:
                items = self._fetch_feed(feed_config, target_date)

                # Filter GIGAZINE by AI keywords
                if feed_config["name"] == "GIGAZINE":
                    items = [
                        item for item in items
                        if AI_KEYWORD.search(item.get("name", "") + " " + item.get("tagline", ""))
                    ]

                all_items.extend(items)
                logger.info(f"[JP] {feed_config['name']}: {len(items)} articles")
            except Exception as e:
                logger.warning(f"[JP] Failed {feed_config['name']}: {e}")

        logger.info(f"[JP] Total: {len(all_items)} articles")
        return all_items
