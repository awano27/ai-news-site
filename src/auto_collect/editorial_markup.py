"""Small, escaped pieces of markup shared by the daily feed and report."""
from __future__ import annotations

from html import escape

from .editorial import STATUS_LABELS, can_feature
from .quality import valid_article_url

SELECTION_NOTE = """<details class="story-notes selection-note"><summary>重要度と新規・続報の見方</summary>
<p>業務への影響、新しさ、出典、変更内容の具体性、利用条件、日本との関連の6項目を同じ重みで数え、100点に換算します。出典は、発表元・論文や編集部が識別した報道媒体のURLで確認します。該当した項目は記事ごとに表示します。</p>
<p>同点なら主要枠でまだ採用していない媒体、実務上の確認点がある記事、直近7日で掲載した記事が少ない媒体を優先します。主要3本が同じ媒体に偏る場合は、業務への影響と具体的な変更が分かる別媒体の記事を3本目に選びます。点数は変えません。</p>
<p>直近7日分の掲載と照合して初出を「新規」、変更点が分かる記事を「続報」、同じ内容を「再掲」と表示します。履歴が欠けている場合は新規と判定しません。出典との照合は、発表元が示す性能の独立検証までは含みません。</p></details>"""


def story_attributes(row: dict) -> str:
    e = row.get("editorial")
    if not e:
        return ""
    return (f' data-story-id="{escape(e["story_id"])}" data-story-status="{escape(e["status"])}"'
            f' data-editorial-eligible="{str(can_feature(row)).lower()}"')


def story_badge(row: dict) -> str:
    e = row.get("editorial") or {}
    label = " · ".join(filter(None, (STATUS_LABELS.get(e.get("status")), e.get("kind"))))
    return f'<span class="story-label">{escape(label)}</span>' if label else ""


def story_details(row: dict, *, expanded: bool = False, listed_urls=()) -> str:
    e = row.get("editorial") or {}
    if not e:
        return ""
    lines = []
    if "sponsored" in e.get("issues", []):
        lines.append("<p>広告・協賛・販売企画を含むため、主要ニュースの選定対象から外しています。</p>")
    if "off_topic" in e.get("issues", []):
        lines.append("<p>AIとの直接の関係を確認できないため、主要ニュースの選定対象から外しています。</p>")
    if e.get("status") == "followup" and e.get("delta"):
        lines.append(f'<p class="story-delta"><b>前回からの変更</b>　{escape(e["delta"])}</p>')
    if e.get("previous_date"):
        stamp = escape(e["previous_date"])
        lines.append(f'<a href="/daily-news/archive/{stamp}.html">前回の掲載日　{stamp}</a>')
    if expanded:
        for label, field in (("対象", "audience"), ("条件・注意点", "conditions"), ("編集部の確認ポイント", "check")):
            if e.get(field):
                lines.append(f'<p><b>{label}</b>　{escape(e[field])}</p>')
    links = [
        f'<a href="{escape(ref["url"])}" rel="noopener noreferrer" target="_blank">{escape(ref["source"])}</a>'
        for ref in e.get("related_sources") or [] if valid_article_url(ref.get("url"))
        and ref["url"] not in listed_urls and ref.get("source")
    ]
    if links:
        lines.append('<p class="related-sources">関連出典　' + ' / '.join(links) + '</p>')
    check = row.get("copy_check") or {}
    scope = {"feed_excerpt": "配信見出し・抜粋との機械照合", "ai_document_review": "出典本文と照合",
             "ai_feed_excerpt_review": "配信見出し・抜粋と照合",
             "ai_index_excerpt_review": "外部の索引に掲載された見出し・抜粋のみ。出典本文は未照合",
             "ai_related_coverage_review": "関連する他媒体の報道と照合。元記事の本文は未照合",
             "ai_primary_source_review": "発表元の資料で確認"}.get(check.get("scope"))
    reasons = e.get("reasons") or []
    basis = []
    if reasons:
        basis.append("<p>該当した項目　" + escape("、".join(reasons)) + "</p>")
    if scope and not check.get("issues"):
        reviewed = "（" + escape(check["reviewed_at"]) + "）" if check.get("reviewed_at") else ""
        basis.append(f'<p class="story-scope">要約の照合範囲　{scope}{reviewed}</p>')
    if basis:
        summary = "選定の根拠と出典" if can_feature(row) else "記事の情報"
        lines.append(f'<details><summary>{summary}</summary>' + ''.join(basis) + '</details>')
    return '<div class="story-notes">' + ''.join(lines) + '</div>' if lines else ""
