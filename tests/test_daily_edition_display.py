"""Public labels and homepage refresh for the two editions of one day."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from scripts.check_daily_publication import Page
from src.auto_collect import daily_news_page, html_report, report_dashboard
from src.auto_collect.formatter import DayFileFormatter


ROOT = Path(__file__).resolve().parents[1]
DAY = datetime.now(timezone(timedelta(hours=9))).date()
ITEM = {
    "title": "国内向けのAIサービスを公開",
    "url": "https://example.org/news",
    "source": "公開ニュース",
    "category": "Product",
    "summary": "新しい音声認識サービスの日本語対応が発表されました。",
    "score": 82,
    "processing_status": "llm",
}


@pytest.mark.parametrize("edition,model,label", [
    ("basic", "Qwen3-4B", "基本版"),
    ("extended", "gemma3:4b", "拡張版"),
    (None, None, None),
])
def test_labels_match_both_json_mirrors_and_all_four_pages(tmp_path, monkeypatch, edition, model, label):
    report = tmp_path / "latest.html"
    mirror = tmp_path / "latest.json"
    archive = tmp_path / "reports"
    daily = tmp_path / "daily-news"
    monkeypatch.setattr(html_report, "OUTPUT_PATH", report)
    monkeypatch.setattr(html_report, "JSON_OUTPUT_PATH", mirror)
    monkeypatch.setattr(html_report, "ARCHIVE_DIR", archive)
    monkeypatch.setattr(html_report, "PUBLIC_API_DIR", tmp_path / "api")
    monkeypatch.setattr(html_report, "rebuild_archive_index", lambda: 1)
    monkeypatch.setattr(html_report.ogp_generator, "render", lambda **kw: None)
    monkeypatch.setattr(report_dashboard, "load_watch", lambda _: None)
    monkeypatch.setattr(daily_news_page, "DAILY_NEWS_DIR", daily)
    monkeypatch.setattr(daily_news_page, "ARCHIVE_DIR", daily / "archive")
    transport = tmp_path / f"{DAY:%m%d}.txt"
    DayFileFormatter().write([ITEM], transport, DAY)
    kwargs = {"edition": edition, "model": model} if edition else {}
    html_report.generate_html_report(transport, **kwargs)
    daily_news_page.generate_daily_news(DAY, [ITEM], quality=kwargs)
    report_data = json.loads(mirror.read_text(encoding="utf-8"))
    assert report_data == json.loads((tmp_path / "api/latest.json").read_text(encoding="utf-8"))
    assert report_data.get("edition") == edition and report_data.get("model") == model
    assert json.loads((daily / "data.json").read_text(encoding="utf-8")).get("edition") == edition
    for file in (report, archive / f"auto_daily_report_{DAY:%Y_%m_%d}.html",
                 daily / "index.html", daily / f"archive/{DAY}.html"):
        text = file.read_text(encoding="utf-8")
        page = Page(text)
        assert page.meta.get("report:edition") == edition
        assert page.elements.get("report-edition") == label
        assert text.count('id="report-edition"') == int(edition is not None)
        assert "X投稿" not in text and "X 0件" not in text
        assert 'href="#model-watch"' not in text and "GitHub・モデル（下段）" not in text
        assert "Ollama gemma3:4b" not in text
        assert "{{" not in text
    if model:
        assert model in report.read_text(encoding="utf-8")


def test_timeline_describes_x_only_when_it_has_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(daily_news_page, "DAILY_NEWS_DIR", tmp_path)
    monkeypatch.setattr(daily_news_page, "ARCHIVE_DIR", tmp_path / "archive")
    x = {**ITEM, "url": "https://x.com/example/status/42"}
    out = daily_news_page.generate_daily_news(DAY, [ITEM], x_articles=[x],
                                               quality={"edition": "extended"}, x_authoritative=True)
    page = out.read_text(encoding="utf-8")
    assert "X投稿" in page and "X 1件" in page


def test_timeline_preserves_the_morning_summary_model_only_when_present():
    morning, local = daily_news_page._flatten_news([{**ITEM, "summary_model": "Qwen3-4B"}, ITEM])
    assert morning["summary_model"] == "Qwen3-4B"
    assert "summary_model" not in local


def _check_same_day_feed_updates(node, index, edition):
    """Exercise the shipped homepage script without a browser or network access."""
    subprocess.run([node, "-e", r"""
const assert = require('node:assert/strict');
const html = require('node:fs').readFileSync('index.html', 'utf8');
const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)]
  .find(m => m[1].includes('news/latest.json'))[1];
const grid = html.match(/<div id="catGrid"[^>]+>/)[0];
const attrs = Object.fromEntries([...grid.matchAll(/(data-news-[\w-]+)="([^"]*)"/g)].map(m => m.slice(1)));
const day = attrs['data-news-date'];
const built = process.argv[1] || undefined;
assert.equal(attrs['data-news-edition'], built);
for (const edition of ['basic', 'extended', undefined]) {
  const feed = {news_date: day, dailyReportEdition: edition, generated_at: day + 'T05:00:00+09:00',
    sections: {tech: [{title: 'From fetched JSON'}]}};
  const elements = {
    catGrid: {getAttribute: name => attrs[name], removeAttribute() {}, innerHTML: 'built'},
    heroSlideBtn: {getAttribute: () => 'day_slide_' + day.replace(/-/g, '_') + '.html'},
    heroUpdatedAt: {textContent: 'built'}
  };
  const document = {getElementById: id => elements[id], querySelectorAll: () => []};
  const fetch = async url => ({ok: url === 'news/latest.json', json: () => feed});
  require('node:vm').runInNewContext(script, {document, fetch, URL});
  setImmediate(() => {
    const accept = !built || built === edition;
    assert.equal(elements.catGrid.innerHTML.includes('From fetched JSON'), accept);
    assert.equal(elements.heroUpdatedAt.textContent !== 'built', accept);
  });
}
""", edition or ""], cwd=index.parent, check=True)


def test_homepage_replaces_the_morning_sections_and_clears_the_label_on_legacy(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node required")
    for folder in ("scripts", "presentations/day_slides", "public-pages/api/auto_daily_report", "news"):
        (tmp_path / folder).mkdir(parents=True)
    script = tmp_path / "scripts/build-homepage-latest.js"
    shutil.copy2(ROOT / "scripts/build-homepage-latest.js", script)
    index = tmp_path / "index.html"
    shutil.copy2(ROOT / "index.html", index)
    (tmp_path / f"presentations/day_slides/day_slide_{DAY:%Y_%m_%d}.html").write_text(
        "<title>New slide</title><h1>New slide</h1>", encoding="utf-8")
    latest = tmp_path / "news/latest.json"
    data = tmp_path / "public-pages/api/auto_daily_report/latest.json"
    for edition, label in (("basic", "基本版"), ("extended", "拡張版"), (None, None)):
        headline = {**ITEM, "title": f"主なニュースを公開（{label or '従来版'}）"}
        payload = {"date": str(DAY), "headlines": [headline]}
        if edition:
            payload["edition"] = edition
        data.write_text(json.dumps(payload), encoding="utf-8")
        for flags in ([], ["--check"]):
            subprocess.run([node, str(script), *flags], cwd=tmp_path, capture_output=True, check=True)
        html = index.read_text(encoding="utf-8")
        assert html.count('id="dailyReportEdition"') == int(edition is not None)
        assert Page(html).elements.get("dailyReportEdition") == label
        _check_same_day_feed_updates(node, index, edition)
        news = json.loads(latest.read_text(encoding="utf-8"))
        assert news.get("dailyReportEdition") == edition
        assert [item["title"] for rows in news["sections"].values() for item in rows] == [headline["title"]]
