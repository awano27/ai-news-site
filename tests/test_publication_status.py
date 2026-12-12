"""JST publication timing on both generated page types."""
import json
import shutil
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from src.auto_collect import daily_news_page, html_report_renderer


def test_timestamp_is_jst_and_matches_the_visible_minute(tmp_path, monkeypatch):
    monkeypatch.setattr(daily_news_page, "DAILY_NEWS_DIR", tmp_path)
    monkeypatch.setattr(daily_news_page, "ARCHIVE_DIR", tmp_path / "archive")
    news = daily_news_page.generate_daily_news(date(2026, 12, 11), [])
    report, _ = html_report_renderer.generate_html(
        {"date": "2026-12-11", "headlines": [], "github": [], "funding": [], "models": []},
        tmp_path,
        "https://example.org/cover.jpg",
    )
    for html in (news.read_text(encoding="utf8"), report):
        soup = BeautifulSoup(html, "html.parser")
        stamp = soup.select_one("#generated-at")
        generated = datetime.fromisoformat(stamp["datetime"])
        assert generated.utcoffset() == timedelta(hours=9)
        assert stamp.text == generated.strftime("%Y-%m-%d %H:%M JST")
        assert soup.select_one("#edition").text == "対象日 2026-12-11"
        assert not soup.select_one("#latest-edition[href]")
        assert "あなたが X" not in html
        assert "{{" not in soup.select_one(".publication-status").text


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js required for the browser date calculation")
@pytest.mark.parametrize("date_text,stamp,path,edition,age,hidden", [
    ("2026-12-11", "2026-12-11T23:40:00+09:00", "/daily-news/", "過去号", "40分", True),
    ("2026-12-12", "2026-12-11T15:02:00Z", "/presentations/auto_daily_report.html", "本日分", "18分", True),
    ("2026-12-11", "2026-12-11T08:36+09:00", "/presentations/daily_reports/auto_daily_report_2026_12_11.html", "アーカイブ · 過去号", "15時間", False),
    ("invalid", "", "/daily-news/archive/2026-12-11.html", "対象日不明", "経過時間不明", False),
])
def test_edition_and_age_use_different_clocks(date_text, stamp, path, edition, age, hidden):
    source = Path(daily_news_page.__file__).with_name("publication_status.html").read_text(encoding="utf8")
    script = BeautifulSoup(source, "html.parser").script.string
    harness = """
    const [content, dateTime, pathname] = JSON.parse(process.argv[1]);
    const location = {pathname};
    const nodes = {'edition': {}, 'elapsed': {}, 'generated-at': {dateTime},
                   'latest-edition': {hidden: true, dataset: {path: '/latest'}}};
    const document = {getElementById: id => nodes[id], querySelector: () => ({content})};
    Date.now = () => Date.parse('2026-12-12T00:20:00+09:00');
    const setInterval = () => {};
    """
    result = subprocess.check_output(
        ["node", "-e", harness + script + ";console.log(JSON.stringify(nodes))",
         json.dumps([date_text, stamp, path])],
        encoding="utf8",
    )
    nodes = json.loads(result)
    assert edition in nodes["edition"]["textContent"]
    assert age in nodes["elapsed"]["textContent"]
    assert nodes["latest-edition"]["hidden"] is hidden
