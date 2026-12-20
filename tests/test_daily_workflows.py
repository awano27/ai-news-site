from __future__ import annotations

from datetime import datetime, timezone
from fnmatch import fnmatchcase
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 10, 9, 22, 0, tzinfo=timezone.utc)  # October 10 JST


def workflow(name):
    return yaml.safe_load((ROOT / '.github/workflows' / name).read_text())


def events(data):
    return data.get('on', data.get(True, {}))


def recovery():
    script = ROOT / 'scripts/daily_recovery.py'
    assert script.exists(), 'Missing bounded recovery controller'
    spec = importlib.util.spec_from_file_location('daily_recovery', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('name', ['ai-news.yml', 'update-news.yml', 'presentations-daily.yml', 'deploy-pages.yml.disabled'])
def test_retired_producers_are_deleted_not_left_as_dormant_writers(name):
    assert not (ROOT / '.github/workflows' / name).exists()


def test_every_workflow_declares_top_level_permissions():
    for path in sorted((ROOT / '.github/workflows').glob('*.yml')):
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
        assert isinstance(data.get('permissions'), dict), path.name


def test_cloud_daily_validates_quality_before_publish_and_keeps_diagnostics():
    data = workflow('auto-daily-report-cloud-fallback.yml')
    mode = events(data)['workflow_dispatch']['inputs']['mode']
    assert mode['default'] == 'preview' and mode['options'] == ['preview', 'publish']
    assert data['run-name'].startswith('Daily report ')
    assert "&& 'publish' || 'preview'" in data['run-name']
    publish = data['jobs']['primary']['env']['PUBLISH']
    assert "github.ref == 'refs/heads/main'" in publish
    assert "github.event_name == 'schedule' || inputs.mode == 'publish'" in publish
    steps = data['jobs']['primary']['steps']
    runs = '\n'.join(s.get('run', '') for s in steps)
    assert runs.index('run_cloud_basic.sh') < runs.rindex('check_daily_publication.py') < runs.index('publish_daily_report.py')
    assert 'sync_daily_search.py' not in runs and 'build-homepage-latest.js' not in runs
    main = (ROOT / 'src/auto_collect/main.py').read_text(encoding='utf-8')
    assert main.index('sync_daily_search.py') < main.index('build-homepage-latest.js') < main.index('check_daily_publication.py')
    publisher = next(s for s in steps if 'publish_daily_report.py' in s.get('run', ''))
    assert "env.PUBLISH == 'true'" in publisher['if'] and "env.QUALITY_ONLY == 'false'" in publisher['if']
    assert '--edition basic --require-quality' in publisher['run'] and '--push' in publisher['run']
    diagnostics = [s for s in steps if s.get('uses', '').startswith('actions/upload-artifact@')]
    assert any(s.get('if') == 'failure()' and 'logs/auto_collect/daily_quality_' in str(s.get('with')) for s in diagnostics)
    assert '|| true' not in runs


def test_pages_explicitly_follows_successful_cloud_run_on_current_main():
    data = workflow('pages.yml')
    triggers = events(data)
    assert 'workflow_call' in triggers
    assert triggers['workflow_call']['inputs']['expected_day'] == {'type': 'string', 'required': True}
    assert data['env']['EXPECTED_DAY'] == '${{ inputs.expected_day }}'
    assert 'Auto Daily Report — Cloud Primary' not in triggers['workflow_run']['workflows']
    assert triggers['workflow_run']['types'] == ['completed']
    assert 'success' in data['jobs']['build']['if']
    cloud = workflow('auto-daily-report-cloud-fallback.yml')['jobs']
    pages = cloud['pages']
    assert pages['uses'] == './.github/workflows/pages.yml' and pages['needs'] == 'primary'
    assert "needs.primary.result == 'success'" in pages['if']
    assert "github.ref == 'refs/heads/main'" in pages['if']
    assert "inputs.mode == 'publish'" in pages['if'] and "github.event_name == 'schedule'" in pages['if']
    assert "needs.primary.outputs.generated == 'true'" in pages['if']
    assert "steps.plan.outputs.generate" in cloud['primary']['outputs']['generated']
    assert 'steps.plan.outputs.report_date' in cloud['primary']['outputs']['report_date']
    assert pages['with']['expected_day'] == '${{ needs.primary.outputs.report_date }}'
    assert 'report_date={today}' in next(s for s in cloud['primary']['steps'] if s.get('id') == 'plan')['run']
    assert pages['permissions'] == {'contents': 'read', 'pages': 'write', 'id-token': 'write'}
    steps = data['jobs']['build']['steps']
    checkout = next(s for s in steps if s.get('uses', '').startswith('actions/checkout@'))
    assert checkout['with']['ref'] == 'main'
    runs = '\n'.join(s.get('run', '') for s in steps)
    assert runs.index('sync_daily_search.py') < runs.index('build-homepage-latest.js')
    assert runs.count('sync_daily_search.py') == 1 and 'build_search_index.py' not in runs
    assert runs.index('build_sitemap.py') < runs.index('stage_pages_site.py')
    assert 'check_daily_publication.py' in runs
    verify = data['jobs']['verify']
    assert 'deploy' in verify['needs']
    assert '--base-url' in str(verify)
    assert '--require-quality' in str(verify)
    assert '--require-archive' in runs and '--require-archive' in str(verify)
    for code in (runs, '\n'.join(s.get('run', '') for s in verify['steps'])):
        assert '--date "${EXPECTED_DAY:-$REPORT_DATE}"' in code
        assert '-n "$EXPECTED_DAY" ]]' in code and 'QUALITY_FLAG+=(--require-quality)' in code
    assert 'git push' not in str(data)


def test_compatibility_feed_tracks_only_legacy_snapshots_and_keeps_regular_runs():
    job = workflow('generate-daily-news-json.yml')
    triggers = events(job)
    assert 'workflow_dispatch' in triggers and triggers['schedule'] == [{'cron': '0 0 * * *'}]
    assert triggers['push']['branches'] == ['main']
    patterns = triggers['push']['paths']
    assert all('*' not in p and '?' not in p for p in patterns)
    def triggers_job(*paths):
        return any(fnmatchcase(path, pattern) for path in paths for pattern in patterns)
    current = ['input/day/1214.txt', 'daily-news/data.json', 'public-pages/news/daily/2026-12-14.json',
               'public-pages/news/search_index.json', 'news/latest.json', 'index.html']
    assert not triggers_job(*current)
    for suffix in ('.json', '_daily.json'):
        legacy = 'public-pages/news/2026-12-14' + suffix
        assert triggers_job(legacy) and triggers_job(legacy, *current)
    assert not triggers_job('public-pages/news/2026-12-14-something.json', 'public-pages/news/version.json')
    assert 'Generate Daily News JSON' not in events(workflow('pages.yml'))['workflow_run']['workflows']
    assert 'Daily Archive and Build' in events(workflow('pages.yml'))['workflow_run']['workflows']
    assert job['permissions'] == {'contents': 'read'}
    writer = job['jobs']['generate-json']
    assert writer['permissions'] == {'contents': 'write'}
    assert writer['concurrency'] == {'group': 'repo-push', 'cancel-in-progress': False}
    assert writer['outputs']['changed'] == '${{ steps.check_changes.outputs.changed }}'
    assert '--require-quality --require-archive' in str(writer['steps'])
    commands = '\n'.join(s.get('run', '') for s in writer['steps'])
    assert 'build_sitemap.py' not in commands and 'sitemap.xml' not in commands
    deploy = job['jobs']['pages']
    assert deploy['needs'] == 'generate-json' and deploy['uses'] == './.github/workflows/pages.yml'
    assert "needs.generate-json.result == 'success'" in deploy['if']
    assert "needs.generate-json.outputs.changed == 'true' || github.run_attempt > 1" in deploy['if']
    assert "github.event_name == 'workflow_dispatch' && inputs.redeploy" in deploy['if']
    option = triggers['workflow_dispatch']['inputs']['redeploy']
    assert option['type'] == 'boolean' and option['default'] is False
    identity = next(step for step in writer['steps'] if step.get('id') == 'publication')
    assert 'if' not in identity and 'report_date=' in identity['run']
    assert "needs.generate-json.outputs.report_date != ''" in deploy['if']
    assert deploy['with']['expected_day'] == '${{ needs.generate-json.outputs.report_date }}'
    assert deploy['permissions'] == {'contents': 'read', 'pages': 'write', 'id-token': 'write'}


@pytest.mark.parametrize(('name', 'mode'), [('auto-daily-report-safety.yml', 'primary'), ('pages-heal.yml', 'pages')])
def test_watchdogs_validate_content_reserve_attempt_then_dispatch(name, mode):
    data = workflow(name)
    assert data['permissions']['actions'] == 'write'
    assert data['permissions']['contents'] == 'read'
    assert data['concurrency']['cancel-in-progress'] is False
    text = str(data)
    assert 'check_daily_publication.py' in text and '--require-archive' in text
    assert f'--kind {mode}' in text
    assert '--plan' in text and '--dispatch' in text
    assert 'actions/upload-artifact@v4' in text
    assert '|| true' not in text
    assert '/pages/builds' not in text


def test_morning_alert_verifies_today_without_triggering_cloud_generation():
    data = workflow('auto-daily-report-safety.yml')
    assert {'cron': '30 0 * * *'} in events(data)['schedule']
    job = data['jobs']['check-and-heal']
    assert job['env']['TZ'] == 'Asia/Tokyo'
    steps = job['steps']
    probe = next(s for s in steps if s.get('id') == 'publication')['run']
    assert 'GITHUB_EVENT_NAME' in probe and 'date +%H%M' in probe and '"0930"' in probe
    assert 'date +%F' in probe and '--require-quality --require-archive' in probe
    assert 'GITHUB_STEP_SUMMARY' in probe and '::error' in probe
    alert = next(s for s in steps if s.get('run') == 'exit 1')
    plan = next(s for s in steps if s.get('id') == 'recovery')
    assert "github.event.schedule == '30 0 * * *'" in alert['if']
    assert "github.event.schedule != '30 0 * * *'" in plan['if']
    assert "healthy == 'false'" in alert['if'] and "healthy == 'false'" in plan['if']
    assert '--root . --date "$day" --require-quality --require-archive' in probe
    assert 'main_ready=true' in probe and 'main_ready=false' in probe
    assert "main_ready == 'true'" in alert['if'] and "main_ready == 'false'" in plan['if']
    assert 'NVIDIA' not in str(job) and 'secrets.' not in str(job)
    assert "github.event.repository.visibility == 'public'" in job['if']
    assert "github.ref == 'refs/heads/main'" in job['if']


def marker(number, minute=0, day='2026-10-10'):
    return {'name': f'daily-recovery-primary-{day}-{number}-1', 'created_at': f'2026-10-09T21:{minute:02d}:00Z', 'expired': False}


def test_scheduled_pages_probe_shares_safety_ledger_for_missed_runs_only():
    pages = workflow('pages-heal.yml')
    assert events(pages)['schedule'] == [{'cron': '17 * * * *'}]
    job = pages['jobs']['missing-primary']
    assert job['uses'] == './.github/workflows/auto-daily-report-safety.yml'
    assert job['with'] == {'missed_only': True}
    assert "github.event_name == 'schedule'" in job['if'] and "github.ref == 'refs/heads/main'" in job['if']
    assert "github.event.repository.visibility == 'public'" in job['if']
    assert "needs.probe.outputs.missed == 'true'" in job['if']
    assert 'check_missed_primary' in str(pages['jobs']['probe'])
    safety = workflow('auto-daily-report-safety.yml')
    assert events(safety)['workflow_call']['inputs']['missed_only'] == {'type': 'boolean', 'default': False}
    assert safety['concurrency']['group'] == 'auto-daily-report-safety'
    commands = [s['run'] for s in safety['jobs']['check-and-heal']['steps'] if 'daily_recovery.py' in s.get('run', '')]
    assert len(commands) == 2 and all("inputs.missed_only && '--missed-only'" in c for c in commands)


@pytest.mark.parametrize('hour,minute,eligible', [(6, 14, False), (6, 15, True), (22, 59, True), (23, 0, False)])
def test_hourly_missing_run_window_uses_jst_and_only_an_older_day(hour, minute, eligible):
    module = recovery()
    now = datetime(2026, 10, 10, hour, minute, tzinfo=module.JST).astimezone(timezone.utc)
    assert module.check_missed_primary('2026-10-09', now) is eligible
    assert not module.check_missed_primary('2026-10-10', now)
    assert not module.check_missed_primary('2026-10-11', now)


def test_recovery_skips_active_workflow_and_refuses_exhausted_jst_budget():
    module = recovery()
    assert module.plan_recovery([{'status': 'in_progress'}], [], 'primary', NOW)['dispatch'] is False
    with pytest.raises(module.RecoveryError, match='exhausted'):
        module.plan_recovery([], [marker(1), marker(2)], 'primary', NOW)


def test_recovery_counts_failed_attempt_reservations_and_observes_cooldown():
    module = recovery()
    assert module.plan_recovery([], [marker(1)], 'primary', NOW)['dispatch'] is True
    recent = marker(1)
    recent['created_at'] = '2026-10-09T21:55:00Z'
    result = module.plan_recovery([], [recent], 'primary', NOW)
    assert result['dispatch'] is False
    assert 'cooldown' in result['reason']
    # Yesterday's reservations cannot exhaust today's JST budget.
    assert module.plan_recovery([], [marker(1, day='2026-10-09'), marker(2, day='2026-10-09')], 'primary', NOW)['dispatch'] is True


def test_ledger_includes_late_pages_and_rejects_truncated_results(monkeypatch):
    module = recovery()
    pages = [{'total_count': 3, 'artifacts': [marker(1, day='2026-10-09')]},
             {'artifacts': [marker(2), marker(3)]}]
    monkeypatch.setattr(module, 'gh', lambda *args: pages)
    with pytest.raises(module.RecoveryError, match='exhausted'):
        module.plan_recovery([], module.list_artifacts('owner/repo'), 'primary', NOW)
    pages.pop()
    with pytest.raises(module.RecoveryError, match='incomplete'):
        module.list_artifacts('owner/repo')


@pytest.mark.parametrize('target', ['requested', 'pending', 'waiting', 'queued', 'in_progress', None])
def test_pages_only_needs_active_status_probes_not_full_history(monkeypatch, target):
    module = recovery()
    calls = []

    def gh(path):
        assert 'branch=main' in path and '&status=' in path
        status = path.split('&status=')[1]
        calls.append(status)
        if status == target:
            return {'total_count': 5000, 'workflow_runs': [{'status': status}]}
        return {'total_count': 0, 'workflow_runs': []}

    monkeypatch.setattr(module, 'gh', gh)
    runs = module.list_runs('owner/repo', 'pages.yml')
    assert module.plan_recovery(runs, [], 'pages', NOW)['dispatch'] is (target is None)
    assert len(calls) <= 5


def test_dispatch_checks_http_response_and_visible_run_without_ignoring_api_errors(monkeypatch):
    module = recovery()
    calls = []
    def gh(*args):
        calls.append(args)
        if '--method' in args:
            return 'HTTP/2.0 204 No Content\r\n\r\n'
        return [{'workflow_runs': [{'id': 42, 'event': 'workflow_dispatch', 'created_at': '2026-10-09T22:00:01Z', 'html_url': 'https://github.com/owner/repo/actions/runs/42'}]}]
    monkeypatch.setattr(module, 'gh', gh)
    monkeypatch.setattr(module.time, 'sleep', lambda _: None)
    result = module.dispatch_workflow('owner/repo', 'pages.yml', NOW, [])
    assert result['run_id'] == 42
    assert '--include' in calls[0]
    assert any('ref=main' in value for value in calls[0])
    assert 'inputs[mode]=publish' not in calls[0]
    assert 'event=workflow_dispatch&created=%3E%3D2026-10-09T21:59:55Z' in calls[1][0]
    monkeypatch.setattr(module, 'gh', lambda *args: 'HTTP/2.0 403 Forbidden\r\n\r\n')
    with pytest.raises(module.RecoveryError, match='204'):
        module.dispatch_workflow('owner/repo', 'pages.yml', NOW, [])


def test_dispatch_visibility_wait_is_finite_and_does_not_repeat_post(monkeypatch):
    module = recovery()
    calls = []
    def gh(*args):
        calls.append(args)
        if '--method' in args:
            return 'HTTP/2.0 204 No Content\r\n\r\n'
        return [{'workflow_runs': []}]
    monkeypatch.setattr(module, 'gh', gh)
    monkeypatch.setattr(module.time, 'sleep', lambda _: None)
    with pytest.raises(module.RecoveryError, match='not visible'):
        module.dispatch_workflow('owner/repo', 'pages.yml', NOW, [])
    assert sum('--method' in c for c in calls) == 1
    assert len(calls) <= 7


@pytest.mark.parametrize('reason', ['network_error', 'http_429', 'http_500', 'http_502', 'http_503', 'http_504', 'collection_unavailable', 'transient_generation_failed'])
def test_primary_retry_allows_only_classified_transient_failures(reason):
    module = recovery()
    assert module.primary_retry_eligible({'conclusion': 'failure'}, {'failure_reason': reason}) is True


@pytest.mark.parametrize('reason', ['model_not_configured', 'api_key_missing', 'production_entitlement_unverified', 'http_403', 'http_404', 'japanese_quality_failed', 'render_or_validation_failed', '', 'unknown'])
def test_primary_retry_blocks_permanent_or_unknown_failures(reason):
    module = recovery()
    with pytest.raises(module.RecoveryError, match='not retryable'):
        module.primary_retry_eligible({'conclusion': 'failure'}, {'failure_reason': reason})


def test_missing_schedule_and_timeout_are_retryable_but_cancelled_is_not():
    module = recovery()
    assert module.primary_retry_eligible(None, None)
    assert module.primary_retry_eligible({'conclusion': 'timed_out'}, None)
    with pytest.raises(module.RecoveryError, match='not retryable'):
        module.primary_retry_eligible({'conclusion': 'cancelled'}, None)


def test_offline_daily_ci_covers_push_and_pr_without_provider_secrets():
    path = ROOT / '.github/workflows/daily-pipeline-tests.yml'
    assert path.exists(), 'Missing offline daily regression workflow'
    data = workflow(path.name)
    assert 'push' in events(data) and 'pull_request' in events(data)
    assert 'schedule' not in events(data)
    text = str(data)
    for name in ['daily_quality', 'auto_collect_main', 'build_search_index', 'sync_daily_search', 'daily_publication',
                 'daily_editions', 'daily_edition_display', 'daily_news_publication_priority', 'daily_workflows',
                 'daily_resilience', 'publish_daily_report', 'finalize_daily_search', 'build_homepage_latest']:
        assert f'tests/test_{name}.py' in text
    assert 'secrets.' not in text
    assert 'daily_override_automation' not in text


@pytest.fixture
def primary(monkeypatch, tmp_path):
    """Exercise the actual plan and dispatch CLI without any GitHub access."""
    module = recovery()
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return state.now.astimezone(tz)

    monkeypatch.setattr(module, 'datetime', Clock)
    monkeypatch.delenv('GITHUB_OUTPUT', raising=False)
    for key in ('NVIDIA_MODEL', 'NVIDIA_API_KEY', 'NVIDIA_PRODUCTION_USE_CONFIRMED'):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv('GITHUB_RUN_ID', '7')
    monkeypatch.setenv('GITHUB_RUN_ATTEMPT', '1')
    state = SimpleNamespace(module=module, now=NOW, runs=[], artifacts=[], posts=[], queries=[], main_day='2026-10-09',
                            reservation=tmp_path / 'reservation.json',
                            response='HTTP/2 200 OK\r\ncontent-type: application/json\r\n\r\n{"workflow_run_id":42}')

    def gh(path, *args):
        if '--method' in args:
            assert path == 'repos/owner/repo/actions/workflows/auto-daily-report-cloud-fallback.yml/dispatches'
            assert 'POST' in args and 'ref=main' in args and 'inputs[mode]=publish' in args
            state.posts.append(args)
            return state.response
        if '/runs?branch=main' in path:
            state.queries.append(path)
            return [{'workflow_runs': state.runs}]
        if '/actions/artifacts?' in path:
            return [{'artifacts': state.artifacts}]
        assert path == 'repos/owner/repo/contents/daily-news/data.json?ref=main'
        assert 'Accept: application/vnd.github.raw+json' in args
        return {'date': state.main_day}

    monkeypatch.setattr(module, 'gh', gh)
    monkeypatch.setattr(module.subprocess, 'run', lambda *a, **k: pytest.fail('unexpected external command'))
    monkeypatch.setattr(module.time, 'sleep', lambda _: None)
    state.cli = lambda mode, *options: module.main(['--kind', 'primary', '--repo', 'owner/repo',
                                                  '--reservation', str(state.reservation), mode, *options])
    return state


def daily_run(**changes):
    return {'id': 123, 'event': 'schedule', 'status': 'completed', 'conclusion': 'failure',
            'created_at': '2026-10-09T20:53:00Z', 'display_title': 'Daily report publish', **changes}


def test_hourly_probe_can_fill_a_missing_run_exactly_once_in_the_shared_budget(primary):
    primary.runs = [daily_run(event='workflow_dispatch', display_title='Daily report preview')]
    assert primary.cli('--plan', '--missed-only') == 0
    assert json.loads(primary.reservation.read_text())['name'] == marker(7)['name']
    primary.artifacts = [marker(7)]
    assert primary.cli('--dispatch', '--missed-only') == 0
    assert len(primary.posts) == 1
    primary.reservation = primary.reservation.with_name('next.json')
    assert primary.cli('--plan', '--missed-only') == 0
    assert not primary.reservation.exists() and len(primary.posts) == 1


@pytest.mark.parametrize('change', ['started', 'timed_out', 'published', 'other_reservation', 'too_late'])
def test_hourly_dispatch_rechecks_and_never_retries_a_previous_run(primary, change):
    assert primary.cli('--plan', '--missed-only') == 0
    primary.artifacts = [marker(7)]
    if change == 'started':
        primary.runs = [daily_run(status='queued', conclusion=None)]
    elif change == 'timed_out':
        primary.runs = [daily_run(conclusion='timed_out')]
    elif change == 'published':
        primary.main_day = '2026-10-10'
    elif change == 'other_reservation':
        primary.artifacts.append(marker(6))
    else:
        primary.now = datetime(2026, 10, 10, 14, 0, tzinfo=timezone.utc)
    assert primary.cli('--dispatch', '--missed-only') == 0
    assert not primary.posts


def test_pages_repair_waits_for_nested_cloud_deploy_but_not_preview(primary, monkeypatch, capsys):
    module = primary.module
    monkeypatch.setattr(module, 'list_runs', lambda repo, workflow:
                        primary.runs if workflow == module.WORKFLOWS['primary'] else [])
    args = ['--kind', 'pages', '--repo', 'owner/repo', '--plan', '--reservation', str(primary.reservation)]
    primary.runs = [daily_run(status='in_progress', conclusion=None)]
    assert module.main(args) == 0
    assert 'queued or in progress' in capsys.readouterr().out and not primary.reservation.exists()
    primary.runs = [daily_run(event='workflow_dispatch', display_title='Daily report preview',
                              status='in_progress', conclusion=None)]
    assert module.main(args) == 0
    assert json.loads(primary.reservation.read_text())['kind'] == 'pages'


def test_pages_repair_waits_for_compatibility_publisher(primary, monkeypatch, capsys):
    module = primary.module
    monkeypatch.setattr(module, 'list_runs', lambda repo, workflow:
                        [daily_run(status='in_progress', conclusion=None)]
                        if workflow == 'generate-daily-news-json.yml' else [])
    args = ['--kind', 'pages', '--repo', 'owner/repo', '--plan', '--reservation', str(primary.reservation)]
    assert module.main(args) == 0
    assert 'queued or in progress' in capsys.readouterr().out and not primary.reservation.exists()


def test_missed_schedule_ignores_previous_day_and_preview_and_publishes_once(primary, capsys):
    primary.runs = [
        daily_run(created_at='2026-10-09T14:59:59Z'),
        daily_run(event='workflow_dispatch', display_title='Daily report preview'),
        daily_run(event='workflow_dispatch', display_title='Daily report preview', status='in_progress', conclusion=None),
    ]
    assert primary.cli('--plan') == 0
    assert 'created=%3E%3D2026-09-07T22:00:00Z' in primary.queries[0]
    assert json.loads(primary.reservation.read_text())['name'] == marker(7)['name']
    assert not primary.posts
    primary.artifacts = [marker(7)]
    assert primary.cli('--dispatch') == 0
    dispatched = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert dispatched['run_id'] == 42 and dispatched['url'] == 'https://github.com/owner/repo/actions/runs/42'
    assert primary.cli('--dispatch') == 1
    assert 'already used' in capsys.readouterr().err and len(primary.posts) == 1


def test_a_manual_check_before_daily_schedule_does_not_treat_it_as_missed(primary, capsys):
    primary.now = NOW.replace(hour=20, minute=52)
    assert primary.cli('--plan') == 0
    assert 'not due yet' in capsys.readouterr().out
    assert not primary.reservation.exists() and not primary.posts


@pytest.mark.parametrize('body', ['', 'not json', '{}', '{"workflow_run_id":false}', '{"workflow_run_id":0}'])
def test_ambiguous_http_200_never_repeats_post(primary, body, capsys):
    primary.response = 'HTTP/2.0 200 OK\n\n' + body
    assert primary.cli('--plan') == 0
    primary.artifacts = [marker(7)]
    assert primary.cli('--dispatch') == 1
    assert 'workflow_run_id' in capsys.readouterr().err
    assert primary.cli('--dispatch') == 1
    assert len(primary.posts) == 1


def test_http_204_primary_visibility_excludes_concurrent_preview(primary):
    primary.response = 'HTTP/2 204 No Content\r\n\r\n'
    manual = dict(event='workflow_dispatch', created_at='2026-10-09T22:00:01Z')
    primary.runs = [daily_run(**manual, id=55, display_title='Daily report preview'),
                    daily_run(**manual, id=56)]
    result = primary.module.dispatch_workflow('owner/repo', primary.module.WORKFLOWS['primary'], NOW, [])
    assert result['run_id'] == 56 and len(primary.posts) == 1


@pytest.mark.parametrize('status', ['queued', 'in_progress', 'waiting', 'pending', 'requested'])
def test_recheck_does_not_post_when_primary_started_since_reservation(primary, status, capsys):
    assert primary.cli('--plan') == 0
    primary.artifacts = [marker(7)]
    primary.runs = [daily_run(status=status, conclusion=None)]
    assert primary.cli('--dispatch') == 0
    assert 'queued or in progress' in capsys.readouterr().out and not primary.posts


def test_queued_rerun_with_original_timestamp_is_still_active(primary, capsys):
    primary.runs = [daily_run(status='queued', conclusion=None, run_attempt=2,
                              created_at='2026-10-01T14:30:00Z', run_started_at=None)]
    assert primary.cli('--plan') == 0
    assert 'queued or in progress' in capsys.readouterr().out
    assert not primary.reservation.exists() and not primary.posts


@pytest.mark.parametrize('after_reservation', [True, False])
def test_main_already_published_requires_pages_only(primary, after_reservation, capsys):
    if after_reservation:
        assert primary.cli('--plan') == 0
        primary.artifacts = [marker(7)]
    primary.main_day = '2026-10-10'
    assert primary.cli('--dispatch' if after_reservation else '--plan') == 0
    assert 'inspect Pages' in capsys.readouterr().out and not primary.posts
    assert primary.reservation.exists() is after_reservation


@pytest.mark.parametrize('run', [daily_run(conclusion='cancelled'), daily_run(conclusion='success'),
                                 daily_run(event='workflow_dispatch', display_title='unrecognized')])
def test_unknown_or_successful_run_is_not_a_missed_schedule(primary, run):
    primary.runs = [run]
    assert primary.cli('--plan') == 1
    assert not primary.reservation.exists() and not primary.posts


@pytest.mark.parametrize(('day', 'reason', 'allowed'), [
    ('2026-10-10', 'network_error', True),
    ('2026-10-10', 'model_digest_mismatch', False),
    ('2026-10-10', 'runtime_digest_mismatch', False),
    ('2026-10-10', 'provider_probe_failed', False),
    ('2026-10-09', 'network_error', False),
])
def test_only_exact_latest_attempt_with_today_transient_diagnostic_can_retry(primary, monkeypatch, day, reason, allowed):
    primary.runs = [daily_run(id=44, conclusion='cancelled'),
                    daily_run(id=45, event='workflow_dispatch', created_at='2026-10-09T14:30:00Z',
                              run_attempt=2, run_started_at='2026-10-09T21:20:00Z')]
    def download(command, **kwargs):
        assert command[0:4] == ['gh', 'run', 'download', '45']
        assert 'daily-quality-45-2' in command
        directory = Path(command[command.index('--dir') + 1])
        (directory / f'daily_quality_{day}.json').write_text(json.dumps(
            {'date': day, 'status': 'failed', 'failure_reason': reason}))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(primary.module.subprocess, 'run', download)
    assert primary.cli('--plan') == (0 if allowed else 1)
    assert primary.reservation.exists() is allowed and not primary.posts
    if allowed:
        primary.artifacts = [marker(7)]
        assert primary.cli('--dispatch') == 0
        assert len(primary.posts) == 1


def test_reservation_cannot_be_replayed_by_another_attempt(primary, monkeypatch, capsys):
    assert primary.cli('--plan') == 0
    primary.artifacts = [marker(7)]
    monkeypatch.setenv('GITHUB_RUN_ATTEMPT', '2')
    assert primary.cli('--dispatch') == 1
    assert 'another Actions run or attempt' in capsys.readouterr().err
    assert not primary.posts


def test_dispatch_requires_uploaded_reservation(monkeypatch, tmp_path, capsys):
    module = recovery()
    reservation = tmp_path / 'reservation.json'
    now = datetime.now(timezone.utc)
    reservation.write_text(json.dumps({'name': module.ledger_prefix('pages', now) + '1-1', 'kind': 'pages'}))
    monkeypatch.setattr(module, 'list_runs', lambda *args: [])
    monkeypatch.setattr(module, 'list_artifacts', lambda *args: [])
    monkeypatch.setattr(module, 'dispatch_workflow', lambda *args: pytest.fail('must reserve first'))
    assert module.main(['--kind', 'pages', '--repo', 'owner/repo', '--dispatch', '--reservation', str(reservation)]) == 1
    assert 'no dispatch without durable' in capsys.readouterr().err


def test_primary_installs_lean_daily_dependencies():
    data = workflow('auto-daily-report-cloud-fallback.yml')
    steps = data['jobs']['primary']['steps']
    install = next(s['run'] for s in steps if s.get('name') == 'Install deps')
    assert 'pip install -r requirements-daily.txt' in install
    assert 'pip install -r requirements.txt' not in install
    assert 'pip install -e .' not in install


def test_pages_follows_the_ranking_build_because_its_bot_push_fires_no_deploy():
    ranking = workflow('build-ranking-preview.yml')
    pusher = str(ranking['jobs']['build']['steps'][-1])
    assert 'git push' in pusher and 'secrets.' not in str(ranking)
    followed = events(workflow('pages.yml'))['workflow_run']
    assert ranking['name'] in followed['workflows'] and followed['branches'] == ['main']


def test_pages_packaging_does_not_hide_cleanup_errors():
    assert '|| true' not in str(workflow('pages.yml'))


def test_only_standalone_cron_and_archive_may_skip_a_verified_deployment():
    pages = workflow('pages.yml')['jobs']
    build = pages['build']
    assert "github.event.workflow_run.conclusion == 'success'" in build['if']
    steps = build['steps']
    probe = next(step for step in steps if step.get('id') == 'live')
    assert probe['if'] == ("github.run_attempt == 1 && inputs.expected_day == '' && "
                           "(github.event_name == 'schedule' || github.event_name == 'workflow_run')")
    assert probe['env']['BUILD_REVISION'] == '${{ steps.revision.outputs.sha }}'
    assert 'if python scripts/pages_revision.py verify-current --expect-revision "$BUILD_REVISION"; then' in probe['run']
    assert 'echo "current=true" >> "$GITHUB_OUTPUT"' in probe['run'].split('else')[0]
    assert 'current=true' not in probe['run'].split('else')[1]
    assert any('check_daily_publication.py' in s.get('run', '') for s in steps[:steps.index(probe)])
    package = steps[steps.index(probe)+1:]
    assert len(package) >= 4 and all(s.get('if') == "steps.live.outputs.current != 'true'" for s in package)
    assert build['outputs']['current'] == '${{ steps.live.outputs.current }}'
    assert pages['deploy']['needs'] == 'build' and pages['deploy']['if'] == "needs.build.outputs.current != 'true'"
    assert 'deploy' in pages['verify']['needs'] and '--check-compatibility' in str(pages['verify'])


def test_diagnostics_artifacts_match_the_actual_writer_log_directory():
    from src.auto_collect.config import LOG_DIR, PROJECT_ROOT
    paths = str(next(s for s in workflow('auto-daily-report-cloud-fallback.yml')['jobs']['primary']['steps'] if s.get('uses', '').startswith('actions/upload-artifact@'))['with']['path'])
    relative = LOG_DIR.relative_to(PROJECT_ROOT).as_posix()
    assert f'{relative}/daily_quality_*.json' in paths
    assert f'{relative}/daily_candidate_*.json' in paths


def test_legacy_archive_workflow_preserves_reviews_and_validates_whole_bundle_before_commit():
    workflow = (ROOT / '.github/workflows/daily-archive.yml').read_text(encoding='utf-8')
    assert 'public-pages/version.json' not in workflow
    assert 'git diff --cached --quiet' in workflow
    assert set(json.loads((ROOT / 'public-pages/version.json').read_bytes())) == {'sha', 'ts'}
    assert 'python tools/normalize_archive_json.py --preserve-reviewed' in workflow
    rebuild = workflow.index('node scripts/rebuild-news-indexes.js')
    generate = workflow.index('node scripts/generate-daily-news-json.js')
    verify = workflow.index('python tools/check_legacy_archive_bundle.py --base-ref HEAD')
    commit = workflow.index('git commit')
    assert rebuild < generate < verify < commit
    assert 'git add presentations/api/daily-news.json presentations/api/daily-news-latest.json' in workflow
    assert 'actions/setup-node@v4' in workflow
