"""Priority for the public daily timeline, independent of collector credentials."""
from datetime import date


EDITIONS = ("basic", "extended")


def should_publish(existing: dict | None, candidate: dict) -> bool:
    """Decide whether a named edition may replace an entire daily bundle.

    Once a day is published, the only automatic replacement is an upgrade
    from basic to extended. Legacy and unknown editions are protected, even
    if they contain no X posts. A later calendar day starts afresh.
    """
    if candidate.get("edition") not in EDITIONS:
        raise ValueError("a basic or extended candidate edition is required")
    candidate_date = date.fromisoformat(candidate["date"])
    if existing is None:
        return True
    existing_date = date.fromisoformat(existing["date"])
    if existing_date != candidate_date:
        return existing_date < candidate_date
    return existing.get("edition") == "basic" and candidate["edition"] == "extended"


def prefer_existing(existing: dict, candidate: dict) -> bool:
    """Never roll back a date.

    Sync can refresh the same edition but never downgrade extended to basic.
    Keep a same-day bundle with more X posts only when the candidate did
    not judge X itself. A missing vault yields no posts and must not erase
    curated ones. A candidate marked x_authoritative read bookmarks and ran
    the quality gate, so its smaller set replaces the previous bundle.
    """
    existing_date = date.fromisoformat(existing["date"])
    candidate_date = date.fromisoformat(candidate["date"])
    if existing_date != candidate_date:
        return existing_date > candidate_date
    if existing.get("edition") == "extended" and candidate.get("edition") == "basic":
        return True
    if candidate.get("x_authoritative") is True:
        return False
    existing_x = sum(item.get("type") == "x" for item in existing["items"])
    candidate_x = sum(item.get("type") == "x" for item in candidate["items"])
    return existing_x > candidate_x
