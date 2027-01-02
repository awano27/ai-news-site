from copy import deepcopy
import json
from types import SimpleNamespace
import pytest
from src.auto_collect import processor, llm_provider
from src.auto_collect.copy_quality import check_copy, complete_sentence, figures, protected_terms, text_issues
from src.auto_collect.processor import LLMProcessor
from src.auto_collect.quality import article_errors


def article(**changes):
    a={'title':'新しいモデルを公開','summary':'新しい言語モデルを公開しました。開発者は公式資料を確認できます。', 'url':'https://example.com/news','source':'Official','processing_status':'llm'}
    a.update(changes)
    return a


def test_quality_rejects_english_fallback_and_preserves_input():
    from src.auto_collect.quality import validate_articles
    rows=[article(), article(url='https://other.com/a',source='Other',summary='English fallback',processing_status='fallback')]
    before=deepcopy(rows)
    result=validate_articles(rows)
    assert result['status']=='failed'
    assert result['japanese_count']==1
    assert any('fallback' in e for e in result['errors'])
    assert rows==before


def test_quality_requires_actual_article_urls_and_sources():
    from src.auto_collect.quality import validate_articles
    r=validate_articles([article(url='javascript:alert(1)'),article(url='https://other.com/a',source='')])
    assert r['status']=='failed'
    assert any('URL' in e for e in r['errors'])
    assert any('source' in e for e in r['errors'])


def test_quality_does_not_accept_generic_japanese_wrapper_or_chinese_only():
    from src.auto_collect.quality import is_japanese_summary
    assert not is_japanese_summary('This model was released. 日本語')
    assert not is_japanese_summary('新模型研究成果測試結果')
    assert is_japanese_summary('OpenAIが新しいモデルを公開しました。APIから利用できます。')


def test_spliced_katakana_matches_published_glitches_but_not_glued_names():
    from src.auto_collect.quality import spliced_katakana
    for glitch in ('AIがチャットボットからアgentに進化した', '2026年最も好きなインストaller',
                   'ナスdaqでIPOした', 'ニューラルインferenceアーキテクチャ'):
        assert spliced_katakana(glitch), glitch
    for clean in ('ツールyomiyasu-minを公開', 'エンジニアsnuri00氏が作成', 'マチ★アソビvol.31で発表',
                  'OpenAIがiOSアプリを公開', 'マルチモーダルstealth frontier'):
        assert not spliced_katakana(clean), clean


def test_processor_marks_invalid_llm_english_response_as_fallback():
    class Provider:
        available=True
        name='test'
        def chat(self,_):return '{"title_ja":"New Model", "summary":"English only", "score":70}'
    row=processor.LLMProcessor(Provider())._process_one({'name':'New Model','tagline':'Original English','links':{'official':'https://example.com/a'}})
    assert row.get('processing_status')=='fallback'


def test_processor_marks_actual_japanese_model_response():
    class Provider:
        available=True
        name='test'
        def chat(self,_):return '{"title_ja":"新モデルを公開", "summary":"新しいモデルを公開しました。公式サイトで確認できます。", "score":70}'
    row=processor.LLMProcessor(Provider())._process_one({'name':'New Model','tagline':'Original English','published_at':'2026-10-09T01:00:00Z','links':{'official':'https://example.com/a'}})
    assert row.get('processing_status')=='llm'
    assert row.get('published_at')=='2026-10-09T01:00:00Z'


def test_provider_does_not_call_retired_default_model(monkeypatch):
    monkeypatch.delenv('NVIDIA_MODEL',raising=False)
    monkeypatch.setenv('NVIDIA_API_KEY','unit-test-key')
    calls=[]
    monkeypatch.setattr(llm_provider.requests,'post',lambda *a,**k:calls.append(1))
    p=llm_provider.make_provider('nvidia')
    assert not p.available
    assert calls==[]
    assert p.last_error=='model_not_configured'


def test_provider_retries_transient_only_and_rejects_truncated_response(monkeypatch):
    seq=[SimpleNamespace(status_code=503,headers={}),SimpleNamespace(status_code=200,headers={},json=lambda:{'choices':[{'message':{'content':'incomplete'},'finish_reason':'length'}]})]
    calls=[]
    def post(*a,**kw):calls.append(kw);return seq.pop(0)
    monkeypatch.setattr(llm_provider.requests,'post',post)
    monkeypatch.setattr(llm_provider,'sleep',lambda _:None,raising=False)
    p=object.__new__(llm_provider.LLMProvider)
    p.config=llm_provider.ProviderConfig('test','https://example.com/v1','unit-test-key','model')
    assert p._call([{'role':'user','content':'hello'}]) is None
    assert len(calls)==2
    assert p.last_error=='truncated_response'
    assert calls[0]['json']['max_tokens']<=2048


def test_provider_410_is_not_retried_or_logged_with_body(monkeypatch,caplog):
    calls=[]
    def post(*a,**kw):calls.append(1);return SimpleNamespace(status_code=410,headers={},text='unit-test-key secret body')
    monkeypatch.setattr(llm_provider.requests,'post',post)
    p=object.__new__(llm_provider.LLMProvider)
    p.config=llm_provider.ProviderConfig('test','https://example.com/v1','unit-test-key','model')
    assert p._call([]) is None
    assert calls==[1]
    assert p.last_error=='http_410'
    assert 'secret body' not in caplog.text


def test_structured_resource_summary_is_localized_without_renaming_repo():
    class Provider:
        available=True
        name='test'
        def chat(self,_):return '{"title_ja":"新しいツール", "summary":"開発者向けの公開ツールです。導入手順を公式資料で確認できます。", "score":70}'
    row=processor.LLMProcessor(Provider()).process_github_repos([{'name':'owner/tool','url':'https://github.com/owner/tool','tagline':'A tool for developers','stars':200}])[0]
    assert row['title']=='owner/tool'
    assert row.get('processing_status')=='llm'
    assert '開発者向け' in row['summary']
    assert row['evidence']['metrics']


def test_quality_gate_enforces_minimum_source_coverage():
    from src.auto_collect.quality import validate_articles
    result=validate_articles([article()], min_articles=3, min_sources=2)
    assert result['status']=='failed'
    assert any('minimum' in e for e in result['errors'])


def test_daily_json_retains_quality_and_processing_status(monkeypatch,tmp_path):
    import json
    from datetime import date
    from src.auto_collect import daily_news_page
    monkeypatch.setattr(daily_news_page,'DAILY_NEWS_DIR',tmp_path/'daily-news')
    monkeypatch.setattr(daily_news_page,'ARCHIVE_DIR',tmp_path/'daily-news/archive')
    quality={'status':'passed','article_count':1,'japanese_count':1,'provider':'test','model':'model','sources':['Official']}
    daily_news_page.generate_daily_news(date(2026,10,9),[article()],quality=quality)
    data=json.loads((tmp_path/'daily-news/data.json').read_text())
    assert data['quality']==quality
    assert data['items'][0]['processing_status']=='llm'


@pytest.mark.parametrize('url',['https://example.com/news/\\','https://example.com:invalid/news','https://example.com/news\x00'])
def test_quality_rejects_malformed_url_bytes_and_ports(url):
    from src.auto_collect.quality import valid_article_url
    assert not valid_article_url(url)


def test_transient_article_failure_keeps_retryable_provenance():
    from src.auto_collect.quality import failure_reason, validate_articles
    class Provider:
        available=True
        name='test'
        last_error='http_429'
        def chat(self,_):return None
    row=processor.LLMProcessor(Provider())._process_one({'name':'Model update','tagline':'original English','source':'Official','links':{'official':'https://example.com/a'}})
    assert row['processing_error']=='http_429'
    assert failure_reason([row],validate_articles([row]))=='transient_generation_failed'
    row['processing_error']='invalid_japanese'
    assert failure_reason([row],validate_articles([row]))=='japanese_quality_failed'


def test_provider_error_state_is_thread_local():
    from concurrent.futures import ThreadPoolExecutor
    p=object.__new__(llm_provider.LLMProvider)
    p.last_error='main_error'
    def worker():
        p.last_error='http_429'
        return p.last_error
    with ThreadPoolExecutor(max_workers=1) as ex:
        assert ex.submit(worker).result()=='http_429'
    assert p.last_error=='main_error'


def test_quality_uses_rendered_source_attribution():
    from src.auto_collect.quality import validate_articles
    result=validate_articles([article(source='TechCrunch',source_attribution='TechCrunch（Bloomberg報道）')])
    assert result['sources']==['TechCrunch（Bloomberg報道）']


def _numbered(count, *, bad_at=()):
    rows=[]
    for i in range(count):
        row=article(url=f'https://example.com/n{i}', source='Official' if i % 2 == 0 else 'Other', title=f'記事{i}の見出し')
        if i in bad_at:
            row.update(summary='English fallback', processing_status='fallback', processing_error='invalid_japanese', title=f'bad {i}')
        rows.append(row)
    return rows


def test_two_of_seventy_five_fallbacks_are_excluded_and_the_day_passes():
    from src.auto_collect.quality import filter_publishable
    rows=_numbered(75, bad_at={72, 73})
    before=deepcopy(rows)
    kept, quality=filter_publishable(rows, min_articles=3, min_sources=2)
    assert rows==before
    assert quality['status']=='passed'
    assert quality['excluded_count']==2
    assert quality['input_count']==75
    assert quality['article_count']==73
    assert quality['japanese_count']==73
    assert round(quality['excluded_ratio'], 3)==round(2/75, 3)
    assert [row['index'] for row in quality['excluded']]==[73, 74]
    assert quality['excluded'][0]['url']=='https://example.com/n72'
    assert quality['excluded'][0]['title']=='bad 72'
    assert any('fallback' in err for err in quality['excluded'][0]['errors'])
    assert any('Japanese' in err for err in quality['excluded'][0]['errors'])
    assert all(row.get('processing_status')=='llm' for row in kept)


def test_exclusion_ratio_above_twenty_percent_holds_the_day():
    from src.auto_collect.quality import filter_publishable
    rows=_numbered(100, bad_at=set(range(79, 100)))
    _kept, quality=filter_publishable(rows, min_articles=3, min_sources=2)
    assert quality['status']=='failed'
    assert any(err=='too many excluded articles: 21/100 > 20%' for err in quality['errors'])


def test_headline_only_items_are_unpublished_but_not_counted_as_failures():
    from src.auto_collect.quality import filter_publishable
    # 2026-11-01 evening: 20 HN headlines without a body plus 4 real failures
    # in 105 inputs held the day at 24/105.
    rows=_numbered(105, bad_at=set(range(101, 105)))
    for row in rows[:20]:
        row.update(summary='', processing_status='fallback', processing_error='source_context_missing', title=f'hn {row["url"]}')
    kept, quality=filter_publishable(rows, min_articles=3, min_sources=2)
    assert quality['status']=='passed'
    assert len(kept)==81 and quality['excluded_count']==24 and quality['ineligible_count']==20
    assert quality['excluded_ratio']==round(4/85, 3)
    # A provider failure among the eligible items still holds the day.
    for row in rows[20:46]:
        row.update(summary='English fallback', processing_status='fallback', processing_error='invalid_japanese', title='bad')
    _kept, quality=filter_publishable(rows, min_articles=3, min_sources=2)
    assert quality['status']=='failed'
    assert 'too many excluded articles: 30/85 > 30%' in quality['errors']


def test_thin_day_tolerates_the_usual_exclusion_count_but_not_a_provider_failure():
    from src.auto_collect.quality import filter_publishable
    # 2026-10-25 (Sunday): 20 of 78 excluded, the same count as a normal day.
    _kept, quality=filter_publishable(_numbered(78, bad_at=set(range(58, 78))), min_articles=3, min_sources=2)
    assert quality['status']=='passed'
    assert quality['max_excluded_ratio']==0.30
    _kept, quality=filter_publishable(_numbered(78, bad_at=set(range(48, 78))), min_articles=3, min_sources=2)
    assert quality['status']=='failed'
    assert any(err=='too many excluded articles: 30/78 > 30%' for err in quality['errors'])


def test_exclusion_ratio_of_exactly_twenty_percent_still_publishes():
    from src.auto_collect.quality import filter_publishable
    rows=_numbered(10, bad_at={8, 9})
    kept, quality=filter_publishable(rows, min_articles=3, min_sources=2)
    assert quality['status']=='passed'
    assert len(kept)==8
    assert quality['excluded_count']==2


def test_exclusion_that_drops_below_source_minimum_holds_the_day():
    from src.auto_collect.quality import filter_publishable
    rows=[article(url=f'https://example.com/only{i}', source='Official') for i in range(4)]
    rows.append(article(url='https://example.com/other', source='Other', summary='English fallback', processing_status='fallback'))
    _kept, quality=filter_publishable(rows, min_articles=3, min_sources=2)
    assert quality['status']=='failed'
    assert any('source' in err for err in quality['errors'])
    assert not any('too many excluded' in err for err in quality['errors'])


def test_clean_articles_match_validate_articles_and_record_no_exclusions():
    from src.auto_collect.quality import filter_publishable, validate_articles
    rows=[article(), article(url='https://other.example/a', source='Other')]
    kept, quality=filter_publishable(rows, min_articles=1, min_sources=1)
    base=validate_articles(rows, min_articles=1, min_sources=1)
    for key in ('status', 'article_count', 'japanese_count', 'sources', 'errors'):
        assert quality[key]==base[key]
    assert kept==rows
    assert quality['excluded']==[]
    assert quality['excluded_count']==0
    assert quality['input_count']==2


def test_non_dict_article_is_excluded_without_a_title_or_url():
    from src.auto_collect.quality import filter_publishable
    rows=_numbered(4)+['not-an-article']
    _kept, quality=filter_publishable(rows, min_articles=3, min_sources=2)
    assert quality['status']=='passed'
    assert quality['excluded']==[{'index': 5, 'title': None, 'url': None, 'errors': ['invalid object']}]


def test_rate_limit_exclusions_remain_transient_when_the_day_is_held():
    from src.auto_collect.quality import failure_reason, filter_publishable
    rows=_numbered(8)
    rows+=[article(url=f'https://example.com/rate{i}', source='Official' if i % 2 == 0 else 'Other', summary='English fallback', processing_status='fallback', processing_error='http_429') for i in range(4)]
    _kept, quality=filter_publishable(rows, min_articles=3, min_sources=2)
    assert quality['status']=='failed'
    assert failure_reason(rows, quality)=='transient_generation_failed'


def test_wait_budget_exclusions_remain_transient_when_the_day_is_held():
    from src.auto_collect.quality import failure_reason, filter_publishable
    rows=_numbered(8)
    rows+=[article(url=f'https://example.com/wait{i}', source='Official' if i % 2 == 0 else 'Other', summary='English fallback', processing_status='fallback', processing_error='wait_budget_exceeded') for i in range(4)]
    _kept, quality=filter_publishable(rows, min_articles=3, min_sources=2)
    assert quality['status']=='failed'
    assert failure_reason(rows, quality)=='transient_generation_failed'


def test_structural_exclusions_are_not_classified_as_transient():
    from src.auto_collect.quality import failure_reason, filter_publishable
    rows=_numbered(8)
    rows.append(article(url='javascript:alert(1)', source='Official', summary='English fallback', processing_status='fallback', processing_error='http_429'))
    rows+=[article(url=f'https://example.com/rate{i}', source='Other', summary='English fallback', processing_status='fallback', processing_error='http_429') for i in range(3)]
    _kept, quality=filter_publishable(rows, min_articles=3, min_sources=2)
    assert quality['status']=='failed'
    assert failure_reason(rows, quality)=='japanese_quality_failed'


def test_processor_retries_unparseable_json_once_then_accepts_japanese():
    calls=[]
    class Provider:
        available=True
        name='test'
        last_error=''
        def chat(self, _prompt):
            calls.append(_prompt)
            if len(calls)==1:
                return 'not json at all'
            return '{"title_ja":"新モデルを公開", "summary":"新しいモデルを公開しました。公式サイトで確認できます。", "score":70}'
    row=processor.LLMProcessor(Provider())._process_one({'name':'New Model','tagline':'Original English','links':{'official':'https://example.com/a'}})
    assert len(calls)==2
    assert row.get('processing_status')=='llm'


def test_processor_stops_after_one_json_retry():
    calls=[]
    class Provider:
        available=True
        name='test'
        last_error=''
        def chat(self, _prompt):
            calls.append(1)
            return 'still not json'
    row=processor.LLMProcessor(Provider())._process_one({'name':'New Model','tagline':'Original English','links':{'official':'https://example.com/a'}})
    assert len(calls)==2
    assert row.get('processing_status')=='fallback'
    assert row.get('processing_error')=='invalid_japanese'


def test_processor_does_not_retry_json_when_the_provider_returns_nothing():
    calls=[]
    class Provider:
        available=True
        name='test'
        last_error='http_429'
        def chat(self, _prompt):
            calls.append(1)
            return None
    row=processor.LLMProcessor(Provider())._process_one({'name':'New Model','tagline':'Original English','source':'Official','links':{'official':'https://example.com/a'}})
    assert calls==[1]
    assert row.get('processing_error')=='http_429'


def _ok_response():
    return SimpleNamespace(status_code=200, headers={}, json=lambda: {'choices':[{'message':{'content':'ok'},'finish_reason':'stop'}]})


def _http(code, headers=None):
    return SimpleNamespace(status_code=code, headers=headers or {}, text='secret body')


def test_provider_retries_429_with_exponential_backoff(monkeypatch):
    sleeps=[]
    seq=[_http(429), _http(429), _http(429), _ok_response()]
    monkeypatch.setattr(llm_provider.random, 'uniform', lambda _a, _b: 0)
    monkeypatch.setattr(llm_provider, 'sleep', lambda seconds: sleeps.append(seconds))
    monkeypatch.setattr(llm_provider.requests, 'post', lambda *_a, **_k: seq.pop(0))
    p=object.__new__(llm_provider.LLMProvider)
    p.config=llm_provider.ProviderConfig('test','https://example.com/v1','unit-test-key','model')
    assert p._call([{'role':'user','content':'hello'}])=='ok'
    assert sleeps==[2, 4, 8]
    assert seq==[]


def test_provider_honors_retry_after_on_each_429(monkeypatch):
    sleeps=[]
    seq=[_http(429, {'Retry-After':'5'}), _http(429, {'Retry-After':'5'}), _ok_response()]
    monkeypatch.setattr(llm_provider, 'sleep', lambda seconds: sleeps.append(seconds))
    monkeypatch.setattr(llm_provider.requests, 'post', lambda *_a, **_k: seq.pop(0))
    p=object.__new__(llm_provider.LLMProvider)
    p.config=llm_provider.ProviderConfig('test','https://example.com/v1','unit-test-key','model')
    assert p._call([{'role':'user','content':'hello'}])=='ok'
    assert sleeps==[5, 5]


def test_provider_stops_after_the_retry_budget(monkeypatch):
    calls=[]
    monkeypatch.setenv('LLM_MAX_RETRIES', '4')
    monkeypatch.setattr(llm_provider.random, 'uniform', lambda _a, _b: 0)
    monkeypatch.setattr(llm_provider, 'sleep', lambda _seconds: None)
    def post(*_a, **_k):
        calls.append(1)
        return _http(429)
    monkeypatch.setattr(llm_provider.requests, 'post', post)
    p=object.__new__(llm_provider.LLMProvider)
    p.config=llm_provider.ProviderConfig('test','https://example.com/v1','unit-test-key','model')
    assert p._call([{'role':'user','content':'hello'}]) is None
    assert calls==[1, 1, 1, 1, 1]
    assert p.last_error=='http_429'


def test_nvidia_paces_by_default_and_ollama_does_not(monkeypatch):
    sleeps=[]
    clock={'now': 10.0}
    monkeypatch.delenv('LLM_MIN_INTERVAL_SEC', raising=False)
    monkeypatch.setattr(llm_provider, 'monotonic', lambda: clock['now'])
    def sleep(seconds):
        sleeps.append(seconds)
        clock['now'] += seconds
    monkeypatch.setattr(llm_provider, 'sleep', sleep)
    monkeypatch.setattr(llm_provider.requests, 'post', lambda *_a, **_k: _ok_response())
    nvidia=object.__new__(llm_provider.LLMProvider)
    nvidia.config=llm_provider.ProviderConfig('nvidia','https://example.com/v1','unit-test-key','model')
    assert nvidia._call([{'role':'user','content':'a'}])=='ok'
    assert nvidia._call([{'role':'user','content':'b'}])=='ok'
    ollama=object.__new__(llm_provider.LLMProvider)
    ollama.config=llm_provider.ProviderConfig('ollama','http://localhost/v1','ollama','gemma3:4b')
    assert ollama._call([{'role':'user','content':'a'}])=='ok'
    assert ollama._call([{'role':'user','content':'b'}])=='ok'
    assert sleeps==[1.5]


def test_provider_waits_for_the_minimum_interval_between_calls(monkeypatch):
    clock={'now': 1000.0}
    sleeps=[]
    monkeypatch.setenv('LLM_MIN_INTERVAL_SEC', '1.5')
    monkeypatch.setattr(llm_provider, 'monotonic', lambda: clock['now'])
    def sleep(seconds):
        sleeps.append(seconds)
        clock['now']+=seconds
    monkeypatch.setattr(llm_provider, 'sleep', sleep)
    monkeypatch.setattr(llm_provider.requests, 'post', lambda *_a, **_k: _ok_response())
    p=object.__new__(llm_provider.LLMProvider)
    p.config=llm_provider.ProviderConfig('nvidia','https://example.com/v1','unit-test-key','model')
    assert p._call([{'role':'user','content':'hello'}])=='ok'
    assert p._call([{'role':'user','content':'hello'}])=='ok'
    assert sleeps==[1.5]
    assert not p._pace_lock.locked()


def test_provider_interval_sleep_is_outside_the_lock(monkeypatch):
    monkeypatch.setenv('LLM_MIN_INTERVAL_SEC', '1.5')
    monkeypatch.setattr(llm_provider, 'monotonic', lambda: 50.0)
    p=object.__new__(llm_provider.LLMProvider)
    p.config=llm_provider.ProviderConfig('test','https://example.com/v1','unit-test-key','model')
    def sleep(seconds):
        assert seconds==1.5
        assert not p._pace_lock.locked()
    monkeypatch.setattr(llm_provider, 'sleep', sleep)
    monkeypatch.setattr(llm_provider.requests, 'post', lambda *_a, **_k: _ok_response())
    p._call([{'role':'user','content':'one'}])
    p._call([{'role':'user','content':'two'}])


def test_provider_does_not_wait_once_the_total_budget_is_exhausted(monkeypatch):
    sleeps=[]
    clock={'now': 0.0}
    monkeypatch.setenv('LLM_MIN_INTERVAL_SEC', '1.5')
    monkeypatch.setenv('LLM_MAX_TOTAL_WAIT_SEC', '1')
    monkeypatch.setattr(llm_provider, 'monotonic', lambda: clock['now'])
    def sleep(seconds):
        sleeps.append(seconds)
        clock['now']+=seconds
    monkeypatch.setattr(llm_provider, 'sleep', sleep)
    monkeypatch.setattr(llm_provider.requests, 'post', lambda *_a, **_k: _ok_response())
    p=object.__new__(llm_provider.LLMProvider)
    p.config=llm_provider.ProviderConfig('test','https://example.com/v1','unit-test-key','model')
    assert p._call([{'role':'user','content':'hello'}])=='ok'
    assert p._call([{'role':'user','content':'hello'}]) is None
    assert sleeps==[]
    assert p.last_error=='wait_budget_exceeded'


def test_retry_backoff_stops_without_sleeping_past_the_wait_budget(monkeypatch):
    calls=[]
    sleeps=[]
    monkeypatch.setenv('LLM_MAX_TOTAL_WAIT_SEC', '3')
    monkeypatch.setattr(llm_provider.random, 'uniform', lambda _a, _b: 0)
    monkeypatch.setattr(llm_provider, 'sleep', lambda seconds: sleeps.append(seconds))
    def post(*_a, **_k):
        calls.append(1)
        return _http(429)
    monkeypatch.setattr(llm_provider.requests, 'post', post)
    p=object.__new__(llm_provider.LLMProvider)
    p.config=llm_provider.ProviderConfig('test','https://example.com/v1','unit-test-key','model')
    assert p._call([{'role':'user','content':'hello'}]) is None
    assert sleeps==[2]
    assert calls==[1, 1]
    assert p.last_error=='http_429'


def test_nvidia_override_requires_a_confirmed_key_and_hides_the_secret():
    from src.auto_collect.provider_selection import select_daily_provider
    provider, note=select_daily_provider('nvapi-unit-test-secret', None)
    assert provider=='ollama'
    assert "NVIDIA_PRODUCTION_USE_CONFIRMED is not 'true'" in note
    assert 'nvapi-unit-test-secret' not in note
    assert select_daily_provider('nvapi-unit-test-secret', 'true')==('nvidia', None)
    assert select_daily_provider('NVAPI-unit-test-secret', 'True')[0]=='ollama'
    assert select_daily_provider('', 'true')==('ollama', None)
    assert select_daily_provider('sk-other', 'true')==('ollama', None)


def test_provider_selection_cli_prints_provider_not_the_key():
    import os
    import subprocess
    import sys
    env=dict(os.environ)
    env['NVIDIA_API_KEY']='nvapi-unit-test-secret'
    env['NVIDIA_PRODUCTION_USE_CONFIRMED']='false'
    result=subprocess.run([sys.executable, '-m', 'src.auto_collect.provider_selection'], capture_output=True, text=True, env=env)
    assert result.returncode==0
    assert 'provider=ollama' in result.stdout
    assert 'nvapi-unit-test-secret' not in result.stdout + result.stderr
    assert "not 'true'" in result.stdout


def test_anthropic_news_rss_is_not_collected():
    from src.auto_collect.config import EN_RSS_FEEDS, JP_RSS_FEEDS
    urls=[feed['url'] for feed in EN_RSS_FEEDS+JP_RSS_FEEDS]
    assert 'https://www.anthropic.com/news/rss.xml' not in urls


def _ollama_provider(monkeypatch):
    monkeypatch.setattr(llm_provider.LLMProvider, '_health_check', lambda self: True)
    return llm_provider.make_provider('ollama')


def test_ollama_defaults_to_ipv4_loopback_not_localhost(monkeypatch):
    monkeypatch.delenv('OLLAMA_HOST', raising=False)
    monkeypatch.delenv('OLLAMA_BASE_URL', raising=False)
    from src.auto_collect.config import ollama_origin, ollama_generate_url, ollama_chat_url
    assert ollama_origin()=='http://127.0.0.1:11434'
    assert ollama_generate_url()=='http://127.0.0.1:11434/api/generate'
    assert ollama_chat_url()=='http://127.0.0.1:11434/v1/chat/completions'
    provider=_ollama_provider(monkeypatch)
    assert provider.config.base_url=='http://127.0.0.1:11434/v1'
    assert 'localhost' not in provider.config.base_url


def test_ollama_base_url_overrides_host(monkeypatch):
    monkeypatch.setenv('OLLAMA_HOST', '10.0.0.2:11434')
    monkeypatch.setenv('OLLAMA_BASE_URL', 'http://10.0.0.8:11434/v1/')
    from src.auto_collect.config import ollama_origin, ollama_generate_url, ollama_chat_url
    assert ollama_origin()=='http://10.0.0.8:11434'
    assert ollama_generate_url()=='http://10.0.0.8:11434/api/generate'
    assert ollama_chat_url()=='http://10.0.0.8:11434/v1/chat/completions'
    assert _ollama_provider(monkeypatch).config.base_url=='http://10.0.0.8:11434/v1'


def test_ollama_host_without_scheme_is_an_http_origin(monkeypatch):
    monkeypatch.delenv('OLLAMA_BASE_URL', raising=False)
    monkeypatch.setenv('OLLAMA_HOST', '192.168.1.9:11434')
    from src.auto_collect.config import ollama_origin
    assert ollama_origin()=='http://192.168.1.9:11434'
    assert _ollama_provider(monkeypatch).config.base_url=='http://192.168.1.9:11434/v1'


X_SUMMARY = '新しい言語モデルの発表を紹介しています。研究者は公式資料を確認できます。'
LUNCH_SUMMARY = '昼ごはんの写真が共有されています。食事の様子が写っています。'


def x_post(**changes):
    row = {
        'name': 'New model thread',
        'description': 'A new language model was announced for researchers.',
        'tagline': 'A new language model was announced.',
        'rss_source': 'X (@example)',
        'source': 'X',
        'url': 'https://x.com/example/status/1',
        'links': {'official': 'https://x.com/example/status/1'},
        'x_curated': True,
        'x_tweet_id': '1',
        'x_images': ['https://pbs.twimg.com/media/a.jpg'],
        'x_note': 'memo',
        'bookmark_date': '2026-10-12',
        'authors': '@example',
    }
    row.update(changes)
    return row


def x_json(*, related=True, summary=X_SUMMARY, title='新しいモデルの発表'):
    return '{"title_ja":"%s","summary":"%s","ai_related":%s}' % (title, summary, 'true' if related else 'false')


def test_news_without_an_ai_judgement_still_passes_article_checks():
    from src.auto_collect.quality import article_errors
    assert article_errors(article()) == []
    assert 'ai_related' not in article()


def test_x_posts_are_summarized_through_provider_chat():
    prompts = []

    class Provider:
        available = True
        name = 'ollama'
        last_error = ''

        def chat(self, prompt):
            prompts.append(prompt)
            return x_json()

    row = processor.LLMProcessor(Provider()).process_x_posts([x_post()])[0]
    assert prompts and 'ai_related' in prompts[0]
    assert 'language model was announced' in prompts[0]
    assert row['processing_status'] == 'llm'
    assert row['ai_related'] is True
    assert row['x_curated'] is True
    assert row['summary'] == X_SUMMARY
    assert row['url'] == 'https://x.com/example/status/1'
    assert row['rss_source'] == 'X (@example)'
    assert row['x_tweet_id'] == '1'
    assert row['x_images'] == ['https://pbs.twimg.com/media/a.jpg']
    assert row['bookmark_date'] == '2026-10-12'


def test_x_summary_retries_broken_json_once_then_accepts():
    calls = []

    class Provider:
        available = True
        name = 'ollama'
        last_error = ''

        def chat(self, _prompt):
            calls.append(1)
            return 'not json' if len(calls) == 1 else x_json()

    row = processor.LLMProcessor(Provider()).process_x_posts([x_post()])[0]
    assert calls == [1, 1]
    assert row['processing_status'] == 'llm'
    assert row['ai_related'] is True


def test_x_summary_does_not_retry_when_the_provider_returns_nothing():
    calls = []

    class Provider:
        available = True
        name = 'ollama'
        last_error = 'http_429'

        def chat(self, _prompt):
            calls.append(1)
            return None

    row = processor.LLMProcessor(Provider()).process_x_posts([x_post()])[0]
    assert calls == [1]
    assert row['processing_status'] == 'fallback'
    assert row['processing_error'] == 'http_429'
    assert row['url'] == 'https://x.com/example/status/1'


def test_failed_x_summary_is_excluded_with_a_reason():
    from src.auto_collect.quality import filter_publishable

    class Provider:
        available = True
        name = 'ollama'
        last_error = ''

        def chat(self, _prompt):
            return 'not json'

    broken = processor.LLMProcessor(Provider()).process_x_posts([x_post()])[0]
    kept, quality = filter_publishable(_numbered(4) + [broken], min_articles=3, min_sources=2)
    assert quality['status'] == 'passed'
    assert quality['input_count'] == 5
    assert quality['article_count'] == 4
    assert quality['excluded_count'] == 1
    assert quality['excluded'][0]['url'] == 'https://x.com/example/status/1'
    assert 'Japanese summary missing or invalid' in quality['excluded'][0]['errors']
    assert 'fallback or unverified processing' in quality['excluded'][0]['errors']
    assert all(row.get('url') != 'https://x.com/example/status/1' for row in kept)


def test_x_post_judged_not_ai_related_is_excluded_with_that_reason():
    from src.auto_collect.quality import article_errors, filter_publishable

    class Provider:
        available = True
        name = 'ollama'
        last_error = ''

        def chat(self, _prompt):
            return x_json(related=False, summary=LUNCH_SUMMARY, title='昼ごはんの写真')

    row = processor.LLMProcessor(Provider()).process_x_posts([x_post(description='NOTAI lunch photo')])[0]
    assert row['processing_status'] == 'llm'
    assert row['ai_related'] is False
    assert article_errors(row) == ['not AI-related']
    kept, quality = filter_publishable(_numbered(4) + [row], min_articles=3, min_sources=2)
    assert quality['status'] == 'passed'
    assert quality['excluded_count'] == 1
    assert quality['excluded'][0]['errors'] == ['not AI-related']
    assert all(item.get('ai_related') is not False for item in kept)


def test_x_post_without_a_boolean_judgement_is_excluded():
    from src.auto_collect.quality import article_errors
    row = article(x_curated=True, url='https://x.com/example/status/9', rss_source='X (@example)', source='X (@example)')
    assert 'AI relevance judgement missing' in article_errors(row)


def test_x_posts_share_one_gate_with_news():
    """X joins the same input, 20% ratio, article count, and source minimum.

    Six irrelevant posts among 64 combined items stay under 20% and do not
    hold the day. Kept posts increase article_count and sources. There is
    no separate X budget, and these drops are quality.excluded, not
    excluded_item_count.
    """
    from src.auto_collect.quality import filter_publishable
    unrelated = [
        article(
            url=f'https://x.com/example/status/{i}',
            source=f'X (@user{i})',
            rss_source=f'X (@user{i})',
            x_curated=True,
            ai_related=False,
            title=f'昼ごはん {i}',
        )
        for i in range(6)
    ]
    kept, quality = filter_publishable(_numbered(58) + unrelated, min_articles=3, min_sources=2)
    assert quality['status'] == 'passed'
    assert quality['input_count'] == 64
    assert quality['excluded_count'] == 6
    assert quality['excluded_ratio'] == round(6 / 64, 3)
    assert quality['article_count'] == 58
    assert quality['japanese_count'] == 58
    assert 'excluded_item_count' not in quality
    assert len(kept) == 58
    assert [row['errors'] for row in quality['excluded']] == [['not AI-related']] * 6

    related = article(
        url='https://x.com/example/status/kept',
        source='X (@example)',
        rss_source='X (@example)',
        x_curated=True,
        ai_related=True,
        title='新しいモデルの発表',
    )
    kept, quality = filter_publishable(_numbered(4) + [related], min_articles=3, min_sources=2)
    assert quality['status'] == 'passed'
    assert quality['article_count'] == 5
    assert quality['japanese_count'] == 5
    assert quality['input_count'] == 5
    assert quality['excluded_count'] == 0
    assert 'X (@example)' in quality['sources']

    boundary, boundary_quality = filter_publishable(_numbered(4) + unrelated[:1], min_articles=3, min_sources=2)
    assert boundary_quality['excluded_count'] == 1
    assert boundary_quality['input_count'] == 5
    assert boundary_quality['status'] == 'passed'
    assert len(boundary) == 4
    held, held_quality = filter_publishable(_numbered(4) + unrelated[:2], min_articles=3, min_sources=2)
    assert held_quality['status'] == 'failed'
    assert any('too many excluded articles: 2/6' in err for err in held_quality['errors'])
    assert len(held) == 4


def test_not_ai_related_exclusions_are_not_transient():
    from src.auto_collect.quality import failure_reason, filter_publishable
    rows = _numbered(2) + [
        article(url=f'https://x.com/example/status/{i}', x_curated=True, ai_related=False, title=f'昼ごはん {i}')
        for i in range(3)
    ]
    _kept, quality = filter_publishable(rows, min_articles=3, min_sources=2)
    assert quality['status'] == 'failed'
    assert failure_reason(rows, quality) == 'japanese_quality_failed'


def test_x_summary_retries_http_429_through_the_provider(monkeypatch):
    payload = x_json()
    seq = [
        _http(429, {'Retry-After': '5'}),
        SimpleNamespace(status_code=200, headers={}, json=lambda: {'choices': [{'message': {'content': payload}, 'finish_reason': 'stop'}]}),
    ]
    sleeps = []
    monkeypatch.setattr(llm_provider, 'sleep', lambda seconds: sleeps.append(seconds))
    monkeypatch.setattr(llm_provider.requests, 'post', lambda *_a, **_k: seq.pop(0))
    provider = object.__new__(llm_provider.LLMProvider)
    provider.config = llm_provider.ProviderConfig('ollama', 'http://127.0.0.1:11434/v1', 'ollama', 'gemma3:4b')
    provider.available = True
    row = processor.LLMProcessor(provider).process_x_posts([x_post()])[0]
    assert sleeps == [5]
    assert seq == []
    assert row['processing_status'] == 'llm'
    assert row['ai_related'] is True
    assert row['summary'] == X_SUMMARY


def test_published_x_card_shows_the_japanese_summary(monkeypatch, tmp_path):
    import json
    from datetime import date
    from src.auto_collect import daily_news_page
    monkeypatch.setattr(daily_news_page, 'DAILY_NEWS_DIR', tmp_path / 'daily-news')
    monkeypatch.setattr(daily_news_page, 'ARCHIVE_DIR', tmp_path / 'daily-news' / 'archive')
    day = date(2026, 10, 12)
    daily_news_page.generate_daily_news(day, [], x_articles=[{
        'name': 'New model thread',
        'title': '新しいモデルの発表',
        'url': 'https://x.com/example/status/1',
        'summary': X_SUMMARY,
        'description': 'raw english tweet should not be the card',
        'processing_status': 'llm',
        'rss_source': 'X (@example)',
        'ai_related': True,
        'bookmark_date': '2026-10-12',
    }])
    data = json.loads((tmp_path / 'daily-news' / 'data.json').read_text(encoding='utf-8'))
    item = data['items'][0]
    assert item['type'] == 'x'
    assert item['summary'] == X_SUMMARY
    assert item['processing_status'] == 'llm'
    assert item['source'] == 'X (@example)'
    html = (tmp_path / 'daily-news' / 'index.html').read_text(encoding='utf-8')
    assert X_SUMMARY in html
    assert 'raw english tweet should not be the card' not in html


def _eligible(rows, today, *, x=False):
    from src.auto_collect.daily_news_page import within_publication_window
    return [row for row in rows if within_publication_window(row, today, x=x)]


def test_quality_counts_match_the_published_page_when_stale_items_are_dropped(monkeypatch, tmp_path):
    """2026-10-13: article_count 115 (122-7) was computed before the page dropped 22 stale items, leaving 93."""
    import json
    from datetime import date
    from src.auto_collect.daily_news_page import generate_daily_news
    from src.auto_collect.quality import filter_publishable
    from scripts.check_daily_publication import validate_quality

    today = date(2026, 10, 13)
    recent_news = [
        article(url=f'https://example.com/recent/{i}', source='Official' if i % 2 == 0 else 'Other', title=f'新しい見出し{i}', date='2026-10-13')
        for i in range(82)
    ]
    recent_x = [
        article(
            url=f'https://x.com/lab/status/{i}', rss_source='X (@lab)', source='X (@lab)',
            title=f'Model thread {i}', date='', bookmark_date='2026-10-13', x_curated=True, ai_related=True,
        )
        for i in range(11)
    ]
    stale = [
        article(url=f'https://example.com/stale/{i}', source='Official', title=f'古い見出し{i}', date='2026-10-10', published_at='2026-10-10')
        for i in range(22)
    ]
    bad = [
        article(url=f'https://example.com/bad/{i}', source='Other', title=f'失敗{i}', date='2026-10-13', summary='English fallback', processing_status='fallback')
        for i in range(7)
    ]
    assert len(recent_news) + len(recent_x) + len(stale) + len(bad) == 122
    eligible = _eligible(recent_news + stale + bad, today) + _eligible(recent_x, today, x=True)
    kept, quality = filter_publishable(eligible, min_articles=3, min_sources=2)
    quality.update(provider='ollama', model='gemma3:4b')
    assert quality['status'] == 'passed'
    assert quality['input_count'] == 100
    assert quality['excluded_count'] == 7
    assert quality['excluded_ratio'] == round(7 / 100, 3)
    assert quality['article_count'] == 93
    assert quality['japanese_count'] == 93
    assert all(not str(row.get('url', '')).startswith('https://example.com/stale/') for row in quality['excluded'])
    news_kept = [row for row in kept if 'x.com' not in row['url']]
    x_kept = [row for row in kept if 'x.com' in row['url']]
    monkeypatch.setattr('src.auto_collect.daily_news_page.DAILY_NEWS_DIR', tmp_path / 'daily-news')
    monkeypatch.setattr('src.auto_collect.daily_news_page.ARCHIVE_DIR', tmp_path / 'daily-news' / 'archive')
    generate_daily_news(today, news_kept, x_articles=x_kept, quality=quality)
    data = json.loads((tmp_path / 'daily-news' / 'data.json').read_text(encoding='utf-8'))
    assert data['total'] == 93
    assert data['news_count'] == 82
    assert data['x_count'] == 11
    assert data['quality']['article_count'] == len(data['items']) == 93
    validate_quality(data)


def test_overnight_x_bookmarks_stay_while_stale_news_is_windowed(monkeypatch, tmp_path, caplog):
    """10/15 02:49: 19 X bookmarks dated 10/13 were all removed as older than 10/14."""
    import json
    import logging
    from datetime import date
    from src.auto_collect.daily_news_page import generate_daily_news, log_publication_window_drops
    from src.auto_collect.quality import filter_publishable
    from scripts.check_daily_publication import validate_quality

    today = date(2026, 10, 15)
    news = [
        article(url='https://example.com/fresh', source='Official', title='今日の見出し', date='2026-10-15'),
        article(url='https://example.com/yesterday', source='Other', title='昨日の見出し', date='2026-10-14'),
        article(url='https://example.com/stale', source='Official', title='古い見出し', date='2026-10-13'),
    ]
    x_posts = [
        article(
            url=f'https://x.com/lab/status/{i}', rss_source='X (@lab)', source='X (@lab)',
            title=f'Thread {i}', bookmark_date='2026-10-13', x_curated=True, ai_related=True,
        )
        for i in range(19)
    ]
    eligible_news = _eligible(news, today)
    assert [row['url'] for row in eligible_news] == [
        'https://example.com/fresh', 'https://example.com/yesterday',
    ]
    assert _eligible(x_posts, today, x=True) == x_posts
    kept, quality = filter_publishable(eligible_news + x_posts, min_articles=3, min_sources=2)
    quality.update(provider='ollama', model='gemma3:4b')
    assert quality['status'] == 'passed'
    assert quality['article_count'] == 21
    assert quality['excluded_count'] == 0
    monkeypatch.setattr('src.auto_collect.daily_news_page.DAILY_NEWS_DIR', tmp_path / 'daily-news')
    monkeypatch.setattr('src.auto_collect.daily_news_page.ARCHIVE_DIR', tmp_path / 'daily-news' / 'archive')
    with caplog.at_level(logging.INFO):
        generate_daily_news(
            today,
            [row for row in kept if row['url'].startswith('https://example.com/')],
            x_articles=[row for row in kept if 'x.com' in row['url']],
            quality=quality,
        )
    data = json.loads((tmp_path / 'daily-news' / 'data.json').read_text(encoding='utf-8'))
    assert data['news_count'] == 2
    assert data['x_count'] == 19
    assert data['total'] == 21
    assert data['quality']['article_count'] == len(data['items']) == 21
    assert 'https://example.com/stale' not in {item['url'] for item in data['items']}
    assert not any(record.levelno >= logging.WARNING and 'X posts' in record.message for record in caplog.records)
    validate_quality(data)
    caplog.clear()
    with caplog.at_level(logging.INFO):
        log_publication_window_drops(logging.getLogger('test.date-window'), news_dropped=4, x_dropped=19, cutoff=date(2026, 10, 14))
    assert any('4 news' in record.message and '19 X posts' in record.message for record in caplog.records)
    assert any(record.levelno >= logging.WARNING and '19' in record.message for record in caplog.records)


def test_stale_items_neither_dilute_nor_inflate_the_exclusion_ratio():
    from datetime import date
    from src.auto_collect.quality import filter_publishable
    today = date(2026, 10, 13)
    stale = [article(url=f'https://example.com/old/{i}', date='2026-10-10') for i in range(20)]
    held = _eligible(
        [article(url=f'https://example.com/good/{i}', source='Official' if i % 2 == 0 else 'Other') for i in range(4)]
        + [article(url=f'https://example.com/bad/{i}', summary='English fallback', processing_status='fallback', source='Other') for i in range(2)]
        + stale,
        today,
    )
    _kept, quality = filter_publishable(held, min_articles=3, min_sources=2)
    assert quality['input_count'] == 6
    assert quality['status'] == 'failed'
    assert any('too many excluded articles: 2/6' in err for err in quality['errors'])
    published, ok = filter_publishable(_eligible(
        [article(url=f'https://example.com/keep/{i}', source='Official' if i % 2 == 0 else 'Other') for i in range(8)]
        + [article(url='https://example.com/one-bad', summary='English fallback', processing_status='fallback', source='Other')]
        + stale,
        today,
    ), min_articles=3, min_sources=2)
    assert ok['status'] == 'passed'
    assert ok['input_count'] == 9
    assert ok['excluded_count'] == 1
    assert ok['article_count'] == len(published) == 8


# Editorial copy checks shared by both editions.
@pytest.mark.parametrize("text", [
    "Google Flowアgentを新たに公開しました。",
    "エMBEDディングジェッマを使った新しい検索機能です。",
    "調査では senators が質問を続けた。",
    "コーディングエージェン트를対象にした事例が報告されました。",
    "会社 بشأن 設定について話しました。",
    "対象期間は12月11?17日です。",
    "Copilotに「GPT-6",
    "新しいアプリの利用について詳しく説明して",
    "利用は有料で、利用者は結果を確認する必要がありま",
    "Acmeは開発者向けサービスを提供してい",
    "入力条件は記事で公開されていま",
    "英語の資料を翻訳してください。<script>",
])
def test_broken_text(text):
    assert text_issues(text)


@pytest.mark.parametrize("text", [
    "Microsoft CopilotでGPT-6.3 Astraを選べます。",
    "国産モデルedama-petit-0.1-31b-a3bの重みを公開しました。",
    "fast.aiがNode.jsの検証結果を発表した。", "APIキーを設定し、AIアプリに接続する。",
    "「Gemma 4」のAPIは1.5倍速いとGoogleが発表。",
])
def test_complete_copy(text):
    assert not text_issues(text)
    assert complete_sentence(text + "次の説明です。") == text


def test_pending_announcement_cannot_be_reported_as_completed():
    source = ("OpenAI may announce GPT-6.3", "OpenAI may announce GPT-6.3 soon.")
    title = "OpenAI、GPT-6.3を発表する可能性"
    assert "lost_uncertainty" in check_copy(*source, "OpenAI、GPT-6.3を発表", title + "があります。")
    assert "lost_uncertainty" in check_copy(*source, title, "OpenAIはGPT-6.3を発表した。提供時期は未確定です。")
    assert "lost_uncertainty" not in check_copy(*source, title, "OpenAIはGPT-6.3を発表する可能性があります。")
    assert "lost_uncertainty" not in check_copy(
        "OpenAI announces plans for GPT-6.3", "OpenAI plans to offer GPT-6.3 soon.",
        "OpenAI、GPT-6.3の提供計画を発表", "OpenAIはGPT-6.3の提供予定を発表しました。")


@pytest.mark.parametrize("title,source,bad", [
    ("Introducing EmbeddingGemma", "Use EmbeddingGemma for search.", "エMBEDディングジェッマで検索できます。"),
    ("Deutsche Telekom uses Codex", "Deutsche Telekom offers live translation.", "デュテスケモでCodexを利用できます。"),
    ("NovaForge introduces ZX-9410", "NovaForge is testing ZX-9410.", "NovaForgeがZX-941を試験しています。"),
    ("The data center boom", "New engines could increase methane emissions.", "データセンターの台風で排出量が増加する可能性があります。"),
    ("Data centers", "New engines could increase emissions.", "新規の設備で排出量が増加しました。"),
    ("OpenAI claims a result", "OpenAI says it solved a problem.", "OpenAIが難問を解決した。"),
    ("Metaの新機能", "早ければ2027年3月31日に提供する予定。", "Metaは2027年3月31日に提供する予定です。"),
    ("New chip", "The test took 23 ms.", "測定時間は23秒でした。"),
    ("New chip", "Costs fell to $10.", "利用料は10円になりました。"),
    ("New chip", "It cost $6 million.", "費用は6億ドルでした。"),
    ("New chip", "It is 20% faster than Alpha in the CPU test.", "Betaより20%高速になりました。"),
    ("New chip", "It is up to 20% faster than Alpha on H100.", "Alphaより20%高速です。"),
    ("New chip", "Accuracy rose from 82% to 93%.", "精度は93%から82%に変わりました。"),
    ("Acme", "Acme charges $5 for input and $10 for output.", "Acmeは入力に10ドル、出力に5ドルを請求します。"),
    ("Acme", "Acme is 20% slower than Alpha on H100.", "H100での測定では、AcmeはAlphaより20%高速です。"),
    ("Acme may launch a service", "Acme may release the service.", "Acmeがサービスを公開しました。"),
    ("Acme", "Acme does not support Japanese.", "Acmeで日本語を利用できます。"),
    ("Acme", "Acme is not available in Japan.", "Acmeは国内で提供されています。"),
    ("Acme", "新機能を公開　日本はまだ", "Acmeは日本国内でも提供しています。"),
    ("Acme", "AIエージェントの数は人間の8倍以上", "AcmeではClaudeの利用が8倍以上です。"),
    ("Acme", "初任給が11%減、転職も減り、賃金交渉で変化が見られました。", "転職も増加しました。"),
    ("Acme", "AIが失業率に影響を与えていないと報告。", "失業率への影響は未認可です。"),
    ("Acme", "この数学の難問を証明したとする論文草稿を示した。", "数学の難問を証明しました。"),
    ("Acme", "Acme raises $20M at $300M valuation.", "Acmeの資金調達額は3億ドルです。評価額は2000万ドルです。"),
    ("Acme", "Acme reported revenue of $40 million and a valuation of $200M.", "Acmeの売上高は2億ドルでした。"),
    ("Acme", "Software accounts for 30% to 40% of its revenue.", "Acmeは前年比40%増を達成しました。"),
    ("Acme AI", "Acme AI reported annualized revenue of $200 million.", "Acmeは年間売上高2億ドルを達成しました。"),
    ("Gemini Helium", "Gemini Heliumの料金は入力1.5ドル/出力7.5ドル。", "Gemini Heliumは入力1.5ドルで利用できます。"),
    ("Acme", "Acme charges $5 per million tokens for input.", "Acmeは入力に5ドルを請求します。"),
    ("Acme", "Acme is on par with Alpha.", "AcmeはAlphaに匹敵する性能を持ちます。"),
    ("Acme、旧版を更新", "Acmeによると大幅に改善した。", "Acmeが新版を発表しました。性能が大幅に改善しました。"),
    ("‘Dune’ director on AI", "If it replaces creativity there is a problem.", "ドーナツの監督はAIの利用について語りました。"),
    ("Deutsche Telekom launches translation", "The carrier now offers translation.", "デュテスケモは音声翻訳を開始しました。"),
])
def test_corruption_or_loss_of_context(title, source, bad):
    assert check_copy(title, source, "新しい動きを発表", bad)


def test_roundup_must_not_credit_one_vendor_with_other_vendors_work():
    args = ("今週のAIアップデートまとめ", "今週のニュースをピックアップ。各社が開発ツールを更新しました。")
    assert "roundup_as_announcement" in check_copy(*args, "Acme、各社のAIを更新して新機能を公開", "複数の製品が登場しました。")
    assert not check_copy(*args, "編集部、各社が発表した更新内容を整理", "開発ツールの新機能を紹介する記事です。")
    assert not check_copy("Acme", "Acmeによると大幅に改善した。", "Acmeが旧版を更新", "Acmeは大幅な改善があったと説明しました。")


def test_preserve_qualifiers_units_and_named_entities():
    assert protected_terms("‘Dune’ director says ‘there’s no AI in the film’", "") == ["Dune"]
    assert not check_copy("Acme", "Acme does not support Japanese.", "Acme、日本語に未対応",
                          "Acmeでは日本語を利用できません。")
    assert "missing_name" in check_copy("Deutsche Telekom launches translation", "The carrier offers it.",
                                        "デュテスケモが発表", "Deutsche Telekomが翻訳機能を提供しました。")
    assert not check_copy("Acme GPT-6.3", "Acme offers GPT-6.3 to developers at $10 per month.",
                          "AcmeがGPT-6.3を公開", "Acmeは開発者向けにGPT-6.3の提供を始めました。")
    assert not check_copy("Acme", "Acme released it in May.", "Acmeが公開", "Acmeがサービスを公開しました。")
    assert not check_copy("Acme", "Acme charges $5 for input and $10 for output.",
                          "Acmeが料金を公開", "Acmeは入力に5ドル、出力に10ドルを請求します。")
    assert figures("$10 million") == figures("1,000万ドル")
    assert figures("$8.2M") == figures("820万ドル")
    assert figures("$335M") == figures("3億3,500万ドル")
    assert figures("$35B") == figures("350億ドル")
    assert figures("600K devices") == figures("60万台")
    assert figures("490,074 users") == figures("49万74人")
    assert figures("in 2026.") == figures("2026年")
    assert figures("per million tokens") == figures("100万トークン")
    assert not check_copy("Jev 1.16が登場", "Jev 1.14と比べて大幅な改善がなされているとのこと。",
                          "Jev 1.16が登場", "Jev 1.14と比較して大幅に改善したと発表されました。")
    assert not check_copy("Acme", "Acme charges $5 per million tokens for input.",
                          "Acmeが料金を公開", "Acmeの入力は100万トークンあたり5ドルです。")
    assert figures("1.5 seconds") == figures("１．５秒")
    assert figures("25 percentage points") != figures("25%")
    assert "Deutsche Telekom" in protected_terms("Deutsche Telekom uses Codex", "Deutsche Telekom is testing it.")
    assert not check_copy("NovaForge", "NovaForge is up to 20% faster than Alpha on H100.",
                          "NovaForgeの性能を比較", "H100での測定では、NovaForgeはAlphaより最大20%高速です。")
    assert not check_copy("Data center boom", "Emissions could increase.", "データセンター建設が拡大",
                          "新しい設備で排出量が増える可能性があります。")


@pytest.mark.parametrize("english,japanese", [
    ("August 2024 to July 2026", "2024年8月から2026年7月"),
    ("within two years", "2年以内"),
    ("15-minute reminders", "15分ごとの通知"),
    ("490,074 Claude and Claude Code users", "ClaudeとClaude Codeの利用者49万74人"),
    ("30% to 40%", "30〜40%"),
    ("$4 to $5 million", "400万～500万ドル"),
    ("from $5 million to $30 million", "500万〜3,000万ドル"),
    ("2026 users", "2026人"),
    ("$2026 today", "現在2026ドル"),
    ("tripled over the past year", "過去1年で3倍"),
])
def test_spans_keep_units(english, japanese):
    assert figures(english) and figures(english) == figures(japanese)


# Correct translations that the check rejected on 2026-12-31, when 4 of 12 rejections held the edition.
@pytest.mark.parametrize("english,japanese", [
    ("Acme used it for more than a year.", "Acmeは1年以上利用しました。"),
    ("Acme requires one outside review instead of two.", "Acmeは外部の査読者を2人から1人に減らしました。"),
    ("From December 1st to 25th Acme published videos.", "Acmeは12月1日から25日まで動画を公開しました。"),
    ("Acme was attacked on December 24 and 25, 2026.", "Acmeは2026年12月24日と25日に攻撃を受けました。"),
    ("Acme removes it from Pixel 10 and Pixel 11 devices on January 31st.",
     "AcmeはPixel 10と11から1月31日に機能を削除します。"),
    ("In less than two months, Acme grew 50-fold.", "Acmeの利用は2か月足らずで50倍になりました。"),
])
def test_japanese_wording_of_a_figure_is_accepted(english, japanese):
    assert "value_or_unit" not in check_copy("Acme", english, "Acmeが発表", japanese)


@pytest.mark.parametrize("english,japanese", [
    ("Acme requires two reviewers.", "Acmeは査読者を3人にしました。"),
    ("Acme works with 5 companies.", "Acmeは5人と協力します。"),
    ("Acme grew by 30%.", "Acmeは30件増えました。"),
    ("Acme charges $5.", "Acmeは5件を請求します。"),
    ("Acme was attacked on December 24.", "Acmeは12月25日に攻撃を受けました。"),
    ("Acme met on December 24 and 3 people came.", "Acmeは12月3日に開催しました。"),
    ("Acme may 10 times out of 12 fail.", "Acmeは5月10日に失敗しました。"),
    ("Acme used it for more than a year.", "Acmeは2年以上利用しました。"),
])
def test_a_changed_figure_is_still_rejected(english, japanese):
    assert "value_or_unit" in check_copy("Acme", english, "Acmeが発表", japanese)


def test_range_and_count_do_not_become_a_point_estimate_or_a_date():
    assert figures("30〜40%") != figures("30〜40ドル")
    assert figures("2026 users") != figures("2026年")
    assert figures("one-day") == set()
    assert not figures("Capital One Softwareの協賛記事です。")
    assert figures("one software company") == figures("1 software company")
    assert "value_or_unit" in check_copy("Acme", "Acme says 20% to 30%.", "Acmeが調査", "Acmeは20〜35%と発表しました。")


def test_numeric_conditions_belong_to_the_relevant_quantity():
    name = "Acme、NovaForge 2を発表"
    excerpt = "AcmeはNovaForge 2を12月14日に発表。処理時間は約4割短縮し、最大26倍の速度になりました。"
    assert not check_copy(name, excerpt, name, "Acmeは12月14日にNovaForge 2を発表しました。")
    assert "qualifier" in check_copy(name, excerpt, name, "処理時間は40%短縮しました。")
    assert "qualifier" in check_copy(name, excerpt, name, "処理速度は26倍になりました。")
    assert "model_id" in check_copy(name, excerpt, name, "AcmeはNovaForge 14を発表しました。")
    assert "model_id" in check_copy(name, excerpt, "Acmeが発表", "NovaForgeを発表しました。")
    assert "model_id" in check_copy("Orion 2.7", "Orion 2.7 is here.", "Orion 2を発表", "Orion 2.7の更新です。")
    assert "qualifier" in check_copy("Acme", "Acme costs up to $5 million.", "Acmeの価格", "Acmeは500万ドルです。")
    assert figures("2割5分") == figures("25%")
    assert figures("20-year anniversary") == figures("20周年")
    assert figures("24fps") != figures("24p")


def test_noncommercial_terms_and_abrupt_conditions_are_not_lost():
    name = "NovaForgeを非商用・国内組織限定で無償提供"
    assert "license_restriction" in check_copy(name, "開発元が発表しました。", "NovaForgeを公開", "商用利用できます。")
    assert not check_copy(name, "開発元が発表しました。", "NovaForgeを公開", "国内組織の非商用利用に限られます。")
    assert "unfinished" in text_issues("NovaForgeを無償提供、国内の法人限定で", headline=True)


def test_a_comparison_can_be_dropped_only_as_a_whole():
    title = "Acme、OpenAIのモデルに並ぶ性能"
    excerpt = "Acmeは画像認識用のモデルを公開しました。"
    assert not check_copy(title, excerpt, "Acmeが画像認識モデルを公開", excerpt)
    assert "missing_name" in check_copy(title, excerpt, "Acmeが他社に並ぶ性能を達成", excerpt)
    assert "missing_name" in check_copy(title, excerpt + "OpenAIが評価を担当しました。",
                                        "Acmeが画像認識モデルを公開", excerpt)


def test_subgroup_count_and_negated_cause_must_not_be_inverted():
    news = "開発が遅れる原因を調査"
    source = "構築の難しさが原因になることは少ない。エンジニア15人のうち14人が回答した。"
    errors = check_copy(news, source, news, "構築の難しさが主要な原因だと14人のエンジニアのうち14人が回答した。")
    assert {"sample_size", "lost_negation"} <= set(errors)
    assert not check_copy(news, source, news, "15人中14人が回答し、構築の難しさが原因になることは少ないとした。")
    assert not check_copy("Acme", "Acme raises $20M at $300M valuation.", "Acme、2000万ドルを調達",
                          "Acmeの評価額は3億ドルです。")
    assert not check_copy("Acme", "Acme is available in Canada, not available in Japan yet.",
                          "Acme、カナダで提供開始", "カナダで利用できます。日本は対象外です。")


@pytest.mark.parametrize("provider", ["llama_cpp", "ollama"])
@pytest.mark.parametrize("teaser", ["GoogleのGeminiが日本でも利用可能になりました。", "Geminiで大幅に改善しました。"])
def test_optional_teaser_cannot_reverse_denial_or_assert_unqualified_performance(provider, teaser):
    article = {"name": "Gemini from Google", "description": "Gemini from Google is not available in Japan yet.",
               "links": {"official": "https://example.org/announcement"}, "rss_source": "Publisher"}
    def chat(_):
        return json.dumps({"title_ja": "Google、Geminiを国内では未提供", "summary": "GoogleのGeminiは日本ではまだ利用できません。",
                           "tldr": teaser})
    result = LLMProcessor(SimpleNamespace(name=provider, available=True, chat=chat))._process_one(article)
    assert result["processing_status"] == "llm" and not result["tldr"]
    assert result["copy_check"]["omitted"] == ["tldr"]


def test_approved_financial_copy_rebuilds_instead_of_inheriting_conflicting_extractions():
    from src.auto_collect.reviewed_summaries import apply_reviewed_summary
    source = "https://example.org/deal"
    row = {"url": source, "financial_claims": [{"metric": "valuation", "amount": "20", "unit": "million",
                                               "currency": "USD", "event_date": "unknown"}]}
    review = {"source_url": source, "reviewed_at": "2026-12-21", "source_date": "2026-12-20",
              "title": "Acme、2000万ドルを調達", "summary": "評価額は3億ドルと説明しました。", "tldr": "",
              "impact": "", "review_method": "ai_document_review", "correction_note": "調達額と評価額を訂正。"}
    result = apply_reviewed_summary(row, {source: review})
    assert {c["metric"] for c in result["financial_claims"]} == {"funding", "valuation"}
    assert all(str(c["amount"]) != "20" for c in result["financial_claims"] if c["metric"] == "valuation")
    assert row["financial_claims"][0]["amount"] == "20"
    review.pop("correction_note")
    enriched = apply_reviewed_summary(dict(row, metrics=["旧数字"], evidence={"points": ["未照合"]},
                                           actionable="旧版の勧め"), {source: review})
    assert not enriched["metrics"] and not enriched["evidence"] and not enriched["actionable"]
    assert "correction_note" not in enriched
    assert {c["metric"] for c in enriched["financial_claims"]} == {"funding", "valuation"}


def test_reviewed_copy_also_meets_japanese_publication_contract():
    from src.auto_collect.quality import is_japanese_summary
    from src.auto_collect.reviewed_summaries import load_reviewed_summaries
    for record in load_reviewed_summaries().values():
        assert is_japanese_summary(record["summary"]), record["source_url"]


@pytest.mark.parametrize("provider", ["ollama", "llama_cpp"])
@pytest.mark.parametrize("recovery", [True, False])
def test_both_editions_retry_once_and_keep_reasons(provider, recovery):
    prompts = []

    def chat(prompt):
        prompts.append(prompt)
        name = "NovaForge" if recovery and len(prompts) == 2 else "ノバフォゲ"
        return json.dumps({"title_ja": f"{name}の新製品", "summary": f"{name}は新型センサーを発売しました。",
                           "score": 90, "category": "Hardware"})

    row = LLMProcessor(SimpleNamespace(name=provider, available=True, chat=chat))._process_one({
        "name": "NovaForge releases a sensor", "description": "NovaForge launched its new sensor.",
        "rss_source": "Source", "links": {"official": "https://example.org/one"},
    })
    assert len(prompts) == 2 and "NovaForge" in prompts[1]
    assert row["copy_check"]["attempts"] == 2
    assert "missing_name" in row["copy_check"]["corrections"]
    assert bool(article_errors(row)) is not recovery


def test_summary_cannot_hide_inaccuracies_in_teaser_or_suggested_command():
    def chat(prompt):
        return json.dumps({"title_ja": "新サービスの提供を開始", "summary": "開発者向けのサービスが公開されました。",
                           "tldr": "無料で100件使えます。", "actionable": "pip install fake",
                           "metrics": ["98%"], "competitors": ["FictionAI"], "impact_ja": "業務効率が100倍に。"})
    row = LLMProcessor(SimpleNamespace(name="ollama", available=True, chat=chat))._process_one({
        "name": "A service", "description": "New service released to developers.",
        "rss_source": "Source", "links": {"official": "https://example.org/one"},
    })
    assert row["processing_status"] == "llm" and not row["tldr"]
    assert not any(row["evidence"][key] for key in ("metrics", "competitors", "impact_ja", "actionable"))
    assert row["copy_check"]["omitted"]


def test_mirrored_title_still_requires_japanese_and_exact_model():
    provider = SimpleNamespace(name="ollama", available=True)
    data = {"name": "NovaForge releases ZX-9410", "description": "NovaForge ships ZX-9410.",
            "rss_source": "Source", "links": {"official": "https://example.org/one"}}
    for code, expected in (("ZX-9410", "llm"), ("ZX-941", "fallback")):
        provider.chat = lambda _: json.dumps({"title": f"NovaForgeが{code}を発売", "summary": "新しい製品を発売しました。"})
        assert LLMProcessor(provider)._process_one(data)["processing_status"] == expected
    assert LLMProcessor(provider)._accepted_summary('{"title":"English only","summary":"新たに製品を発売しました。"}') is None
    provider.chat = lambda _: json.dumps({"title_ja": "NovaForgeがZX-9410を発売",
                                          "summary_ja": "新しい製品を発売しました。"})
    assert LLMProcessor(provider)._process_one(data)["copy_check"]["attempts"] == 1
    provider.chat = lambda _: json.dumps({"title_ja": "NovaForgeがZX-9410を発売",
                                          "summary_ja": "価格は300万円と発表しました。"})
    assert LLMProcessor(provider)._process_one(data)["processing_status"] == "fallback"


def test_body_only_product_typo_is_not_accepted_as_a_new_name():
    assert "name_spelling" in check_copy("A new device", "Customers tried Grokbot at home.",
                                         "家庭での利用事例を紹介", "利用者が自宅でGroktbotを試しました。")
    assert not check_copy("A new device", "Customers tried Grokbot at home.",
                          "家庭での利用事例を紹介", "利用者が自宅でGrokbotを試しました。")
