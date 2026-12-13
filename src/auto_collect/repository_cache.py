"""Short-lived translations of public GitHub descriptions on the dedicated PC."""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
import re
import time

import requests

from scripts.build_search_index import atomic_write, json_bytes
from .llm_provider import REPOSITORY_OPTIONS
from .quality import is_japanese_summary

logger = logging.getLogger(__name__)
MAX_AGE = 7 * 24 * 60 * 60
MAX_ROWS = 256
MAX_BYTES = 256 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}")
_ORIGIN = "http://127.0.0.1:11434"


def _hash(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def open_local_cache(provider, log_dir: Path):
    """Disable reuse unless the pinned loopback daemon confirms the selected model digest."""
    cfg = getattr(provider, "config", None)
    if (getattr(provider, "name", None) != "ollama" or not getattr(provider, "available", False)
            or getattr(cfg, "base_url", None) != _ORIGIN + "/v1" or not getattr(cfg, "model", None)):
        return None
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.get(_ORIGIN + "/api/tags", timeout=2, allow_redirects=False)
            if response.status_code != 200:
                return None
            matches = [row.get("digest") for row in response.json()["models"]
                       if row.get("name") == cfg.model]
        if len(matches) == 1 and isinstance(matches[0], str) and _DIGEST.fullmatch(matches[0]):
            return RepositoryCache(log_dir / "github_summaries.json", cfg.model, matches[0])
    except (requests.RequestException, AttributeError, KeyError, TypeError, ValueError, OSError, RecursionError):
        logger.warning("[GitHub] Summary reuse unavailable; continuing with fresh translations")
    return None


class RepositoryCache:
    """Only hashes, creation times and validated translations are persisted.

    A hit never renews the creation time. Only rows that passed the final
    publication checks are saved. A checksum detects accidental file edits.
    """

    def __init__(self, path: Path, model: str, digest: str, clock=time.time):
        self.path, self.clock = path, clock
        self.scope = _hash("github-v1", model, digest, REPOSITORY_OPTIONS)
        self.rows, self.pending = {}, {}
        self.changed = False
        if path.is_symlink() or path.parent.is_symlink():
            raise OSError("Unexpected summary cache link")
        if not path.exists():
            return
        if path.stat().st_size > MAX_BYTES:
            raise OSError("Summary cache too large")
        try:
            rows = json.loads(path.read_bytes())
            if not isinstance(rows, dict):
                raise ValueError
            self.rows = {key: row for key, row in rows.items() if self._valid(key, row)}
            self.changed = len(self.rows) != len(rows)
        except (ValueError, RecursionError):
            self.changed = True
            logger.warning("[GitHub] Ignoring unreadable translation data")

    def key(self, url: str, prompt: str, retry: str, description_digest: str) -> str:
        return _hash(self.scope, url, prompt, retry, description_digest)

    def _valid(self, key, row):
        if not _DIGEST.fullmatch(key) or not isinstance(row, dict) or row.keys() != {"created", "summary", "checksum"}:
            return False
        created, summary = row["created"], row["summary"]
        # Compare against bounds without converting a corrupt integer to a float.
        now = self.clock()
        return (type(created) is int and now - MAX_AGE < created <= now
                and isinstance(summary, str) and len(summary) <= 160 and is_japanese_summary(summary)
                and row["checksum"] == _hash(key, created, summary))

    def get(self, key: str) -> str | None:
        row = self.rows.get(key)
        return row["summary"] if self._valid(key, row) else None

    def put(self, key: str, summary: str, url: str):
        created = int(self.clock())
        self.pending[key] = (url, dict(created=created, summary=summary, checksum=_hash(key, created, summary)))

    def flush(self, accepted: list[dict]):
        try:
            kept = {(r["url"], r["summary"]) for r in accepted if r.get("processing_status") == "llm"}
            saved = {k: row for k, (url, row) in self.pending.items() if (url, row["summary"]) in kept}
            rows = {k: v for k, v in {**self.rows, **saved}.items() if self._valid(k, v)}
            if not self.changed and rows == self.rows and len(rows) <= MAX_ROWS:
                return
            newest = sorted(rows, key=lambda k: rows[k]["created"], reverse=True)[:MAX_ROWS]
            data = json_bytes({key: rows[key] for key in newest})
            if len(data) <= MAX_BYTES and not self.path.is_symlink() and not self.path.parent.is_symlink():
                atomic_write(self.path, data)
        except (OSError, ValueError, TypeError, KeyError):
            logger.warning("[GitHub] Could not save local translations")


def prune_local_cache(log_dir: Path):
    """The task can skip generation when an edition has already been published."""
    try:
        cache = RepositoryCache(log_dir / "github_summaries.json", "", "")
        cache.flush([])
    except (OSError, ValueError):
        logger.warning("[GitHub] Local translation cleanup unavailable")


if __name__ == "__main__":
    import argparse
    from .config import LOG_DIR

    parser = argparse.ArgumentParser(description="Remove expired local GitHub translations")
    parser.add_argument("--prune", action="store_true", required=True)
    parser.parse_args()
    prune_local_cache(LOG_DIR)
