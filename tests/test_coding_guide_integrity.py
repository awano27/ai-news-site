from __future__ import annotations

import json
import re
import subprocess
import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_coding_guide_integrity.py"
GUIDE = ROOT / "presentations" / "ai_coding_agents_guide.html"


class _GuideLinks(HTMLParser):
    def __init__(self, path: Path):
        super().__init__()
        self.ids = set()
        self.links = set()
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if "id" in data:
            self.ids.add(data["id"])
        if tag == "a" and "href" in data:
            self.links.add(data["href"])


class CodingGuideIntegrityTest(unittest.TestCase):
    def test_use_cases_and_dated_comparison_precede_archived_announcements(self):
        html = GUIDE.read_text(encoding="utf-8")
        body = html.split("<main>", 1)[1]
        choices, details = body.split('id="comparison"', 1)
        comparison, history = details.split('id="history"', 1)
        self.assertIn('id="choose"', choices)
        self.assertIn("<table", choices)
        self.assertIn('class="comparison-table evidence-comparison"', comparison)
        self.assertIn('class="news-grid"', history)
        self.assertNotIn('class="news-grid"', choices + comparison)
        self.assertIn("現行の料金・モデル・提供条件は未確認", choices)
        self.assertNotIn("毎日使う運営者", html)
        self.assertNotIn("生産性10倍", body)
        self.assertEqual(html.count('<meta name="description"'), 1)
        claims = json.loads(re.search(r'id="claim-evidence-data">(.+?)</script>', html, re.S)[1])
        for claim in claims["claims"]:
            if claim["id"].startswith(("G-PRICE-", "G-PERF-")):
                self.assertIn(claim["as_of"], comparison.split("<table", 1)[0])
                self.assertIn(f'data-claim-id="{claim["id"]}"', comparison)

    def test_guide_routes_connect_practice_and_verification(self):
        paths = {
            "ai-task-guide.html": {"ai_coding_agents_guide.html", "ai-meeting-notes-guide.html",
                                   "ai-coding-workflow-guide.html", "my_tools.html"},
            "ai_coding_agents_guide.html": {"ai-coding-workflow-guide.html", "claim-evidence-design.html"},
            "ai-coding-workflow-guide.html": {"ai_coding_agents_guide.html", "visionhub-publishing.html"},
            "ai-meeting-notes-guide.html": {"my_tools.html"},
            "my_tools.html": {"visionhub-publishing.html", "claim-evidence-design.html", "ai-task-guide.html"},
            "visionhub-publishing.html": {"claim-evidence-design.html", "my_tools.html"},
            "claim-evidence-design.html": {"visionhub-publishing.html", "ai_coding_agents_guide.html"},
        }
        pages = {name: ROOT / ("articles" if name == "claim-evidence-design.html" else "presentations") / name
                 for name in paths}
        parsed = {name: _GuideLinks(path) for name, path in pages.items()}
        for name, expected in paths.items():
            targets = set()
            for href in parsed[name].links:
                url = urlsplit(href)
                if url.netloc or url.scheme:
                    continue
                target = Path(url.path).name if url.path else name
                if target not in pages:
                    continue
                targets.add(target)
                if url.path:
                    base = ROOT if url.path.startswith("/") else pages[name].parent
                    self.assertEqual((base / url.path.lstrip("/")).resolve(), pages[target], href)
                if url.fragment:
                    self.assertIn(url.fragment, parsed[target].ids, f"{name} → {href}")
            self.assertFalse(expected - targets, f"{name} is missing links to {expected - targets}")

    def test_product_chapters_are_reachable_and_do_not_promise_multipliers(self):
        hub = _GuideLinks(GUIDE)
        css = ROOT / "assets/css/product-guide.css"
        self.assertTrue(css.is_file())
        for folder in ("claude-code-guide", "copilot-guide", "codex-guide", "antigravity-guide"):
            directory = GUIDE.parent / folder
            chapters = {path.name for path in directory.glob("*.html") if path.name != "index.html"}
            index = directory / "index.html"
            intro = index.read_text(encoding="utf-8")
            self.assertIn(f"全{len(chapters)}章", intro)
            self.assertIn("現行の料金・モデル・提供条件は未確認", intro)
            self.assertIn("../ai_coding_agents_guide.html#comparison", _GuideLinks(index).links)
            self.assertFalse({f"{folder}/{name}" for name in chapters} - hub.links)
            for path in directory.glob("*.html"):
                html = path.read_text(encoding="utf-8")
                self.assertIn('href="../../assets/css/product-guide.css"', html, str(path))
                self.assertNotRegex(html, r"生産性(?:を|の)?(?:[0-9]+倍|倍増)|1日で劇的変化", path.name)
                self.assertNotRegex(html, r"100%ブロック|再現性100%|約80%(?:しか守|の確率で遵守)", path.name)
                if folder == "copilot-guide" and path != index:
                    self.assertFalse(chapters - _GuideLinks(path).links, path.name)
                    self.assertNotIn("全12章", html)

    def test_checked_guide_has_no_known_errors(self) -> None:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), str(GUIDE)],
            cwd=ROOT,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_known_regression_fails_but_warning_only_claim_passes(self) -> None:
        bad = self._fixture("Claude Codeはサンドボックスなし")
        bad_result = self._run(bad)
        self.assertEqual(bad_result.returncode, 1)
        self.assertIn("ERROR:", bad_result.stdout)

        warning_only = self._fixture("完全自動")
        warning_result = self._run(warning_only)
        self.assertEqual(warning_result.returncode, 0, warning_result.stdout)
        self.assertIn("WARNING:", warning_result.stdout)

    def _fixture(self, body: str) -> Path:
        self._tmp = Path(self._testMethodName + ".html")
        self._tmp.write_text(
            "<html><body>"
            "Bash とその子プロセス macOS・Linux・WSL2 ネイティブ Windows は未対応 "
            "作業ディレクトリ allowUnsandboxedCommands サンドボックス外 Copilot CLI Cloud Agent "
            "https://code.claude.com/docs/en/sandboxing "
            "https://code.claude.com/docs/en/hooks "
            "https://docs.github.com/en/copilot/concepts/agents/hooks "
            "https://docs.github.com/en/copilot/reference/hooks-reference "
            f"{body}</body></html>",
            encoding="utf-8",
        )
        self.addCleanup(self._tmp.unlink, missing_ok=True)
        return self._tmp

    def _run(self, fixture: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(fixture)],
            cwd=ROOT,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )


if __name__ == "__main__":
    unittest.main()
