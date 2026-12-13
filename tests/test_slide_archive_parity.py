import json
from html import unescape
from pathlib import Path

from bs4 import BeautifulSoup

from script.build_day_slides_index import clean_description
from script.build_day_slides_list import search_text


ARCHIVE = Path(__file__).resolve().parents[1] / 'presentations'


def test_archives_cover_the_same_dates_and_searchable_metadata():
    issues = json.loads((ARCHIVE / 'day_slides/meta_index.json').read_text(encoding='utf8'))['issues']
    files = [issue['file'] for issue in issues]
    assert len(set(files)) == len(files)

    simple = BeautifulSoup((ARCHIVE / 'day_slides_index.html').read_text(encoding='utf8'), 'html.parser')
    assert [card['href'].split('/')[-1] for card in simple.select('.slide-card')] == files
    assert int(simple.select_one('#filterTotal').text) == len(files)
    for group in simple.select('.month-group'):
        assert len(group.select('.slide-card')) == int(group.select_one('.month-count').text.split()[0])

    rich = BeautifulSoup((ARCHIVE / 'day_slides_list.html').read_text(encoding='utf8'), 'html.parser')
    cards = rich.select('.card')
    assert [card['href'].split('/')[-1] for card in cards] == files
    for issue, card in zip(issues, cards):
        assert card['data-text'] == unescape(search_text(issue))
        assert issue['description'] == clean_description(issue['description'])


def test_legacy_navigation_is_removed_only_from_known_menu_fragments():
    assert clean_description('🏠 TOPに戻る ← 日次スライド一覧 🏠 ホーム 🔗 Google') == '🔗 Google'
    assert clean_description('紹介 ← ホームに戻る 📅 スライド一覧 🔍 アーカイブ検索 例') == '紹介 例'
    assert clean_description('AI Daily Briefing — 2026-04-22 記事 戻る Issue № 04/22') == 'Issue № 04/22'
    editorial = '画面の「TOPに戻る」ボタンを押して一覧へ戻る方法'
    assert clean_description(editorial) == editorial
