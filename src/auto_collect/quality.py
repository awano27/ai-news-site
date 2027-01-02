"""Conservative publication gates; heuristic fallbacks are never a full success."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from .model_facts import valid_model_facts

KANA = re.compile(r'[ぁ-ゖァ-ヺー]')
JAPANESE = re.compile(r'[ぁ-ゖァ-ヺー一-鿿]')
# Models sometimes splice an English tail onto a katakana head ("アgentに").
# Requiring Japanese or the end after the letters spares names glued to a
# word ("ツールyomiyasu-min"), which were a third of the published matches.
SPLICED_KATAKANA = re.compile(r'[ァ-ヺ][a-z]{2,}(?=[^\x00-\x7f]|$)')


def spliced_katakana(value: object) -> bool:
    return isinstance(value, str) and bool(SPLICED_KATAKANA.search(value))


def is_japanese_summary(value: object) -> bool:
    if not isinstance(value, str):
        return False
    text = re.sub(r'https?://\S+', '', value).strip()
    visible = re.sub(r'[\W_\d]', '', text)
    # Kana prevents a Chinese-only response passing on shared Han characters;
    # the ratio rejects an English paragraph with a decorative Japanese suffix.
    return (len(text) >= 12 and len(KANA.findall(text)) >= 3
            and len(JAPANESE.findall(text)) >= max(8, len(visible) * 0.25))


def valid_article_url(value: object) -> bool:
    if not isinstance(value, str) or re.search(r'[\s\x00-\x1f\x7f\\]', value):
        return False
    try:
        parts = urlsplit(value)
        _ = parts.port
        return parts.scheme in ('http', 'https') and bool(parts.hostname) and not parts.username and not parts.password
    except ValueError:
        return False


def article_source(article: dict) -> str:
    return str(article.get('source_attribution') or article.get('rss_source') or article.get('source') or '').strip()


def is_japanese(text):
    return bool(re.search(r'[\u3040-\u30ff\u3400-\u9fff]', str(text)))


# Repository and model listings are titled by their identifier ("owner/repo"),
# so they keep English titles. Match the listing sources exactly: a substring
# test also exempted narrative feeds such as the Hugging Face blog, whose
# English headlines then passed this gate but failed the report verifier.
LISTING_SOURCES = frozenset({'github trending', 'huggingface trending', 'github_trending', 'hf_trending'})


def narrative_title(item):
    return article_source(item).lower() not in LISTING_SOURCES


def verified_processing(article: dict) -> bool:
    if article.get('processing_status') == 'source_metrics' or 'model_metrics' in article:
        return valid_model_facts(article)
    return article.get('processing_status') in ('llm', 'source_japanese')


def article_errors(article) -> list[str]:
    """Per-article problems. Empty means the article may be published."""
    if not isinstance(article, dict):
        return ['invalid object']
    errors: list[str] = []
    if not valid_article_url(article.get('url')):
        errors.append('invalid URL')
    if not article_source(article):
        errors.append('missing source')
    if not str(article.get('title') or '').strip():
        errors.append('missing title')
    elif article.get('type') != 'x' and article.get('x_curated') is not True and narrative_title(article) and not is_japanese(article.get('title')):
        errors.append('Japanese headline missing')
    if not is_japanese_summary(article.get('summary')):
        errors.append('Japanese summary missing or invalid')
    if not verified_processing(article):
        errors.append('fallback or unverified processing')
    for reason in (article.get("copy_check") or {}).get("issues", []):
        errors.append(f"source check: {reason}")
    # News items omit ai_related. X posts (x_curated) must be judged, and a
    # successful summary that is not about AI is still unpublished.
    if article.get('x_curated') is True and article.get('processing_status') in ('llm', 'source_japanese'):
        related = article.get('ai_related')
        if related is False:
            errors.append('not AI-related')
        elif related is not True:
            errors.append('AI relevance judgement missing')
    return errors


def validate_articles(articles: list[dict], *, min_articles: int = 1, min_sources: int = 1) -> dict:
    errors: list[str] = []
    japanese = 0
    sources: set[str] = set()
    if not articles:
        errors.append('no articles')
    for i, article in enumerate(articles, 1):
        for err in article_errors(article):
            errors.append(f'article {i}: {err}')
        if isinstance(article, dict):
            source = article_source(article)
            if source:
                sources.add(source)
            if is_japanese_summary(article.get('summary')):
                japanese += 1
    if len(articles) < min_articles:
        errors.append(f'below minimum article count: {len(articles)} < {min_articles}')
    if len(sources) < min_sources:
        errors.append(f'below minimum source coverage: {len(sources)} < {min_sources}')
    return {'status': 'failed' if errors else 'passed',
            'article_count': len(articles), 'japanese_count': japanese,
            'sources': sorted(sources), 'errors': errors}


MAX_EXCLUDED_RATIO = 0.20
# Exclusions run at a steady ~15-30 items a day whatever the volume, so on a
# thin day (weekends: ~80 inputs instead of 110-180) the same count crosses
# 20% without anything being wrong. Below SMALL_DAY_INPUTS the ratio limit is
# relaxed; a provider-wide failure still excludes far more than this.
SMALL_DAY_INPUTS = 100
SMALL_DAY_MAX_EXCLUDED_RATIO = 0.30


def excluded_ratio_limit(total: int, max_excluded_ratio: float = MAX_EXCLUDED_RATIO) -> float:
    if total < SMALL_DAY_INPUTS:
        return max(max_excluded_ratio, SMALL_DAY_MAX_EXCLUDED_RATIO)
    return max_excluded_ratio


def filter_publishable(articles: list, *, min_articles: int = 1, min_sources: int = 1,
                       max_excluded_ratio: float = MAX_EXCLUDED_RATIO) -> tuple[list, dict]:
    """Drop unverified articles, then apply the day-level gate to what remains.

    A few bad summaries no longer fail the day. The day still fails when the
    kept set misses the article or source minimum, or when exclusions exceed
    max_excluded_ratio (the boundary itself is still publishable).

    Callers pass news and X posts in one list, already limited to the daily
    page's today/yesterday window. input_count, article_count, japanese_count,
    sources, the article and source minimums, and the exclusion ratio all use
    that combined set. Older items are omitted before this function and are
    not exclusions. There is no separate X budget.
    A kept X post counts toward the minimums and adds its source. A dropped
    post is listed in excluded with its reasons. excluded_item_count is not
    this list; that counter belongs to the daily normalizer.
    """
    kept: list = []
    excluded: list[dict] = []
    total = len(articles)
    for index, article in enumerate(articles, 1):
        errs = article_errors(article)
        if errs:
            excluded.append({
                'index': index,
                **({'private_input': True} if isinstance(article, dict)
                   and (article.get('x_curated') is True or article.get('type') == 'x') else {}),
                'title': article.get('title') if isinstance(article, dict) else None,
                'url': article.get('url') if isinstance(article, dict) else None,
                'errors': errs,
            })
        else:
            kept.append(article)
    quality = validate_articles(kept, min_articles=min_articles, min_sources=min_sources)
    # The ratio measures processing failures. Headline-only items never reach the
    # model, and HN rows carry a one-line excerpt of an arbitrary site, so neither
    # says whether the model works. Rejected ones still stay unpublished.
    def outside_ratio(article) -> bool:
        return isinstance(article, dict) and (
            article.get('processing_error') == 'source_context_missing' or article.get('source') == 'Hacker News')

    ineligible = sum(map(outside_ratio, articles))
    eligible = total - ineligible
    failed = sum(not outside_ratio(articles[row['index'] - 1]) for row in excluded)
    ratio = (failed / eligible) if eligible else 1.0
    limit = excluded_ratio_limit(eligible, max_excluded_ratio)
    if ratio > limit:
        quality['status'] = 'failed'
        quality['errors'].append(
            f'too many excluded articles: {failed}/{eligible} > {limit:.0%}')
    quality.update({
        'input_count': total,
        'ineligible_count': ineligible,
        'excluded_count': len(excluded),
        'excluded_ratio': round(ratio, 3),
        'max_excluded_ratio': limit,
        'excluded': excluded,
    })
    return kept, quality


def public_quality(quality: dict) -> dict:
    """Keep the reasons and counts public, without disclosing rejected bookmarks."""
    if 'excluded' not in quality:
        return dict(quality)
    excluded = []
    for row in quality['excluded']:
        try:
            host = (urlsplit(str(row.get('url') or '')).hostname or '').lower().rstrip('.')
        except ValueError:
            host = ''
        if row.get('private_input') or host in {'x.com', 'twitter.com'} or host.endswith(('.x.com', '.twitter.com')):
            row = {key: row[key] for key in ('index', 'errors') if key in row}
        excluded.append(row)
    return {**quality, 'excluded': excluded}


TRANSIENT_ERRORS = {
    'network_error', 'http_429', 'http_500', 'http_502', 'http_503', 'http_504',
    'wait_budget_exceeded',
}
_HARD_TOKENS = ('URL', 'missing title', 'invalid object', 'missing source')


def failure_reason(articles: list[dict], quality: dict) -> str:
    failed = [row for row in articles if isinstance(row, dict)
              and not verified_processing(row)
              and row.get('processing_error') != 'source_context_missing']
    blobs = list(quality.get('errors') or [])
    for row in quality.get('excluded') or []:
        blobs.extend(row.get('errors') or [])
    structural = any(any(token in error for token in _HARD_TOKENS) for error in blobs)
    # Minimum-count failures on a filtered day are the result of dropping
    # articles. They stay retryable when every drop was a transient provider error.
    if not quality.get('excluded_count'):
        structural = structural or any('minimum' in error for error in quality.get('errors') or [])
    if failed and not structural and all(row.get('processing_error') in TRANSIENT_ERRORS for row in failed):
        return 'transient_generation_failed'
    return 'japanese_quality_failed'
