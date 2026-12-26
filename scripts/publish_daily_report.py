from __future__ import annotations

import argparse
import functools
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.build_search_index import canonical_url
from src.auto_collect.editions import edition_day
from src.auto_collect.news_notes import as_published
from src.auto_collect.publication_priority import EDITIONS, prefer_existing, should_publish


MANIFEST_PATH = Path(__file__).with_name("daily_report_paths.json")
MANIFEST_REPO_PATH = "scripts/daily_report_paths.json"
DAILY_DATA = "daily-news/data.json"


def _check_day(report_date: date, edition: str | None) -> None:
    if edition is not None and report_date != edition_day():
        raise ValueError("named publication date is not today in JST; regenerate for the current day")


def _daily_data(repo: Path, ref: str | None = None) -> dict:
    raw = (_git(repo, ("show", f"{ref}:{DAILY_DATA}")).stdout if ref
           else (repo / DAILY_DATA).read_text(encoding="utf-8"))
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError(f"invalid {DAILY_DATA} in {ref or 'candidate'}")
    return data


def _urls(data: dict) -> set[str]:
    urls = set()
    for item in data["items"]:
        url = canonical_url(item.get("url")) if isinstance(item, dict) else None
        if not url:
            raise ValueError("invalid article URL while checking basic edition coverage")
        urls.add(url)
    return urls


def _superseded(existing: dict, candidate: dict, report_date: date, edition: str | None) -> bool:
    """Apply one decision to every artifact, before staging and on a push race."""
    if edition is None:
        if "edition" in existing or "edition" in candidate:
            raise ValueError("publication of named editions requires --edition and --require-quality")
        keep = prefer_existing(existing, candidate)
    else:
        _check_day(report_date, edition)
        if candidate.get("date") != report_date.isoformat() or candidate.get("edition") != edition:
            raise ValueError(f"{DAILY_DATA} does not match --date and --edition")
        keep = not should_publish(existing, candidate)
        if not keep and existing["date"] == candidate["date"]:
            basic_urls, extended_urls = _urls(existing), _urls(candidate)
            missing = basic_urls - extended_urls
            if missing:
                raise ValueError(f"extended edition lost {len(missing)} basic URLs; regenerate from current main")
            if not extended_urls - basic_urls:
                raise ValueError("extended edition must add new articles to the basic edition")
    if keep:
        print(f"PUBLICATION_SUPERSEDED: retaining {existing['date']} {existing.get('edition', 'legacy')} bundle")
    return keep


@functools.lru_cache(maxsize=None)
def _pattern_matcher(pattern: str) -> re.Pattern[str]:
    """Compile a manifest entry, where `*` matches within a single path segment.

    update_news_archive.py rewrites public-pages/news/<date>.json for every
    input/day/*.txt whose mtime overtakes its JSON, so a git operation that
    refreshes old day files drags historical dates into the run. Pinning the
    manifest to the report date alone rejected the whole publish when that
    happened (2026-07-20, which cost that day's X posts), hence the glob.
    """
    return re.compile("[^/]*".join(re.escape(part) for part in pattern.split("*")) + r"\Z")


@dataclass(frozen=True)
class PublicationManifest:
    required: tuple[str, ...]
    optional: tuple[str, ...]

    @property
    def allowed(self) -> tuple[str, ...]:
        """Manifest entries as Git pathspecs. Optional entries may contain a `*` glob."""
        return (*self.required, *self.optional)

    def matches(self, path: str) -> bool:
        return any(_pattern_matcher(pattern).match(path) for pattern in self.allowed)


def _expand_path(template: str, report_date: date) -> str:
    values = {
        "MMDD": report_date.strftime("%m%d"),
        "YYYY-MM-DD": report_date.isoformat(),
        "YYYY_MM_DD": report_date.strftime("%Y_%m_%d"),
    }
    expanded = template
    for key, value in values.items():
        expanded = expanded.replace("{" + key + "}", value)
    relative = Path(expanded)
    if relative.is_absolute() or ".." in relative.parts or expanded != relative.as_posix():
        raise ValueError(f"manifest path must be a safe relative POSIX path: {template}")
    return expanded


def _manifest_from_data(data: object, report_date: date) -> PublicationManifest:
    if not isinstance(data, dict):
        raise ValueError("manifest must be a JSON object")
    if set(data) != {"required", "optional"}:
        raise ValueError("manifest must contain exactly required and optional lists")
    if not all(isinstance(data[key], list) and all(isinstance(item, str) for item in data[key]) for key in data):
        raise ValueError("manifest paths must be lists of strings")
    required = tuple(_expand_path(item, report_date) for item in data["required"])
    optional = tuple(_expand_path(item, report_date) for item in data["optional"])
    # Required entries are checked with is_file(), so they must name one real path.
    globbed = [item for item in required if "*" in item]
    if globbed:
        raise ValueError(f"required manifest paths must not contain '*': {globbed}")
    if len(set((*required, *optional))) != len(required) + len(optional):
        raise ValueError("manifest paths must be unique")
    return PublicationManifest(required=required, optional=optional)


def load_manifest(path: Path, report_date: date) -> PublicationManifest:
    return _manifest_from_data(json.loads(path.read_text(encoding="utf-8")), report_date)


def _git(repo: Path, args: Sequence[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=check,
        text=True,
        encoding="utf-8",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _load_manifest_from_head(repo: Path, report_date: date) -> PublicationManifest:
    result = _git(repo, ("show", f"HEAD:{MANIFEST_REPO_PATH}"))
    return _manifest_from_data(json.loads(result.stdout), report_date)


def _status_paths(repo: Path) -> tuple[str, ...]:
    result = _git(repo, ("status", "--porcelain=v1", "-z", "--untracked-files=all"))
    records = result.stdout.split("\0")
    paths: list[str] = []
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if not record:
            continue
        if len(record) < 4 or record[2] != " ":
            raise ValueError(f"unexpected git status record: {record!r}")
        status, path = record[:2], record[3:]
        paths.append(path)
        if "R" in status or "C" in status:
            if index >= len(records) or not records[index]:
                raise ValueError("rename or copy status record is missing its source path")
            paths.append(records[index])
            index += 1
    return tuple(paths)


def _has_staged_changes(repo: Path) -> bool:
    result = _git(repo, ("diff", "--cached", "--quiet"), check=False)
    if result.returncode in (0, 1):
        return result.returncode == 1
    raise RuntimeError(result.stderr.strip() or "could not inspect the Git index")


def _ignored_manifest_paths(repo: Path, manifest: PublicationManifest) -> tuple[str, ...]:
    result = _git(
        repo,
        (
            "ls-files",
            "--others",
            "--ignored",
            "--exclude-standard",
            "-z",
            "--",
            *sorted(manifest.allowed),
        ),
    )
    return tuple(path for path in result.stdout.split("\0") if path)


def _changed_paths(repo: Path, manifest: PublicationManifest) -> tuple[str, ...]:
    visible = _status_paths(repo)
    ignored = _ignored_manifest_paths(repo, manifest)
    return tuple(dict.fromkeys((*visible, *ignored)))


def validate_changes(
    repo: Path,
    manifest: PublicationManifest,
    *,
    changed_paths: tuple[str, ...] | None = None,
) -> list[str]:
    errors: list[str] = []
    if not repo.is_dir():
        return [f"repository does not exist: {repo}"]
    for relative_path in manifest.required:
        if not (repo / relative_path).is_file():
            errors.append(f"missing required path: {relative_path}")
    try:
        if _has_staged_changes(repo):
            errors.append("pre-existing staged changes are not allowed")
        if changed_paths is None:
            changed_paths = _changed_paths(repo, manifest)
    except (RuntimeError, subprocess.CalledProcessError, ValueError) as error:
        errors.append(str(error))
        return errors
    outside = sorted(path for path in set(changed_paths) if not manifest.matches(path))
    errors.extend(f"manifest excludes changed path: {path}" for path in outside)
    return errors


def _cached_paths(repo: Path) -> tuple[str, ...]:
    result = _git(repo, ("diff", "--cached", "--name-only", "-z"))
    return tuple(path for path in result.stdout.split("\0") if path)


def _head_commit_paths(repo: Path) -> tuple[str, ...]:
    result = _git(repo, ("diff-tree", "--root", "--no-commit-id", "--name-only", "-r", "-z", "HEAD"))
    return tuple(path for path in result.stdout.split("\0") if path)


def _check_daily_publication(repo: Path, report_date: date) -> list[str]:
    check = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("check_daily_publication.py")),
         "--root", str(repo), "--date", report_date.isoformat(), "--require-quality", "--require-archive"],
        text=True, encoding="utf-8", stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=120,
    )
    if check.returncode:
        return [check.stdout + check.stderr]
    return []


_EDITION_PAGE = re.compile(r"(?:daily-news/archive/|presentations/daily_reports/auto_daily_report_)"
                           r"(\d{4})[-_](\d{2})[-_](\d{2})\.html")


def _earlier_edition_errors(repo: Path, report_date: date, changed_paths: Sequence[str], base: str) -> list[str]:
    """A later run may add marked notes to an earlier edition, nothing else."""
    errors = []
    for path in changed_paths:
        match = _EDITION_PAGE.fullmatch(path)
        if not match or "-".join(match.groups()) == report_date.isoformat():
            continue
        before, page = _git(repo, ("show", f"{base}:{path}"), check=False), repo / path
        if (before.returncode or not page.is_file()
                or as_published(before.stdout) != as_published(page.read_text(encoding="utf-8"))):
            errors.append(f"publication cannot change the published text of an earlier edition: {path}")
    return errors


def _strict_bundle_errors(repo: Path, report_date: date, changed_paths: Sequence[str]) -> list[str]:
    """Errors that make the working tree an unpublishable strict bundle for report_date."""
    errors = []
    for path in changed_paths:
        match = re.fullmatch(r"public-pages/news/(?:daily/)?(\d{4}-\d{2}-\d{2})\.json", path)
        if match and match.group(1) != report_date.isoformat():
            errors.append(f"strict daily publication cannot rewrite historical news: {path}")
    if errors:
        return errors
    return _check_daily_publication(repo, report_date)


def _only_basic_bundle_overlaps(repo: Path) -> bool:
    """Allow automatic conflict resolution only against the competing basic commit.

    A basic edition might already have been present at generation time. In that
    case the later conflict could be an operator's change to a shared file such
    as index.html. Leave those conflicts to a fresh run on the updated branch.
    """
    log = ("rev-list", "--max-count=2", "HEAD..origin/main", "--")
    overlapping = _git(repo, (*log, *_head_commit_paths(repo))).stdout.splitlines()
    return len(overlapping) == 1 and overlapping == _git(repo, (*log, DAILY_DATA)).stdout.splitlines()


def _push_with_one_rebase_retry(repo: Path, report_date: date, *, require_quality: bool = False,
                                edition: str | None = None) -> int:
    # Archive jobs and slide publishing can advance main during generation.
    # Replay once onto the new tip and validate again. Never force-push.
    _check_day(report_date, edition)
    initial_push = _git(repo, ("push", "origin", "HEAD:main"), check=False)
    if initial_push.returncode == 0:
        return 0
    fetch = _git(repo, ("fetch", "origin", "main"), check=False)
    if fetch.returncode != 0:
        print(fetch.stderr.strip() or "git fetch origin main failed", file=sys.stderr)
        return 1
    # A losing replay must not publish stale report, homepage or search files
    # alongside the winning timeline. Preserve the local commit for inspection.
    existing = _daily_data(repo, "origin/main")
    candidate = _daily_data(repo, "HEAD")
    if _superseded(existing, candidate, report_date, edition):
        return 0
    # Only a direct upgrade may resolve generated-content conflicts in favour
    # of the candidate. For an independent edit, stop and regenerate on conflict.
    upgrade = existing["date"] == candidate["date"] and existing.get("edition") == "basic"
    resolve = edition is None or (upgrade and _only_basic_bundle_overlaps(repo))
    strategy = ("-X", "theirs") if resolve else ()
    rebase = _git(repo, ("rebase", *strategy, "origin/main"), check=False)
    if rebase.returncode != 0:
        _git(repo, ("rebase", "--abort"), check=False)
        print(rebase.stderr.strip() or "git rebase origin/main failed", file=sys.stderr)
        return 1
    try:
        rebased_manifest = _load_manifest_from_head(repo, report_date)
        rebased_paths = _head_commit_paths(repo)
        errors = validate_changes(repo, rebased_manifest, changed_paths=rebased_paths)
        errors += _earlier_edition_errors(repo, report_date, rebased_paths, "HEAD~1")
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"post-rebase publication validation failed: {error}", file=sys.stderr)
        return 1
    if not rebased_paths:
        print("post-rebase publication commit has no changed paths", file=sys.stderr)
        return 1
    if edition is not None and _daily_data(repo, "HEAD") != candidate:
        errors.append("replay changed daily edition data; regenerate from current main")
    if not errors and require_quality:
        errors = _strict_bundle_errors(repo, report_date, rebased_paths)
    if errors:
        print("post-rebase publication rejected:\n" + "\n".join(errors), file=sys.stderr)
        return 1
    _check_day(report_date, edition)
    retry = _git(repo, ("push", "origin", "HEAD:main"), check=False)
    if retry.returncode != 0:
        print(retry.stderr.strip() or "git push retry failed", file=sys.stderr)
        return 1
    return 0


def publish(repo: Path, report_date: date, message: str, *, push: bool = False,
            require_quality: bool = False, edition: str | None = None) -> int:
    try:
        if edition is not None and not require_quality:
            raise ValueError("--edition requires --require-quality")
        manifest = _load_manifest_from_head(repo, report_date)
        changed_paths = _changed_paths(repo, manifest)
        errors = validate_changes(repo, manifest, changed_paths=changed_paths)
        errors += _earlier_edition_errors(repo, report_date, changed_paths, "HEAD")
        if not errors:
            candidate = _daily_data(repo)
            if _superseded(_daily_data(repo, "HEAD"), candidate, report_date, edition):
                return 0
            if push and edition is not None:
                # Generation can take an hour. Avoid even attempting a push
                # when the winner landed while this candidate was in flight.
                _git(repo, ("fetch", "origin", "main"))
                if _superseded(_daily_data(repo, "origin/main"), candidate, report_date, edition):
                    return 0
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print(str(error), file=sys.stderr)
        return 1
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1

    if require_quality:
        strict_errors = _strict_bundle_errors(repo, report_date, changed_paths)
        if strict_errors:
            print("\n".join(strict_errors), file=sys.stderr)
            return 1
    if not changed_paths:
        print("no manifest paths have changed", file=sys.stderr)
        return 1
    if edition is not None and report_date != edition_day():
        print("JST date changed during validation; regenerate before committing", file=sys.stderr)
        return 1
    _git(repo, ("add", "-f", "--", *changed_paths))
    cached_paths = _cached_paths(repo)
    if not all(manifest.matches(path) for path in cached_paths):
        print("staging produced paths outside the manifest", file=sys.stderr)
        return 1
    if not cached_paths:
        print("no manifest paths were staged", file=sys.stderr)
        return 1
    try:
        _git(repo, ("commit", "-m", message))
    except subprocess.CalledProcessError as error:
        print(error.stderr.strip() or "git commit failed", file=sys.stderr)
        return 1
    if not push:
        return 0
    try:
        return _push_with_one_rebase_retry(repo, report_date, require_quality=require_quality, edition=edition)
    except (OSError, KeyError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        print(f"publication stopped: {error}", file=sys.stderr)
        return 1


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Publish a daily report from an explicit manifest.")
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--message", required=True)
    parser.add_argument("--edition", choices=EDITIONS, help="Require today's JST edition and enforce publication order")
    parser.add_argument("--push", action="store_true")
    parser.add_argument("--require-quality", action="store_true", help="Validate the full Japanese/search bundle before commit and again after any race rebase")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    return publish(args.repo.resolve(), args.date, args.message, push=args.push,
                   require_quality=args.require_quality, edition=args.edition)


if __name__ == "__main__":
    raise SystemExit(main())
