"""End-to-end contract tests for local and deployed daily publication checks."""
from __future__ import annotations

import copy
from datetime import date, timedelta
import functools
import http.server
import json
from pathlib import Path
import subprocess
import sys
import threading

import pytest
from node_clock import fixed_node_clock
from src.auto_collect.copy_quality import check_record
from src.auto_collect.dedup import canonical_url, dedup_across_sections, same_story
from src.auto_collect.editorial import curate, load_history, select_report

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/check_daily_publication.py'
DATE = '2026-10-09'
ITEM = {'title': '新しい日本語の見出し', 'url': 'https://example.com/news', 'summary': '日本語でニュースの要点を説明します。', 'processing_status': 'llm', 'source': 'Example', 'type': 'news'}


def write_json(root, path, data):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')


def refresh_capture(root):
    from scripts.build_search_index import normalize_daily_payload, _daily_rows
    daily = json.loads((root / 'daily-news/data.json').read_text())
    snapshot = normalize_daily_payload(daily)
    write_json(root, f'public-pages/news/daily/{daily["date"]}.json', snapshot)
    write_json(root, 'public-pages/news/search_index.json', _daily_rows(snapshot) + [{'date': '2026-10-08', 'type': 'slide', 'title': '前日のスライド', 'url': '/presentations/day_slides/day_slide_2026_10_08.html'}])


def fixture_site(root):
    item = copy.deepcopy(ITEM)
    quality = {'status': 'passed', 'provider': 'test', 'model': 'test-model', 'article_count': 1, 'japanese_count': 1, 'sources': ['Example']}
    daily = {'date': DATE, 'total': 1, 'news_count': 1, 'items': [item], 'quality': quality}
    report = {'date': DATE, 'total': 1, 'headlines': [item]}
    write_json(root, 'daily-news/data.json', daily)
    write_json(root, 'presentations/auto_daily_report.json', report)
    write_json(root, 'public-pages/api/auto_daily_report/latest.json', report)
    refresh_capture(root)
    html = f'<meta name="report:date" content="{DATE}"><meta name="report:total" content="1"><article class="card"><h2 class="card-title"><a href="{item["url"]}">{item["title"]}</a></h2><div class="card-body">{item["summary"]}</div></article>'
    (root / 'daily-news/index.html').write_text(html, encoding='utf-8')
    (root / 'presentations/auto_daily_report.html').write_text(html.replace('class="card"', 'class="row"').replace('card-title', 'row-title').replace('card-body', 'd-summary'), encoding='utf-8')
    (root / 'index.html').write_text(f'<time id="dailyReportDate">{DATE}</time><time id="dailyNewsDate">{DATE}</time><ol id="dailyHeadlines"><li>{item["title"]}<a href="{item["url"]}">出典</a></li></ol><a href="day_slide_2026_10_08.html">前日のスライド</a>', encoding='utf-8')
    return root


@pytest.mark.parametrize(('day', 'edition', 'requested'), [
    ('2026-10-08', 'extended', None), (DATE, 'basic', 'extended'), (DATE, 'basic', None)])
def test_waiting_for_current_deployment_reads_only_the_daily_identity(day, edition, requested):
    from scripts.check_daily_publication import PublicationError, verify

    class IdentityOnly:
        def __init__(self, current_day, current_edition):
            self.value = {'date': current_day, 'edition': current_edition}

        def json(self, name):
            assert name == 'daily-news/data.json'
            return self.value

    expected = None if requested else IdentityOnly(DATE, 'extended')
    with pytest.raises(PublicationError, match='edition|date'):
        verify(IdentityOnly(day, edition), DATE, expected=expected, expected_edition=requested)


def test_delivery_wait_accepts_six_one_minute_checks_and_rejects_longer_delays(monkeypatch):
    from scripts import check_daily_publication as check
    delays = []
    monkeypatch.setattr(check.time, 'sleep', delays.append)

    def pending(*args):
        raise check.PublicationError('still waiting for Pages')

    monkeypatch.setattr(check, 'verify', pending)
    args = ['--root', '.', '--date', DATE, '--attempts', '6', '--delay']
    assert check.main([*args, '60']) == 1
    assert delays == [60] * 5
    with pytest.raises(SystemExit):
        check.main([*args, '61'])


def run_check(root=None, *extra):
    command = [sys.executable, str(SCRIPT), '--date', DATE, *extra]
    if root is not None:
        command += ['--root', str(root)]
    return subprocess.run(command, capture_output=True, text=True)


def change_json(root, path, change):
    data = json.loads((root / path).read_text())
    change(data)
    write_json(root, path, data)


def test_strict_verifier_rejects_a_published_article_that_was_marked_excluded(tmp_path):
    root = fixture_site(tmp_path)
    change_json(root, 'daily-news/data.json', lambda d: d['quality'].update(
        excluded_count=1,
        excluded=[{'index': 9, 'title': '落ちた記事', 'url': ITEM['url'], 'errors': ['fallback or unverified processing']}],
    ))
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert 'excluded' in (result.stderr + result.stdout).lower()


def test_strict_verifier_rejects_excluded_candidate_in_search_only(tmp_path):
    root = fixture_site(tmp_path)
    excluded_url = 'https://example.com/uncertain'
    change_json(root, 'daily-news/data.json', lambda d: d['quality'].update(
        excluded_count=1, excluded=[{'url': excluded_url, 'errors': ['source context missing']}]))
    refresh_capture(root)
    change_json(root, 'public-pages/news/search_index.json', lambda rows: rows.append(
        dict(ITEM, date=DATE, title='uncertain', url=excluded_url, capture_schema=1)))
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert 'excluded article remains in search index' in result.stderr


X_ITEM = {
    'title': 'New model thread',
    'url': 'https://x.com/example/status/1',
    'summary': '新しい言語モデルの発表を紹介しています。研究者は公式資料を確認できます。',
    'body': '新しい言語モデルの発表を紹介しています。研究者は公式資料を確認できます。',
    'processing_status': 'llm',
    'source': 'X (@example)',
    'type': 'x',
    'category': 'X',
}


def site_with_x(root):
    fixture_site(root)
    def add(data):
        data['items'].append(copy.deepcopy(X_ITEM))
        data['total'] = 2
        data['x_count'] = 1
        data['quality'].update(article_count=2, japanese_count=2, sources=['Example', 'X (@example)'])
    change_json(root, 'daily-news/data.json', add)
    refresh_capture(root)
    page = root / 'daily-news/index.html'
    html = page.read_text(encoding='utf-8').replace('content="1"', 'content="2"', 1)
    html += (
        f'<article class="card x-post"><h2 class="card-title"><a href="{X_ITEM["url"]}">'
        f'{X_ITEM["title"]}</a></h2><div class="card-body">{X_ITEM["summary"]}</div></article>'
    )
    page.write_text(html, encoding='utf-8')
    return root


def test_strict_quality_counts_x_summaries_and_allows_an_english_x_title(tmp_path):
    result = run_check(site_with_x(tmp_path), '--require-quality')
    assert result.returncode == 0, result.stderr


def test_strict_quality_rejects_a_published_x_post_listed_as_excluded(tmp_path):
    root = site_with_x(tmp_path)
    change_json(root, 'daily-news/data.json', lambda d: d['quality'].update(
        excluded_count=1,
        excluded=[{'index': 2, 'title': 'New model thread', 'url': X_ITEM['url'], 'errors': ['not AI-related']}],
    ))
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert 'excluded' in (result.stderr + result.stdout).lower()


def test_strict_quality_rejects_an_x_post_without_a_japanese_summary(tmp_path):
    root = site_with_x(tmp_path)
    change_json(root, 'daily-news/data.json', lambda d: d['items'][1].update(summary='English tweet with no Japanese summary.'))
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert 'Japanese' in result.stderr


def test_strict_quality_checks_the_rendered_x_summary(tmp_path):
    root = site_with_x(tmp_path)
    page = root / 'daily-news/index.html'
    page.write_text(page.read_text(encoding='utf-8').replace(X_ITEM['summary'], 'raw english tweet'), encoding='utf-8')
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert 'rendered' in result.stderr


def test_strict_verifier_accepts_exclusion_metadata_for_articles_that_were_not_published(tmp_path):
    root = fixture_site(tmp_path)
    change_json(root, 'daily-news/data.json', lambda d: d['quality'].update(
        excluded_count=1,
        input_count=2,
        excluded_ratio=0.5,
        excluded=[{'index': 2, 'title': '落ちた記事', 'url': 'https://example.com/dropped', 'errors': ['Japanese summary missing or invalid', 'fallback or unverified processing']}],
    ))
    result = run_check(root, '--require-quality')
    assert result.returncode == 0, result.stderr + result.stdout
    assert 'excluded=0' in result.stdout


def test_complete_linked_publication_passes_with_previous_day_slide(tmp_path):
    result = run_check(fixture_site(tmp_path), '--require-quality')
    assert result.returncode == 0, result.stderr + result.stdout
    assert 'passed' in result.stdout.lower()


ARCHIVE_INDEX = 'presentations/daily_reports/index.json'
ARCHIVE_FILE = 'auto_daily_report_2026_10_09.html'
ARCHIVE_PATH = f'presentations/daily_reports/{ARCHIVE_FILE}'


def site_with_archive(root):
    fixture_site(root)
    write_json(root, ARCHIVE_INDEX, {'count': 1, 'reports': [{'date': DATE, 'file': ARCHIVE_FILE}]})
    report = (root / 'presentations/auto_daily_report.html').read_text()
    (root / ARCHIVE_PATH).write_text(f'<h1 id="hero-date">{DATE}</h1>' + report)
    with (root / 'index.html').open('a') as page:
        page.write(f'<a id="dailyReportLink" href="{ARCHIVE_PATH}">日次レポートを読む</a>')
    return root


def test_archive_check_requires_the_dated_page_even_when_latest_is_valid(tmp_path):
    root = site_with_archive(tmp_path)
    result = run_check(root, '--require-quality', '--require-archive')
    assert result.returncode == 0, result.stderr
    (root / ARCHIVE_PATH).unlink()
    result = run_check(root, '--require-quality', '--require-archive')
    assert result.returncode != 0
    assert ARCHIVE_FILE in result.stderr


@pytest.mark.parametrize(('old', 'new', 'message'), [
    (f'content="{DATE}"', 'content="2026-10-08"', 'date mismatch'),
    (f'>{DATE}</h1>', '>2026-10-08</h1>', 'heading'),
    ('content="1"', 'content="2"', 'total mismatch'),
    (ITEM['title'], '古い見出し', 'rendered'),
    (ITEM['summary'], '別の記事の要約', 'rendered'),
    (ITEM['url'], 'https://example.com/other', 'missing item URLs'),
])
def test_archive_html_must_match_report(tmp_path, old, new, message):
    root = site_with_archive(tmp_path)
    archive = root / ARCHIVE_PATH
    archive.write_text(archive.read_text().replace(old, new))
    result = run_check(root, '--require-archive', '--require-quality')
    assert result.returncode != 0
    assert message in result.stderr


@pytest.mark.parametrize('first', [
    {'date': '2026-10-08', 'file': ARCHIVE_FILE},
    {'date': DATE, 'file': 'auto_daily_report_2026_10_08.html'},
])
def test_archive_index_must_start_with_expected_date_and_file(tmp_path, first):
    root = site_with_archive(tmp_path)
    change_json(root, ARCHIVE_INDEX, lambda index: index['reports'].insert(0, first))
    result = run_check(root, '--require-archive')
    assert result.returncode != 0
    assert 'archive index' in result.stderr


def test_homepage_report_button_must_target_archive_even_if_other_links_are_correct(tmp_path):
    root = site_with_archive(tmp_path)
    home = root / 'index.html'
    home.write_text(home.read_text().replace(ARCHIVE_FILE, 'auto_daily_report_2026_10_08.html')
                    + f'<a href="{ARCHIVE_PATH}">別のリンク</a>')
    result = run_check(root, '--require-archive')
    assert result.returncode != 0
    assert 'dailyReportLink' in result.stderr


@pytest.mark.parametrize(('path', 'change', 'message'), [
    ('daily-news/data.json', lambda d: d.update(date='2026-10-08'), 'date'),
    ('daily-news/data.json', lambda d: d.update(total=2), 'total'),
    ('daily-news/data.json', lambda d: d.pop('quality'), 'quality'),
    ('daily-news/data.json', lambda d: d['quality'].update(status='degraded'), 'quality'),
    ('daily-news/data.json', lambda d: d['quality'].update(article_count=2), 'article_count'),
    ('daily-news/data.json', lambda d: d['items'][0].update(processing_status='fallback'), 'processing_status'),
    ('daily-news/data.json', lambda d: d['items'][0].update(summary='English summary only'), 'Japanese'),
    ('public-pages/news/search_index.json', lambda d: d[0].update(date='2026-10-08'), 'search'),
    ('public-pages/news/search_index.json', lambda d: d[0].update(title='古い記事の見出し'), 'search'),
    (f'public-pages/news/daily/{DATE}.json', lambda d: d.update(total=2), 'snapshot'),
    (f'public-pages/news/daily/{DATE}.json', lambda d: d['items'][0].update(url='https://example.com/missing'), 'snapshot'),
    ('presentations/auto_daily_report.json', lambda d: d['headlines'][0].update(url='https://example.com/absent'), 'headline'),
    ('public-pages/api/auto_daily_report/latest.json', lambda d: d.update(date='2026-10-08'), 'API'),
])
def test_strict_verifier_rejects_false_freshness(tmp_path, path, change, message):
    root = fixture_site(tmp_path)
    change_json(root, path, change)
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert message.lower() in (result.stdout + result.stderr).lower()


def test_generic_structural_check_does_not_claim_legacy_quality(tmp_path):
    root = fixture_site(tmp_path)
    change_json(root, 'daily-news/data.json', lambda d: d.pop('quality'))
    result = run_check(root)
    assert result.returncode == 0, result.stderr
    assert 'not certified' in result.stdout


@pytest.mark.parametrize(('path', 'old', 'new', 'message'), [
    ('daily-news/index.html', 'content="1"', 'content="2"', 'HTML'),
    ('daily-news/index.html', ITEM['url'], 'https://example.com/stale', 'HTML'),
    ('index.html', DATE, '2026-10-08', 'homepage'),
    ('index.html', ITEM['title'], '別の記事', 'homepage'),
])
def test_html_linkage_is_checked(tmp_path, path, old, new, message):
    root = fixture_site(tmp_path)
    target = root / path
    text = target.read_text().replace(old, new)
    # The home contract allows matching top title OR source link; corrupt both.
    if path == 'index.html' and old == ITEM['title']:
        text = text.replace(ITEM['url'], 'https://example.com/stale')
    target.write_text(text)
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert message.lower() in (result.stderr + result.stdout).lower()


def test_remote_verification_compares_content_not_only_dates(tmp_path):
    expected = fixture_site(tmp_path / 'expected')
    live = fixture_site(tmp_path / 'live')
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(live))
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f'http://127.0.0.1:{server.server_port}'
        assert run_check(expected, '--base-url', url, '--require-quality').returncode == 0
        for path in ['daily-news/data.json', 'presentations/auto_daily_report.json', 'public-pages/api/auto_daily_report/latest.json', f'public-pages/news/daily/{DATE}.json', 'public-pages/news/search_index.json']:
            target = live / path
            target.write_text(target.read_text().replace(ITEM['title'], '別の日本語見出し'))
        for path in ['index.html', 'daily-news/index.html', 'presentations/auto_daily_report.html']:
            target = live / path
            target.write_text(target.read_text().replace(ITEM['title'], '別の日本語見出し'))
        result = run_check(expected, '--base-url', url, '--require-quality')
        assert result.returncode != 0
        assert 'repository' in (result.stderr + result.stdout).lower()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_snapshot_uses_canonical_unique_counts_not_raw_daily_total(tmp_path):
    root = fixture_site(tmp_path)
    def duplicate(data):
        data['items'].append(dict(data['items'][0], url=ITEM['url'] + '?utm_source=rss'))
        data['total'] = 2
    change_json(root, 'daily-news/data.json', duplicate)
    refresh_capture(root)
    target = root / 'daily-news/index.html'
    target.write_text(target.read_text().replace('content="1"', 'content="2"'))
    result = run_check(root)
    assert result.returncode == 0, result.stderr


def test_quality_source_provenance_must_match_actual_items(tmp_path):
    root = fixture_site(tmp_path)
    change_json(root, 'daily-news/data.json', lambda d: d['quality'].update(sources=['Wrong source']))
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert 'sources' in result.stderr


def test_quality_japanese_cannot_be_a_token_suffix(tmp_path):
    root = fixture_site(tmp_path)
    change_json(root, 'daily-news/data.json', lambda d: d['items'][0].update(summary='This long English paragraph did not receive Japanese localization. 日本語'))
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert 'Japanese' in result.stderr


def test_generic_excluded_rows_disclosed_and_strict_exclusion_fails(tmp_path):
    root = fixture_site(tmp_path)
    def unsafe(data):
        data['items'].append(dict(data['items'][0], url='https://example.com/unsafe\\'))
        data['total'] = 2
        data['quality'].update(article_count=2, japanese_count=2)
    change_json(root, 'daily-news/data.json', unsafe)
    refresh_capture(root)
    target = root / 'daily-news/index.html'
    target.write_text(target.read_text().replace('content="1"', 'content="2"') + '<a href="https://example.com/unsafe\\">unsafe</a>')
    result = run_check(root)
    assert result.returncode == 0, result.stderr
    assert 'excluded=1' in result.stdout
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert 'excluded' in result.stderr


def test_critical_url_probe_includes_binary_assets(tmp_path):
    root = fixture_site(tmp_path)
    for relative in ['about.html', 'contact.html', 'privacy-policy.html', 'credits.html', '404.html', 'ads.txt', 'robots.txt', 'sitemap.xml', 'assets/js/analytics.js', 'assets/hero-planck.jpg', 'assets/og/default.png']:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b'\xff\xd8\xff' if relative.endswith(('.jpg', '.png')) else b'content')
    assert run_check(root, '--check-urls').returncode == 0
    (root / 'assets/hero-planck.jpg').unlink()
    result = run_check(root, '--check-urls')
    assert result.returncode != 0
    assert 'hero-planck.jpg' in result.stderr


def test_report_api_count_must_match_report(tmp_path):
    root = fixture_site(tmp_path)
    change_json(root, 'public-pages/api/auto_daily_report/latest.json', lambda d: d.update(total=99))
    result = run_check(root)
    assert result.returncode != 0
    assert 'API' in result.stderr


@pytest.mark.parametrize('path', ['daily-news/index.html', 'presentations/auto_daily_report.html'])
@pytest.mark.parametrize('field', ['title', 'summary'])
def test_strict_checks_rendered_card_content_not_only_json_or_link(tmp_path, path, field):
    root = fixture_site(tmp_path)
    target = root / path
    text = target.read_text().replace(ITEM[field], 'Stale untranslated English content')
    # Expected data hidden in scripts or attributes is not reader-visible content.
    text += f'<script type="application/json">{ITEM[field]}</script><span hidden>{ITEM[field]}</span><div data-search="{ITEM[field]}"></div>'
    target.write_text(text)
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert 'rendered' in result.stderr


def test_strict_homepage_title_cannot_be_replaced_while_link_stays_correct(tmp_path):
    root = fixture_site(tmp_path)
    target = root / 'index.html'
    target.write_text(target.read_text().replace(ITEM['title'], 'Stale English headline'))
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert 'homepage' in result.stderr


def test_daily_rendered_summary_accepts_renderer_truncation(tmp_path):
    root = fixture_site(tmp_path)
    full = ITEM['summary'] * 30
    change_json(root, 'daily-news/data.json', lambda d: d['items'][0].update(summary=full))
    refresh_capture(root)
    target = root / 'daily-news/index.html'
    target.write_text(target.read_text().replace(ITEM['summary'], full[:239] + '…'))
    result = run_check(root, '--require-quality')
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('section', ['funding', 'github', 'models'])
def test_strict_verifies_unsafe_urls_in_every_report_section(tmp_path, section):
    root = fixture_site(tmp_path)
    for path in ['presentations/auto_daily_report.json', 'public-pages/api/auto_daily_report/latest.json']:
        change_json(root, path, lambda d: d.update({section: [dict(ITEM, url='javascript:alert(1)', title='English extra', summary='English extra')], 'total': 2}))
    target = root / 'presentations/auto_daily_report.html'
    target.write_text(target.read_text().replace('content="1"', 'content="2"') + '<a href="javascript:alert(1)">English extra</a>')
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert 'unsafe' in result.stderr


@pytest.mark.parametrize('section', ['funding', 'github', 'models'])
def test_generic_verifies_all_report_api_sections(tmp_path, section):
    root = fixture_site(tmp_path)
    change_json(root, 'public-pages/api/auto_daily_report/latest.json', lambda d: d.update({section: [dict(ITEM, url='https://example.com/extra')]}))
    result = run_check(root)
    assert result.returncode != 0
    assert 'API' in result.stderr


def test_report_total_counts_all_sections(tmp_path):
    root = fixture_site(tmp_path)
    for path in ['presentations/auto_daily_report.json', 'public-pages/api/auto_daily_report/latest.json']:
        change_json(root, path, lambda d: d.update(total=2))
    target = root / 'presentations/auto_daily_report.html'
    target.write_text(target.read_text().replace('content="1"', 'content="2"'))
    result = run_check(root)
    assert result.returncode != 0
    assert 'section' in result.stderr


def add_report_section(root, section, title='org/EnglishModel'):
    item = dict(ITEM, url=f'https://example.com/{section}', title=title, source='HuggingFace Trending' if section == 'models' else 'GitHub Trending')
    for path in ['daily-news/data.json', f'public-pages/news/daily/{DATE}.json']:
        def update(data):
            data['items'].append(dict(item, date=DATE))
            data['total'] = 2
            data['news_count'] = 2
            if 'quality' in data:
                data['quality'].update(article_count=2, japanese_count=2, sources=['Example', item['source']])
        change_json(root, path, update)
    change_json(root, 'public-pages/news/search_index.json', lambda d: d.append(dict(item, date=DATE)))
    for path in ['presentations/auto_daily_report.json', 'public-pages/api/auto_daily_report/latest.json']:
        change_json(root, path, lambda d: d.update({section: [item], 'total': 2}))
    target = root / 'daily-news/index.html'
    target.write_text(target.read_text().replace('content="1"', 'content="2"') + f'<article class="card"><h2 class="card-title"><a href="{item["url"]}">{item["title"]}</a></h2><div class="card-body">{item["summary"]}</div></article>')
    target = root / 'presentations/auto_daily_report.html'
    container, title_class, summary_class = {'github': ('gh', 'gh-name', 'gh-desc'), 'models': ('mdl', 'gh-name', 'mdl-summary'), 'funding': ('row', 'row-title', 'd-summary')}[section]
    target.write_text(target.read_text().replace('content="1"', 'content="2"') + f'<div class="{container}"><span class="{title_class}"><a href="{item["url"]}">{item["title"]}</a></span><div class="{summary_class}">{item["summary"]}</div></div>')
    refresh_capture(root)
    return item


@pytest.mark.parametrize('section', ['github', 'models'])
def test_report_proper_names_allowed_but_rendered_summary_must_be_japanese(tmp_path, section):
    root = fixture_site(tmp_path)
    item = add_report_section(root, section)
    result = run_check(root, '--require-quality')
    assert result.returncode == 0, result.stderr
    target = root / 'presentations/auto_daily_report.html'
    # Corrupt only the secondary section, retaining the correct first headline.
    text = target.read_text()
    split = text.rfind(item['summary'])
    target.write_text(text[:split] + text[split:].replace(item['summary'], 'Stale English summary', 1))
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert 'rendered' in result.stderr


@pytest.mark.parametrize('section', ['funding', 'github', 'models'])
def test_every_report_section_must_exist_in_daily_and_search(tmp_path, section):
    root = fixture_site(tmp_path)
    for path in ['presentations/auto_daily_report.json', 'public-pages/api/auto_daily_report/latest.json']:
        change_json(root, path, lambda d: d.update({section: [dict(ITEM, url='https://example.com/absent')], 'total': 2}))
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert 'absent' in result.stderr


def test_next_day_real_formatter_renderer_search_homepage_strict_end_to_end(tmp_path, monkeypatch):
    """A new edition must cross real serialization boundaries, not only fixtures."""
    from datetime import date
    import shutil
    from scripts.sync_daily_search import sync_daily_search
    from src.auto_collect import daily_news_page
    from src.auto_collect.formatter import DayFileFormatter
    from src.auto_collect.html_report_parser import parse_daily_txt
    from src.auto_collect.html_report_renderer import generate_html
    from src.auto_collect.quality import validate_articles

    repo = tmp_path / 'repo'
    repo.mkdir()
    source_root = SCRIPT.parents[1]
    (repo / 'scripts').mkdir()
    shutil.copy(source_root / 'scripts/build-homepage-latest.js', repo / 'scripts')
    shutil.copy(source_root / 'index.html', repo / 'index.html')
    write_json(repo, 'public-pages/news/archive_index.json', [{'date': DATE, 'count': 150}])
    write_json(repo, 'public-pages/news/search_index.json', [])
    slide = repo / 'presentations/day_slides/day_slide_2026_10_09.html'
    slide.parent.mkdir(parents=True)
    slide.write_text('<title>前日の独立したスライド</title><meta name="description" content="前日のスライドです。"><h1>前日の独立したスライド</h1>')
    day = date(2026, 10, 10)
    monkeypatch.setenv("NODE_OPTIONS", fixed_node_clock(tmp_path, "2026-10-10T00:00:00Z"))
    def article(title, url, source):
        return dict(ITEM, title=title, url=url, source=source, category='Product', score=80, evidence={})
    headline = article('翌日の新しい技術ニュース', 'https://example.com/new-day', 'Official')
    funding = article('企業が新しい投資の取り組みを発表', 'https://example.com/business', 'Business')
    github = article('owner/tool', 'https://github.com/owner/tool', 'GitHub Trending')
    model = article('owner/model', 'https://huggingface.co/owner/model', 'HuggingFace Trending')
    items = [headline, funding, github, model]
    quality = dict(validate_articles(items, min_articles=3, min_sources=2), provider='test', model='test-model')
    assert quality['status'] == 'passed'
    transport = repo / 'input/day/1010.txt'
    DayFileFormatter().write([headline], transport, day, github_articles=[github], benchmark_articles=[model], funding_articles=[funding])
    parsed = parse_daily_txt(transport)
    html, report = generate_html(parsed, repo / 'presentations/daily_reports', 'https://example.com/og.png')
    assert report['total'] == 4
    write_json(repo, 'presentations/auto_daily_report.json', report)
    write_json(repo, 'public-pages/api/auto_daily_report/latest.json', report)
    (repo / 'presentations/auto_daily_report.html').write_text(html)
    monkeypatch.setattr(daily_news_page, 'DAILY_NEWS_DIR', repo / 'daily-news')
    monkeypatch.setattr(daily_news_page, 'ARCHIVE_DIR', repo / 'daily-news/archive')
    daily_news_page.generate_daily_news(day, [headline], github_articles=[github], benchmark_articles=[model], funding_articles=[funding], quality=quality)
    sync_daily_search(repo)
    build = subprocess.run(['node', str(repo / 'scripts/build-homepage-latest.js')], capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    result = subprocess.run([sys.executable, str(SCRIPT), '--root', str(repo), '--date', day.isoformat(), '--require-quality'], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '2026-10-10' in result.stdout and '4 daily items' in result.stdout
    assert '<time id="dailyNewsDate">2026-10-10</time>' in (repo / 'index.html').read_text()


def test_failed_articles_are_omitted_and_strict_publication_still_passes(tmp_path, monkeypatch):
    """Kept articles must satisfy --require-quality; exclusions stay in quality metadata."""
    from datetime import date
    import shutil
    from scripts.sync_daily_search import sync_daily_search
    from src.auto_collect import daily_news_page
    from src.auto_collect.formatter import DayFileFormatter
    from src.auto_collect.html_report_parser import parse_daily_txt
    from src.auto_collect.html_report_renderer import generate_html
    from src.auto_collect.quality import filter_publishable

    repo = tmp_path / 'repo'
    repo.mkdir()
    source_root = SCRIPT.parents[1]
    (repo / 'scripts').mkdir()
    shutil.copy(source_root / 'scripts/build-homepage-latest.js', repo / 'scripts')
    shutil.copy(source_root / 'index.html', repo / 'index.html')
    write_json(repo, 'public-pages/news/archive_index.json', [{'date': DATE, 'count': 150}])
    write_json(repo, 'public-pages/news/search_index.json', [])
    slide = repo / 'presentations/day_slides/day_slide_2026_10_09.html'
    slide.parent.mkdir(parents=True)
    slide.write_text('<title>前日の独立したスライド</title><meta name="description" content="前日のスライドです。"><h1>前日の独立したスライド</h1>')
    day = date(2026, 10, 10)
    monkeypatch.setenv("NODE_OPTIONS", fixed_node_clock(tmp_path, "2026-10-10T00:00:00Z"))
    summary = '日本語でニュースの要点を説明します。'
    def good(title, url, source):
        return dict(ITEM, title=title, url=url, source=source, summary=summary, category='Product', score=80, evidence={}, published_at='2026-10-10')
    rows = [
        good('翌日の新しい技術ニュース', 'https://example.com/new-day', 'Official'),
        good('別の研究チームが評価を公開', 'https://example.com/research', 'Other'),
        good('開発者が試せる新しい道具', 'https://example.com/tool-news', 'Official'),
        good('国内向けの推論サービスが開始', 'https://example.com/service', 'Other'),
        good('画像モデルの更新点が判明', 'https://example.com/image', 'Official'),
        good('音声認識の精度が改善', 'https://example.com/speech', 'Other'),
        good('小型モデルが端末で動く', 'https://example.com/edge', 'Official'),
        good('企業が導入手順を公開', 'https://example.com/rollout', 'Other'),
        dict(ITEM, title='Broken one', url='https://example.com/bad-1', source='Official', summary='English fallback', processing_status='fallback', processing_error='invalid_japanese'),
        dict(ITEM, title='Broken two', url='https://example.com/bad-2', source='Other', summary='English fallback', processing_status='fallback', processing_error='invalid_japanese'),
    ]
    kept, quality = filter_publishable(rows, min_articles=3, min_sources=2)
    assert quality['status'] == 'passed' and quality['excluded_count'] == 2
    quality = dict(quality, provider='test', model='test-model', date=day.isoformat())
    transport = repo / 'input/day/1010.txt'
    DayFileFormatter().write(kept, transport, day)
    parsed = parse_daily_txt(transport)
    html, report = generate_html(parsed, repo / 'presentations/daily_reports', 'https://example.com/og.png')
    assert report['total'] == 8
    assert all(item['url'] not in {'https://example.com/bad-1', 'https://example.com/bad-2'} for item in report['headlines'])
    write_json(repo, 'presentations/auto_daily_report.json', report)
    write_json(repo, 'public-pages/api/auto_daily_report/latest.json', report)
    (repo / 'presentations/auto_daily_report.html').write_text(html)
    monkeypatch.setattr(daily_news_page, 'DAILY_NEWS_DIR', repo / 'daily-news')
    monkeypatch.setattr(daily_news_page, 'ARCHIVE_DIR', repo / 'daily-news/archive')
    daily_news_page.generate_daily_news(day, kept, quality=quality)
    sync_daily_search(repo)
    build = subprocess.run(['node', str(repo / 'scripts/build-homepage-latest.js')], capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    result = subprocess.run([sys.executable, str(SCRIPT), '--root', str(repo), '--date', day.isoformat(), '--require-quality'], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'excluded=0' in result.stdout
    published = json.loads((repo / 'daily-news/data.json').read_text(encoding='utf-8'))
    assert published['quality']['article_count'] == 8
    assert published['quality']['excluded_count'] == 2
    assert {row['url'] for row in published['quality']['excluded']} == {'https://example.com/bad-1', 'https://example.com/bad-2'}
    assert all(item['url'] not in {'https://example.com/bad-1', 'https://example.com/bad-2'} for item in published['items'])
    assert all(item.get('processing_status') in {'llm', 'source_japanese'} for item in published['items'])


@pytest.mark.parametrize('field,value', [('summary', 'Stale English summary'), ('source', 'Wrong source'), ('category', 'Wrong category'), ('published_at', '2020-01-01')])
@pytest.mark.parametrize('target', ['snapshot', 'search'])
def test_strict_rejects_stale_capture_metadata_even_with_correct_url_and_title(tmp_path, target, field, value):
    root = fixture_site(tmp_path)
    path = f'public-pages/news/daily/{DATE}.json' if target == 'snapshot' else 'public-pages/news/search_index.json'
    def stale(data):
        rows = data['items'] if target == 'snapshot' else data
        rows[0][field] = value
    change_json(root, path, stale)
    result = run_check(root, '--require-quality')
    assert result.returncode != 0
    assert target in result.stderr


@pytest.mark.parametrize('target', ['snapshot', 'search'])
def test_remote_strict_rejects_stale_capture_summary_against_repository(tmp_path, target):
    root = fixture_site(tmp_path)
    path = f'public-pages/news/daily/{DATE}.json' if target == 'snapshot' else 'public-pages/news/search_index.json'
    change_json(root, path, lambda d: (d['items'] if target == 'snapshot' else d)[0].update(summary='Stale English summary'))
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = run_check(root, '--base-url', f'http://127.0.0.1:{server.server_port}', '--require-quality')
        assert result.returncode != 0
        assert target in result.stderr
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


# Story identity, follow-ups and report placement.
STORY_DATE = date(2026, 12, 21)


def story_candidate(title, url="https://example.org/new", summary="開発者向けのAPIを一般公開しました。", **extra):
    return dict(title=title, url=url, summary=summary, source="Daily", score=85, category="AI Model",
                processing_status="llm", copy_check=check_record(title, summary, 1)) | extra


def story_archive(root, *rows, day=STORY_DATE):
    for i in range(1, 8):
        stamp = (day - timedelta(days=i)).isoformat()
        path = root / "public-pages/news/daily" / f"{stamp}.json"
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(json.dumps({"date": stamp, "items": list(rows) if i == 3 else []}), encoding="utf8")
    return load_history(root, day)


def test_tracking_query_order_and_hash_do_not_create_new_articles():
    assert canonical_url("https://www.example.org:443/a/?z=9&utm_internal=x&v=2#b") == canonical_url("https://example.org/a?v=2&z=9")
    assert canonical_url("https://example.org/?part=x%26foo%3D1") != canonical_url("https://example.org/?part=x&foo=1")


def test_distinct_events_keep_both_urls_but_only_one_identical_home_title(tmp_path):
    from src.auto_collect.editorial import can_feature

    title = "Google、Geminiの機能を発表"
    rows = [story_candidate(title, f"https://example.com/{n}", f"GoogleはGeminiの{feature}を一般公開しました。")
            for n, feature in enumerate(("会議要約", "在庫管理"))]
    history = story_archive(tmp_path)
    articles = curate(rows, history, {})
    assert len({item["editorial"]["story_id"] for item in articles}) == 2
    assert all(item["editorial"]["status"] == "new" for item in articles)
    assert [can_feature(item) for item in articles] == [True, False]
    assert articles[1]["editorial"]["issues"] == ["promotion_overlap"]
    occupied = set()
    curate(rows[:1], history, {}, occupied=occupied)
    funding, = curate([dict(rows[1], title="Google, GEMINI の機能を発表")], history, {}, occupied=occupied)
    assert not can_feature(funding)


@pytest.fixture(scope='module')
def curated_publication(tmp_path_factory):
    """Cross the real report, homepage and API boundaries once, then mutate copies in memory."""
    import shutil
    from src.auto_collect import daily_news_page
    from src.auto_collect.claim_evidence import article_fingerprint
    from src.auto_collect.html_report_renderer import generate_html
    from src.auto_collect.quality import validate_articles
    from scripts.check_daily_publication import Source, verify

    root = tmp_path_factory.mktemp('curated')
    (root / 'scripts').mkdir()
    for relative in ('scripts/build-homepage-latest.js', 'index.html'):
        shutil.copy(SCRIPT.parents[1] / relative, root / relative)
    slide = root / 'presentations/day_slides/day_slide_2026_10_09.html'
    slide.parent.mkdir(parents=True)
    slide.write_text('<title>開発者向けの図解</title><h1>開発者向けの図解</h1>', encoding='utf-8')
    day = date.fromisoformat(DATE)
    rows = curate([
        story_candidate(title, f'https://example.org/{n}', source=f'出典{n}',
                        summary=f'日本語に対応した製品{n}のAPIを公開しました。',
                        tldr=f'製品{n}の提供が始まりました。', published_at=DATE, correction_note='')
        for n, title in enumerate(('製品の機能追加を発表', '画像分類ツールを公開', '業務用の音声認識を提供',
                                   '検索機能の提供を開始', '端末向けの新機能を追加'))
    ], story_archive(root, day=day), registry={})
    rows[0]['editorial'].update(status='followup', delta='試験提供から一般提供へ移行しました。',
                                conditions='利用には法人契約が必要です。', audience='導入担当者',
                                check='対象プランを確認してください。',
                                related_sources=[{'source': '発表資料', 'url': 'https://example.org/press'}])
    rows[1]['tldr'] = ''  # The first complete sentence supplies the report teaser.
    rows[1]['editorial']['copy_hash'] = article_fingerprint(rows[1])
    rows[-1]['editorial'].update(status='repeat', eligible=False)
    quality = dict(validate_articles(rows, min_articles=3, min_sources=2), provider='test',
                   model='test-model', edition='extended', date=DATE)
    html, report = generate_html(dict(date=DATE, headlines=rows, funding=[], github=[], models=[],
                                      edition='extended', model='test-model'),
                                 root / 'presentations/daily_reports', 'https://example.org/og.png')
    write_json(root, 'presentations/auto_daily_report.json', report)
    write_json(root, 'public-pages/api/auto_daily_report/latest.json', report)
    (root / 'presentations/auto_daily_report.html').write_text(html, encoding='utf-8')
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(daily_news_page, 'DAILY_NEWS_DIR', root / 'daily-news')
        patch.setattr(daily_news_page, 'ARCHIVE_DIR', root / 'daily-news/archive')
        daily_news_page.generate_daily_news(day, rows, quality=quality)
        refresh_capture(root)
        patch.setenv("NODE_OPTIONS", fixed_node_clock(root, DATE + "T03:00:00Z"))
        subprocess.run(['node', str(root / 'scripts/build-homepage-latest.js')], check=True)
    verify(Source(root=root), DATE, require_quality=True, expected_edition='extended')
    return root


@pytest.mark.parametrize('path,before,after,reason', [
    ('index.html', '何が変わったか</strong>', '何が変わったか</strong>誤った情報。', 'explanation'),
    ('index.html', '試験提供から一般提供へ移行しました。', 'まだ試験中です。', 'explanation'),
    ('index.html', '誰に関係するか</strong>導入担当者', '誰に関係するか</strong>販売担当者', 'explanation'),
    ('index.html', '<p><strong>利用条件・注意点</strong>利用には法人契約が必要です。</p>', '', 'conditions'),
    ('index.html', '対象プランを確認してください。', '申し込み不要です。', 'guidance'),
    ('index.html', '続報 · ', '新規掲載 · ', 'status'),
    ('index.html', '出典 · 出典0', '出典 · 別の媒体', 'source'),
    ('index.html', '関連出典 · 発表資料', '関連出典 · 別の媒体', 'source'),
    ('presentations/auto_daily_report.html', 'class="row-tldr">', 'class="row-tldr">誤った要約。', 'row-tldr'),
    ('presentations/auto_daily_report.html', 'class="row-score ', 'class="wrong-score ', 'row score'),
    ('presentations/auto_daily_report.html', 'class="top3-title">', 'class="top3-title">別件', 'top3'),
    ('presentations/auto_daily_report.html', 'class="top3-tldr">', 'class="top3-tldr">別件', 'top3'),
    ('presentations/auto_daily_report.html', 'class="top3-card" href="#sig-01"',
     'class="top3-card" href="#sig-02"', 'top3'),
])
def test_visible_editorial_copy_is_bound_to_sources(curated_publication, path, before, after, reason):
    from scripts.check_daily_publication import Source, PublicationError, verify

    class StaleHtml(Source):
        def text(self, relative):
            content = super().text(relative)
            if relative == path:
                assert before in content
                return content.replace(before, after, 1)
            return content

    with pytest.raises(PublicationError, match=reason):
        verify(StaleHtml(root=curated_publication), DATE, require_quality=True)


@pytest.mark.parametrize('change', [
    lambda items: items[0].update(title='訂正前の見出し'),
    lambda items: items[0].update(blurb='訂正前の要約です。'),
    lambda items: items[0]['source'].update(url='https://example.org/other'),
    lambda items: items[0]['editorial'].update(eligible=False),
    lambda items: items[0].update(report_order=123),
    lambda items: items.reverse(),
    lambda items: items.pop(),
])
def test_latest_news_must_match_selected_projection(curated_publication, change):
    from scripts.check_daily_publication import Source, PublicationError, verify

    class StaleFeed(Source):
        def json(self, relative):
            data = super().json(relative)
            if relative == 'news/latest.json':
                change(next(group for group in data['sections'].values() if len(group) > 1))
            return data

    with pytest.raises(PublicationError, match='news/latest.json'):
        verify(StaleFeed(root=curated_publication), DATE, require_quality=True)


def test_editorial_report_api_must_preserve_order(curated_publication):
    from scripts.check_daily_publication import Source, PublicationError, verify

    class ReorderedApi(Source):
        def json(self, relative):
            data = super().json(relative)
            if relative == 'public-pages/api/auto_daily_report/latest.json':
                data['headlines'].reverse()
            return data

    with pytest.raises(PublicationError, match='API headlines order'):
        verify(ReorderedApi(root=curated_publication), DATE, require_quality=True)


@pytest.mark.parametrize("prefix", ["本日の", "・", "- ", "ソース: ", "📊 ", "🎯 ", "URL: ", "🧭 Editorial: "])
def test_dayfile_summary_cannot_be_interpreted_as_metadata(tmp_path, prefix):
    from src.auto_collect.formatter import DayFileFormatter
    from src.auto_collect.html_report_parser import parse_daily_txt
    row = story_candidate("端末内での検索機能を追加", summary=prefix + "発表では、過去の会話を検索できる機能が紹介されました。",
                          tldr="標的を示す🎯の表示を追加しました。")
    rows = curate([row], story_archive(tmp_path))
    path = tmp_path / "1221.txt"
    DayFileFormatter().write(rows, path, STORY_DATE, github_articles=[row], benchmark_articles=[row])
    edition = parse_daily_txt(path)
    for key in ("headlines", "github", "models"):
        assert edition[key][0]["summary"] == row["summary"]
        assert edition[key][0]["source"] == row["source"]
        assert edition[key][0]["url"] == row["url"]
    assert edition["headlines"][0]["tldr"] == row["tldr"]


@pytest.mark.parametrize("left,right,match", [
    ("OpenAI releases GPT-6.3 Astra", "OpenAI、GPT-6.3 Astraを正式発表", True),
    ("OpenAI、GPT-6.3 Astraを正式発表", "OpenAI、GPT-6.4 Astraを正式発表", False),
    ("OpenAI、GPT-6.3 Astraを正式発表", "Microsoft CopilotがGPT-6.3 Astraに対応", False),
    ("Google、Gemini 3 Proを公開", "Google、Gemini 3 Flashを公開", False),
    ("Google、Gemini 3 Proを公開", "Google、Gemini 4 Proを公開", False),
    ("OpenAI、ChatGPTの価格を改定", "OpenAIがChatGPTの新機能を発表", False),
    ("AMD、Taalasを買収", "AMD to acquire Taalas", True),
    ("OpenAIがCodexを公開", "OpenAIが別のアプリを公開", False),
    ("OpenAI、ChatGPTの音声機能を公開", "OpenAI、ChatGPTの画像編集機能を公開", False),
    ("OpenAI、ChatGPTを日本向けに公開", "OpenAI、ChatGPTを米国向けに公開", False),
    ("OpenAI launches GPT-6.3", "OpenAIが新しいGPT-6.3の提供を開始", True),
])
def test_event_match_is_more_specific_than_company_name(left, right, match):
    assert same_story({"title": left}, {"title": right}) is match


def test_multi_outlet_links_retained_and_translation_detected(tmp_path):
    a = story_candidate("OpenAI、GPT-6.3 Astraを正式発表", "https://openai.com/x", source="OpenAI")
    b = story_candidate("OpenAI releases GPT-6.3 Astra", source="Other")
    rows = dedup_across_sections(headlines=[a, b])[0]
    assert len(rows) == 1
    assert rows[0]["related_sources"] == [{"url": b["url"], "source": "Other"}]
    again = story_candidate("同じ記事の別の訳文", url=b["url"] + "?utm_source=digest")
    result = curate([again], story_archive(tmp_path, rows[0]))[0]["editorial"]
    assert result["status"] == "repeat" and not result["eligible"]


def test_teaser_may_supply_an_action_only_for_the_same_model_id():
    first = {"title": "OpenAI、GPT-Live-1.2発表　多機能AIモデル"}
    other = {"title": "GPT-Live-1.2でフルデュプレックスビデオを実現"}
    assert same_story(first, {**other, "summary": "OpenAIはGPT-Live-1.2を発表。"})
    assert not same_story(first, {**other, "summary": "OpenAIは別の製品を発表。"})


def test_same_url_valid_copy_wins_and_basic_urls_do_not_double_feature(tmp_path):
    a = story_candidate("OpenAI、GPT-6.3を発表", summary_model="basic")
    b = story_candidate("OpenAIがGPT-6.3の提供を開始", "https://another.org/news", summary_model="basic")
    good = dedup_across_sections(headlines=[dict(a, processing_status="fallback"), a, b])[0]
    assert good == [a, b]
    rows = curate(good, story_archive(tmp_path))
    assert len(rows) == 2
    assert [x["editorial"]["eligible"] for x in rows] == [True, False]
    assert rows[1]["editorial"]["status"] == "related"
    assert not rows[1]["editorial"]["criteria"]["直近7日で初出または変更あり"]


def test_digest_and_daily_archive_agree_on_inherited_event_source(tmp_path):
    from src.auto_collect.editorial import can_feature
    from src.auto_collect.reviewed_summaries import normalize_source_url
    basic = story_candidate("Acme、NovaForgeを試験提供", "https://z.example.org/basic", summary_model="basic")
    added = story_candidate("Acme、国内向けにNovaForge APIを無料で試験提供", "https://a.example.org/extra")
    records = {normalize_source_url(row["url"]): dict(
        source_url=row["url"], source_date="2026-12-20", reviewed_at="2026-12-21",
        review_method="ai_feed_excerpt_review", title=row["title"], summary=row["summary"],
        impact="", tldr="", event="acme-novaforge-december", source_hash=row["copy_check"].get("source_hash"),
    ) for row in (added, basic)}
    rows = curate([added, basic], story_archive(tmp_path), records)
    assert [r["url"] for r in rows if can_feature(r)] == [basic["url"]]
    digest = dedup_across_sections(headlines=rows)[0]
    assert digest == [rows[0]]
    assert rows[0]["editorial"]["related_sources"][0]["url"] == added["url"]


def test_reviewed_reissue_at_new_url_is_not_new_even_outside_lookback(tmp_path):
    from src.auto_collect.editorial import can_feature

    row = story_candidate("年初のインタビューを再掲載")
    row.pop("copy_check")
    record = dict(source_url=row["url"], source_date="2026-12-20", reviewed_at="2026-12-21",
                  review_method="ai_document_review", kind="過去記事の再掲載", title=row["title"],
                  summary=row["summary"], impact="企業の担当者", tldr="年初の取材を再掲しました。")
    story, = curate([row], story_archive(tmp_path), {row["url"]: record})
    assert story["editorial"]["status"] == "repeat"
    assert not story["editorial"]["delta"] and not can_feature(story)


@pytest.mark.parametrize("method", ["ai_index_excerpt_review", "ai_related_coverage_review"])
def test_indirect_review_cannot_qualify_for_lead_placement(tmp_path, method):
    row = story_candidate("開発元がAPIを一般公開")
    row.pop("copy_check")
    record = dict(source_url=row["url"], source_date="2026-12-20", reviewed_at="2026-12-21",
                  review_method=method, title=row["title"], summary=row["summary"],
                  impact="", tldr="")
    story, = curate([row], story_archive(tmp_path), {row["url"]: record})
    assert "indirect_source" in story["editorial"]["issues"]
    assert not story["editorial"]["eligible"]
    record.update(review_method="ai_document_review", promotion_hold="off_topic")
    story, = curate([row], story_archive(tmp_path), {row["url"]: record})
    assert "off_topic" in story["editorial"]["issues"] and not story["editorial"]["eligible"]
    campaign, = curate([story_candidate("【PR】AIツールを一般公開")], story_archive(tmp_path))
    assert "sponsored" in campaign["editorial"]["issues"] and not campaign["editorial"]["eligible"]


@pytest.mark.parametrize("original", ["Sponsored: New AI tools", "[Sponsored Content] New AI tools", "広告｜AIツール"])
def test_sponsored_source_label_survives_translation(tmp_path, original):
    article = story_candidate("開発元がAPIを一般公開")
    article["title_en"] = original
    story, = curate([article], story_archive(tmp_path))
    assert "sponsored" in story["editorial"]["issues"] and not story["editorial"]["eligible"]
    from src.auto_collect.daily_news_page import _flatten_news
    basic, = _flatten_news([story])
    assert "title_en" not in basic
    extended, = curate([dict(basic, summary_model="basic")], story_archive(tmp_path))
    assert "sponsored" in extended["editorial"]["issues"] and not extended["editorial"]["eligible"]


def test_no_new_on_missing_history_or_on_reworded_url(tmp_path):
    article = story_candidate("開発元がAPIを一般公開")
    assert curate([article], load_history(tmp_path, STORY_DATE))[0]["editorial"]["status"] == "unknown"
    old = story_candidate("開発者向け機能を追加", article["url"] + "/?ref=mail")
    updated = curate([article], story_archive(tmp_path, old))[0]["editorial"]
    assert updated["status"] == "repeat" and not updated["delta"]
    assert not updated["eligible"]


def test_held_funding_cannot_reappear_from_an_excerpt_or_a_structured_feed(tmp_path):
    from src.auto_collect.daily_news_page import _flatten_news, _render_news_card
    from src.auto_collect.processor import LLMProcessor
    from src.auto_collect.reviewed_summaries import apply_reviewed_summary

    class Provider:
        available = True
        name = "test"

        def chat(self, prompt):
            return json.dumps({"title_ja": "Acme、100万ドルを調達",
                               "summary": "Acmeが100万ドルを調達しました。200万ドルを調達しました。"})

    row, = LLMProcessor(Provider()).process_funding([{
        "name": "Acme reports updates to two businesses",
        "tagline": "Acme reported $1,000,000 and $2,000,000 in investments.",
        "url": "https://example.org/funds", "source": "Daily", "funding_amount": "$1,000,000",
    }])
    assert row["processing_status"] == "llm"
    assert row["integrity_status"] == "pending_fact_check" and not row["evidence"]["metrics"]
    record = dict(source_url=row["url"], source_date="2026-12-20", reviewed_at="2026-12-21",
                  review_method="ai_feed_excerpt_review", title="Acme、100万ドルを調達",
                  summary="Acmeが100万ドルを調達しました。", tldr="", impact="",
                  source_hash=row["copy_check"]["source_hash"])
    registry = {row["url"]: record}
    story, = curate([row], story_archive(tmp_path), registry)
    assert not story["editorial"]["eligible"] and "reviewed_summary" not in story
    card = _render_news_card(_flatten_news([story])[0])
    assert "数値整合性を確認中" in card and "万ドル" not in card and "$1," not in card
    record["review_method"] = "ai_document_review"
    corrected = apply_reviewed_summary(story, registry)
    assert corrected["integrity_status"] == "corrected" and corrected["summary"] == record["summary"]


def test_secondary_coverage_has_its_own_review_scope_and_one_source_link(tmp_path):
    from src.auto_collect.daily_news_page import _render_news_card
    from src.auto_collect.html_report_renderer import _render_top3
    a = story_candidate("OpenAI、GPT-6.3を発表", summary_model="basic")
    b = story_candidate("OpenAIがGPT-6.3の提供を開始", "https://another.org/news", summary_model="basic")
    main, secondary = curate([a, b], story_archive(tmp_path))
    main["copy_check"]["scope"] = "ai_document_review"
    card = _render_news_card(main, [secondary])
    assert card.count('href="' + secondary["url"] + '"') == 1
    assert "出典本文と照合" in card and "配信見出し・抜粋との機械照合" in card
    assert "同日の関連記事" in card and "再掲" not in card
    old = {"title": "未照合の見出し", "summary": "旧形式の本文です。", "score": 100}
    top = _render_top3([old, main, secondary], ["other"] * 3)
    assert old["title"] not in top and main["title"] in top and secondary["title"] not in top


def test_daily_charts_and_tabs_count_the_same_visible_stories(tmp_path):
    from datetime import datetime
    from src.auto_collect.daily_news_page import _flatten_news, render_daily_page, timeline_data

    a = story_candidate("OpenAI、GPT-6.3を発表", summary_model="basic")
    b = story_candidate("OpenAIがGPT-6.3の提供を開始", "https://another.org/news", summary_model="basic")
    main, secondary = curate([a, b], story_archive(tmp_path))
    secondary["source"] = "Second"
    legacy = [story_candidate("旧形式の記事を掲載", url=f"https://example.org/{i}",
                              source=f"媒体{i}", score=100) for i in range(9)]
    data = timeline_data(_flatten_news([main, secondary, *legacy]), STORY_DATE, datetime(2026, 12, 21, 12))
    html = render_daily_page(data)
    assert "カテゴリ別件数（一覧の10件）" in html and "出典別件数（一覧の10件）" in html
    assert "<dt>Second</dt>" not in html and "<dt>媒体8</dt><dd>1</dd>" in html
    assert "重要度 100" not in html and data["high_count"] == int(main["score"] >= 80)
    assert data["total"] == sum(data["sources"].values()) == 11


def test_followup_requires_a_concrete_transition(tmp_path):
    old = story_candidate("Acme、NovaForgeをプレビュー公開", summary="Acmeが開発者向けプレビューを開始しました。")
    new = story_candidate("Acme、NovaForgeを一般公開", url="https://example.org/ga")
    e = curate([new], story_archive(tmp_path, old))[0]["editorial"]
    assert e["status"] == "followup" and "プレビュー" in e["delta"] and "一般公開" in e["delta"]
    assert e["previous_date"] == "2026-12-18" and e["eligible"]


@pytest.mark.parametrize("claim", ["一般公開していない", "一般公開していません", "一般公開する方針",
                                    "一般公開を計画", "一般公開しましたか？", "一般公開したとの噂です"])
def test_unconfirmed_launch_is_not_a_followup(tmp_path, claim):
    old = story_candidate("Acme、NovaForgeをプレビュー公開", summary="Acmeが開発者向けプレビューを開始しました。")
    row = story_candidate("Acme、NovaForgeを" + claim, summary="AcmeはNovaForgeを" + claim + "。")
    e = curate([row], story_archive(tmp_path, old))[0]["editorial"]
    assert e["status"] == "repeat" and not e["delta"] and not e["eligible"]


def test_news_order_and_diversity_are_reproducible(tmp_path):
    history = story_archive(tmp_path)
    examples = [story_candidate(f"企業{n}が製品{n}のAPIを一般公開", f"https://{host}.co.jp/{n}",
                     source=host, score=rate) for n, (host, rate) in enumerate(
                         [("alpha", 99), ("alpha", 98), ("alpha", 99), ("beta", 45), ("gamma", 20)])]
    rows = curate(examples, history)
    assert len({r["source"] for r in rows[:3]}) == 3
    assert [r["url"] for r in rows] == [r["url"] for r in curate(examples[::-1], history)]
    for row in rows:
        e = row["editorial"]
        assert len(e["criteria"]) == 6 and e["score"] == round(100 * sum(e["criteria"].values()) / 6)
        assert e["reasons"] and e["status"] == "new"
    assert rows[0]["editorial"]["score"] == rows[-1]["editorial"]["score"]


def test_source_concentration_changes_placement_only(tmp_path):
    rows = [story_candidate(f"日本向けAPIを一般公開 モデル{n}", f"https://itmedia.co.jp/a{n}", source="A") for n in range(4)]
    rows.append(story_candidate("英語版APIの仕様を変更", "https://gigazine.net/news/other/", source="B",
                     summary="APIを使った認証の仕様が変わりました。"))
    ranked = curate(rows, story_archive(tmp_path))
    assert [a["source"] for a in ranked[:3]] == ["A", "A", "B"]
    assert ranked[2]["score"] < ranked[3]["score"]


def test_availability_question_is_not_evidence_of_a_release(tmp_path):
    history = story_archive(tmp_path)
    row = story_candidate("開発者が保険の仕組みを考察", summary="独立した評価を保険料の算定に使えるかを検討しています。")
    criteria = curate([row], history)[0]["editorial"]["criteria"]
    assert not criteria["変更や発表の内容が具体的"]
    assert not criteria["利用できる範囲や条件に言及"]
    row["summary"] += "試験提供を開始した機能もあります。"
    criteria = curate([row], history)[0]["editorial"]["criteria"]
    assert criteria["変更や発表の内容が具体的"] and criteria["利用できる範囲や条件に言及"]
    row["summary"] = "開発者に提供し始めました。全員が利用できるかは分かりません。"
    assert curate([row], history)[0]["editorial"]["criteria"]["利用できる範囲や条件に言及"]


def test_equal_scores_rotate_sources_without_counting_prior_reprints_twice(tmp_path):
    previous = story_candidate("旧サービスの移行を実施", "https://a.example/old", source="A")
    history = story_archive(tmp_path, previous)
    candidates = [story_candidate(f"日本向けAPIを一般公開 モデル{n}", f"https://{name}.example/{n}", source=name.upper())
                  for n, name in enumerate(("a", "b", "c", "d"))]
    chosen = curate(candidates, history)
    assert [r["source"] for r in chosen[:3]] == ["B", "C", "D"]
    assert len({r["score"] for r in chosen}) == 1


def test_two_desks_from_one_media_group_do_not_count_as_diversity(tmp_path):
    rows = [story_candidate(f"新サービス{n}のAPIを一般公開", f"https://{host}/new/{n}", source=desk)
            for n, (host, desk) in enumerate([
                ("a.itmedia.co.jp", "Desk A"), ("b.itmedia.co.jp", "Desk B"),
                ("openai.com", "OpenAI"), ("techcrunch.com", "TechCrunch")])]
    chosen = curate(rows, story_archive(tmp_path))
    assert len({r["source"] for r in chosen[:3]} & {"Desk A", "Desk B"}) == 1
    assert len({r["score"] for r in chosen}) == 1


def test_release_of_article_alone_does_not_imply_product_access(tmp_path):
    article = story_candidate("Acme、調査記事を公開", summary="Acmeは日本の市場動向を紹介した記事を公開しました。")
    e = curate([article], story_archive(tmp_path))[0]["editorial"]
    assert not e["criteria"]["利用できる範囲や条件に言及"]
    assert e["criteria"]["日本語対応・国内利用への言及"]


def test_editorial_judgement_depends_on_feature_and_date(tmp_path):
    from src.auto_collect.reviewed_summaries import load_reviewed_summaries
    from src.auto_collect.quality import article_errors
    r = load_reviewed_summaries()
    mac = story_candidate("初回の発表です", "https://openai.com/index/meet-skydive")
    win = story_candidate("別のOSで使えるようになりました", "https://www.theverge.com/ai-artificial-intelligence/1059712/openai-chatgpt-skydive-windows-voice-control")
    # This archived update has a verified primary source, no retained feed excerpt.
    win.pop("copy_check")
    mac['copy_check']['source_hash'] = r[mac['url']]['source_hash']
    old = curate([mac], story_archive(tmp_path))[0]
    assert not article_errors(old)
    update = curate([win], story_archive(tmp_path, old))[0]
    assert update['editorial']['status'] == 'followup' and 'Windows' in update['editorial']['delta']
    assert curate([win], story_archive(tmp_path, update))[0]['editorial']['status'] == 'repeat'
    changed = curate([dict(mac, copy_check=check_record("Updated headline", "different excerpt", 1))],
                     story_archive(tmp_path))[0]
    assert changed['title'] == mac['title'] and 'reviewed_summary' not in changed


def test_legacy_review_cannot_overwrite_new_source_or_an_unseen_revision():
    from src.auto_collect.reviewed_summaries import apply_reviewed_summary, load_reviewed_summaries
    url = "https://www.itmedia.co.jp/aiplus/article/2612/18/2000004186"
    record = load_reviewed_summaries()[url]
    row = story_candidate("更新後の記事", url)
    assert apply_reviewed_summary(row, {url: record}) == row
    approved = {url: dict(record, source_hashes=["1" * 64, row["copy_check"]["source_hash"]])}
    assert apply_reviewed_summary(row, approved)["title"] == record["title"]
    row["copy_check"] = check_record("New version", "The price has changed.", 1)
    assert apply_reviewed_summary(row, approved) == row


def test_held_integrity_and_trends_not_promoted(tmp_path):
    rows = [story_candidate("検討案件を発表", integrity_status="pending_fact_check"),
            story_candidate("新しいAIの導入", source="GitHub Trending"),
            story_candidate("新しいモデルを配布", source="HuggingFace Trending"),
            story_candidate("記事の要約", copy_check=None),
            story_candidate("処理に失敗しました", processing_status="fallback"),
            story_candidate("新しいAIモデル", summary="今後の動向に注目が必要です。")]
    assert all(not x["editorial"]["eligible"] for x in curate(rows, story_archive(tmp_path)))


def test_inherited_urls_survive_but_do_not_override_editorial_order(tmp_path):
    rich = story_candidate("Acme、CLIを一般公開", url="https://example.jp/cli")
    inherited = story_candidate("旧記事の別見出し", "https://example.org/old", summary_model="basic")
    rows = curate([rich, inherited, story_candidate("第三の記事です")], story_archive(tmp_path, inherited))
    assert select_report(rows, 2) == [rows[0], rows[-1]]
    assert not rows[-1]["editorial"]["eligible"]
