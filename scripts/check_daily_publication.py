#!/usr/bin/env python3
"""Verify linked daily outputs locally or over HTTP; never infer freshness from date alone.

Basic and extended editions always require quality checks. For older unmarked
publications --require-quality opts in. Slides have an independent schedule.
"""
from __future__ import annotations

import argparse
from datetime import date
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
import time
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_search_index import canonical_url as external_url, normalize_daily_payload, _daily_rows
from src.auto_collect.editions import BASIC_MODEL, inherited_headlines
from src.auto_collect.model_facts import report_metrics
from src.auto_collect.publication_status import EDITION_LABELS
from src.auto_collect.quality import is_japanese_summary, is_japanese, narrative_title, public_quality, verified_processing


class PublicationError(ValueError):
    pass


def canonical_url(value):
    return external_url(value) or str(value or '').strip()


class Page(HTMLParser):
    """Capture rendered text and source links within real cards, not script data."""
    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.meta = {}
        self.links = set()
        self.elements = {}
        self.stack = []
        self.nodes = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        hidden = (any(node['hidden'] for node in self.stack)
                  or tag in {'script', 'style', 'template'}
                  or 'hidden' in attrs or attrs.get('aria-hidden') == 'true'
                  or bool(re.search(r'display\s*:\s*none', attrs.get('style', ''), re.I)))
        node = {'tag': tag, 'id': attrs.get('id'), 'classes': set(attrs.get('class', '').split()),
                'hidden': hidden, 'text': '', 'links': set(), 'descendants': []}
        self.nodes.append(node)
        for ancestor in self.stack:
            ancestor['descendants'].append(node)
        if tag == 'meta':
            self.meta[attrs.get('name')] = attrs.get('content')
        if tag == 'a' and attrs.get('href') and not hidden:
            url = canonical_url(attrs['href'])
            self.links.add(url)
            node['links'].add(url)
            for ancestor in self.stack:
                ancestor['links'].add(url)
        if tag not in {'meta', 'link', 'br', 'img', 'input', 'hr', 'source', 'wbr', 'area', 'base', 'embed', 'param', 'track', 'col'}:
            self.stack.append(node)
        if attrs.get('id'):
            self.elements.setdefault(attrs['id'], '')

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index]['tag'] == tag:
                del self.stack[index:]
                return

    def handle_data(self, text):
        if any(node['hidden'] for node in self.stack):
            return
        for node in self.stack:
            node['text'] += text
            if node['id']:
                self.elements[node['id']] += text


def plain(value):
    return ' '.join(str(value or '').split())


def validate_rendered(page, items, daily, section='headlines'):
    container = 'card' if daily else {'github': 'gh', 'models': 'mdl'}.get(section, 'row')
    title_class = 'card-title' if daily else ('gh-name' if section in {'github', 'models'} else 'row-title')
    for item in items:
        url = canonical_url(item.get('url'))
        candidates = [node for node in page.nodes if container in node['classes'] and not node['hidden'] and url in node['links']]
        expected_title = plain(item.get('title'))
        expected_summary = plain(item.get('summary') or item.get('tldr'))
        summary_limit = 600 if daily and item.get('type') == 'x' else 240
        if daily and len(expected_summary) > summary_limit:
            expected_summary = expected_summary[:summary_limit - 1] + '…'
        summary_class = 'card-body' if daily else {'github': 'gh-desc', 'models': 'mdl-summary'}.get(section, 'd-summary' if item.get('summary') else 'row-tldr')
        def has_field(node, class_name, expected):
            return any(class_name in child['classes'] and not child['hidden'] and plain(child['text']) == expected for child in node['descendants'])
        require(any(has_field(node, title_class, expected_title) and has_field(node, summary_class, expected_summary) for node in candidates),
                f"{'daily' if daily else 'report'} HTML rendered title/summary differs from the source-linked JSON item")


class Source:
    def __init__(self, root=None, base_url=None):
        self.root = Path(root) if root is not None else None
        self.base_url = base_url.rstrip('/') if base_url else None

    def read(self, relative):
        try:
            if self.base_url:
                request = Request(self.base_url + '/' + relative.lstrip('/'), headers={'Cache-Control': 'no-cache', 'User-Agent': 'VisionHub-publication-check/1.0'})
                with urlopen(request, timeout=20) as response:
                    return response.read()
            return (self.root / relative).read_bytes()
        except (OSError, UnicodeError) as error:
            raise PublicationError(f'{relative}: could not read publication ({type(error).__name__})') from error

    def text(self, relative):
        try:
            return self.read(relative).decode('utf-8')
        except UnicodeError as error:
            raise PublicationError(f'{relative}: invalid UTF-8 text') from error

    def json(self, relative):
        try:
            return json.loads(self.text(relative))
        except json.JSONDecodeError as error:
            raise PublicationError(f'{relative}: invalid JSON') from error


def require(condition, message):
    if not condition:
        raise PublicationError(message)


def rows_by_url(items):
    require(isinstance(items, list), 'items must be an array')
    rows = {}
    for item in items:
        require(isinstance(item, dict), 'item must be an object')
        url = canonical_url(item.get('url', ''))
        require(bool(url), 'item URL is missing')
        rows[url] = item
    return rows


def validate_quality(daily):
    quality = daily.get('quality') or {}
    if quality.get('mode') == 'editorial_review':
        from scripts.publish_editorial_recovery import validate_editorial_quality
        validate_editorial_quality(daily)
        return
    require(quality.get('status') == 'passed', 'quality.status must be passed; legacy/missing or degraded quality is not fresh')
    require(bool(quality.get('provider')) and bool(quality.get('model')), 'quality provider/model provenance is missing')
    # News and X share the quality counts. article_count, japanese_count, and
    # sources are the published page after the today/yesterday window and the
    # quality gate, so they must match items exactly. A kept X post is included.
    # Its title may stay in the original language; the Japanese summary and
    # processing_status are still required. Quality exclusions, including
    # unrelated X posts, are quality.excluded and must not remain in items.
    # Items older than yesterday are not quality exclusions.
    articles = list(daily['items'])
    require(quality.get('article_count') == len(articles), 'quality.article_count does not match daily news items')
    require(quality.get('japanese_count') == len(articles), 'quality.japanese_count does not match daily news items')
    require(sorted(quality.get('sources') or []) == sorted({str(item.get('source', '')).strip() for item in articles}), 'quality.sources does not match daily source provenance')
    for item in articles:
        require(verified_processing(item), 'quality processing_status missing or inconsistent with source data')
        if item.get('processing_status') == 'source_metrics':
            require('basic' not in (daily.get('edition'), quality.get('edition'))
                    and quality.get('provider') != 'llama_cpp'
                    and item.get('type') == 'news' and item.get('tag_group') == '研究',
                    'source metrics only allowed in local model listings')
        require(is_japanese_summary(item.get('summary')), 'Japanese daily summary missing')
        if item.get('type') != 'x' and narrative_title(item):
            require(is_japanese(item.get('title')), 'Japanese daily headline missing')
    # excluded_item_count is the normalizer's drop count (invalid URL, title,
    # type, or date) and must stay 0. Quality-gate omissions are a different
    # record: quality.excluded. They are not copied into excluded_item_count,
    # and a listed exclusion that is still present in items fails here.
    excluded_rows = quality.get('excluded') or []
    require(isinstance(excluded_rows, list), 'quality.excluded must be a list when present')
    require(quality.get('excluded_count', len(excluded_rows)) == len(excluded_rows), 'quality.excluded_count does not match excluded entries')
    published = {canonical_url(item.get('url')) for item in articles}
    for row in excluded_rows:
        require(isinstance(row, dict), 'quality.excluded entries must be objects')
        reasons = row.get('errors')
        require(isinstance(reasons, list) and any(isinstance(reason, str) and reason.strip() for reason in reasons), 'excluded article is missing a reason')
        url = canonical_url(row.get('url') or '')
        if url:
            require(url not in published, 'excluded article was still published')


def validate_editorial_notice(page, items, label):
    from scripts.publish_editorial_recovery import NOTICE
    text = page.elements.get('editorial-publication-notice', '')
    require(NOTICE in text and '自動収集は未復旧' in text, f'{label} editorial notice missing or hidden')
    notices = [node for node in page.nodes if node['id'] == 'editorial-publication-notice' and not node['hidden']]
    require(len(notices) == 1, f'{label} requires one visible editorial notice')
    for item in items:
        require(any(node['tag'] == 'li' and not node['hidden'] and canonical_url(item['url']) in node['links']
                    and f"原文掲載日: {item['published_at']}" in node['text']
                    for node in notices[0]['descendants']), f'{label} source-linked publication date missing')


def signature(items):
    require(isinstance(items, list) and all(isinstance(row, dict) for row in items), 'report/API items must be objects')
    return sorted(json.dumps(dict(row, url=canonical_url(row.get('url', ''))), sort_keys=True, ensure_ascii=False) for row in items)


def report_sections(report):
    sections = {name: report.get(name, []) for name in ('headlines', 'funding', 'github', 'models')}
    require(all(isinstance(rows, list) and all(isinstance(row, dict) for row in rows) for rows in sections.values()), 'report sections must be arrays of item objects')
    return sections


def verify_edition(daily, report, api, snapshot, expected_date, expected_edition):
    """An unmarked historical bundle stays valid. A partial upgrade never does."""
    quality = daily.get('quality') or {}
    documents = (daily, quality, report, api, snapshot)
    if expected_edition is None and all('edition' not in data for data in documents):
        return None
    edition = daily.get('edition')
    require(edition in EDITION_LABELS and all(data.get('edition') == edition for data in documents),
            'daily, quality, report, API and archive snapshot must identify the same edition')
    require(expected_edition is None or edition == expected_edition,
            f'expected {expected_edition} edition, found {edition}')
    require(bool(quality.get('model')) and quality['model'] == report.get('model') == api.get('model'),
            'daily edition summary model mismatch')
    items = daily.get('items') or []
    require(quality.get('date') == expected_date and quality.get('status') == 'passed',
            'daily edition must have passed quality for this date')
    require(len(items) >= 3 and len({item.get('source') for item in items if item.get('source')}) >= 2,
            'daily edition requires three articles and two sources')
    require(len({external_url(item.get('url')) for item in items}) == len(items),
            'daily edition contains duplicate URLs')
    require(public_quality(quality) == quality and all(not item.get('note') and not item.get('x_note')
            for item in items if item.get('type') == 'x'), 'private bookmark details in public edition')
    if edition == 'basic':
        require(quality.get('model') == BASIC_MODEL and not daily.get('x_authoritative')
                and daily.get('x_count') == 0 and report.get('total') == len(items)
                and len(report.get('headlines', [])) == len(items),
                'basic edition must contain only public news from the runner model')
        try:
            inherited_headlines(daily, date.fromisoformat(expected_date))
        except ValueError as error:
            raise PublicationError(f'invalid basic edition: {error}') from error
    else:
        inherited = [item for item in items if item.get('summary_model')]
        headline_urls = {external_url(row.get('url')) for row in report.get('headlines', [])}
        require(quality.get('inherited_count', 0) == len(inherited) < len(items)
                and all(item.get('summary_model') == BASIC_MODEL and item.get('type') == 'news'
                        and external_url(item.get('url')) in headline_urls
                        for item in inherited), 'extended edition inheritance mismatch')
    return edition


def verify_label(page, element, edition, label):
    nodes = [node for node in page.nodes if node['id'] == element]
    if edition is None:
        require(not nodes, f'{label} unexpectedly has an edition label')
        return
    require(len(nodes) == 1 and not nodes[0]['hidden'] and plain(nodes[0]['text']) == EDITION_LABELS[edition],
            f'{label} edition label missing or incorrect')


def verify(source, expected_date, require_quality=False, expected=None, check_urls=False, require_archive=False,
           expected_edition=None):
    daily = source.json('daily-news/data.json')
    # A deployment in progress often still serves the previous day or the
    # basic edition. Retry that small object before fetching the search index.
    require(isinstance(daily, dict) and daily.get('date') == expected_date, f'daily date does not match {expected_date}')
    if expected:
        expected_daily = expected.json('daily-news/data.json')
        require(isinstance(expected_daily, dict) and expected_daily.get('edition') == daily.get('edition'),
                'deployed edition differs from repository')
    if expected_edition:
        require(daily.get('edition') == expected_edition, f"expected {expected_edition} edition, found {daily.get('edition')}")
    report = source.json('presentations/auto_daily_report.json')
    api = source.json('public-pages/api/auto_daily_report/latest.json')
    snapshot = source.json(f'public-pages/news/daily/{expected_date}.json')
    for label, data in [('report', report), ('report API', api), ('daily snapshot', snapshot)]:
        require(isinstance(data, dict) and data.get('date') == expected_date, f'{label} date does not match {expected_date}')
    edition = verify_edition(daily, report, api, snapshot, expected_date, expected_edition)
    items = daily.get('items')
    normalized_daily = normalize_daily_payload(daily)
    daily_rows = rows_by_url(normalized_daily['items'])
    require(items and daily.get('total') == len(items), 'daily total does not match nonempty items')
    snapshot_rows = rows_by_url(snapshot.get('items'))
    require(snapshot.get('total') == len(snapshot_rows), 'daily snapshot total does not match items')
    require(set(snapshot_rows) == set(daily_rows), 'daily snapshot URL coverage does not match daily items')
    require(all(item.get('date') == expected_date for item in snapshot_rows.values()), 'daily snapshot item date mismatch')
    search = source.json('public-pages/news/search_index.json')
    require(isinstance(search, list), 'search index must be an array')
    search_rows = rows_by_url([row for row in search if row.get('date') == expected_date and row.get('type') != 'slide'])
    require(set(daily_rows) <= set(search_rows), 'search index missing current-date daily URLs')
    for url, item in daily_rows.items():
        require(item.get('title') == snapshot_rows[url].get('title'), 'daily snapshot title mismatch')
        require(item.get('title') == search_rows[url].get('title'), 'search index current-date title mismatch')
    sections = report_sections(report)
    api_sections = report_sections(api)
    headlines = sections['headlines']
    report_items = [item for rows in sections.values() for item in rows]
    require(bool(headlines), 'report headlines are empty')
    require(report.get('total') == len(report_items), 'report total does not match all section counts')
    for name in sections:
        require(signature(sections[name]) == signature(api_sections[name]), f'report API {name} differ from report')
    require(report.get('total') == api.get('total'), 'report API total differs from report')
    if edition:
        # Every deployment of a named edition must pass the full Japanese
        # checks, even when Pages arrived via push instead of workflow_run.
        require_quality = True
    if require_quality:
        require(normalized_daily.get('excluded_item_count', 0) == 0, 'strict publication has excluded unsafe or invalid daily items')
        validate_quality(daily)
        excluded_urls = {canonical_url(row.get('url', '')) for row in (daily.get('quality') or {}).get('excluded', [])}
        require(not any(row.get('date') == expected_date and row.get('type') != 'slide'
                        and canonical_url(row.get('url', '')) in excluded_urls for row in search),
                'excluded article remains in search index')
        require(snapshot.get('schema_version') == 1, 'strict daily snapshot schema is missing')
        require(normalize_daily_payload(snapshot) == normalized_daily, 'daily snapshot metadata/content differs from normalized daily publication')
        fields = ('date', 'title', 'url', 'type', 'category', 'source', 'published_at', 'summary', 'capture_schema')
        for projected in _daily_rows(normalized_daily):
            url = canonical_url(projected['url'])
            matches = [row for row in search if row.get('date') == expected_date and row.get('type') != 'slide' and canonical_url(row.get('url')) == url]
            require(matches and all({key: row[key] for key in fields if key in row} == projected for row in matches),
                    'search index managed current-date metadata/content differs from daily publication')
        for section, section_items in sections.items():
            for item in section_items:
                url = external_url(item.get('url'))
                require(bool(url), f'report {section} has an unsafe or invalid URL')
                require(url in daily_rows and url in search_rows, f'report {section} item absent from daily news or current-date search')
                original = daily_rows[url]
                if original.get('processing_status') == 'source_metrics':
                    require(section == 'models' and all(item.get(k) == original.get(k)
                            for k in ('title', 'url', 'source', 'summary')),
                            'report model summary differs from source metrics')
                    require(item.get('metrics') == report_metrics(original['model_metrics']),
                            'report model counters differ from source metrics')
                require(is_japanese_summary(item.get('summary') or item.get('tldr')), f'Japanese report {section} summary missing')
                if section not in {'github', 'models'}:
                    require(is_japanese(item.get('title')), f'Japanese report {section} title missing')
    pages = [('daily-news/index.html', daily, 'daily HTML'),
             ('presentations/auto_daily_report.html', report, 'report HTML')]
    if require_archive:
        filename = f"auto_daily_report_{expected_date.replace('-', '_')}.html"
        archive_path = f'presentations/daily_reports/{filename}'
        index = source.json('presentations/daily_reports/index.json')
        entries = index.get('reports') if isinstance(index, dict) else None
        require(isinstance(entries, list) and entries and isinstance(entries[0], dict)
                and entries[0].get('date') == expected_date and entries[0].get('file') == filename,
                f'archive index must start with {expected_date} and {filename}')
        pages.append((archive_path, report, 'archived report HTML'))
        if edition:
            pages.append((f'daily-news/archive/{expected_date}.html', daily, 'archived daily HTML'))
    for relative, data, label in pages:
        page_text = source.text(relative)
        page = Page(page_text)
        if require_quality and (daily.get('quality') or {}).get('mode') == 'editorial_review':
            validate_editorial_notice(page, daily['items'], label)
        require(page.meta.get('report:date') == expected_date, f'{label} date mismatch')
        require(page.meta.get('report:edition') == edition, f'{label} edition mismatch')
        verify_label(page, 'report-edition', edition, label)
        require(page.meta.get('report:total') == str(data.get('total')), f'{label} total mismatch')
        if require_archive and relative == archive_path:
            require(plain(page.elements.get('hero-date')) == expected_date, f'{label} heading date mismatch')
        wanted = data.get('items', report_items)
        require(set(rows_by_url(wanted)) <= page.links, f'{label} is missing item URLs')
        if require_quality:
            if relative.startswith('daily-news/'):
                validate_rendered(page, wanted, True)
            else:
                for name, rows in sections.items():
                    validate_rendered(page, rows, False, name)
    home_text = source.text('index.html')
    homepage = Page(home_text)
    verify_label(homepage, 'dailyReportEdition', edition, 'homepage')
    if edition:
        news = source.json('news/latest.json')
        require(news.get('news_date') == expected_date and news.get('dailyReportEdition') == edition,
                'homepage news/latest.json date or edition mismatch')
    if require_archive:
        buttons = [node for node in homepage.nodes if node['id'] == 'dailyReportLink'
                   and node['tag'] == 'a' and not node['hidden']]
        targets = {archive_path, '/' + archive_path, 'https://visionhub.jp/' + archive_path}
        require(len(buttons) == 1 and bool(buttons[0]['links'] & targets),
                f'homepage dailyReportLink must point to {archive_path}')
    if require_quality and (daily.get('quality') or {}).get('mode') == 'editorial_review':
        from scripts.publish_editorial_recovery import CONTENT_FIELDS, validate_editorial_quality
        validate_editorial_notice(homepage, daily['items'], 'homepage')
        validate_editorial_quality({'date': report['date'], 'total': report['total'], 'items': report_items, 'quality': report.get('quality')})
        require(report.get('quality') == daily['quality'] == api.get('quality'), 'report editorial provenance mismatch')
        for item in report_items:
            original = daily_rows[canonical_url(item['url'])]
            require(all(item.get(key) == original.get(key) for key in CONTENT_FIELDS + ('editorial_review', 'processing_status')), 'report editorial source/copy mismatch')
    require(homepage.elements.get('dailyReportDate', '').strip() == expected_date, 'homepage dailyReportDate mismatch')
    require(homepage.elements.get('dailyNewsDate', '').strip() == expected_date, 'homepage dailyNewsDate mismatch')
    first = headlines[0]
    require(first.get('title', '') in homepage.elements.get('dailyHeadlines', '') or canonical_url(first.get('url')) in homepage.links, 'homepage does not contain the top report headline or link')
    if require_quality:
        require(plain(first.get('title')) in plain(homepage.elements.get('dailyHeadlines', '')), 'homepage rendered top headline text mismatch')
    if expected:
        expected_report = expected.json('presentations/auto_daily_report.json')
        require(daily.get('date') == expected_daily.get('date') and signature(items) == signature(expected_daily.get('items', [])), 'deployed daily content differs from expected repository data')
        expected_sections = report_sections(expected_report)
        require(report.get('date') == expected_report.get('date') and report.get('total') == expected_report.get('total'), 'deployed report count/date differs from expected repository data')
        for name in sections:
            require(signature(sections[name]) == signature(expected_sections[name]), f'deployed report {name} differs from expected repository data')
        if require_quality:
            require(daily.get('quality') == expected_daily.get('quality'), 'deployed quality differs from expected repository data')
    if check_urls:
        for relative in ['about.html', 'contact.html', 'privacy-policy.html', 'credits.html', '404.html', 'ads.txt', 'robots.txt', 'sitemap.xml', 'assets/js/analytics.js', 'assets/hero-planck.jpg', 'assets/og/default.png']:
            require(bool(source.read(relative).strip()), f'critical URL {relative} is empty')
    mode = 'quality and content passed' if require_quality else 'structural checks passed; publication quality not certified'
    if require_quality and (daily.get('quality') or {}).get('mode') == 'editorial_review':
        mode = 'editorial source review and content passed; automatic collection not recovered'
    if edition:
        mode = f'{edition} edition; {mode}'
    return f"{expected_date}: {len(items)} daily items, {len(search_rows)} searchable news rows; excluded={normalized_daily.get('excluded_item_count', 0)}, duplicates={normalized_daily.get('duplicate_item_count', 0)}; {mode}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--base-url')
    parser.add_argument('--date', required=True, type=lambda value: date.fromisoformat(value).isoformat())
    parser.add_argument('--require-quality', action='store_true')
    parser.add_argument('--edition', choices=EDITION_LABELS)
    parser.add_argument('--require-archive', action='store_true',
                        help='Also check the dated report HTML, archive index and homepage report link')
    parser.add_argument('--check-urls', action='store_true')
    parser.add_argument('--attempts', type=int, default=1)
    parser.add_argument('--delay', type=float, default=15)
    args = parser.parse_args(argv)
    if not args.root and not args.base_url:
        parser.error('provide --root, --base-url, or both to compare live content with the repository')
    if not 1 <= args.attempts <= 6 or not 0 <= args.delay <= 60:
        parser.error('attempts must be 1..6 and delay 0..60 seconds')
    source = Source(args.root, args.base_url)
    expected = Source(args.root) if args.root and args.base_url else None
    for attempt in range(args.attempts):
        try:
            print(verify(source, args.date, args.require_quality, expected, args.check_urls, args.require_archive,
                         args.edition))
            return 0
        except (PublicationError, KeyError, TypeError, ValueError) as error:
            print(f'Publication verification failed: {error}', file=sys.stderr)
            if attempt + 1 < args.attempts:
                time.sleep(args.delay)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
