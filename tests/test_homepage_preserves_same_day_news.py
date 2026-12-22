import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT=Path(__file__).resolve().parents[1]


def test_new_edition_includes_reviewed_summary_on_first_build(tmp_path):
    node = shutil.which('node')
    if not node:
        pytest.skip('node is required')
    for folder in ['scripts', 'presentations/day_slides', 'public-pages/api/auto_daily_report', 'config', 'news']:
        (tmp_path / folder).mkdir(parents=True)
    script = tmp_path / 'scripts/build-homepage-latest.js'
    shutil.copy2(ROOT / 'scripts/build-homepage-latest.js', script)
    shutil.copy2(ROOT / 'index.html', tmp_path / 'index.html')
    today = datetime.now(timezone(timedelta(hours=9))).date()
    (tmp_path / f'presentations/day_slides/day_slide_{today:%Y_%m_%d}.html').write_text('<title>Slide</title>')
    url = 'https://github.com/owner/demo'
    copy = dict(source_url=url, source_date=str(today), reviewed_at=str(today), review_method='manual',
                publisher='owner', title='owner/demo', summary='確認済みの本文です。', tldr='確認済みの要約です。', impact='影響')
    (tmp_path / 'config/reviewed_news_summaries.json').write_text(json.dumps({'version': 1, 'articles': {url: copy}}))
    report = dict(date=str(today), edition='extended', github=[dict(title='owner/demo', url=url, summary='raw')])
    (tmp_path / 'public-pages/api/auto_daily_report/latest.json').write_text(json.dumps(report))
    output = tmp_path / 'news/latest.json'
    output.write_text(json.dumps(dict(news_date=str(today), dailyReportEdition='basic', sections={'tech': [{'title': 'old'}]})))
    subprocess.run([node, str(script)], cwd=tmp_path, capture_output=True, check=True)
    initial = output.read_bytes()
    item = json.loads(initial)['sections']['tools'][0]
    assert item['reviewed_summary']['source_url'] == url
    assert item['summary'] == copy['summary'] and item['blurb'] == copy['tldr']
    subprocess.run([node, str(script), '--check'], cwd=tmp_path, capture_output=True, check=True)
    assert initial == output.read_bytes()


@pytest.mark.parametrize('same_day',[True,False])
@pytest.mark.parametrize('date_format',['explicit','producer','conflicting'])
def test_slide_refresh_keeps_only_current_day_news(tmp_path,same_day,date_format):
    node=shutil.which('node')
    if not node: pytest.skip('node is required')
    scripts=tmp_path/'scripts';scripts.mkdir()
    shutil.copy2(ROOT/'scripts/build-homepage-latest.js',scripts/'build-homepage-latest.js')
    shutil.copy2(ROOT/'index.html',tmp_path/'index.html')
    slides=tmp_path/'presentations/day_slides';slides.mkdir(parents=True)
    (slides/'day_slide_2026_10_03.html').write_text('<title>New slide | 2026-10-03</title><h1>New slide</h1>',encoding='utf8')
    today=datetime.now(timezone.utc).date()
    report=tmp_path/'public-pages/api/auto_daily_report';report.mkdir(parents=True)
    (report/'latest.json').write_text(json.dumps({'date':today.isoformat(),'news':[]}),encoding='utf8')
    news=tmp_path/'news';news.mkdir()
    kept={'tools':[{'title':'Existing tool','source':{'url':'https://example.com/tool'}}],
          'sns':[{'title':'Existing X post','source':{'url':'https://x.com/example/status/1'}}]}
    news_day=today if same_day else today-timedelta(days=1)
    published={'sections':kept}
    if date_format != 'producer':
        published['news_date']=news_day.isoformat()
    generated_day=(today-timedelta(days=1) if same_day else today) if date_format == 'conflicting' else news_day
    published['generated_at']=f'{generated_day.isoformat()}T09:00:00+09:00'
    (news/'latest.json').write_text(json.dumps(published),encoding='utf8')
    csv=tmp_path/'public-pages/news';csv.mkdir(parents=True)
    (csv/'daily_latest.json').write_text(json.dumps({'sections':{'sns':[{'title':'CSV sentinel'}]}}),encoding='utf8')
    subprocess.run([node,str(scripts/'build-homepage-latest.js')],cwd=tmp_path,capture_output=True,check=True)
    generated=json.loads((news/'latest.json').read_text(encoding='utf8'))
    assert generated['highlight']['title']=='New slide'
    assert generated['sections']==(kept if same_day else {})
    assert 'CSV sentinel' not in json.dumps(generated)
    first=(news/'latest.json').read_bytes()
    subprocess.run([node,str(scripts/'build-homepage-latest.js')],cwd=tmp_path,capture_output=True,check=True)
    assert (news/'latest.json').read_bytes()==first


def test_same_day_homepage_keeps_sections_but_uses_report_correction(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node is required")
    for folder in ["scripts", "presentations/day_slides", "public-pages/api/auto_daily_report", "news"]:
        (tmp_path / folder).mkdir(parents=True)
    script = tmp_path / "scripts/build-homepage-latest.js"
    shutil.copy2(ROOT / "scripts/build-homepage-latest.js", script)
    shutil.copy2(ROOT / "index.html", tmp_path / "index.html")
    today = datetime.now(timezone(timedelta(hours=9))).date()
    (tmp_path / f"presentations/day_slides/day_slide_{today:%Y_%m_%d}.html").write_text("<title>Slide</title>")
    url = "https://example.com/secondary-report/"
    primary = "https://example.com/primary-opinion"
    stale_title = "事実と誤認する古い見出し"
    forecast_title = "監視手法の限界についての予測"
    unchanged = {"title": "関係のない掲載項目", "blurb": "維持する", "source": {"url": "https://example.com/unchanged"}}
    forecast = {
        "title": forecast_title, "tldr": "ある監視手法が使える期間についての見積もり。", "url": url,
        "evidence_label": "Claim", "correction_note": "予測と事実を区別",
        "claim_evidence": {"sources": [{"id": "primary", "url": primary}],
                           "claims": [{"id": "forecast", "status": "matched", "source_refs": [{"source_id": "primary"}]}]},
    }
    report = {"date": str(today), "edition": "extended", "headlines": [forecast]}
    (tmp_path / "public-pages/api/auto_daily_report/latest.json").write_text(json.dumps(report))
    output = tmp_path / "news/latest.json"
    output.write_text(json.dumps({
        "news_date": str(today), "dailyReportEdition": "extended",
        "sections": {"tech": [{"title": stale_title, "blurb": stale_title,
                               "evidence_label": "Fact", "source": {"url": url}}, unchanged]},
    }))

    subprocess.run([node, str(script)], cwd=tmp_path, capture_output=True, check=True)
    first = output.read_bytes()
    corrected, still_present = json.loads(first)["sections"]["tech"]
    assert corrected["title"] == forecast_title and corrected["blurb"] == forecast["tldr"]
    assert corrected["evidence_label"] == "Claim"
    assert corrected["claim_evidence"] == forecast["claim_evidence"]
    assert still_present == unchanged
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert forecast_title in html and stale_title not in html and primary in html
    subprocess.run([node, str(script), "--check"], cwd=tmp_path, capture_output=True, check=True)
    assert output.read_bytes() == first
