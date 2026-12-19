"""Build a feature (特集) page from presentations/hubs/<slug>.json.

Usage: python scripts/build_feature_page.py <slug>
"""
import datetime as dt
import json
import re
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HUBS = ROOT / "presentations" / "hubs"
META_INDEX = ROOT / "presentations" / "day_slides" / "meta_index.json"
SITE = "https://visionhub.jp"
OG_IMAGE = f"{SITE}/assets/og/default.png"

REQUIRED = (
    "slug", "eyebrow", "title", "h1", "description", "keywords", "published", "updated",
    "lede", "summary", "actors", "events", "axes", "metrics", "open_questions", "practice",
    "followups", "followups_note", "background_slides", "verification", "changelog", "related",
)
EVENT_REQUIRED = ("date", "slide", "actor", "kind", "headline", "points", "sources")
KIND_BADGE = {"official": "当事者の発表", "report": "報道"}
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

EXTRA_CSS = """
    h1 .ph{display:inline-block}
    .nav a{display:inline-block;white-space:nowrap}
    .summary{background:var(--panel2);border:1px solid var(--line);border-radius:14px;padding:18px 24px;margin:0 0 28px}
    .summary ul{list-style:none;padding:0;margin:0}.summary li{margin:10px 0}
    .summary strong{display:block;color:var(--accent);font-size:14px}
    .page-nav{display:flex;flex-wrap:wrap;gap:6px 16px;font-size:14px;margin:0 0 8px}
    .timeline{list-style:none;padding:0;margin:20px 0;border-left:2px solid var(--line)}
    .event{position:relative;margin:0 0 28px;padding:0 0 0 20px}
    .event::before{content:"";position:absolute;left:-7px;top:9px;width:12px;height:12px;border-radius:50%;background:var(--accent)}
    .ev-meta{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;color:var(--mute);font-size:13px}
    .ev-meta time{color:var(--ink);font-weight:700}
    .ev-actor{color:var(--mute2);font-weight:700}
    .badge{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;font-weight:700;border:1px solid var(--accent2);color:var(--accent2)}
    .badge.report{border-color:var(--mute);color:var(--mute2)}
    .event h3{color:var(--ink);margin:8px 0 6px}
    .ev-links{font-size:14px;color:var(--mute);margin:4px 0}
    .event,.metric,.summary,td,li{overflow-wrap:anywhere}
    .cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:12px;margin:14px 0}
    .metric{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px 16px;font-size:14px}
    .metric h3{margin:0 0 8px}.metric dl{margin:0}.metric dt{color:var(--accent);font-size:12px;font-weight:700;margin-top:8px}.metric dd{margin:2px 0 0}
    .note{color:var(--mute2);font-size:14px}
    .compare{overflow-x:auto}
    .compare table{min-width:640px}"""


def is_iso(value) -> bool:
    if not isinstance(value, str) or not ISO_DATE.match(value):
        return False
    try:
        dt.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def validate(page: dict, slides: dict) -> list[str]:
    errors = [f"missing required field: {k}" for k in REQUIRED if k not in page]
    if errors:
        return errors

    def date(where, value):
        if not is_iso(value):
            errors.append(f"{where}: not an ISO date (YYYY-MM-DD): {value!r}")

    def https(where, url):
        if not isinstance(url, str) or not url.startswith("https://"):
            errors.append(f"{where}: URL must be https: {url!r}")

    def slide(where, value):
        if is_iso(value) and value not in slides:
            errors.append(f"{where}: no day slide for {value} in meta_index.json")
        else:
            date(where, value)

    date("published", page["published"])
    date("updated", page["updated"])
    if is_iso(page["published"]) and is_iso(page["updated"]) and page["updated"] < page["published"]:
        errors.append(f"updated {page['updated']} is before published {page['published']}")
    if not (isinstance(page["h1"], list) and len(page["h1"]) == 2):
        errors.append("h1: must be a list of 2 lines")

    actors = page["actors"]
    for i, ev in enumerate(page["events"]):
        where = f"events[{i}]"
        missing = [k for k in EVENT_REQUIRED if k not in ev]
        if missing:
            errors.append(f"{where}: missing required field(s): {', '.join(missing)}")
            continue
        date(f"{where}.date", ev["date"])
        slide(f"{where}.slide", ev["slide"])
        if ev["kind"] not in KIND_BADGE:
            errors.append(f"{where}.kind: {ev['kind']!r} not in {sorted(KIND_BADGE)}")
        if ev["actor"] not in actors:
            errors.append(f"{where}.actor: {ev['actor']!r} not in actors")
        if not ev["sources"]:
            errors.append(f"{where}.sources: at least one source required")
        for j, src in enumerate(ev["sources"]):
            https(f"{where}.sources[{j}]", src.get("url"))

    for i, axis in enumerate(page["axes"]):
        cells = axis.get("cells", {})
        for key in cells:
            if key not in actors:
                errors.append(f"axes[{i}].cells: unknown actor {key!r}")
        for key in actors:
            if key not in cells:
                errors.append(f"axes[{i}].cells: missing cell for actor {key!r}")

    for i, value in enumerate(page["background_slides"]):
        slide(f"background_slides[{i}]", value)
    for i, item in enumerate(page["followups"]):
        date(f"followups[{i}].date", item.get("date"))
        https(f"followups[{i}]", item.get("url"))
    for i, item in enumerate(page["changelog"]):
        date(f"changelog[{i}].date", item.get("date"))
    date("verification.checked_on", page["verification"].get("checked_on"))
    for i, item in enumerate(page["related"]):
        if not (item.get("tag") and item.get("text") and str(item.get("href", "")).startswith("/")):
            errors.append(f"related[{i}]: needs tag, text and a site-relative href starting with '/'")
    return errors


def ja_date(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d.year}年{d.month}月{d.day}日"


def e(text) -> str:
    return escape(str(text), quote=True)


def phrases(text: str) -> str:
    # A narrow screen then breaks a headline after 、 instead of stranding its last character.
    return "".join(f'<span class="ph">{e(part)}</span>' for part in re.findall(r"[^、]+、?", text))


def ext_link(label: str, url: str, cls: str) -> str:
    return f'<a class="{cls}" href="{e(url)}" rel="noopener">{e(label)}</a>'


def slide_link(slides: dict, iso: str) -> str:
    issue = slides[iso]
    return f'<a class="slide-link" href="../day_slides/{e(issue["file"])}">{e(issue["title"])}</a>'


def render_timeline(page, slides):
    items = []
    for ev in sorted(page["events"], key=lambda ev: ev["date"]):
        note = f'<span class="ev-note">（{e(ev["date_note"])}）</span>' if ev.get("date_note") else ""
        points = "".join(f"<li>{e(p)}</li>" for p in ev["points"])
        sources = "、".join(ext_link(s["label"], s["url"], "source-link") for s in ev["sources"])
        items.append(
            f'<li class="event" data-date="{e(ev["date"])}">'
            f'<div class="ev-meta"><time datetime="{e(ev["date"])}">{ja_date(ev["date"])}</time>{note}'
            f'<span class="ev-actor">{e(page["actors"][ev["actor"]])}</span>'
            f'<span class="badge {e(ev["kind"])}">{KIND_BADGE[ev["kind"]]}</span></div>\n'
            f'<h3>{e(ev["headline"])}</h3>\n<ul>{points}</ul>\n'
            f'<p class="ev-links">図解：{slide_link(slides, ev["slide"])}</p>\n'
            f'<p class="ev-links">出典：{sources}</p></li>'
        )
    return '<ol class="timeline">\n' + "\n".join(items) + "\n</ol>"


def render_axes(page, _slides):
    keys = list(page["actors"])
    head = "".join(f'<th scope="col">{e(page["actors"][k])}</th>' for k in keys)
    rows = "".join(
        f'<tr><th scope="row">{e(axis["label"])}</th>'
        + "".join(f'<td>{e(axis["cells"][k])}</td>' for k in keys)
        + "</tr>\n"
        for axis in page["axes"]
    )
    return (
        '<div class="compare" tabindex="0" role="region" aria-label="立場の対照表。狭い画面では左右にスクロールできます">'
        f'<table><thead><tr><th scope="col">論点</th>{head}</tr></thead><tbody>\n{rows}</tbody></table></div>'
    )


def render_metrics(page, _slides):
    fields = (("measures", "測るもの"), ("strength", "長所"), ("weakness", "弱点"), ("said_by", "出どころ"))
    cards = []
    for m in page["metrics"]:
        dl = "".join(f"<dt>{label}</dt><dd>{e(m[key])}</dd>" for key, label in fields)
        cards.append(f'<div class="metric"><h3>{e(m["name"])}</h3><dl>{dl}</dl></div>')
    return '<div class="cards">\n' + "\n".join(cards) + "\n</div>"


def plain_list(key):
    return lambda page, _slides: "<ul>" + "".join(f"<li>{e(x)}</li>" for x in page[key]) + "</ul>"


def render_followups(page, _slides):
    items = "".join(
        f'<li><time datetime="{e(f["date"])}">{e(f["date"])}</time>　{e(f["source"])}：'
        f'{ext_link(f["title"], f["url"], "followup-link")}</li>'
        for f in page["followups"]
    )
    return f'<p class="note">{e(page["followups_note"])}</p><ul>{items}</ul>'


def render_background(page, slides):
    items = "".join(
        f'<li><time datetime="{e(d)}">{e(d)}</time>　{slide_link(slides, d)}</li>'
        for d in page["background_slides"]
    )
    return f"<ul>{items}</ul>"


def render_sources(page, _slides):
    seen = {}
    for ev in sorted(page["events"], key=lambda ev: ev["date"]):
        for s in ev["sources"]:
            seen.setdefault(s["url"], s["label"])
    items = "".join(f"<li>{ext_link(label, url, 'source-link')}</li>" for url, label in seen.items())
    v = page["verification"]
    return (
        f'<p>確認日：{ja_date(v["checked_on"])}</p><p>{e(v["note"])}</p><ul>{items}</ul>'
    )


def render_changelog(page, _slides):
    return "<ul>" + "".join(
        f'<li><time datetime="{e(c["date"])}">{e(c["date"])}</time>　{e(c["note"])}</li>' for c in page["changelog"]
    ) + "</ul>"


def render_related(page, _slides):
    links = "".join(
        f'\n          <a href="{e(r["href"])}"><span class="date">{e(r["tag"])}</span>{e(r["text"])}</a>'
        for r in page["related"]
    )
    return f'<div class="related">{links}\n        </div>'


SECTIONS = (
    ("timeline", lambda p: "時系列", render_timeline),
    ("positions", lambda p: "立場の対照表", render_axes),
    ("metrics", lambda p: f"{len(p['metrics'])}つの物差し", render_metrics),
    ("open", lambda p: "まだ決まっていないこと", plain_list("open_questions")),
    ("practice", lambda p: "実務での読み方", plain_list("practice")),
    ("followups", lambda p: "続報", render_followups),
    ("background", lambda p: "前史", render_background),
    ("sources", lambda p: "出典と確認範囲", render_sources),
    ("changelog", lambda p: "更新履歴", render_changelog),
    ("related", lambda p: "関連記事", render_related),
)


def json_ld(page: dict, url: str) -> str:
    data = {
        "@context": "https://schema.org", "@type": "Article",
        "headline": page["title"],
        "description": page["description"],
        "datePublished": page["published"], "dateModified": page["updated"], "inLanguage": "ja",
        "author": {"@type": "Person", "name": "awano27", "alternateName": "Claudian", "url": f"{SITE}/about.html"},
        "publisher": {"@type": "Organization", "name": "AI Intelligence Hub", "url": f"{SITE}/",
                      "logo": {"@type": "ImageObject", "url": OG_IMAGE, "width": 1200, "height": 630}},
        "image": [OG_IMAGE],
        "mainEntityOfPage": url,
        "articleSection": "Feature",
        "keywords": page["keywords"],
    }
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def render(page: dict, slides: dict) -> str:
    url = f"{SITE}/presentations/hubs/{page['slug']}.html"
    title, desc = e(page["title"]), e(page["description"])
    nav = "　".join(f'<a href="#{sid}">{label(page)}</a>' for sid, label, _ in SECTIONS)
    summary = "".join(f'<li><strong>{e(s["label"])}</strong>{e(s["text"])}</li>' for s in page["summary"])
    sections = "\n".join(
        f'      <section id="{sid}"><h2>{label(page)}</h2>\n{body(page, slides)}</section>'
        for sid, label, body in SECTIONS
    )
    css = TEMPLATE_CSS + EXTRA_CSS
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{title}</title>
  <meta name="description" content="{desc}" />
  <meta name="keywords" content="{e(page["keywords"])}" />
  <link rel="canonical" href="{url}" />
  <meta name="robots" content="index,follow,max-snippet:-1,max-image-preview:large" />
  <meta name="author" content="awano27 (Claudian)" />
  <meta property="og:type" content="article" />
  <meta property="og:site_name" content="AI Intelligence Hub" />
  <meta property="og:title" content="{title}" />
  <meta property="og:description" content="{desc}" />
  <meta property="og:url" content="{url}" />
  <meta property="og:image" content="{OG_IMAGE}" />
  <meta property="og:locale" content="ja_JP" />
  <meta property="article:published_time" content="{e(page["published"])}" />
  <meta property="article:modified_time" content="{e(page["updated"])}" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="{title}" />
  <meta name="twitter:description" content="{desc}" />
  <meta name="twitter:image" content="{OG_IMAGE}" />
  <script type="application/ld+json">{json_ld(page, url)}</script>
  <style>{css}
  </style>
<!-- GA4_INJECTED v1 -->
<script src="/assets/js/analytics.js" defer></script>
</head>
<body>
  <header class="site-header">
    <div class="container header-row">
      <a class="brand" href="/"><span class="brand-mark">AI</span><span>INTELLIGENCE HUB</span></a>
      <nav class="nav" aria-label="グローバル">
        <a href="/">ホーム</a><a href="/presentations/recommended_tools/">ツール</a><a href="/about.html">運営者</a>
        <a href="/privacy-policy.html">プライバシー</a><a href="/contact.html">お問い合わせ</a>
      </nav>
    </div>
  </header>

  <main>
    <article class="container">
      <div class="eyebrow"><span class="dot"></span><span>{e(page["eyebrow"])}</span></div>
      <h1>{phrases(page["h1"][0])}<br><span class="accent">{phrases(page["h1"][1])}</span></h1>
      <p class="byline">公開日　{ja_date(page["published"])} ／ 更新日　{ja_date(page["updated"])} ／ <a href="/about.html">awano27</a></p>
      <p class="lede">{e(page["lede"])}</p>
      <div class="summary" role="note" aria-label="要点"><ul>{summary}</ul></div>
      <nav class="page-nav" aria-label="このページの項目">{nav}</nav>
{sections}

      <p style="color:var(--mute);font-size:12px;margin-top:48px;text-align:center">
        最終更新：{e(page["updated"])} ／ © 2026 awano27 — AI Intelligence Hub
      </p>
    </article>
  </main>

  <footer class="site-footer">
    <div class="container footer-row">
      <span>© 2026 awano27 — AI Intelligence Hub — AIの最前線を5分で</span>
      <span>
        <a href="/about.html">About</a> ·
        <a href="/privacy-policy.html">Privacy</a> ·
        <a href="/contact.html">Contact</a> ·
        <a href="https://github.com/awano27/ai-news-site">GitHub</a>
      </span>
    </div>
  </footer>
</body>
</html>
"""


TEMPLATE_CSS = """
    :root{--bg:#070F26;--panel:#0D1733;--panel2:#121E42;--ink:#EDF2FF;--mute:#8A9ABF;--mute2:#B5C3E1;--accent:#FFCC00;--accent2:#5EE7DF;--line:rgba(255,255,255,.08);--code-bg:#08122A}
    *{box-sizing:border-box}html{scroll-behavior:smooth}
    body{margin:0;background:var(--bg);color:var(--ink);font-family:"Inter","Noto Sans JP",system-ui,sans-serif;line-height:1.85;font-size:16px}
    a{color:var(--accent2);text-decoration:none}a:hover{text-decoration:underline}
    .container{max-width:880px;margin:0 auto;padding:0 24px}
    header.site-header{border-bottom:1px solid var(--line);padding:18px 0;background:rgba(7,15,38,.92);backdrop-filter:saturate(140%) blur(8px);position:sticky;top:0;z-index:10}
    .header-row{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap}
    .brand{display:flex;gap:10px;align-items:center;color:var(--ink);font-weight:700}
    .brand-mark{display:inline-grid;place-items:center;width:34px;height:34px;border-radius:8px;background:var(--accent);color:#111;font-weight:900}
    .nav a{color:var(--mute);margin-left:18px;font-size:14px;font-weight:600}.nav a:hover{color:var(--ink)}
    main{padding:56px 0 96px}
    .eyebrow{display:inline-flex;align-items:center;gap:10px;color:var(--mute);font-size:12px;letter-spacing:.18em;text-transform:uppercase;margin-bottom:14px}
    .eyebrow .dot{width:8px;height:8px;background:var(--accent);border-radius:50%}
    h1{font-size:clamp(28px,4.5vw,42px);line-height:1.25;margin:0 0 14px;letter-spacing:-.01em}
    h1 .accent{color:var(--accent)}
    .lede{color:var(--mute2);font-size:17px;margin:0 0 24px;max-width:66ch}
    .byline{color:var(--mute);font-size:13px;margin:-6px 0 32px}.byline a{color:var(--mute2)}
    h2{font-size:clamp(22px,3vw,28px);margin:48px 0 12px;padding-left:14px;border-left:4px solid var(--accent);scroll-margin-top:80px}
    h3{font-size:18px;margin:24px 0 8px;color:var(--accent2)}
    p{margin:8px 0 14px}
    ul,ol{padding-left:22px;margin:8px 0 16px}li{margin:6px 0}
    table{width:100%;border-collapse:collapse;margin:14px 0;font-size:14px}
    th,td{border-bottom:1px solid var(--line);padding:10px 12px;text-align:left;vertical-align:top}
    th{color:var(--accent);font-weight:700;font-size:13px;text-transform:uppercase;letter-spacing:.04em}
    tr:hover td{background:rgba(255,255,255,.02)}
    .related{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:12px;margin-top:12px}
    .related a{display:block;background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px;color:var(--ink);font-size:14px;line-height:1.5}
    .related a:hover{border-color:var(--accent);text-decoration:none}
    .related .date{display:block;color:var(--mute);font-size:12px;margin-bottom:4px}
    footer.site-footer{border-top:1px solid var(--line);padding:28px 0;color:var(--mute);font-size:13px}
    .footer-row{display:flex;justify-content:space-between;flex-wrap:wrap;gap:10px}"""


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python scripts/build_feature_page.py <slug>", file=sys.stderr)
        return 2
    slug = argv[0]
    src = HUBS / f"{slug}.json"
    try:
        page = json.loads(src.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read {src}: {exc}", file=sys.stderr)
        return 1
    issues = json.loads(META_INDEX.read_text(encoding="utf-8"))["issues"]
    slides = {i["date"]: i for i in issues}
    errors = validate(page, slides)
    if page.get("slug") not in (None, slug):
        errors.append(f"slug: {page['slug']!r} does not match file name {slug!r}")
    if errors:
        print(f"error: {src.name} is invalid:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    out = HUBS / f"{slug}.html"
    out.write_bytes(render(page, slides).encode("utf-8"))
    print(f"wrote {out.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
