"""Hugging Face Daily Papers collector: the papers that readers voted for."""

import logging
from datetime import date, datetime
from typing import Dict, List, Optional

from scripts.collectors.base import BaseCollector
from scripts.collectors.rss import _in_daily_window

logger = logging.getLogger(__name__)

DAILY_PAPERS_URL = "https://huggingface.co/api/daily_papers"
MIN_UPVOTES = 10
MAX_PAPERS = 5


class HFPapersCollector(BaseCollector):
    """Collect the most upvoted papers listed today or yesterday."""

    @property
    def source_name(self) -> str:
        return "hf_papers"

    def collect(self, target_date: Optional[date] = None) -> List[Dict]:
        if target_date is None:
            target_date = date.today()

        self._rate_limit()
        response = self.session.get(DAILY_PAPERS_URL, params={"limit": 50}, timeout=15)
        response.raise_for_status()

        papers = []
        for entry in response.json():
            try:
                paper = entry["paper"]
                # publishedAt is the arXiv date, often days before the listing.
                listed = datetime.fromisoformat(paper["submittedOnDailyAt"].replace("Z", "+00:00"))
                if paper["upvotes"] < MIN_UPVOTES or not _in_daily_window(listed, target_date):
                    continue
                abstract = " ".join(paper["summary"].split())
                row = self.create_tool_dict(
                    name=" ".join(paper["title"].split())[:200],
                    tagline=abstract,
                    official_url=f"https://arxiv.org/abs/{paper['id']}",
                    categories=["Research"],
                    source_rank=2,
                    source_votes=paper["upvotes"],
                    description=abstract,
                )
            except (KeyError, TypeError, AttributeError, ValueError) as error:
                logger.debug("[Papers] Skipped an incomplete entry: %s", type(error).__name__)
                continue
            # The model reads this label. Given "Hugging Face", it credits them with the paper.
            row["rss_source"] = "arXiv"
            row["published_at"] = listed.isoformat()
            papers.append(row)

        papers.sort(key=lambda row: row["source_votes"], reverse=True)
        logger.info("[Papers] Collected %d papers, keeping %d", len(papers), min(len(papers), MAX_PAPERS))
        return papers[:MAX_PAPERS]
