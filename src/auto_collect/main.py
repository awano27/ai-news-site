#!/usr/bin/env python3
"""
Daily AI News Auto-Collector (Enhanced)
Collects from RSS, HN, JP news, GitHub Trending, HuggingFace, Funding/M&A.
Processes with an LLM (local Ollama or runner-local llama.cpp)
for summarization + evidence extraction.
Outputs multi-section report to input/day/MMDD.txt.
"""

import argparse
import logging
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from time import perf_counter
from typing import List, Dict

from .config import PROJECT_ROOT, INPUT_DAY_DIR, LOG_DIR
from .collectors import RSSAutoCollector, HNAutoCollector, JPCollector, XBookmarksCollector
from .collectors.github_trending import GitHubTrendingCollector, MAX_REPOS
from .collectors.benchmark_collector import BenchmarkCollector
from .collectors.funding_collector import FundingCollector
from .collectors.hf_papers_collector import HFPapersCollector
from .collectors import model_watch
from .llm_provider import make_provider
from .processor import LLMProcessor
from .formatter import DayFileFormatter
from .html_report import generate_html_report
from .daily_news_page import generate_daily_news, log_publication_window_drops, within_publication_window
from . import dedup as dedup_mod
from .quality import filter_publishable, failure_reason
from .editions import basic_candidates, edition_day, inherited_headlines, read_edition
from .editorial import curate, load_history
from .reviewed_summaries import apply_reviewed_summary, load_reviewed_summaries
from .publication_priority import EDITIONS, should_publish
from scripts.build_search_index import canonical_url


def setup_logging():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    today = date.today().strftime("%Y%m%d")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        handlers=[
            logging.FileHandler(LOG_DIR / f"{today}.log", encoding="utf-8"),
            logging.StreamHandler(),
        ]
    )


def deduplicate(articles: List[Dict]) -> List[Dict]:
    """Delegate to the canonical-URL + fuzzy-title dedup module."""
    return dedup_mod.deduplicate(articles)


def parse_args():
    p = argparse.ArgumentParser(description="AI Daily News auto-collector")
    p.add_argument(
        "--provider",
        choices=["ollama", "nvidia", "llama_cpp"],
        default="ollama",
        help="LLM provider for summarization (default: ollama / local)",
    )
    p.add_argument(
        "--force",
        action="store_true",
        help="Regenerate even if today's output already exists",
    )
    p.add_argument("--edition", choices=EDITIONS)
    p.add_argument("--date", type=date.fromisoformat, help="Stop if the intended JST day has changed")
    p.add_argument("--quality-only", action="store_true", help="Test basic inference without rendering or publishing")
    p.add_argument("--reuse-repository-summaries", action="store_true",
                   help="Reuse verified public repository translations on this local Ollama checkout")
    args = p.parse_args()
    if (args.provider == "llama_cpp") != (args.edition == "basic"):
        p.error("The basic edition runs exclusively on the runner-local llama_cpp provider")
    if args.quality_only and args.edition != "basic":
        p.error("--quality-only is for basic edition previews")
    if args.reuse_repository_summaries and (args.edition != "extended" or args.provider != "ollama"):
        p.error("--reuse-repository-summaries requires the local Ollama extended edition")
    return args


def build_processor(provider_name: str) -> LLMProcessor:
    provider = make_provider(provider_name)
    if not provider.available:
        logging.getLogger("auto_collect").warning(
            "[Main] %s provider unavailable; publication will be held",
            provider_name,
        )
    return LLMProcessor(provider=provider)


def _quality_log(today: date, payload: dict) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    (LOG_DIR / f"daily_quality_{today.isoformat()}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def collect_public_sources(today: date, *, basic: bool):
    """Overlap the paced HN API with independent public feeds. Preserve merge order."""
    logger = logging.getLogger("auto_collect")

    def collect(collector, name):
        start = perf_counter()
        try:
            rows = collector().collect(today)
        except Exception as error:
            logger.error("[Main] %s failed: %s", name, type(error).__name__)
            rows = []
        logger.info("[Collection] %s seconds=%.2f inputs=%d", name, perf_counter() - start, len(rows))
        return rows

    if basic:
        return collect(RSSAutoCollector, "RSS") + collect(JPCollector, "JP"), [], [], []

    # Only HN uses hacker-news.firebaseio.com. Its requests remain sequential
    # with their original rate limit. No vault or model operation runs here.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="hn") as pool:
        hn = pool.submit(collect, HNAutoCollector, "HN")
        rss = collect(RSSAutoCollector, "RSS")
        jp = collect(JPCollector, "JP")
        papers = collect(HFPapersCollector, "Papers")
        github = collect(GitHubTrendingCollector, "GitHub")
        models = collect(BenchmarkCollector, "Benchmark")
        funding = collect(FundingCollector, "Funding")
        return rss + hn.result() + jp + papers, github, models, funding


def main():
    args = parse_args()
    setup_logging()
    logger = logging.getLogger("auto_collect")

    edition = getattr(args, "edition", None)
    basic = edition == "basic"
    preview = getattr(args, "quality_only", False)
    today = edition_day() if edition else date.today()
    if getattr(args, "date", None) and args.date != today:
        raise SystemExit("Publication date changed before collection")
    inherited = []
    if edition and not preview:
        existing = read_edition(PROJECT_ROOT)
        if not should_publish(existing, {"date": today.isoformat(), "edition": edition}):
            print(f"PUBLICATION_SUPERSEDED: no eligible {edition} update for {today}")
            return
        if edition == "extended":
            inherited = inherited_headlines(existing, today)
    mmdd = today.strftime("%m%d")
    output_path = INPUT_DAY_DIR / f"{mmdd}.txt"

    if output_path.exists() and not args.force and not edition:
        logger.info(f"[Main] {output_path} already exists, skipping (use --force to override)")
        return

    logger.info(f"[Main] Starting enhanced auto-collection for {today} (provider={args.provider})")
    started = last_stage = perf_counter()

    def timing(stage, **counts):
        nonlocal last_stage
        now = perf_counter()
        # Keep performance data in the run log. Never include prompts, identifiers or post text.
        logger.info("[Timing] %s seconds=%.2f total_seconds=%.2f %s", stage, now - last_stage,
                    now - started, " ".join(f"{key}={value}" for key, value in counts.items()))
        last_stage = now

    articles, github_raw, benchmark_raw, funding_raw = collect_public_sources(today, basic=basic)

    # X bookmarks (Obsidian vault). Summarized and judged with the news provider below.
    # x_authoritative means this run read bookmarks and can filter them. A missing
    # vault or a collector error is not authoritative, so a same-day bundle that
    # already has X posts is kept. An empty window is also not authoritative.
    x_articles = []
    x_authoritative = False
    if not basic:
        try:
            x_collector = XBookmarksCollector()
            x_articles = x_collector.collect(today)
            x_authoritative = bool(getattr(x_collector, "vault_available", bool(x_articles))) and bool(x_articles)
        except Exception as e:
            logger.error(f"[Main] X bookmarks failed: {e}")

    logger.info(f"[Main] Collected {len(articles)} raw articles + {len(x_articles)} X bookmarks")
    articles = deduplicate(articles)
    logger.info(f"[Main] {len(articles)} after dedup")

    history = load_history(PROJECT_ROOT, today)
    if basic:
        repeats = sum(map(history.published, articles))
        articles = basic_candidates(articles, today, history)
        used = sum(map(history.published, articles))
        logger.info("[Main] %d eligible public feed articles selected", len(articles))
        logger.info("[Main] Repeats: dropped %d, kept %d to fill the edition", repeats - used, used)
    if inherited:
        # Preserve the morning copy and avoid paying the local inference cost twice.
        inherited_urls = {canonical_url(item["url"]) for item in inherited}
        articles = [a for a in articles if canonical_url(a.get("links", {}).get("official")) not in inherited_urls]
        logger.info("[Main] Reusing %d verified basic headlines", len(inherited))
    if not basic:
        collected = len(articles), len(github_raw), len(funding_raw)
        articles, github_raw, funding_raw = (
            [row for row in rows if not history.published(row)] for rows in (articles, github_raw, funding_raw))
        logger.info("[Main] Repeats: dropped %d news, %d GitHub, %d funding", collected[0] - len(articles),
                    collected[1] - len(github_raw), collected[2] - len(funding_raw))
        github_raw = github_raw[:MAX_REPOS]

    if not (articles or github_raw or x_articles or (inherited and (benchmark_raw or funding_raw))):
        _quality_log(today, {"date": today.isoformat(), "status": "failed",
                            "failure_reason": "collection_unavailable", "errors": ["No articles collected."]})
        logger.error("[Main] No headline, GitHub, or X bookmarks collected; aborting report generation")
        raise SystemExit(1)

    # Keep public-source observations available even when publication is held.
    # X bookmarks are deliberately omitted from diagnostic artifacts.
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    (LOG_DIR / f"daily_candidate_{today.isoformat()}.json").write_text(
        json.dumps({"date": today.isoformat(), "articles": articles,
                    "github": github_raw, "models": benchmark_raw, "funding": funding_raw},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    timing("collection", inherited=len(inherited))
    # === Phase 2: Process with LLM + Evidence ===
    processor = build_processor(args.provider)
    timing("provider")
    if not processor.available:
        reason = getattr(processor.provider, "last_error", "provider_unavailable")
        _quality_log(today, {"date": today.isoformat(), "status": "failed",
                            "provider": args.provider, "failure_reason": reason,
                            "errors": ["A production-authorized Japanese provider is unavailable."]})
        logger.error("[Main] Publication held: %s", reason)
        raise SystemExit(1)

    generated = processor.process_batch(articles)
    processed = inherited + generated
    logger.info(f"[Main] Processed {len(processed)} news articles")
    timing("news", inputs=len(articles))

    cache = None
    if github_raw and edition == "extended" and args.provider == "ollama" and getattr(
            args, "reuse_repository_summaries", False):
        from .repository_cache import open_local_cache
        cache = open_local_cache(processor.provider, LOG_DIR)
        processor.repository_cache = cache
    github_processed = processor.process_github_repos(github_raw)
    logger.info(f"[Main] Processed {len(github_processed)} GitHub repos")
    timing("github", inputs=len(github_raw), **getattr(processor, "repo_stats", {}))

    benchmark_processed = processor.process_benchmarks(benchmark_raw)
    logger.info(f"[Main] Processed {len(benchmark_processed)} trending models")
    timing("models", inputs=len(benchmark_raw),
           source_metrics=sum(row.get("processing_status") == "source_metrics" for row in benchmark_processed))

    funding_processed = processor.process_funding(funding_raw)
    logger.info(f"[Main] Processed {len(funding_processed)} funding articles")
    timing("funding", inputs=len(funding_raw))

    x_processed = processor.process_x_posts(x_articles)
    logger.info(f"[Main] Processed {len(x_processed)} X bookmarks")
    timing("bookmarks", inputs=len(x_articles))

    # Count application-level retries before dropping a duplicate, an old
    # item or a failed summary. Inherited rows did not invoke this processor.
    retries = sum((row.get("copy_check") or {}).get("attempts") == 2
                  for group in (generated, funding_processed, github_processed, benchmark_processed, x_processed)
                  for row in group)

    # === Phase 2.5: Cross-section dedup (post-LLM) ===
    # Catches canonical-URL leakage across sections, HuggingFace base/quant
    # variants (Qwen/X + unsloth/X-GGUF), and same-story-multi-outlet
    # duplicates that survived the raw-stage dedup because the LLM rewrote
    # them into divergent Japanese headlines.
    # Use reviewed event identities before section counts are frozen. An
    # unsuccessful generation remains a failure at the publication gate.
    reviewed = load_reviewed_summaries()
    processed = [apply_reviewed_summary(row, reviewed)
                 if row.get("processing_status") == "llm" else row for row in processed]
    funding_processed = [apply_reviewed_summary(row, reviewed)
                         if row.get("processing_status") == "llm" else row for row in funding_processed]
    before = (len(processed), len(funding_processed),
              len(benchmark_processed), len(github_processed))
    processed, funding_processed, benchmark_processed, github_processed = (
        dedup_mod.dedup_across_sections(
            headlines=processed,
            funding=funding_processed,
            models=benchmark_processed,
            github=github_processed,
        )
    )
    after = (len(processed), len(funding_processed),
             len(benchmark_processed), len(github_processed))
    if before != after:
        logger.info(
            f"[Main] Cross-section dedup: headlines {before[0]}->{after[0]}, "
            f"funding {before[1]}->{after[1]}, models {before[2]}->{after[2]}, "
            f"github {before[3]}->{after[3]}"
        )

    # News publishes today and yesterday only. Apply that window before the
    # gate so article_count and the 20% ratio match the page. X bookmarks are
    # already limited by X_LOOKBACK_HOURS at collection; applying this cutoff
    # again drops an entire overnight batch (for example every 10/13 bookmark
    # on a 10/15 02:49 run). Older news rows are not quality exclusions.
    def _in_window(rows):
        kept_rows = [row for row in rows if within_publication_window(row, today)]
        return kept_rows, len(rows) - len(kept_rows)

    processed, dropped_news = _in_window(processed)
    github_processed, dropped_github = _in_window(github_processed)
    benchmark_processed, dropped_models = _in_window(benchmark_processed)
    funding_processed, dropped_funding = _in_window(funding_processed)
    log_publication_window_drops(
        logger,
        news_dropped=dropped_news + dropped_github + dropped_models + dropped_funding,
        x_dropped=0,
        cutoff=today - timedelta(days=1),
    )

    # News and X share one gate. input_count, article_count, japanese_count,
    # sources, the minimum of 3 articles and 2 sources, and the 20% exclusion
    # ratio (30% below 100 inputs, see quality.excluded_ratio_limit) all use
    # this combined list. A kept X post counts in those totals
    # and contributes its rss_source (typically "X (@author)"). A dropped post
    # is quality.excluded with a reason and is not published. There is no
    # separate X budget. Six unrelated posts among 64 combined items stay
    # under 20% and do not hold the day. A row that arrived without a body
    # (HN, the Hugging Face blog) is excluded and listed but is outside the
    # ratio: see quality.ineligible_count. excluded_item_count is
    # the normalizer's invalid-item counter and is not incremented here.
    all_news = processed + github_processed + benchmark_processed + funding_processed + x_processed
    kept, quality = filter_publishable(all_news, min_articles=3, min_sources=2)
    quality.update({"date": today.isoformat(), "provider": args.provider,
                    "model": getattr(getattr(processor.provider, "config", None), "model", "")})
    if edition:
        quality["edition"] = edition
    if inherited:
        quality["inherited_count"] = len(inherited)
        if not inherited_urls < {canonical_url(item["url"]) for item in kept}:
            quality["status"] = "failed"
            quality["errors"].append("Extended edition must retain all basic articles and add new content")
    if quality["status"] != "passed":
        quality["failure_reason"] = failure_reason(all_news, quality)
        _quality_log(today, quality)
        logger.error("[Main] Publication held: %s", "; ".join(quality["errors"]))
        raise SystemExit(1)
    kept_ids = {id(article) for article in kept}
    processed = [article for article in processed if id(article) in kept_ids]
    github_processed = [article for article in github_processed if id(article) in kept_ids]
    benchmark_processed = [article for article in benchmark_processed if id(article) in kept_ids]
    funding_processed = [article for article in funding_processed if id(article) in kept_ids]
    x_processed = [article for article in x_processed if id(article) in kept_ids]
    occupied = set()
    processed = curate(processed, history, reviewed, occupied=occupied)
    funding_processed = curate(funding_processed, history, reviewed, occupied=occupied) if funding_processed else []
    quality["editorial"] = {
        "history_days": history.days,
        "eligible": sum(row["editorial"]["eligible"] for row in processed),
        "retries": retries,
    }
    if quality.get("excluded_count"):
        detail = "; ".join(
            f"article {row.get('index')}: {row.get('title') or ''} ({'; '.join(row.get('errors') or [])})"
            for row in quality.get("excluded") or []
        )
        logger.warning(
            "[Main] Excluded %d/%d articles: %s",
            quality["excluded_count"], quality["input_count"], detail,
        )
    _quality_log(today, quality)
    timing("quality", accepted=len(kept), excluded=quality.get("excluded_count", 0))
    if preview:
        logger.info("[Main] Basic inference preview passed for %d articles, %d sources. No publication.",
                    len(kept), len(quality["sources"]))
        return
    if edition and edition_day() != today:
        raise SystemExit("JST date changed before rendering")

    # === Phase 3: Write multi-section report ===
    formatter = DayFileFormatter()
    formatter.write(
        processed, output_path, today,
        github_articles=github_processed,
        benchmark_articles=benchmark_processed,
        funding_articles=funding_processed,
    )

    # Model watch is supplementary: a vendor outage must not block the report,
    # the dashboard simply omits the panel when no snapshot exists.
    if not basic:
        try:
            model_watch.collect(today)
        except Exception as e:
            logger.warning(f"[Main] Model watch failed (continuing): {e}")

    # Rendering and indexing are required stages. Never log-and-continue a
    # failed stage or rewrite historical dates through legacy mtime guessing.
    try:
        metadata = {"edition": edition, "model": quality["model"]} if edition else {}
        html_path = generate_html_report(output_path, **metadata)
        if not html_path:
            raise RuntimeError("HTML report not generated")
        dn_path = generate_daily_news(
            today, articles=processed, github_articles=github_processed,
            benchmark_articles=benchmark_processed, funding_articles=funding_processed,
            x_articles=x_processed, quality=quality, x_authoritative=x_authoritative,
        )
        if not dn_path:
            raise RuntimeError("Daily News not generated")
        timing("render")
        subprocess.run([sys.executable, "scripts/sync_daily_search.py", "--root", str(PROJECT_ROOT)],
                       cwd=str(PROJECT_ROOT), check=True, timeout=120)
        timing("sync_daily_search")
        # Notes on earlier editions are supplementary. A bad record keeps the
        # pages as they were and must not hold back today's news.
        try:
            subprocess.run([sys.executable, "scripts/annotate_news.py", "--root", str(PROJECT_ROOT)],
                           cwd=str(PROJECT_ROOT), check=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as error:
            logger.warning(f"[Main] News notes were not updated (continuing): {error}")
        timing("annotate_news")
        for command in (
            ["node", "scripts/build-homepage-latest.js"],
            [sys.executable, "scripts/check_daily_publication.py", "--root", str(PROJECT_ROOT),
             "--date", today.isoformat(), "--require-quality", "--require-archive"],
        ):
            subprocess.run(command, cwd=str(PROJECT_ROOT), check=True, timeout=120)
            timing(Path(command[1]).stem)
    except Exception as error:
        quality.update(status="failed", failure_reason="render_or_validation_failed",
                       errors=[f"Required publication stage failed: {type(error).__name__}"])
        _quality_log(today, quality)
        raise

    if cache is not None:
        cache.flush(github_processed)
    total = len(processed) + len(github_processed) + len(benchmark_processed) + len(funding_processed) + len(x_processed)
    logger.info(f"[Main] Done: {total} total items -> {output_path}")


if __name__ == "__main__":
    main()
