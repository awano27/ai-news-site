"""Rising AI repositories: created recently, ranked by stars."""

import hashlib
import logging
import re
import time
from datetime import date, timedelta
from typing import List, Dict, Optional

from scripts.collectors.base import BaseCollector

logger = logging.getLogger(__name__)

GITHUB_API_SEARCH = "https://api.github.com/search/repositories"

# One request each. An unauthenticated client may search 10 times a minute.
AI_TOPICS = ["llm", "ai-agents", "mcp", "generative-ai", "machine-learning"]
MAX_AGE_DAYS = 30
MAX_REPOS = 8

# The page tells readers to clone these repositories. Leave out kits that remove
# safeguards or resell accounts.
_UNSAFE = re.compile(
    r"uncensor|jail-?break|abliterat|bypass|crack(?:ed|er)|resell|resale|account[ -]?(?:pool|shar|sell|generator)|shar(?:ed|ing) account|"
    r"破甲|破限|破解|越狱|越獄|绕过|繞過|解锁|解鎖|无审查|無審查|中转|中轉|转售|代充|倒卖|拼车|合租|号池|接码", re.I)


def _recommendable(repo: Dict) -> bool:
    """New repositories attract bought stars, so require an accountable owner and a real license."""
    description = repo.get("description")
    return ((repo.get("owner") or {}).get("type") == "Organization"
            and (repo.get("license") or {}).get("spdx_id") not in (None, "", "NOASSERTION")
            and isinstance(description, str) and bool(description.strip())
            and not _UNSAFE.search(repo["full_name"] + " " + description))


class GitHubTrendingCollector(BaseCollector):
    """Collect rising AI/ML repos from GitHub."""

    REQUEST_DELAY = 1.0

    @property
    def source_name(self) -> str:
        return "github_trending"

    def _search(self, query: str):
        return self.session.get(
            GITHUB_API_SEARCH,
            params={"q": query, "sort": "stars", "order": "desc", "per_page": 50},
            headers={"Accept": "application/vnd.github.v3+json"},
            timeout=15,
        )

    def collect(self, target_date: Optional[date] = None) -> List[Dict]:
        """Every candidate, best first. The caller drops recent listings, then keeps MAX_REPOS."""
        if target_date is None:
            target_date = date.today()

        all_repos = []
        waited = False

        since = (target_date - timedelta(days=MAX_AGE_DAYS)).isoformat()

        for topic in AI_TOPICS:
            query = f"topic:{topic} stars:>=50 created:>={since}"
            try:
                self._rate_limit()
                resp = self._search(query)
                if resp.status_code == 403 and not waited:
                    # Other programs on this address share the limit, which resets every minute.
                    waited = True
                    reset = resp.headers.get("Retry-After") or float(resp.headers.get("X-RateLimit-Reset", 0)) - time.time()
                    time.sleep(min(max(float(reset), 1), 60) + 1)
                    resp = self._search(query)
                if resp.status_code == 403:
                    logger.warning("[GitHub] Rate limited, skipping remaining queries")
                    break
                resp.raise_for_status()
                data = resp.json()

                for repo in data.get("items", []):
                    if repo.get("private") or repo.get("visibility", "public") != "public":
                        continue
                    if not _recommendable(repo):
                        continue
                    description = repo["description"]
                    repo_info = {
                        "name": repo["full_name"],
                        "tagline": description[:300],
                        # Also invalidate reuse when a later, untranslated part changes.
                        "description_digest": hashlib.sha256(description.encode()).hexdigest(),
                        "url": repo["html_url"],
                        "stars": repo["stargazers_count"],
                        "forks": repo["forks_count"],
                        "language": repo.get("language", ""),
                        "topics": repo.get("topics", []),
                        "created_at": repo.get("created_at", ""),
                        "updated_at": repo.get("updated_at", ""),
                        "source": "github_trending",
                        "open_issues": repo.get("open_issues_count", 0),
                        "license": repo["license"]["spdx_id"],
                    }
                    all_repos.append(repo_info)

            except Exception as e:
                logger.warning(f"[GitHub] Query failed: {e}")

        # Deduplicate by full_name
        seen = set()
        unique = []
        for repo in all_repos:
            if repo["name"] not in seen:
                seen.add(repo["name"])
                unique.append(repo)

        # Sort by stars
        unique.sort(key=lambda x: x["stars"], reverse=True)

        logger.info(f"[GitHub] Collected {len(unique)} rising AI repos")
        return unique
