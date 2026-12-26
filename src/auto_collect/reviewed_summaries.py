"""Apply fixed, source-reviewed Japanese copy to explicitly listed article URLs.

This is editorial text, not a claim-evidence verification badge. Existing claim
bundles retain their wording and author-recorded fingerprints; builds must not
refresh or discard those records. No translation is invented for unlisted URLs.
The JSON registry is also consumed by the homepage builder.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .claim_evidence import safe_http_url
from .config import PROJECT_ROOT

REGISTRY_PATH = PROJECT_ROOT / "config" / "reviewed_news_summaries.json"
COPY_FIELDS = ("title", "tldr", "summary", "impact")
REVIEW_FIELDS = ("source_url", "source_date", "reviewed_at", "review_method")
INDIRECT_REVIEWS = ("ai_index_excerpt_review", "ai_related_coverage_review")


def normalize_source_url(value: str) -> str:
    """Ignore scheme/host case and one final slash; retain path/query/fragment."""
    if not isinstance(value, str) or not safe_http_url(value.strip()):
        return ""
    parts = urlsplit(value.strip())
    return urlunsplit((
        parts.scheme.lower(), parts.netloc.lower(), parts.path.removesuffix("/"),
        parts.query, parts.fragment,
    ))


def load_reviewed_summaries(path: Path = REGISTRY_PATH) -> dict:
    """Read the shared, versioned editorial registry once per report."""
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise ValueError("reviewed summaries: unsupported registry version")
    if not isinstance(payload.get("articles"), dict):
        raise ValueError("reviewed summaries: articles object required")
    summaries = {}
    for url, record in payload["articles"].items():
        canonical = normalize_source_url(url)
        if not canonical or canonical in summaries:
            raise ValueError("reviewed summaries: unsafe or duplicate source URL")
        fields = COPY_FIELDS + REVIEW_FIELDS + ("publisher",)
        if not isinstance(record, dict) or any(
            not isinstance(record.get(field), str) or not record[field].strip()
            for field in fields
        ):
            raise ValueError("reviewed summaries: nonempty copy and source metadata required")
        if canonical != normalize_source_url(record["source_url"]):
            raise ValueError("reviewed summaries: source URL must match its registry key")
        try:
            source_date = date.fromisoformat(record["source_date"])
            reviewed_at = date.fromisoformat(record["reviewed_at"])
            if (
                source_date.isoformat() != record["source_date"]
                or reviewed_at.isoformat() != record["reviewed_at"]
                or reviewed_at < source_date
            ):
                raise ValueError
        except ValueError as error:
            raise ValueError("reviewed summaries: valid source/review dates required") from error
        summaries[canonical] = record
        if "source_hash" in record and not re.fullmatch(r"[0-9a-f]{64}", str(record["source_hash"])):
            raise ValueError("reviewed summaries: invalid source fingerprint")
        if "source_hashes" in record:
            hashes = record["source_hashes"]
            if ("source_hash" in record or not isinstance(hashes, list) or not hashes
                    or any(not isinstance(h, str) or not re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes)
                    or len(set(hashes)) != len(hashes)):
                raise ValueError("reviewed summaries: invalid source fingerprints")
        for field in ("event", "previous_event"):
            if field in record and not re.fullmatch(r"[a-z0-9][a-z0-9-]{5,79}", str(record[field])):
                raise ValueError("reviewed summaries: invalid event key")
        if record.get("previous_event") or record.get("delta"):
            if (not record.get("event") or not record.get("previous_event") or not str(record.get("delta", "")).strip()
                    or record["event"] == record["previous_event"]):
                raise ValueError("reviewed summaries: a follow-up needs two distinct events and a change")
        if "verification_url" in record and not safe_http_url(record["verification_url"]):
            raise ValueError("reviewed summaries: invalid verification link")
        if "promotion_hold" in record and record["promotion_hold"] not in ("sponsored", "off_topic"):
            raise ValueError("reviewed summaries: invalid promotion hold")
    return summaries


def apply_reviewed_summary(item: dict, summaries: dict | None = None) -> dict:
    """Return enriched copy while leaving source data and evidence untouched."""
    result = dict(item)
    if item.get("claim_evidence") is not None:
        return result
    if summaries is None:
        summaries = load_reviewed_summaries()
    record = summaries.get(normalize_source_url(item.get("url", "")))
    check = item.get("copy_check") or {}
    # A legacy correction with only a URL can repair the retained archive, but
    # must never replace newly collected text. Some publishers vary the title
    # between two feeds, so permit each explicitly reviewed version.
    hashes = (record or {}).get("source_hashes", [(record or {}).get("source_hash")])
    if record and check.get("source_hash") and check["source_hash"] not in hashes:
        result.pop("reviewed_summary", None)
        return result
    held = result.get("integrity_status") == "pending_fact_check"
    # An excerpt can repeat one of the conflicting amounts. It cannot
    # establish which value is correct, even if it matches the source hash.
    if held and record and record["review_method"] != "ai_document_review":
        result.pop("reviewed_summary", None)
        return result
    if record is not None:
        result.update({field: record[field] for field in COPY_FIELDS})
        result["reviewed_summary"] = {field: record[field] for field in REVIEW_FIELDS}
        for field in ("event", "previous_event", "delta", "verification_url"):
            if record.get(field):
                result["reviewed_summary"][field] = record[field]
        if record.get("correction_note"):
            result["correction_note"] = record["correction_note"]
        if held or record.get("correction_note") or any(item.get(k) != record[k] for k in COPY_FIELDS):
            # A newly reviewed item can replace generated text even without
            # a public erratum. Its old metrics and advice were not reviewed.
            result.update(metrics=[], points=[], competitors=[], evidence={}, actionable="", evidence_label="")
            # Never carry amounts extracted from discarded prose into the new
            # text. Only a document review may clear an existing financial hold.
            from .content_integrity import apply_financial_integrity
            if held:
                result.update(integrity_status="corrected", integrity_warning="")
            result = apply_financial_integrity(dict(result, financial_claims=[]))
        if record.get("category"):
            result.update(category=record["category"], category_raw=record["category"])
    return result
