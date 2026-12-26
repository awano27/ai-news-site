"""
RankingReportGenerator: AIニュースランキング用レポート生成クラス

improved-requirements-doc.htmlのデザインフォーマットを使用して
AIニュースランキングデータからプロフェッショナルなレポートを生成
"""

from collections import Counter
from datetime import datetime
from pathlib import Path

from jinja2 import Template

# Re-export public symbols so existing callers are unaffected
from .ranking_data_parser import (
    JST,
    parse_ranking_data,
    analyze_ranking_metrics,
    prepare_ranking_chart_data,
)
from .ranking_template import get_template_string


class RankingReportGenerator:
    """AIニュースランキング専用レポート生成クラス"""

    def __init__(self, templates_dir: str = "templates", output_dir: str = "presentations"):
        self.templates_dir = Path(templates_dir)
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def parse_ranking_data(self, file_path: str):
        return parse_ranking_data(file_path)

    def analyze_ranking_metrics(self, data):
        return analyze_ranking_metrics(data)

    def generate_ranking_report(self, data_file: str, report_title: str = None, *, output_date: str = None) -> str:
        """improved-requirements-doc.htmlスタイルのランキングレポート生成"""
        data = self.parse_ranking_data(data_file)
        if not data or not data["ranking_items"]:
            return ""

        analysis = self.analyze_ranking_metrics(data)

        items = data["ranking_items"]
        counts = Counter(item["total_score"] for item in items)
        tied = len(counts) == 1
        from_archives = all(item.get("stars") for item in items)
        title = report_title or "AIニュースランキング"
        if from_archives or tied:
            title = f"AIニュース 注目{len(items)}件"
            if not tied:
                title += "｜掲載時の評価順"
        if from_archives:
            items.sort(key=lambda item: item.get("report_date") or "", reverse=True)
        if not tied:
            # Competition ranks: 1, 1, 3. Stable order within each score.
            items.sort(key=lambda item: item["total_score"], reverse=True)
            ranks = {}
            for index, item in enumerate(items, 1):
                item["rank"] = ranks.setdefault(item["total_score"], index)

        now = datetime.now(JST)
        stamp = datetime.strptime(output_date, "%Y%m%d") if output_date else now
        output_name = f"ai_ranking_report_{stamp:%Y%m%d}.html"
        canonical_url = f"https://visionhub.jp/presentations/{output_name}"
        publishers = {item.get("publisher") for item in items}
        publishers.update(ref["source"] for item in items for ref in item.get("related_sources", []))
        template_data = {
            "title": title,
            "tied": tied,
            "score_counts": sorted(counts.items(), reverse=True),
            "from_archives": from_archives,
            "has_daily_scores": any(item.get("daily_score") is not None for item in items),
            "has_legacy_scores": any(item.get("daily_score") is None for item in items),
            "archive_days": data.get("archive_days"),
            "publishers": len(publishers - {None, "", "—"}),
            "canonical_url": canonical_url,
            "period_start": data["period_start"],
            "period_end": data["period_end"],
            "generation_timestamp": now.strftime("%Y年%m月%d日 %H:%M JST"),
            "ranking_items": data["ranking_items"],
            "key_points": data["key_points"],
            "total_items": len(items),
            "score_stats": analysis["score_stats"],
        }

        template_content = get_template_string()
        template = Template(template_content, autoescape=True, trim_blocks=True, lstrip_blocks=True)

        try:
            html_content = template.render(**template_data)

            output_file = self.output_dir / output_name
            with open(output_file, "w", encoding="utf-8", newline="\n") as f:
                f.write(html_content)

            print(f"✅ AI Ranking Report generated: {output_file}")
            return str(output_file)

        except Exception as e:
            print(f"❌ Error generating ranking report: {e}")
            import traceback
            print(traceback.format_exc())
            return ""

    # ---------------------------------------------------------------------------
    # Backward-compat shims for callers using private names on the class instance
    # ---------------------------------------------------------------------------
    _prepare_ranking_chart_data = staticmethod(prepare_ranking_chart_data)
    _get_requirements_doc_style_template = staticmethod(get_template_string)


def main():
    """メイン関数"""
    generator = RankingReportGenerator()

    input_file = r"C:\Users\yoshitaka\input\20250826AIニュースランキング 直近1ヶ月間のトップ30.txt"
    result = generator.generate_ranking_report(
        input_file,
        "AIニューステクノロジーランキング・レポート 2025",
    )

    if result:
        print(f"🎉 AI Ranking Report generated: {result}")
        print(f"🌐 ブラウザで開く: file://{Path(result).absolute()}")
    else:
        print("❌ Report generation failed")


if __name__ == "__main__":
    main()
