"""The public list of stories that later changed, and its JSON mirror."""
from __future__ import annotations

from html import escape

from .story_threads import Threads, _date_label, render_change, story_href

URL = "https://visionhub.jp/presentations/story-updates.html"
TITLE = "あのニュース、その後どうなった？"
DESCRIPTION = "過去に掲載したAIニュースのうち、その後の変化を確認できた出来事を、掲載日順にたどれます。"


def _label(threads: Threads, chain) -> str:
    labels = [link.label for link in threads.links if link.after in chain and link.label]
    return labels[-1] if labels else threads.items[chain[-1]]["title"]


def public_threads(threads: Threads) -> dict:
    rows = []
    for chain in threads.chains():
        changes = {link.after: link for link in threads.links if link.after in chain}
        rows.append({
            "label": _label(threads, chain), "updated": chain[-1].day,
            "entries": [{
                "date": node.day, "title": threads.items[node]["title"], "url": threads.items[node]["url"],
                "source": threads.items[node].get("source") or "", "href": story_href(node, threads.items[node]["url"]),
                **({"change": changes[node].change, "checked_on": changes[node].checked_on} if node in changes else {}),
                **({"occurred_on": changes[node].occurred_on}
                   if node in changes and changes[node].occurred_on else {}),
            } for node in chain],
        })
    return {"schema_version": 1, "threads": rows}


def _entry(threads: Threads, chain, node) -> str:
    item = threads.items[node]
    links = [link for link in threads.links if link.after == node and link.before in chain]
    detail = render_change(links[-1]) if links else f"<p>{escape(item.get('summary') or '')}</p>"
    return (f'<li><p class="when"><time datetime="{node.day}">{_date_label(node.day)}</time>掲載</p>'
            f'<h3><a href="{story_href(node, item["url"])}">{escape(item["title"])}</a></h3>{detail}</li>')


def render_page(threads: Threads) -> str:
    chains = threads.chains()
    sections = "\n".join(
        f'<section><h2>{escape(_label(threads, chain))}</h2><ol>'
        + "".join(_entry(threads, chain, node) for node in chain) + "</ol></section>" for chain in chains)
    if not chains:
        sections = "<p>続報を確認できた出来事は、まだありません。</p>"
    return f"""<!doctype html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{TITLE}｜VisionHub</title>
  <meta name="description" content="{DESCRIPTION}">
  <link rel="canonical" href="{URL}">
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="VisionHub">
  <meta property="og:locale" content="ja_JP">
  <meta property="og:title" content="{TITLE}">
  <meta property="og:description" content="{DESCRIPTION}">
  <meta property="og:url" content="{URL}">
  <meta property="og:image" content="https://visionhub.jp/assets/og-image.png">
  <link rel="stylesheet" href="../assets/ntt-theme.css">
  <script src="../assets/js/analytics.js" defer></script>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; line-height: 1.85; }}
    main {{ width: min(920px, 100% - 2 * var(--ntt-pad-x)); margin: auto; padding: clamp(32px, 6vw, 68px) 0; overflow-wrap: anywhere; }}
    h1, h2, h3, p, ol {{ margin: 0; }}
    h1 {{ font-size: clamp(28px, 4.5vw, 48px); line-height: 1.4; text-wrap: balance; }}
    h2 {{ font-size: clamp(21px, 3vw, 28px); line-height: 1.45; }}
    h3 {{ font-size: 17px; line-height: 1.6; }}
    main p {{ color: #c9d4e6; margin-top: 10px; }}
    section {{ margin-top: 36px; padding-top: 32px; border-top: 1px solid var(--ntt-line-2); }}
    ol {{ list-style: none; padding: 0; }}
    li {{ margin-top: 20px; padding-left: 18px; border-left: 2px solid var(--ntt-line-2); }}
    li:last-child {{ border-color: var(--ntt-yellow); }}
    .when, .st-meta {{ font-size: 14px; }}
    .ntt-page main a {{ color: var(--ntt-yellow); text-underline-offset: 4px; }}
    a:focus-visible {{ outline: 3px solid var(--ntt-yellow); outline-offset: 4px; }}
    .skip {{ position: absolute; left: 12px; top: -100px; z-index: 101; background: var(--ntt-navy); padding: 8px; }}
    .skip:focus {{ top: 8px; }}
  </style>
</head>
<body class="ntt-page">
  <a class="skip" href="#main">本文へ移動</a>
  <header class="ntt-header"><div class="ntt-header-row">
    <a class="ntt-brand" href="../index.html" aria-label="VisionHub トップ"><span class="ntt-brand-mark" aria-hidden="true">AI</span><span class="ntt-brand-text">VisionHub<small>DAILY AI INSIGHTS</small></span></a>
    <nav class="ntt-nav" aria-label="サイト内"><a class="ntt-cta" href="../daily-news/">今日のニュース</a></nav>
  </div></header>
  <main id="main">
    <h1>{TITLE}</h1>
    <p>{DESCRIPTION}</p>
    <p>製品名が同じだけの記事や、同じ発表の言い換えは続報に含めていません。掲載日、出来事の発生日、情報を確認した日を分けて示します。続報を理由に、過去の記事の本文や当時の判定を書き換えることはありません。誤りを直した記事には、日報のページに「訂正」と記しています。</p>
{sections}
  </main>
  <footer class="ntt-footer"><div class="ntt-footer-row"><a class="ntt-footer-brand" href="../index.html">VisionHub</a><a href="news_archive.html">過去のニュースを検索する →</a></div></footer>
</body>
</html>
"""
