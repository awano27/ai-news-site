#!/usr/bin/env python3
"""Bounded, audited Actions recovery. Upload a reservation artifact before POST.

The serialized watchdog owns the per-kind ledger. Reservations count even if a
POST fails or the run is not visible, so rejection cannot cause endless retries.
The primary may run only for a missed schedule or a classified temporary
failure. A healthy edition on main only needs Pages to catch up.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

JST = timezone(timedelta(hours=9))
ACTIVE = ('requested', 'pending', 'waiting', 'queued', 'in_progress')
WORKFLOWS = {'primary': 'auto-daily-report-cloud-fallback.yml', 'pages': 'pages.yml'}
COMPATIBILITY_WORKFLOW = 'generate-daily-news-json.yml'
PUBLISH_TITLE = 'Daily report publish'
PREVIEW_TITLE = 'Daily report preview'
PRIMARY_START_JST = '05:53'
MAX_ATTEMPTS = 2
COOLDOWN_SECONDS = 30 * 60
TRANSIENT_REASONS = {"network_error", "http_429", "http_500", "http_502", "http_503", "http_504", "collection_unavailable", "transient_generation_failed"}


class RecoveryError(RuntimeError):
    pass


def instant(value):
    if not isinstance(value, str):
        raise RecoveryError('missing Actions timestamp')
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise RecoveryError('Actions timestamp must include a timezone')
    return stamp


def ledger_prefix(kind, now):
    return f'daily-recovery-{kind}-{now.astimezone(JST).date().isoformat()}-'


def missed_primary_window(now):
    """Leave time for the 05:53 run to appear and for a late run to finish by midnight."""
    return '06:15' <= now.astimezone(JST).strftime('%H:%M') < '23:00'


def check_missed_primary(repo_day, now):
    return date.fromisoformat(repo_day) < now.astimezone(JST).date() and missed_primary_window(now)


def plan_recovery(runs, artifacts, kind, now):
    if any(run.get('status') in ACTIVE for run in runs):
        return {'dispatch': False, 'reason': 'target workflow is queued or in progress'}
    reservations = [item for item in artifacts if item.get('name', '').startswith(ledger_prefix(kind, now))]
    if len(reservations) >= MAX_ATTEMPTS:
        raise RecoveryError(f'{kind} recovery budget exhausted: {MAX_ATTEMPTS} reservations for this JST day; inspect failed runs and diagnostics')
    if any((now - instant(item['created_at'])).total_seconds() < COOLDOWN_SECONDS for item in reservations):
        return {'dispatch': False, 'reason': 'recovery cooldown has not elapsed'}
    return {'dispatch': True, 'reason': 'content verification failed and bounded recovery is available'}


def gh(*args):
    result = subprocess.run(['gh', 'api', *args], capture_output=True, text=True, timeout=90)
    if result.returncode:
        # gh errors can include account or response detail; do not echo raw output.
        raise RecoveryError(f'GitHub API request failed (gh exit {result.returncode}); inspect Actions permissions or service availability')
    if '--include' in args:
        return result.stdout
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise RecoveryError('GitHub API returned invalid JSON') from error


def paginated(path, key):
    pages = gh(path, '--paginate', '--slurp')
    if not isinstance(pages, list) or not pages or any(
            not isinstance(page, dict) or not isinstance(page.get(key), list) for page in pages):
        raise RecoveryError(f'invalid GitHub {key} response')
    items = [item for page in pages for item in page[key]]
    if pages[0].get('total_count', 0) > len(items):
        raise RecoveryError(f'incomplete GitHub {key} listing; refusing to infer a missed run or missing reservation')
    return items


def list_runs(repo, workflow, dispatched_since=None):
    path = f'repos/{repo}/actions/workflows/{workflow}/runs?branch=main&per_page=100'
    if dispatched_since is not None:
        path += '&event=workflow_dispatch'
        since = dispatched_since
    elif workflow == WORKFLOWS['primary']:
        # Re-runs keep the original created_at for up to 30 days. Include
        # that entire window, then classify each attempt by run_started_at.
        since = datetime.now(timezone.utc) - timedelta(days=32)
    else:
        # Pages has a high volume of completed deployments. One active run
        # is sufficient to hold, irrespective of when it was first created.
        for status in ACTIVE:
            page = gh(f'{path}&status={status}')
            if not isinstance(page, dict) or not isinstance(page.get('workflow_runs'), list):
                raise RecoveryError('invalid GitHub Pages run response')
            active = [run for run in page['workflow_runs'] if run.get('status') in ACTIVE]
            if active:
                return active
        return []
    start = since.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    return paginated(f'{path}&created=%3E%3D{start}', 'workflow_runs')


def list_artifacts(repo):
    # The artifact API accepts exact names, not a date prefix or creation
    # range. Never cut off the ledger based on the first old artifact.
    return paginated(f'repos/{repo}/actions/artifacts?per_page=100', 'artifacts')


def primary_runs_today(runs, now):
    """Ignore previews, including failures, and use the start of this attempt in JST."""
    today = now.astimezone(JST).date()
    relevant = []
    for run in runs:
        manual = run.get('event') == 'workflow_dispatch'
        if manual and run.get('display_title') == PREVIEW_TITLE:
            continue
        # A queued re-run can still carry the original attempt's timestamps.
        # Never compete with another publisher even across JST midnight.
        if run.get('status') in ACTIVE:
            return [run]
        started = instant(run.get('run_started_at') or run.get('created_at'))
        if started.astimezone(JST).date() != today:
            continue
        if run.get('event') != 'schedule' and not (manual and run.get('display_title') == PUBLISH_TITLE):
            raise RecoveryError('cannot identify primary workflow mode; no unclassified retry')
        relevant.append((started, run))
    return [run for _, run in sorted(relevant, key=lambda item: item[0], reverse=True)]


def main_already_published(repo, now):
    # The checked-out main can become stale between verification and dispatch.
    # Even a damaged same-day edition requires inspection, never replacement.
    data = gh(f'repos/{repo}/contents/daily-news/data.json?ref=main',
              '-H', 'Accept: application/vnd.github.raw+json')
    if not isinstance(data, dict) or not isinstance(data.get('date'), str):
        raise RecoveryError('cannot determine daily edition on main')
    return date.fromisoformat(data['date']) >= now.astimezone(JST).date()


def dispatch_workflow(repo, workflow, now, prior_runs):
    primary = workflow == WORKFLOWS['primary']
    fields = ['-f', 'ref=main']
    if primary:
        fields.extend(['-f', 'inputs[mode]=publish'])
    response = gh(f'repos/{repo}/actions/workflows/{workflow}/dispatches', '--method', 'POST', '--include', *fields)
    headers, _, body = response.replace('\r\n', '\n').partition('\n\n')
    if re.match(r'^HTTP/\S+ 200\b', headers):
        try:
            details = json.loads(body)
        except json.JSONDecodeError:
            details = None
        run_id = details.get('workflow_run_id') if isinstance(details, dict) else None
        if type(run_id) is not int or run_id <= 0:
            raise RecoveryError('HTTP 200 missing valid workflow_run_id; reservation retained, no repeat POST')
        return {'run_id': run_id, 'url': f'https://github.com/{repo}/actions/runs/{run_id}',
                'reason': 'dispatch acknowledged; publication remains pending'}
    if not re.match(r'^HTTP/\S+ 204\b', headers):
        raise RecoveryError('workflow_dispatch was not acknowledged with HTTP 200 or 204; reservation retained, no repeat POST')
    previous_ids = {run.get('id') for run in prior_runs}
    since = now - timedelta(seconds=5)
    for attempt in range(6):
        if attempt:
            time.sleep(5)
        for run in list_runs(repo, workflow, since):
            if primary and run.get('display_title') != PUBLISH_TITLE:
                continue
            if run.get('id') not in previous_ids and run.get('event') == 'workflow_dispatch' and instant(run['created_at']) >= since:
                return {'run_id': run['id'], 'url': run.get('html_url'), 'reason': 'dispatch acknowledged and workflow run visible; publication remains pending'}
    raise RecoveryError('workflow_dispatch acknowledged but run not visible after six checks; reservation retained, no repeat POST')


def primary_retry_eligible(latest, diagnostic):
    if latest is None or latest.get('conclusion') == 'timed_out':
        return True
    if latest.get('conclusion') == 'success':
        raise RecoveryError('primary already succeeded but main is stale; inspect publication before retrying')
    reason = (diagnostic or {}).get('failure_reason', 'missing diagnostic')
    if latest.get('conclusion') == 'failure' and isinstance(reason, str) and reason in TRANSIENT_REASONS:
        return True
    raise RecoveryError('latest primary failure is not retryable; inspect diagnostics and fix configuration/quality first')


def primary_diagnostic(repo, run):
    if run.get('conclusion') != 'failure':
        return None
    run_id = str(run['id'])
    attempt = str(run.get('run_attempt', 1))
    with tempfile.TemporaryDirectory(prefix='daily-recovery-') as directory:
        result = subprocess.run(['gh', 'run', 'download', run_id, '--repo', repo,
                                 '--name', f'daily-quality-{run_id}-{attempt}', '--dir', directory],
                                capture_output=True, text=True, timeout=90)
        if result.returncode:
            raise RecoveryError('primary failure diagnostics could not be downloaded; no unclassified retry')
        paths = sorted(Path(directory).rglob('daily_quality_*.json'))
        if len(paths) != 1:
            raise RecoveryError('primary failure diagnostics are missing or ambiguous; no unclassified retry')
        data = json.loads(paths[0].read_text(encoding='utf-8'))
        day = instant(run.get('run_started_at') or run.get('created_at')).astimezone(JST).date()
        if not isinstance(data, dict) or data.get('status') != 'failed' or data.get('date') != day.isoformat():
            raise RecoveryError('primary failure diagnostic is invalid or for a different JST day')
        return data


def emit(values):
    print(json.dumps(values, ensure_ascii=False))
    output = os.environ.get('GITHUB_OUTPUT')
    if output:
        with open(output, 'a', encoding='utf-8') as stream:
            for key, value in values.items():
                stream.write(f'{key}={str(value).lower() if isinstance(value, bool) else value}\n')


def reservation_name(kind, now):
    run_id = os.environ.get('GITHUB_RUN_ID', '')
    attempt = os.environ.get('GITHUB_RUN_ATTEMPT', '')
    if not run_id.isdigit() or not attempt.isdigit():
        raise RecoveryError('Actions run ID and attempt are required for a unique reservation')
    return ledger_prefix(kind, now) + f'{run_id}-{attempt}'


def check_reservation(path, artifacts, kind, now):
    reservation = json.loads(path.read_text(encoding='utf-8'))
    name = reservation.get('name') if isinstance(reservation, dict) else None
    if not isinstance(name, str) or reservation.get('kind') != kind or not name.startswith(ledger_prefix(kind, now)):
        raise RecoveryError('recovery reservation does not match kind/current JST day')
    matching = [item for item in artifacts if item.get('name') == name]
    if len(matching) != 1 or matching[0].get('expired'):
        raise RecoveryError('unique reservation artifact is not visible; no dispatch without durable retry accounting')
    if name != reservation_name(kind, now):
        raise RecoveryError('reservation belongs to another Actions run or attempt')
    return name


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kind', required=True, choices=WORKFLOWS)
    parser.add_argument('--missed-only', action='store_true',
                        help='Use an existing hourly probe only for the first missing primary run.')
    parser.add_argument('--repo', default=os.environ.get('GITHUB_REPOSITORY'))
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--plan', action='store_true')
    modes.add_argument('--dispatch', action='store_true')
    parser.add_argument('--reservation', type=Path, default=Path('daily-recovery-state/reservation.json'))
    args = parser.parse_args(argv)
    try:
        if not args.repo or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', args.repo):
            raise RecoveryError('valid repository owner/name is required')
        now = datetime.now(timezone.utc)
        if args.missed_only and args.kind != 'primary':
            raise RecoveryError('missed-only is only valid for the primary')
        workflow = WORKFLOWS[args.kind]
        runs = list_runs(args.repo, workflow)
        if args.kind == 'primary':
            runs = primary_runs_today(runs, now)
        elif not runs:
            # A reusable Pages job is listed under its caller. Do not spend
            # a Pages repair attempt while that caller is publishing.
            primary = primary_runs_today(list_runs(args.repo, WORKFLOWS['primary']), now)
            runs = [run for run in primary if run.get('status') in ACTIVE]
            if not runs:
                runs = list_runs(args.repo, COMPATIBILITY_WORKFLOW)
        artifacts = list_artifacts(args.repo)
        if args.dispatch:
            name = check_reservation(args.reservation, artifacts, args.kind, now)
            artifacts = [item for item in artifacts if item.get('name') != name]
        # Repeat every decision after upload. A publisher or another reservation
        # might have appeared in the meantime.
        if args.missed_only and (runs or not missed_primary_window(now) or any(
                item.get('name', '').startswith(ledger_prefix('primary', now)) for item in artifacts)):
            emit({'dispatch': False, 'reason': 'outside the missing-run window or an attempt already exists'})
            return 0
        plan = plan_recovery(runs, artifacts, args.kind, now)
        if plan['dispatch'] and args.kind == 'primary':
            if not runs and now.astimezone(JST).strftime('%H:%M') < PRIMARY_START_JST:
                plan = {'dispatch': False, 'reason': 'scheduled primary is not due yet'}
            elif main_already_published(args.repo, now):
                plan = {'dispatch': False, 'reason': 'main already has this or a newer edition; inspect Pages or publication checks'}
            else:
                latest = runs[0] if runs else None
                diagnostic = primary_diagnostic(args.repo, latest) if latest else None
                primary_retry_eligible(latest, diagnostic)
        if not plan['dispatch']:
            emit(plan)
        elif args.plan:
            name = reservation_name(args.kind, now)
            args.reservation.parent.mkdir(parents=True, exist_ok=True)
            args.reservation.write_text(json.dumps({'name': name, 'kind': args.kind, 'created_at': now.isoformat()}), encoding='utf-8')
            plan['reservation_name'] = name
            emit(plan)
        else:
            # Attempts use distinct artifact names. Claim this one locally before
            # the only POST, even if its response or the visibility check fails.
            try:
                args.reservation.with_name(f'{name}.used').touch(exist_ok=False)
            except FileExistsError as error:
                raise RecoveryError('reservation already used; no repeat POST') from error
            emit(dispatch_workflow(args.repo, workflow, now, runs))
        return 0
    except (RecoveryError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f'::error::{error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
