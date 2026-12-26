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
    <meta name="description" content="{{ title }}（{{ period_start }} 〜 {{ period_end }}）。{% if from_archives %}掲載時の要約、掲載日と出典をまとめました。{% else %}記事と評価の内訳を確認できます。{% endif %}" />
    <meta property="og:type" content="article" />
    <meta property="og:site_name" content="VisionHub" />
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
            display: inline-flex; align-items: center; flex-wrap:wrap; gap:4px 12px;
        }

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
        .source a, .related a { color:var(--accent-d); text-decoration:underline; text-underline-offset:3px; }
        .related, .correction, .story-delta { font-size:.9rem; margin-top:6px; }
        .related a { display:inline-block; margin-right:10px; max-width:100%; }
        .correction, .story-delta { border-left:3px solid var(--yellow); padding-left:10px; }
        .feature-card p + p { margin-top:8px; }
        .feature-card h2 { margin-bottom:8px; }
        .feature-card details { margin-top:10px; font-size:.92rem; }
        summary { cursor:pointer; color:var(--accent-d); font-weight:600; }
        .rating-details { margin-top:8px; font-size:.85rem; }
        .ranking-item p { margin-bottom:12px; }
        .section-wrap { padding:24px 0; }
        #overview { padding-bottom:0; }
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
            .report-hero { padding: 24px 0 28px; }
        }
        @media (max-width: 560px) {
            .stats-grid { grid-template-columns: repeat(2, 1fr); }
            .brand-text { display: none; }
            .section-wrap { padding:16px 0; }
            .section-header { padding-left:12px; margin-bottom:12px; }
            .feature-card { padding:14px; }
            .feature-card h2 { font-size:1.2rem; }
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
                <span class="brand-text">VisionHub</span>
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
            <p class="period">
                <span>{{ period_start }} 〜 {{ period_end }}</span>
                {% if archive_days %}<span>集計対象 {{ archive_days }}日分</span>{% endif %}
                {% if publishers %}<span>出典 {{ publishers }}媒体</span>{% endif %}
            </p>
        </div>
    </div>

    <main class="main-content">
      <div class="container">
        <section id="overview" class="section-wrap">
            {% if not from_archives and not tied %}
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
            {% endif %}

            <div class="card feature-card">
                {% if total_items == 1 %}
                <h2>掲載記事は1件です</h2>
                {% elif tied %}
                <h2>全{{ total_items }}件が{% if from_archives %}★{{ ranking_items[0].stars }}{% else %}{{ ranking_items[0].total_score }}点{% endif %}で同点です</h2>
                <p>{% if from_archives %}掲載日の新しい順{% else %}旧資料の掲載順{% endif %}で、順位は付けません。</p>
                {% elif from_archives %}
                <h2>掲載時の評価が高い順に表示しています</h2>
                <p>同じ評価の記事は同じ順位とし、掲載日の新しい順に並べています。</p>
                {% else %}
                <h2>合計点の分布</h2>
                <div class="distribution">{% for score, count in score_counts %}<span>{{ score }}点　<b>{{ count }}件</b></span>{% endfor %}</div>
                <p>合計点の高い順に表示し、同点は同じ順位とします。</p>
                {% endif %}
                {% if from_archives %}
                <details>
                    <summary>記事の選び方と評価の読み方</summary>
                    <p>期間内の日次資料からAIに関する記事を選び、重複をまとめた上で、評価の高いものから最大30件を掲載します。同じ評価の候補は、各媒体から掲載日が新しいものを1件ずつ順に選びます。</p>
                    <p>日次レポートの点数を20で割って四捨五入し、星1〜5に換算します。以前の資料に星がある場合はその値を使います。製品の性能や導入効果の実測値ではありません。</p>
                    {% if has_daily_scores %}
                    <p>日次レポートの新しい評価では、実務への影響、新規性、出典、変更内容の具体性、利用条件、日本との関連の6項目を同じ重みで数え、100点満点に換算しています。{% if has_legacy_scores %}以前の記事とは採点方法が異なります。{% endif %}</p>
                    {% endif %}
                    {% if has_legacy_scores %}
                    <p>旧資料のEng（開発）とBiz（業務）は、掲載時の分類と星から計算した目安です。通常はEngに星の数、Bizに星の数から1を引いた値を割り当てます。ビジネス・企業・政策では逆にし、各項目の最低点は1点です。</p>
                    {% endif %}
                </details>
                {% else %}
                <p>旧資料に記載されたEng・Biz・合計点を表示しています。</p>
                {% endif %}
            </div>
        </section>
        <section id="rankings" class="section-wrap">
            <div class="section-header">
                <h2>記事一覧</h2>
                <p>見出しと要約には自動生成を含みます。{% if from_archives %}料金や提供条件は当サイトへの掲載時点の情報です。最新の条件は提供元でご確認ください。{% endif %}</p>
            </div>
            {% for item in ranking_items %}
            <article class="ranking-item">
                <h3 class="ranking-title">{% if not tied %}<span class="ranking-number">{{ item.rank }}</span>{% endif %}{{ item.name }}</h3>
                {% if item.description != item.name %}<p>{{ item.description }}</p>{% endif %}
                {% if item.delta %}<p class="story-delta">{{ item.delta }}</p>{% endif %}
                <div class="source">
                    {% if item.report_date %}<span>掲載日 <time datetime="{{ item.report_date }}">{{ item.report_date }}</time></span>{% endif %}
                    {% if item.kind %}<span>{{ item.kind }}</span>{% endif %}
                    {% if item.category %}<span>{{ item.category }}</span>{% else %}<span>{{ item.benefits }}</span>{% endif %}
                    {% if item.source_url %}<a href="{{ item.source_url }}" rel="noopener noreferrer">出典を読む{% if item.publisher %} · {{ item.publisher }}{% endif %} ↗</a>{% elif item.publisher %}<span>{{ item.publisher }}</span>{% endif %}
                </div>
                {% if item.related_sources %}
                <div class="related">関連する出典　{% for ref in item.related_sources %}<a href="{{ ref.url }}" rel="noopener noreferrer">{{ ref.source }} ↗</a>{% endfor %}</div>
                {% endif %}
                {% if item.correction_note %}<div class="correction"><strong>訂正</strong>　{{ item.correction_note }}</div>{% endif %}
                {% if from_archives %}<details class="rating-details"><summary>掲載時の評価 ★{{ item.stars }}</summary>{% endif %}
                <div class="ranking-scores">
                    {% if item.daily_score is number %}
                    <span class="score-pill score-total">日次レポート {{ item.daily_score }}点 / 100点</span>
                    {% else %}
                    <span class="score-pill score-eng">Eng {{ item.eng_tool }}</span>
                    <span class="score-pill score-biz">Biz {{ item.biz_eff }}</span>
                    <span class="score-pill score-total">合計 {{ item.total_score }}点</span>
                    {% endif %}
                </div>
                {% if item.reasons %}<p>{{ item.reasons }}</p>{% endif %}
                {% if item.scope %}<p>{{ item.scope }}</p>{% endif %}
                {% if from_archives %}</details>{% endif %}
            </article>
            {% endfor %}
        </section>
      </div>
    </main>
    <footer class="site-footer">
        <div class="container">
            <div style="display:flex; align-items:center; gap:12px; margin-bottom:14px;">
                <span class="brand-mark">AI</span>
                <strong style="color:#fff; letter-spacing:0.04em;">VisionHub</strong>
            </div>
            <p style="margin-bottom:16px;">{% if from_archives %}集計基準日 {{ period_end }}（JST）{% else %}作成 {{ generation_timestamp }}{% endif %} ｜ {{ total_items }} 件を掲載</p>
            <div style="display:flex; gap:18px; flex-wrap:wrap; font-size:13px;">
                <a href="../index.html" style="color:var(--yellow); font-weight:600;">← TOPページに戻る</a>
                <a href="day_slides_index.html" style="color:#fff;">日次スライド</a>
                <a href="news_archive.html" style="color:#fff;">ニュースアーカイブ</a>
            </div>
        </div>
    </footer>

</body>
</html>'''
