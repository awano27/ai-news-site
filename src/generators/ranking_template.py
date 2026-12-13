"""
ranking_template.py — Pure string: the HTML template for ranking reports.

Zero imports by design (pure data). Extracted from ranking_report_generator.py.
"""
from __future__ import annotations


def get_template_string() -> str:
    """Return the Jinja2 HTML template string for ranking reports."""
    return '''<!DOCTYPE html>
<html lang="ja">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{{ title }}</title>
    <meta name="description" content="{{ title }}（{{ period_start }} 〜 {{ period_end }}）。AIニュースのスコア、掲載日、出典を確認できます。" />
    <meta property="og:type" content="article" />
    <meta property="og:site_name" content="AI Intelligence Hub" />
    <meta property="og:title" content="{{ title }}" />
    <meta property="og:description" content="{{ title }}（{{ period_start }} 〜 {{ period_end }}）。" />
    <meta property="og:locale" content="ja_JP" />
    <meta property="og:url" content="{{ canonical_url }}" />
    <link rel="canonical" href="{{ canonical_url }}" />
    <meta name="twitter:card" content="summary_large_image" />
    <meta name="robots" content="index,follow,max-image-preview:large" />
    <link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><rect width='100' height='100' rx='14' fill='%23070F26'/><text x='50' y='66' text-anchor='middle' font-family='sans-serif' font-weight='700' font-size='38' fill='%23FFCC00'>AI</text></svg>" />
    <link rel="preconnect" href="https://fonts.googleapis.com" />
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
    <link href="https://fonts.googleapis.com/css2?family=Noto+Sans+JP:wght@300;400;500;700;900&family=Source+Serif+4:opsz,wght@8..60,400;8..60,600;8..60,700&display=swap" rel="stylesheet" />
    <style>
        :root {
            --navy: #070F26;
            --navy-2: #0c1838;
            --navy-line: rgba(255,255,255,0.08);
            --primary: #070F26;
            --accent: #0d6efd;
            --accent-d: #0a59cf;
            --yellow: #FFCC00;
            --yellow-d: #e6b800;
            --success: #1f9d57;
            --warning: #e6b800;
            --danger: #d6453a;
            --light: #F6F7F9;
            --panel: #ffffff;
            --border: #e6e8ee;
            --text-primary: #1a1f2e;
            --text-secondary: #4a5260;
            --text-muted: #8a93a3;
            --sans: 'Noto Sans JP', 'Hiragino Kaku Gothic ProN', 'Yu Gothic', 'Meiryo', system-ui, sans-serif;
            --serif: 'Source Serif 4', 'Hiragino Mincho ProN', 'YuMincho', 'Yu Mincho', 'Noto Serif JP', Georgia, serif;
            --maxw: 1180px;
        }

        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }

        body {
            font-family: var(--sans);
            font-size: 15px;
            line-height: 1.7;
            color: var(--text-primary);
            background: var(--light);
        }
        a { color: inherit; text-decoration: none; }

        /* ---- Top header (matches visionhub TOP) ---- */
        .site-header {
            position: sticky; top: 0; z-index: 50;
            background: rgba(7,15,38,0.92);
            backdrop-filter: saturate(140%) blur(16px);
            -webkit-backdrop-filter: saturate(140%) blur(16px);
            border-bottom: 1px solid var(--navy-line);
        }
        .header-row {
            display: flex; align-items: center; justify-content: space-between;
            gap: 18px; height: 68px;
        }
        .brand {
            display: inline-flex; align-items: center; gap: 12px;
            font-weight: 700; font-size: 17px; color: #fff; letter-spacing: 0.04em;
            white-space: nowrap;
        }
        .brand-mark {
            width: 36px; height: 36px; border-radius: 50%;
            border: 2px solid var(--yellow); color: var(--yellow);
            display: inline-flex; align-items: center; justify-content: center;
            font-weight: 900; font-size: 15px;
        }
        .nav {
            display: flex; align-items: center; gap: 2px; font-size: 14px; flex-wrap: nowrap;
        }
        .nav a {
            color: #fff; padding: 8px 12px; font-weight: 500; white-space: nowrap;
            border-radius: 8px; transition: color 0.15s ease, background 0.15s ease;
        }
        .nav a:hover { color: var(--yellow); }
        .cta {
            background: var(--yellow); color: var(--navy);
            padding: 11px 20px; border-radius: 999px; font-weight: 700; font-size: 14px;
            white-space: nowrap; transition: background 0.15s ease;
            display: inline-flex; align-items: center; gap: 7px;
        }
        .cta:hover { background: var(--yellow-d); }

        .container {
            max-width: var(--maxw); margin: 0 auto;
            padding-inline: clamp(20px, 4vw, 48px);
        }

        /* ---- Hero band ---- */
        .report-hero {
            background:
              radial-gradient(900px 460px at 82% -12%, rgba(13,110,253,0.20), transparent 60%),
              radial-gradient(700px 420px at 4% 6%, rgba(255,204,0,0.10), transparent 58%),
              var(--navy);
            color: #fff; padding: 56px 0 60px; border-bottom: 1px solid var(--navy-line);
        }
        .report-hero .eyebrow {
            display: inline-flex; align-items: center; gap: 9px;
            font-size: 12px; font-weight: 700; letter-spacing: 0.14em; text-transform: uppercase;
            color: var(--yellow); margin-bottom: 18px;
        }
        .report-hero .eyebrow::before {
            content: ""; width: 22px; height: 2px; background: var(--yellow); display: inline-block;
        }
        .report-hero h1 {
            font-family: var(--serif); font-weight: 700;
            font-size: clamp(30px, 4.6vw, 50px); line-height: 1.22; color: #fff;
            letter-spacing: 0.005em; margin-bottom: 16px; max-width: 22ch;
        }
        .report-hero .period {
            font-size: 15px; color: var(--on-dark-mu, #a8b2c3); font-weight: 500;
            display: inline-flex; align-items: center; gap: 10px;
        }
        .report-hero .period .dot { width: 6px; height: 6px; border-radius: 50%; background: var(--yellow); }

        .main-content { padding: 0 0 40px; background: var(--light); }
        section { scroll-margin-top: 84px; }
        .site-footer { padding:32px 0; background:var(--navy); color:white; }
        .section-wrap + .section-wrap { border-top: 1px solid var(--border); }

        h1 { font-size: 2rem; color: var(--primary); font-family: var(--serif); }
        h2 { font-size: 1.5rem; margin: 0 0 18px; color: var(--primary); font-family: var(--serif); font-weight: 700; }
        h3 { font-size: 1.12rem; margin: 22px 0 12px; color: var(--primary); font-weight: 700; }
        h4 { font-size: 1rem; color: var(--primary); font-weight: 700; }

        .card {
            background: white;
            padding: 20px;
            border-radius: 8px;
            border: 1px solid var(--border);
            box-shadow: 0 1px 3px rgba(0,0,0,0.06);
            margin-bottom: 16px;
        }

        .stats-card {
            background: var(--navy);
            color: white;
            text-align: center;
            border: 1px solid var(--navy-line);
        }

        .stats-value {
            font-size: 2rem;
            font-weight: 900;
            color: var(--yellow);
            font-family: var(--serif);
            line-height: 1.1;
        }
        .stats-card > div:last-child { color: #cdd4e0; font-size: 0.82rem; margin-top: 6px; }

        .feature-card {
            background: #fffdf2;
            border-left: 3px solid var(--yellow);
        }

        .stats-grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 16px;
            margin: 20px 0;
        }

        .ranking-item {
            background: white;
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 16px;
            margin: 8px 0;
            box-shadow: 0 1px 3px rgba(0,0,0,0.06);
            transition: all 0.2s;
        }

        .ranking-item:hover {
            box-shadow: 0 4px 8px rgba(0,0,0,0.12);
            transform: translateY(-2px);
        }

        .ranking-number {
            background: var(--yellow);
            color: var(--navy);
            width: 34px;
            height: 34px;
            min-width: 34px;
            border-radius: 50%;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            font-weight: 900;
            font-family: var(--serif);
            margin-right: 14px;
        }
        .ranking-item:nth-child(-n+4) .ranking-number { box-shadow: 0 0 0 3px rgba(255,204,0,0.22); }

        .ranking-title {
            font-size: 1.12rem;
            font-weight: 700;
            color: var(--primary);
            margin-bottom: 8px;
        }

        .ranking-scores {
            display: flex;
            gap: 10px;
            margin: 8px 0;
        }

        .score-pill {
            padding: 4px 8px;
            border-radius: 12px;
            font-size: 0.8rem;
            font-weight: bold;
        }

        .score-eng { background: #e7f0ff; color: var(--accent-d); }
        .score-biz { background: #e8f6ee; color: #126037; }
        .score-total { background: var(--navy); color: var(--yellow); }

        .section-header {
            border-left: 4px solid var(--yellow);
            padding: 4px 0 4px 18px;
            margin: 0 0 22px 0;
        }
        .section-header h2 { margin: 0 0 4px; }
        .section-header p { color: var(--text-secondary); font-size: 0.92rem; }

        .ranking-item { overflow-wrap:anywhere; margin:14px 0; padding:20px; }
        .ranking-title { margin-top:0; }
        .ranking-scores { flex-wrap:wrap; }
        .source { display:flex; flex-wrap:wrap; align-items:center; gap:6px 16px; font-size:.9rem; }
        .source a, .feature-card a { color:var(--accent-d); text-decoration:underline; text-underline-offset:3px; }
        .feature-card p + p { margin-top:8px; }
        .section-wrap { padding:24px 0; }
        .distribution { display:flex; flex-wrap:wrap; gap:8px 18px; }
        .distribution b { color:var(--accent-d); }
        .text-secondary { color:var(--text-secondary); }
        @media (max-width:560px) {
            .ranking-item { padding:14px; }
            .report-hero h1 { font-size:1.7rem; }
            .score-pill { font-size:.78rem; }
        }
        /* Narrow screens: brand + CTA on row 1, section links on row 2.
           The negative top equals row 1 (10 + 36 + 8), so only the link row stays stuck. */
        @media (max-width: 900px) {
            .site-header { top: -54px; }
            .header-row { height: auto; flex-wrap: wrap; gap: 8px 0; padding-top: 10px; }
            .brand { height: 36px; }
            .cta { order: 1; margin-left: auto; padding: 8px 16px; font-size: 13px; line-height: 1.4; }
            .nav { order: 2; width: 100%; margin-left: -10px; }
            .nav a { padding: 11px 10px; font-size: 13px; line-height: 1.4; }
            .report-hero { padding: 40px 0 44px; }
        }
        @media (max-width: 560px) {
            .stats-grid { grid-template-columns: repeat(2, 1fr); }
            .brand-text { display: none; }
        }
    </style>
<!-- GA4_INJECTED v1 -->
<script src="/assets/js/analytics.js" defer></script>
</head>
<body>
    <header class="site-header">
        <div class="container header-row">
            <a class="brand" href="../index.html">
                <span class="brand-mark">AI</span>
                <span class="brand-text">AI Intelligence Hub</span>
            </a>
            <nav class="nav" aria-label="セクション">
                <a href="#overview">概要</a>
                <a href="#rankings">記事一覧</a>
                <a href="news_archive.html">アーカイブ</a>
            </nav>
            <a class="cta" href="../index.html"><span aria-hidden="true">←</span> TOPページ</a>
        </div>
    </header>

    <div class="report-hero">
        <div class="container">
            <span class="eyebrow">VisionHub • AI News</span>
            <h1>{{ title }}</h1>
            <p class="period"><span class="dot"></span>{{ period_start }} 〜 {{ period_end }}　|　生成 {{ generation_timestamp }}</p>
        </div>
    </div>

    <div class="main-content">
      <div class="container">
        <section id="overview" class="section-wrap">
            <div class="stats-grid">
                <div class="card stats-card">
                    <div class="stats-value">{{ total_items }}</div>
                    <div>掲載記事数</div>
                </div>
                <div class="card stats-card">
                    <div class="stats-value">{{ "%.1f"|format(score_stats.avg_total_score) }}</div>
                    <div>平均総合スコア</div>
                </div>
                <div class="card stats-card">
                    <div class="stats-value">{{ "%.1f"|format(score_stats.avg_eng_score) }}</div>
                    <div>Eng 平均</div>
                </div>
                <div class="card stats-card">
                    <div class="stats-value">{{ "%.1f"|format(score_stats.avg_biz_score) }}</div>
                    <div>Biz 平均</div>
                </div>
            </div>

            <div class="card feature-card">
                {% if total_items == 1 %}
                <h2>掲載記事は1件です</h2>
                {% elif tied %}
                <h2>全{{ total_items }}件が{{ ranking_items[0].total_score }}点で同点です</h2>
                <p>同点のため順位は付けていません。先頭の記事が最も重要という意味はありません。</p>
                {% else %}
                <h2>合計点の分布</h2>
                <div class="distribution">{% for score, count in score_counts %}<span>{{ score }}点　<b>{{ count }}件</b></span>{% endfor %}</div>
                <p>合計点の高い順に表示し、同点は同じ順位とします。</p>
                {% endif %}
                {% if from_archives %}
                <p><strong>選び方</strong>　期間中に取得できた日次資料からAI関連の記事を抽出し、類似記事をまとめて最大30件を掲載します。合計点が同じ場合は、星の数、まとめた類似記事数、要約の文字数の順に多いものを先に表示します。すべて同じ場合は資料の読み込み順です。</p>
                <p><strong>点数の読み方</strong>　日次レポートの点数を20で割って四捨五入し、星1〜5に換算します。旧ニュース資料は元の星を使います。通常は開発寄りのEngに星の数、業務寄りのBizに星の数から1を引いた値を割り当てます。ビジネス・企業・政策の分類では逆にし、各項目の最低点は1点です。</p>
                <p>例として技術分野の星4はEng 4＋Biz 3で合計7点です。どちらも星と分類から計算した目安で、製品の性能や導入効果を測定した値ではありません。</p>
                {% else %}
                <p>旧資料に記載されたEng・Biz・合計点を表示しています。同点の記事は元の資料の順に並びます。</p>
                {% endif %}
                <p><a href="#rankings">記事一覧へ ↓</a></p>
            </div>
        </section>
        <section id="rankings" class="section-wrap">
            <div class="section-header">
                <h2>注目{{ total_items }}件</h2>
                <p>掲載日は当サイトで取り上げた日です。見出しと要約には自動生成を含みます。詳細は各記事の出典で確認してください。</p>
            </div>
            {% for item in ranking_items %}
            <article class="ranking-item">
                <h3 class="ranking-title">{% if not tied %}<span class="ranking-number">{{ item.rank }}</span>{% endif %}{{ item.name }}</h3>
                <p>{{ item.description }}</p>
                <div class="ranking-scores">
                    {% if item.stars %}<span class="score-pill">★{{ item.stars }}</span>{% endif %}
                    <span class="score-pill score-eng">Eng {{ item.eng_tool }}</span>
                    <span class="score-pill score-biz">Biz {{ item.biz_eff }}</span>
                    <span class="score-pill score-total">合計 {{ item.total_score }}点</span>
                </div>
                <div class="source">
                    {% if item.report_date %}<span>掲載日 <time datetime="{{ item.report_date }}">{{ item.report_date }}</time></span>{% endif %}
                    <span>{{ item.benefits }}</span>
                    {% if item.source_url %}<a href="{{ item.source_url }}" rel="noopener noreferrer">出典を読む ↗</a>{% endif %}
                </div>
            </article>
            {% endfor %}
        </section>
      </div>
    </div>
    <footer class="site-footer">
        <div class="container">
            <div style="display:flex; align-items:center; gap:12px; margin-bottom:14px;">
                <span class="brand-mark">AI</span>
                <strong style="color:#fff; letter-spacing:0.04em;">AI Intelligence Hub</strong>
            </div>
            <p style="margin-bottom:6px;">{{ generation_timestamp }} ｜ {{ total_items }} 件を掲載</p>
            <p style="margin-bottom:16px; color:#bfc7d7;"><em>本レポートは直近1ヶ月のAIニュースアーカイブから抽出・スコアリングしたデータに基づきます。</em></p>
            <div style="display:flex; gap:18px; flex-wrap:wrap; font-size:13px;">
                <a href="../index.html" style="color:var(--yellow); font-weight:600;">← TOPページに戻る</a>
                <a href="day_slides_index.html" style="color:#fff;">日次スライド</a>
                <a href="news_archive.html" style="color:#fff;">ニュースアーカイブ</a>
            </div>
        </div>
    </footer>

</body>
</html>'''
