import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from bs4 import BeautifulSoup

import pytest

from src.auto_collect.claim_evidence import article_fingerprint
from tests.node_clock import fixed_node_clock

ROOT = Path(__file__).resolve().parents[1]

def build(tmp_path, headlines, slide='<title>独立スライド</title><h1>独立スライド</h1>'):
    for row in headlines:
        if row.get('editorial'):
            row['editorial'].setdefault('copy_hash', article_fingerprint(row))
    scripts = tmp_path/'scripts'; scripts.mkdir()
    shutil.copy2(ROOT/'scripts/build-homepage-latest.js', scripts)
    shutil.copy2(ROOT/'index.html', tmp_path/'index.html')
    slides = tmp_path/'presentations/day_slides'; slides.mkdir(parents=True)
    (slides/'day_slide_2026_10_09.html').write_text(slide)
    api = tmp_path/'public-pages/api/auto_daily_report'; api.mkdir(parents=True)
    (api/'latest.json').write_text(json.dumps({'date':'2026-10-09','headlines':headlines}))
    env = {**os.environ, 'NODE_OPTIONS': fixed_node_clock(tmp_path, '2026-10-09T03:00:00Z')}
    result = subprocess.run(['node',str(scripts/'build-homepage-latest.js')],capture_output=True,text=True,env=env)
    assert result.returncode == 0,result.stderr
    return (tmp_path/'index.html').read_text(),json.loads((tmp_path/'news/latest.json').read_text())

def test_unknown_english_data_does_not_promise_nonexistent_japanese_report(tmp_path):
    html,_=build(tmp_path,[{'title':'English only headline','tldr':'English summary','impact':'','score':70}])
    brief=html.split('id="dailyHeadlines"')[1].split('</ol>')[0]
    assert '日本語の要約は日次レポートで確認してください' not in brief
    assert '日本語要約は未作成' not in brief
    assert '影響対象は未確認' not in brief
    assert 'English only headline' not in brief
    assert not BeautifulSoup(html, 'html.parser').select('#dailyHeadlines li')

@pytest.mark.parametrize('suffix',['｜VisionHub','｜VisionHub 2026.11.19'])
def test_slide_site_suffix_is_not_shown_in_homepage_titles(tmp_path,suffix):
    html,data=build(tmp_path,[],slide=f'<title>5つの制御を読む{suffix}</title>')
    today=re.search(r'class="week-card is-today"[^>]*>.*?<div class="week-title">(.*?)</div>',html,re.S).group(1)
    assert today == '5つの制御を読む'
    assert data['highlight']['title'] == '5つの制御を読む'

def test_news_appears_once_without_fabricated_picks_or_monthly_top10(tmp_path):
    html,data=build(tmp_path,[{'title':'日本語ニュース','tldr':'確認済み内容','impact':'利用者','score':70,'url':'https://example.com/story'}])
    brief=html.split('id="dailyHeadlines"')[1].split('</ol>')[0]
    assert '日本語ニュース' in brief
    assert html.count('href="https://example.com/story"') == 1
    for removed in ('id="rankingGrid"', 'id="catGrid"', 'id="ranking"', 'id="categories"', '最新掲載ニュースの注目3本', 'rc-score'):
        assert removed not in html
    assert 'TOP 10 をすべて見る' not in html
    assert 'stars' not in data['highlight']


def test_js_behavior_regressions():
    result=subprocess.run(['node','--test',str(ROOT/'tests/homepage_ui_regressions.cjs')],capture_output=True,text=True)
    assert result.returncode==0,result.stdout+result.stderr

def test_reviewed_registry_reaches_homepage_and_news_sections(tmp_path):
    config=tmp_path/'config';config.mkdir()
    (config/'reviewed_news_summaries.json').write_text(json.dumps({'version':1,'articles':{
        'https://example.com/reviewed/':{'source_url':'https://example.com/reviewed/','source_date':'2026-10-08','reviewed_at':'2026-10-09','review_method':'ai_document_review','publisher':'一次資料','title':'確認した日本語見出し','tldr':'一次資料で確認した変更点。','summary':'確認した詳細です。','impact':'開発者に関係する事例です。'}
    }}))
    html,data=build(tmp_path,[{'title':'English','url':'https://example.com/reviewed','score':70}])
    assert '確認した日本語見出し' in html
    assert '一次資料で確認した変更点。' in html
    assert data['sections']['tech'][0]['title']=='確認した日本語見出し'
    assert data['sections']['tech'][0]['blurb']=='一次資料で確認した変更点。'

import pytest
@pytest.mark.parametrize('url',[
    'https://user:password@openai.com/index/oracle','https://openai.com/\nindex/oracle',
    'https://openai.com:443/index/oracle','https://openai.com/a/../index/oracle',
    'https://openai.com/index/oracle?different=1','https://openai.com/index/oracle#different',
])
def test_reviewed_copy_does_not_cross_url_identity_boundaries(tmp_path,url):
    config=tmp_path/'config';config.mkdir()
    shutil.copy2(ROOT/'config/reviewed_news_summaries.json',config)
    _,data=build(tmp_path,[{'title':'Original title','url':url,'score':70}])
    from src.auto_collect.reviewed_summaries import apply_reviewed_summary
    expected=apply_reviewed_summary({'title':'Original title','url':url,'score':70})
    assert data['sections']['tech'][0]['title']==expected['title']=='Original title'

@pytest.mark.parametrize('corruption',['date','publisher','duplicate','version'])
def test_javascript_rejects_malformed_editorial_registry(tmp_path,corruption):
    payload=json.loads((ROOT/'config/reviewed_news_summaries.json').read_text())
    key,record=next(iter(payload['articles'].items()))
    if corruption=='date':record['source_date']='2026-02-30'
    if corruption=='publisher':record.pop('publisher')
    if corruption=='duplicate':payload['articles'][key.rstrip('/')]=dict(record)
    if corruption=='version':payload['version']=2
    config=tmp_path/'config';config.mkdir()
    (config/'reviewed_news_summaries.json').write_text(json.dumps(payload))
    with pytest.raises(AssertionError,match='reviewed summaries'):
        build(tmp_path,[{'title':'Original title','url':key,'score':70}])


def test_daily_news_date_follows_actual_timeline_on_next_day_rollover(tmp_path):
    daily=tmp_path/'daily-news';daily.mkdir()
    (daily/'data.json').write_text(json.dumps({'date':'2026-10-10','total':1,'items':[{'title':'翌日の実記事'}]}))
    news=tmp_path/'public-pages/news';news.mkdir(parents=True)
    (news/'archive_index.json').write_text(json.dumps([{'date':'2026-10-09'}]))
    html,_=build(tmp_path,[{'title':'ニュース','summary':'日本語の説明','score':70}])
    assert re.search(r'id="dailyNewsDate"[^>]*>2026-10-10<',html)
    assert re.search(r'id="dailyReportDate"[^>]*>2026-10-09<',html)


def story(key, *, title=None, status='new', eligible=True, category='Product', **details):
    return dict(title=title or f'事業者が機能{key}を公開', summary=f'機能{key}が利用できます。',
                url=f'https://example.org/{key}', category=category, source='技術ニュース',
                editorial=dict(story_id=key, eligible=eligible, status=status, **details))


def test_briefing_honours_selection_order_keeps_conditions_and_links_sources(tmp_path):
    detail = '測定手順を確認し、' * 23 + 'GPT-6.3 と GPT-6.2 の精度を比較した。'
    first = story('a', title='企業がGPT-6.3を発表', status='followup', delta='日本語版の提供日を追加。',
                  kind='企業の主張', audience='運用担当者', conditions='法人版のみ。', check='対象プランを確認。',
                  related_sources=[dict(url='https://another.test/same', source='別媒体'),
                                   dict(url='javascript:alert(1)', source='危険な出典')])
    first.update(score=20, summary=detail)
    second = story('b', audience='影響対象は未確認です。', check='今後の動向に注目が必要です。')
    second.update(score=100)
    html, data = build(tmp_path, [first, second, story('c'), story('d')])
    page = BeautifulSoup(html, 'html.parser')
    cards = page.select('#dailyHeadlines li')
    assert len(cards) == 3
    assert cards[0].h3.get_text(strip=True) == first['title']
    text = cards[0].get_text(' ', strip=True)
    for expected in [detail, '続報', '日本語版の提供日を追加。', '企業の主張', '運用担当者', '法人版のみ。', '編集部', '対象プランを確認。']:
        assert expected in text
    assert {'https://example.org/a', 'https://another.test/same'} <= {a['href'] for a in cards[0].select('a')}
    assert '危険な出典' not in text
    assert '未確認' not in cards[1].get_text() and '今後の動向' not in cards[1].get_text()
    assert data['sections']['tools'][0]['blurb'] == detail
    assert data['sections']['tools'][0]['editorial']['story_id'] == 'a'


def test_briefing_and_sections_share_story_and_source_exclusions(tmp_path):
    a = story('a', related_sources=[dict(source='他紙', url='https://other.net/same')])
    alias = dict(story('alias'), url='https://www.example.org/a/?utm_campaign=test#more')
    alternate = dict(story('alternate'), url='https://other.net/same/')
    rows = [story('bad', eligible=False), story('repeat', status='repeat'),
            dict(story('missing'), url=''), dict(story('unsafe'), url='javascript:alert(1)'),
            a, alias, alternate, dict(story('a', title='翻訳された同じ発表'), url='https://news.test/a'),
            story('same-title', title=a['title']), story('b'), story('c'), story('d'),
            story('e', category='Research'), story('f', category='Research'),
            story('g', category='Research'), dict(story('trend'), source='HuggingFace Trending'),
            dict(story('g', category='Hardware', title='別媒体での報道'), url='https://another.test/g')]
    html, data = build(tmp_path, rows)
    page = BeautifulSoup(html, 'html.parser')
    assert [a['href'] for a in page.select('#dailyHeadlines li a:first-of-type')] == [
        'https://example.org/a', 'https://example.org/b', 'https://example.org/c']
    assert not page.select('#rankingGrid, #catGrid')
    assert {key: [row['source']['url'] for row in rows] for key, rows in data['sections'].items()} == {
        'tools': [f'https://example.org/{k}' for k in 'abcd'],
        'research': [f'https://example.org/{k}' for k in 'efg'],
    }


def test_same_edition_quality_refresh_wins_over_cached_headlines(tmp_path):
    news = tmp_path / 'news'
    news.mkdir()
    old = {'title':'誤った見出し', 'source': {'url':'https://example.org/a'}}
    (news / 'latest.json').write_text(json.dumps(dict(news_date='2026-10-09', sections={'tech':[old]})))
    html, data = build(tmp_path, [story('a', eligible=False), story('b', status='repeat')])
    assert '誤った見出し' not in html
    assert '誤った見出し' not in json.dumps(data, ensure_ascii=False)
    page = BeautifulSoup(html, 'html.parser')
    assert not page.select('#dailyHeadlines li, #rankingGrid a, #catGrid a')
    assert data['sections'] == {}
    assert '主要ニュースは更新待ちです' in page.get_text()
    assert page.select_one('a[href="presentations/news_archive.html"]')


def test_reject_reused_review_after_wording_change_or_failed_checks(tmp_path):
    changed = story('a', copy_hash=article_fingerprint(story('a')))
    changed['summary'] = '原稿確認後に本文だけ変更されました。'
    rows = [changed, story('b', copy_hash=None), story('c', issues=['broken_text']),
            story('d', status='followup', delta=''), dict(story('e'), copy_check={'issues':['value_or_unit']}),
            story('f', title='チェック済みの見出し　A社が新機能を公開')]
    html, _ = build(tmp_path, rows)
    page = BeautifulSoup(html, 'html.parser')
    assert [a['href'] for a in page.select('#dailyHeadlines a, #rankingGrid a, #catGrid a')] == ['https://example.org/f']


def test_full_summary_beats_broken_legacy_tldr_and_product_mention_is_not_a_task(tmp_path):
    guide = tmp_path / 'presentations/ai-coding-workflow-guide.html'
    guide.parent.mkdir()
    guide.write_text('<section id="review"></section>')
    article = dict(title='A社が通話翻訳を導入', summary='A社はCodexを使って通話翻訳を開発しました。',
                   tldr='A社は通話翻訳を開発してい', url='https://example.test/review')
    page = BeautifulSoup(build(tmp_path, [article])[0], 'html.parser')
    assert article['summary'] in page.select_one('#dailyHeadlines').get_text()
    assert page.select_one('#dailyHeadlines a[href*="ai-coding-workflow"]') is None


def test_guides_and_diagrams_use_real_destinations_and_exact_model_names(tmp_path):
    for path in ['presentations/ai_governance_guide.html', 'presentations/ai-coding-workflow-guide.html']:
        target = tmp_path / path
        target.parent.mkdir(exist_ok=True)
        target.write_text('<section id="data"></section><section id="review"></section>')
    html, _ = build(tmp_path, [story('a', title='Metaが会話データの広告利用を発表')])
    page = BeautifulSoup(html, 'html.parser')
    assert page.select_one('#dailyHeadlines a[href="presentations/ai_governance_guide.html#data"]')
    slides = tmp_path / 'presentations/day_slides'
    issues = []
    for day, title in [('07', 'GPT-6.3の提供条件'), ('08', 'GPT-6.30の動作')]:
        (slides / f'day_slide_2026_10_{day}.html').write_text(f'<title>{title}</title>')
        issues.append(dict(date=f'2026-10-{day}', title=title))
    issues.append(dict(date='2026-10-10', title='未公開スライドのGPT-6.3の題名'))
    (slides / 'meta_index.json').write_text(json.dumps({'issues':issues}))
    api = tmp_path / 'public-pages/api/auto_daily_report/latest.json'
    article = story('a', title='企業がGPT-6.3を発表')
    article['editorial']['copy_hash'] = article_fingerprint(article)
    api.write_text(json.dumps(dict(date='2026-10-09', headlines=[article])))
    env = {**os.environ, 'NODE_OPTIONS': fixed_node_clock(tmp_path, '2026-10-09T03:00:00Z')}
    subprocess.run(['node', str(tmp_path / 'scripts/build-homepage-latest.js')], env=env, check=True)
    page = BeautifulSoup((tmp_path / 'index.html').read_text(), 'html.parser')
    assert [a['href'] for a in page.select('#dailyHeadlines a[href*="day_slide_"]')] == [
        'presentations/day_slides/day_slide_2026_10_07.html']
