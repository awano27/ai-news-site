from __future__ import annotations

import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from scripts import publish_daily_report
from scripts.publish_daily_report import load_manifest, validate_changes


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "publish_daily_report.py"
MANIFEST_PATH = REPO_ROOT / "scripts" / "daily_report_paths.json"
REPORT_DATE = date(2026, 7, 18)


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=check,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def create_repo(tmp_path: Path, *, include_optional: bool = False, initial_daily=None) -> tuple[Path, object]:
    repo = tmp_path / "daily-report-repo"
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.name", "Test User")
    git(repo, "config", "user.email", "test@example.com")
    manifest = load_manifest(MANIFEST_PATH, REPORT_DATE)
    repo_manifest = repo / "scripts" / "daily_report_paths.json"
    repo_manifest.parent.mkdir(parents=True, exist_ok=True)
    repo_manifest.write_text(MANIFEST_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    for relative_path in manifest.required:
        path = repo / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"baseline {relative_path}\n", encoding="utf-8")
    (repo / "daily-news/data.json").write_text(
        json.dumps(initial_daily or {"date": REPORT_DATE.isoformat(), "items": []}), encoding="utf-8"
    )
    if include_optional:
        for relative_path in manifest.optional:
            if "*" in relative_path:  # a glob names no single file to create
                continue
            path = repo / relative_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"optional")
    baseline_paths = [
        "scripts/daily_report_paths.json",
        *manifest.required,
        *(path for path in manifest.optional if (repo / path).is_file()),
    ]
    git(repo, "add", "--", *baseline_paths)
    git(repo, "commit", "-m", "baseline")
    return repo, manifest


def run_publisher(repo: Path, *, push: bool = False) -> subprocess.CompletedProcess[str]:
    command = [
        sys.executable,
        str(SCRIPT),
        "--repo",
        str(repo),
        "--date",
        REPORT_DATE.isoformat(),
        "--message",
        "publish daily report",
    ]
    if push:
        command.append("--push")
    return subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def test_manifest_expands_all_date_formats_and_optional_ogp() -> None:
    manifest = load_manifest(MANIFEST_PATH, REPORT_DATE)

    assert "input/day/0718.txt" in manifest.required
    assert "daily-news/archive/2026-07-18.html" in manifest.required
    assert "presentations/daily_reports/auto_daily_report_2026_07_18.html" in manifest.required
    assert manifest.optional == (
        "presentations/daily_reports/og/2026_07_18.png",
        "presentations/model_watch/2026-07-18.json",
        "public-pages/news/*.json",
        "daily-news/archive/*.html",
        "presentations/daily_reports/auto_daily_report_*.html",
        "presentations/story-updates.html",
    )


def test_historical_news_json_is_allowed_but_other_strays_are_not() -> None:
    manifest = load_manifest(MANIFEST_PATH, REPORT_DATE)

    # update_news_archive.py regenerates any past date whose input txt looks newer.
    assert manifest.matches("public-pages/news/2026-06-07.json")
    assert manifest.matches("public-pages/news/2026-07-18.json")
    # The glob must not widen past one path segment, nor past that one directory.
    assert not manifest.matches("public-pages/news/nested/2026-06-07.json")
    assert not manifest.matches("public-pages/news/2026-06-07.json.bak")
    assert not manifest.matches("public-pages/api/stray.json")
    assert not manifest.matches(".env")


@pytest.mark.parametrize("path", [
    "daily-news/archive/2026-07-10.html",
    "presentations/daily_reports/auto_daily_report_2026_07_10.html",
])
def test_later_run_may_annotate_but_not_edit_an_earlier_edition(tmp_path: Path, path: str) -> None:
    repo, _ = create_repo(tmp_path)
    page = repo / path
    page.parent.mkdir(parents=True, exist_ok=True)
    article = '<article class="card">\n<p>当日の本文</p>\n</article>\n'
    page.write_text(article, encoding="utf-8")
    git(repo, "add", "--", path)
    git(repo, "commit", "-m", "earlier edition")
    (repo / "public-pages/news/daily/2026-07-18.json").write_text("today\n", encoding="utf-8")

    page.write_text(article.replace("当日の本文", "書き換えた本文"), encoding="utf-8")
    rejected = run_publisher(repo)
    assert rejected.returncode != 0
    assert path in rejected.stderr

    page.write_text(article.replace('<article ', '<article id="story-0123456789ab" ').replace(
        "</article>", "<!-- news-note:start --><aside>続報</aside><!-- news-note:end -->\n</article>"), encoding="utf-8")
    accepted = run_publisher(repo)
    assert accepted.returncode == 0, accepted.stderr
    assert path in git(repo, "show", "--name-only", "--format=", "HEAD").stdout


def test_required_manifest_entry_rejects_a_glob(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps({"required": ["public-pages/news/*.json"], "optional": []}),
        encoding="utf-8",
    )

    try:
        load_manifest(manifest_path, REPORT_DATE)
    except ValueError as error:
        assert "must not contain" in str(error)
    else:  # pragma: no cover - guards against a silently accepted glob
        raise AssertionError("a globbed required path must be rejected")


def test_regenerated_historical_news_json_publishes_with_the_day(tmp_path: Path) -> None:
    repo, manifest = create_repo(tmp_path)
    today_path = "public-pages/news/daily/2026-07-18.json"
    historical_path = "public-pages/news/2026-06-07.json"
    assert today_path in manifest.required
    (repo / today_path).write_text("today\n", encoding="utf-8")
    (repo / historical_path).write_text("regenerated by update_news_archive\n", encoding="utf-8")

    result = run_publisher(repo)

    assert result.returncode == 0, result.stderr
    committed = git(repo, "show", "--format=", "--name-only", "HEAD").stdout.splitlines()
    assert committed == sorted((today_path, historical_path))


def test_unrelated_change_rejects_without_staging_or_losing_work(tmp_path: Path) -> None:
    repo, manifest = create_repo(tmp_path)
    allowed = repo / manifest.required[0]
    unrelated = repo / "unrelated.txt"
    allowed.write_text("allowed update\n", encoding="utf-8")
    unrelated.write_text("keep this change\n", encoding="utf-8")

    result = run_publisher(repo)

    assert result.returncode != 0
    assert git(repo, "diff", "--cached", "--name-only").stdout == ""
    assert allowed.read_text(encoding="utf-8") == "allowed update\n"
    assert unrelated.read_text(encoding="utf-8") == "keep this change\n"


def test_allowed_changes_commit_exactly_changed_manifest_paths(tmp_path: Path) -> None:
    repo, manifest = create_repo(tmp_path)
    changed = (manifest.required[0], manifest.required[3])
    for relative_path in changed:
        (repo / relative_path).write_text("updated\n", encoding="utf-8")

    result = run_publisher(repo)

    assert result.returncode == 0, result.stderr
    committed = git(repo, "show", "--format=", "--name-only", "HEAD").stdout.splitlines()
    assert committed == sorted(changed)
    assert git(repo, "diff", "--cached", "--name-only").stdout == ""


def test_missing_required_path_rejects_before_staging(tmp_path: Path) -> None:
    repo, manifest = create_repo(tmp_path)
    (repo / manifest.required[0]).unlink()
    head_before = git(repo, "rev-parse", "HEAD").stdout

    result = run_publisher(repo)

    assert result.returncode != 0
    assert git(repo, "diff", "--cached", "--name-only").stdout == ""
    assert git(repo, "rev-parse", "HEAD").stdout == head_before


def test_pre_staged_change_rejects_without_new_staged_changes(tmp_path: Path) -> None:
    repo, manifest = create_repo(tmp_path)
    staged = repo / manifest.required[0]
    unstaged = repo / manifest.required[1]
    staged.write_text("already staged\n", encoding="utf-8")
    git(repo, "add", "--", manifest.required[0])
    unstaged.write_text("must remain unstaged\n", encoding="utf-8")
    before = git(repo, "diff", "--cached", "--name-only").stdout

    result = run_publisher(repo)

    assert result.returncode != 0
    assert git(repo, "diff", "--cached", "--name-only").stdout == before
    assert unstaged.read_text(encoding="utf-8") == "must remain unstaged\n"


def test_missing_optional_ogp_succeeds_and_archive_name_is_dated(tmp_path: Path) -> None:
    repo, manifest = create_repo(tmp_path, include_optional=False)
    archive_name = "presentations/daily_reports/auto_daily_report_2026_07_18.html"
    assert archive_name in manifest.required
    assert not (repo / manifest.optional[0]).exists()
    (repo / archive_name).write_text("updated archive\n", encoding="utf-8")

    result = run_publisher(repo)

    assert result.returncode == 0, result.stderr
    assert git(repo, "show", "--format=", "--name-only", "HEAD").stdout.splitlines() == [archive_name]


def test_ignored_required_file_is_discovered_and_force_added(tmp_path: Path) -> None:
    repo, manifest = create_repo(tmp_path)
    ignored_path = manifest.required[0]
    (repo / ".gitignore").write_text("input/\n", encoding="utf-8")
    git(repo, "rm", "--cached", "--", ignored_path)
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-m", "ignore generated input")

    assert git(repo, "status", "--porcelain=v1", "--untracked-files=all").stdout == ""
    assert (repo / ignored_path).is_file()

    result = run_publisher(repo)

    assert result.returncode == 0, result.stderr
    assert git(repo, "show", "--format=", "--name-only", "HEAD").stdout.splitlines() == [ignored_path]


def test_dirty_manifest_cannot_self_allow_an_ignored_secret(
    monkeypatch, tmp_path: Path
) -> None:
    repo, _manifest = create_repo(tmp_path)
    repo_manifest = repo / "scripts" / "daily_report_paths.json"
    (repo / ".gitignore").write_text(".env\n", encoding="utf-8")
    git(repo, "add", ".gitignore", "scripts/daily_report_paths.json")
    git(repo, "commit", "-m", "track publication policy")

    dirty_policy = json.loads(repo_manifest.read_text(encoding="utf-8"))
    dirty_policy["optional"].extend(["scripts/daily_report_paths.json", ".env"])
    repo_manifest.write_text(json.dumps(dirty_policy), encoding="utf-8")
    secret = repo / ".env"
    secret.write_text("TOP_SECRET=must-not-commit\n", encoding="utf-8")
    head_before = git(repo, "rev-parse", "HEAD").stdout
    monkeypatch.setattr(publish_daily_report, "MANIFEST_PATH", repo_manifest)

    result = publish_daily_report.publish(repo, REPORT_DATE, "publish daily report")

    assert result != 0
    assert git(repo, "rev-parse", "HEAD").stdout == head_before
    assert git(repo, "diff", "--cached", "--name-only").stdout == ""
    assert secret.read_text(encoding="utf-8") == "TOP_SECRET=must-not-commit\n"


def test_rebase_retry_revalidates_a_tightened_remote_manifest(tmp_path: Path) -> None:
    repo, manifest = create_repo(tmp_path)
    origin = tmp_path / "origin.git"
    writer = tmp_path / "policy-writer"
    git(tmp_path, "init", "--bare", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-u", "origin", "HEAD:main")
    git(tmp_path, "--git-dir", str(origin), "symbolic-ref", "HEAD", "refs/heads/main")
    git(tmp_path, "clone", str(origin), str(writer))
    git(writer, "config", "user.name", "Policy Writer")
    git(writer, "config", "user.email", "policy@example.com")

    removed_path = manifest.required[0]
    writer_manifest = writer / "scripts" / "daily_report_paths.json"
    tightened = json.loads(writer_manifest.read_text(encoding="utf-8"))
    tightened["required"].remove("input/day/{MMDD}.txt")
    writer_manifest.write_text(json.dumps(tightened), encoding="utf-8")
    git(writer, "add", "scripts/daily_report_paths.json")
    git(writer, "commit", "-m", "tighten publication policy")
    git(writer, "push", "origin", "main")

    (repo / removed_path).write_text("must not cross tightened policy\n", encoding="utf-8")

    result = run_publisher(repo, push=True)

    assert result.returncode != 0
    assert "post-rebase publication rejected" in result.stderr
    remote_subject = git(
        tmp_path,
        "--git-dir",
        str(origin),
        "log",
        "-1",
        "--format=%s",
        "refs/heads/main",
    ).stdout.strip()
    assert remote_subject == "tighten publication policy"


def test_validate_changes_reports_missing_required_path(tmp_path: Path) -> None:
    repo, manifest = create_repo(tmp_path)
    (repo / manifest.required[-1]).unlink()

    errors = validate_changes(repo, manifest)

    assert any("missing required path" in error for error in errors)


def test_publish_stages_the_single_validated_status_snapshot(monkeypatch, tmp_path: Path) -> None:
    repo, manifest = create_repo(tmp_path)
    validated_path = manifest.required[0]
    (repo / validated_path).write_text("validated update\n", encoding="utf-8")
    (repo / "unrelated.txt").write_text("must never be staged\n", encoding="utf-8")
    snapshots = iter(((validated_path,), ("unrelated.txt",)))
    add_calls: list[tuple[str, ...]] = []
    original_git = publish_daily_report._git

    def changing_status(_: Path) -> tuple[str, ...]:
        return next(snapshots)

    def recording_git(repo_path: Path, args, *, check: bool = True):
        if args[0] == "add":
            add_calls.append(tuple(args))
        return original_git(repo_path, args, check=check)

    monkeypatch.setattr(publish_daily_report, "_status_paths", changing_status)
    monkeypatch.setattr(publish_daily_report, "_git", recording_git)

    result = publish_daily_report.publish(repo, REPORT_DATE, "publish daily report")

    assert result == 0
    assert add_calls == [("add", "-f", "--", validated_path)]


def test_manifest_requires_synced_search_and_homepage():
    manifest = load_manifest(MANIFEST_PATH, REPORT_DATE)
    for path in ('public-pages/news/daily/2026-07-18.json', 'public-pages/news/search_index.json',
                 'index.html', 'news/latest.json', 'presentations/news_archive.html'):
        assert path in manifest.required


def test_strict_publication_fails_before_commit_if_bundle_is_invalid(tmp_path):
    repo, manifest = create_repo(tmp_path)
    (repo / manifest.required[0]).write_text('updated\n')
    before = git(repo, 'rev-parse', 'HEAD').stdout
    result = publish_daily_report.publish(repo, REPORT_DATE, 'publish', require_quality=True)
    assert result == 1
    assert git(repo, 'rev-parse', 'HEAD').stdout == before
    assert not git(repo, 'diff', '--cached', '--name-only').stdout


def create_remote_with_unrelated_commit(tmp_path: Path, repo: Path) -> Path:
    """Publish the baseline to a bare origin, then land an unrelated slide on main.

    This is the morning race: the pipeline fast-forwards at 08:00, runs for half
    an hour, and by push time a slide or the cloud archive job has moved main.
    """
    origin = tmp_path / "origin.git"
    writer = tmp_path / "slide-writer"
    git(tmp_path, "init", "--bare", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-u", "origin", "HEAD:main")
    git(tmp_path, "--git-dir", str(origin), "symbolic-ref", "HEAD", "refs/heads/main")
    git(tmp_path, "clone", str(origin), str(writer))
    git(writer, "config", "user.name", "Slide Writer")
    git(writer, "config", "user.email", "slides@example.com")
    slide = writer / "presentations" / "day_slides" / "day_slide_2026_07_18.html"
    slide.parent.mkdir(parents=True, exist_ok=True)
    slide.write_text("<h1>slide</h1>\n", encoding="utf-8")
    git(writer, "add", "presentations/day_slides/day_slide_2026_07_18.html")
    git(writer, "commit", "-m", "feat(slides): publish day slide")
    git(writer, "push", "origin", "main")
    return origin


def remote_log(tmp_path: Path, origin: Path) -> list[str]:
    result = git(tmp_path, "--git-dir", str(origin), "log", "--format=%s", "refs/heads/main")
    return result.stdout.strip().splitlines()


def test_strict_push_replays_onto_an_unrelated_remote_commit_and_rechecks_quality(monkeypatch, tmp_path):
    repo, manifest = create_repo(tmp_path)
    origin = create_remote_with_unrelated_commit(tmp_path, repo)
    (repo / manifest.required[0]).write_text("today's report\n", encoding="utf-8")
    checks: list[Path] = []
    monkeypatch.setattr(
        publish_daily_report, "_check_daily_publication", lambda root, _date: checks.append(root) or [],
        raising=False,
    )

    result = publish_daily_report.publish(repo, REPORT_DATE, "publish", push=True, require_quality=True)

    assert result == 0
    assert remote_log(tmp_path, origin) == ["publish", "feat(slides): publish day slide", "baseline"]
    assert checks == [repo, repo], "quality check must run before commit and again on the rebased tree"
    pushed_files = git(tmp_path, "--git-dir", str(origin), "ls-tree", "-r", "--name-only", "refs/heads/main").stdout
    assert "presentations/day_slides/day_slide_2026_07_18.html" in pushed_files


def test_strict_push_keeps_remote_untouched_when_the_rebased_bundle_fails_quality(monkeypatch, tmp_path, capsys):
    repo, manifest = create_repo(tmp_path)
    origin = create_remote_with_unrelated_commit(tmp_path, repo)
    (repo / manifest.required[0]).write_text("today's report\n", encoding="utf-8")
    verdicts = iter([[], ["daily date does not match 2026-07-18"]])
    monkeypatch.setattr(
        publish_daily_report, "_check_daily_publication", lambda _root, _date: next(verdicts), raising=False
    )

    result = publish_daily_report.publish(repo, REPORT_DATE, "publish", push=True, require_quality=True)

    assert result == 1
    assert "post-rebase publication rejected" in capsys.readouterr().err
    assert remote_log(tmp_path, origin) == ["feat(slides): publish day slide", "baseline"]


def edition_data(edition, *, day=REPORT_DATE, urls=("https://example.org/story",)):
    return {"date": day.isoformat(), "edition": edition,
            "items": [{"type": "news", "url": url} for url in urls]}


def write_edition(repo, edition, **kwargs):
    data = edition_data(edition, **kwargs)
    (repo / "daily-news/data.json").write_text(json.dumps(data), encoding="utf-8")
    (repo / "presentations/auto_daily_report.html").write_text(edition, encoding="utf-8")
    (repo / "input/day/0718.txt").write_text(edition, encoding="utf-8")


@pytest.fixture
def publication_day(monkeypatch):
    monkeypatch.setattr(publish_daily_report, "edition_day", lambda: REPORT_DATE)
    # Fixtures have synthetic HTML. Real rendering validation runs separately.
    monkeypatch.setattr(publish_daily_report, "_check_daily_publication", lambda *_: [])


def test_strict_checker_requires_archive(monkeypatch, tmp_path):
    def run(args, **kwargs):
        assert "--require-archive" in args and "--require-quality" in args
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
    monkeypatch.setattr(subprocess, "run", run)
    assert publish_daily_report._check_daily_publication(tmp_path, REPORT_DATE) == []


def test_named_cli_publishes_once_to_a_local_bare_origin(publication_day, tmp_path, capsys):
    repo, _ = create_repo(tmp_path, initial_daily=edition_data("extended", day=REPORT_DATE - timedelta(days=1)))
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "--bare", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "origin", "HEAD:main")
    write_edition(repo, "basic")
    args = ["--repo", str(repo), "--date", REPORT_DATE.isoformat(), "--message", "daily basic",
            "--edition", "basic", "--require-quality", "--push"]
    assert publish_daily_report.main(args) == 0
    assert publish_daily_report.main(args) == 0
    assert "PUBLICATION_SUPERSEDED" in capsys.readouterr().out
    assert remote_log(tmp_path, origin) == ["daily basic", "baseline"]


@pytest.mark.parametrize("declared,actual,day,strict", [
    ("basic", "extended", REPORT_DATE, True),
    ("extended", "extended", REPORT_DATE - timedelta(days=1), True),
    ("extended", "extended", REPORT_DATE, False),
    (None, "basic", REPORT_DATE, True),
    ("unsupported", "unsupported", REPORT_DATE, True),
])
def test_named_publication_rejects_wrong_identity_before_staging(
    publication_day, tmp_path, declared, actual, day, strict,
):
    repo, _ = create_repo(tmp_path)
    write_edition(repo, actual, day=day)
    before = git(repo, "rev-parse", "HEAD").stdout
    result = publish_daily_report.publish(repo, REPORT_DATE, "report", require_quality=strict, edition=declared)
    assert result == 1
    assert git(repo, "rev-parse", "HEAD").stdout == before
    assert not git(repo, "diff", "--cached", "--name-only").stdout


@pytest.mark.parametrize("incumbent", [None, "extended", "basic", "editorial"])
def test_basic_never_replaces_same_day_checkout(publication_day, tmp_path, capsys, incumbent):
    repo, _ = create_repo(tmp_path, initial_daily=edition_data(incumbent) if incumbent else None)
    write_edition(repo, "basic")
    before = git(repo, "rev-parse", "HEAD").stdout
    # No remote exists. An unnecessary fetch or push would fail this test.
    result = publish_daily_report.publish(repo, REPORT_DATE, "report", edition="basic", require_quality=True, push=True)
    assert result == 0 and "PUBLICATION_SUPERSEDED" in capsys.readouterr().out
    assert git(repo, "rev-parse", "HEAD").stdout == before
    assert not git(repo, "diff", "--cached", "--name-only").stdout


def test_legacy_client_cannot_erase_an_explicit_edition(publication_day, tmp_path):
    repo, _ = create_repo(tmp_path, initial_daily=edition_data("extended"))
    (repo / "daily-news/data.json").write_text(json.dumps({"date": REPORT_DATE.isoformat(), "items": []}))
    before = git(repo, "rev-parse", "HEAD").stdout
    result = publish_daily_report.publish(repo, REPORT_DATE, "legacy")
    assert result == 1 and git(repo, "rev-parse", "HEAD").stdout == before


def test_upgrade_requires_all_basic_urls_but_ignores_tracking(publication_day, tmp_path, capsys):
    basic = edition_data("basic", urls=("https://example.org/story?utm_source=rss", "https://example.org/two"))
    repo, _ = create_repo(tmp_path, initial_daily=basic)
    write_edition(repo, "extended")
    assert publish_daily_report.publish(repo, REPORT_DATE, "bad", edition="extended", require_quality=True) == 1
    assert "regenerate" in capsys.readouterr().err
    assert not git(repo, "diff", "--cached", "--name-only").stdout
    write_edition(repo, "extended", urls=("https://EXAMPLE.org/story", "https://example.org/two#overview"))
    assert publish_daily_report.publish(repo, REPORT_DATE, "duplicate", edition="extended", require_quality=True) == 1
    assert "new" in capsys.readouterr().err
    write_edition(repo, "extended", urls=("https://EXAMPLE.org/story", "https://example.org/two#overview",
                                          "https://example.org/more"))
    assert publish_daily_report.publish(repo, REPORT_DATE, "good", edition="extended", require_quality=True) == 0
    assert git(repo, "log", "-1", "--format=%s").stdout.strip() == "good"


def race_origin(tmp_path):
    repo, _ = create_repo(tmp_path, initial_daily=edition_data("extended", day=REPORT_DATE - timedelta(days=1)))
    origin = create_remote_with_unrelated_commit(tmp_path, repo)
    writer = tmp_path / "slide-writer"
    return repo, origin, writer


def stage_winner(writer, edition):
    write_edition(writer, edition)
    git(writer, "commit", "-am", "winning publication")


def record_pushes(monkeypatch, writer=None):
    calls = []
    invoke = publish_daily_report._git
    def intercept(repo, args, *, check=True):
        if args[0] == "push":
            calls.append(args)
            if writer and len(calls) == 1:
                git(writer, "push", "origin", "main")
        return invoke(repo, args, check=check)
    monkeypatch.setattr(publish_daily_report, "_git", intercept)
    return calls


@pytest.mark.parametrize("remote_edition,candidate,arrives_during_push", [
    ("extended", "basic", False),
    ("extended", "basic", True),
    ("basic", "basic", True),
    ("extended", "extended", True),
])
def test_superseded_publisher_never_replays_any_losing_artifact(
    publication_day, monkeypatch, tmp_path, capsys, remote_edition, candidate, arrives_during_push,
):
    repo, origin, writer = race_origin(tmp_path)
    stage_winner(writer, remote_edition)
    if not arrives_during_push:
        git(writer, "push", "origin", "main")
    calls = record_pushes(monkeypatch, writer if arrives_during_push else None)
    write_edition(repo, candidate)
    (repo / "index.html").write_text("must not leak into the winning bundle")
    result = publish_daily_report.publish(repo, REPORT_DATE, "loser", edition=candidate, push=True, require_quality=True)
    assert result == 0 and "PUBLICATION_SUPERSEDED" in capsys.readouterr().out
    assert len(calls) == int(arrives_during_push)
    assert git(origin, "rev-parse", "main").stdout == git(writer, "rev-parse", "HEAD").stdout
    assert (repo / "index.html").read_text() == "must not leak into the winning bundle"


@pytest.mark.parametrize("retains_basic", [False, True])
def test_advanced_basic_is_covered_before_extended_replay(
    publication_day, monkeypatch, tmp_path, capsys, retains_basic,
):
    repo, origin, writer = race_origin(tmp_path)
    stage_winner(writer, "basic")
    calls = record_pushes(monkeypatch, writer)
    urls = ["https://example.org/more"]
    if retains_basic:
        urls.append("https://example.org/story?utm_source=local")
    write_edition(repo, "extended", urls=urls)
    result = publish_daily_report.publish(repo, REPORT_DATE, "extended", edition="extended", push=True, require_quality=True)
    if retains_basic:
        assert result == 0 and len(calls) == 2
        assert remote_log(tmp_path, origin)[:2] == ["extended", "winning publication"]
        assert git(origin, "show", "main:presentations/auto_daily_report.html").stdout == "extended"
        assert json.loads(git(origin, "show", "main:daily-news/data.json").stdout) == edition_data("extended", urls=urls)
        assert "slide" in git(origin, "show", "main:presentations/day_slides/day_slide_2026_07_18.html").stdout
    else:
        assert result == 1 and "regenerate" in capsys.readouterr().err
        assert len(calls) == 1 and remote_log(tmp_path, origin)[0] == "winning publication"


@pytest.mark.parametrize("rollover_at", [1, 2])
def test_jst_midnight_during_validation_blocks_the_next_push(
    publication_day, monkeypatch, tmp_path, rollover_at,
):
    repo, origin, _ = race_origin(tmp_path)
    write_edition(repo, "basic")
    calls = record_pushes(monkeypatch)
    checks = []
    def validate(*args):
        checks.append(args)
        if len(checks) == rollover_at:
            monkeypatch.setattr(publish_daily_report, "edition_day", lambda: REPORT_DATE + timedelta(days=1))
        return []
    monkeypatch.setattr(publish_daily_report, "_check_daily_publication", validate)
    result = publish_daily_report.publish(repo, REPORT_DATE, "report", edition="basic", push=True, require_quality=True)
    assert result == 1 and len(checks) == rollover_at and len(calls) == rollover_at - 1
    assert remote_log(tmp_path, origin) == ["feat(slides): publish day slide", "baseline"]


def test_upgrade_does_not_discard_an_independent_homepage_edit(publication_day, tmp_path):
    repo, _ = create_repo(tmp_path, initial_daily=edition_data("basic"))
    origin = create_remote_with_unrelated_commit(tmp_path, repo)
    writer = tmp_path / "slide-writer"
    (writer / "index.html").write_text("operator's new home page")
    git(writer, "commit", "-am", "operator edit")
    git(writer, "push", "origin", "main")
    write_edition(repo, "extended", urls=("https://example.org/story", "https://example.org/more"))
    (repo / "index.html").write_text("stale generated home page")
    result = publish_daily_report.publish(repo, REPORT_DATE, "extended", edition="extended", push=True, require_quality=True)
    assert result == 1
    assert git(origin, "show", "main:index.html").stdout == "operator's new home page"
    assert (repo / "index.html").read_text() == "stale generated home page"
    assert not git(repo, "status", "--porcelain").stdout
