"""The published lab kits must match the code and results their articles describe."""
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from html import unescape
from pathlib import Path

import pytest

from src.auto_collect import copy_quality

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "examples/ai-lab-01"
FAILURE = ROOT / "examples/failure-log-01"
LAB_PAGE = ROOT / "presentations/ai-lab-01-model-name-truncation.html"
FAILURE_PAGE = ROOT / "presentations/failure-log-01-leftover-commit-deadlock.html"
BEFORE_FIX = "df3588475341a1df42f8333e5c696b88380ca2aa"


def run(folder: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], cwd=folder, capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, "PYTHONUTF8": "1"})


@pytest.fixture
def lab(tmp_path: Path) -> Path:
    return Path(shutil.copytree(LAB, tmp_path / "lab", ignore=shutil.ignore_patterns("__pycache__")))


def definitions(path: Path, names: set[str]) -> dict[str, str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            found[node.name] = ast.dump(node)
        elif isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) in names:
            found[node.targets[0].id] = ast.dump(node.value)
    return found


def test_published_copy_is_the_production_function():
    names = {"complete_sentence", "_END", "_OPEN"}
    production = definitions(Path(copy_quality.__file__), names)
    assert set(production) == names
    assert definitions(LAB / "current.py", names) == production


def test_legacy_keeps_the_expressions_from_the_commit_before_the_fix():
    source = subprocess.run(["git", "show", f"{BEFORE_FIX}:src/auto_collect/html_report_renderer.py"], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8")
    if source.returncode:
        pytest.skip("full git history is not available")
    legacy = (LAB / "legacy.py").read_text(encoding="utf-8")
    for line in (r'm = re.split(r"[。！？.!?]\s*", s, maxsplit=1)', "(m[0] if m else s).strip()[:90]"):
        assert line in source.stdout
        assert line in legacy


def test_recorded_results_are_what_a_reader_gets(lab: Path):
    result = run(lab, "run.py", "legacy", "current", "--json", "mine.json")
    assert result.returncode == 1, result.stderr
    assert (lab / "mine.json").read_bytes() == (LAB / "results.json").read_bytes()
    assert "fix 0/7 / keep 7/7 / limit 1/5" in result.stdout
    assert "fix 7/7 / keep 7/7 / limit 0/5" in result.stdout
    assert run(lab, "run.py", "current").returncode == 0
    assert run(lab, "run.py", "starter").returncode == 1


def test_starter_reports_success_only_when_every_required_case_passes(lab: Path):
    shutil.copy2(lab / "current.py", lab / "starter.py")
    assert run(lab, "run.py", "starter").returncode == 0
    (lab / "starter.py").write_text("def first_sentence(text):\n    return text\n", encoding="utf-8")
    result = run(lab, "run.py", "starter")
    assert result.returncode == 1
    assert "NG  keep  japanese-period" in result.stdout
    (lab / "starter.py").write_text("def first_sentence(text):\n    raise ValueError('x')\n", encoding="utf-8")
    assert run(lab, "run.py", "starter").returncode == 1


def test_agent_starting_state_matches_the_listed_hashes_and_hides_the_answer(tmp_path: Path):
    guide = (LAB / "compare-agents.md").read_text(encoding="utf-8")
    listed = dict(re.findall(r"^\| `([\w.]+)` \| `([0-9a-f]{64})` \|$", guide, re.M))
    assert set(listed) == {"cases.json", "legacy.py", "run.py", "starter.py"}
    for name, digest in listed.items():
        data = (LAB / name).read_bytes()
        assert b"\r" not in data
        assert hashlib.sha256(data).hexdigest() == digest
        (tmp_path / name).write_bytes(data)
    start = run(tmp_path, "run.py", "starter")
    assert start.returncode == 1 and "fix 0/7 / keep 7/7 / limit 1/5" in start.stdout
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(listed)


def test_agent_comparison_stays_unmeasured():
    guide = (LAB / "compare-agents.md").read_text(encoding="utf-8")
    assert "結果は未測定です" in guide
    template = guide.split("## 6.")[1].split("## 7.")[0]
    rows = [line for line in template.splitlines() if re.fullmatch(r"\|(?:\s*\|)+", line)]
    assert len(rows) == 2


def test_article_table_shows_the_recorded_outputs():
    page = LAB_PAGE.read_text(encoding="utf-8")
    results = json.loads((LAB / "results.json").read_text(encoding="utf-8"))["results"]
    shown = {row[0]: [unescape(re.sub(r"<[^>]+>", "", cell)) for cell in row[1:]] for row in
             re.findall(r'<tr data-case="([\w-]+)">.*?<td data-legacy>(.*?)</td>\s*<td data-current>(.*?)</td>', page, re.S)}
    recorded = {old["id"]: [f"{'合格' if row['passed'] else '不合格'}　{row['output']}" for row in (old, new)]
                for old, new in zip(results["legacy"]["cases"], results["current"]["cases"])}
    assert shown == recorded


def test_browser_demo_agrees_with_python(tmp_path: Path):
    node = shutil.which("node")
    assert node, "Node is required to check the page script"
    script = re.search(r"// demo-functions-start(.*?)// demo-functions-end", LAB_PAGE.read_text(encoding="utf-8"), re.S).group(1)
    results = json.loads((LAB / "results.json").read_text(encoding="utf-8"))["results"]
    inputs = [case["input"] for case in json.loads((LAB / "cases.json").read_text(encoding="utf-8"))["cases"]]
    extra = ["", "日本A. 次の文", "x B. y", "(a. b", "句点なし", "a\u3000b. c"]
    checker = tmp_path / "check.cjs"
    checker.write_text(script + "\nconst t=JSON.parse(require('fs').readFileSync(0,'utf8'));"
                       "process.stdout.write(JSON.stringify(t.map(x=>[legacySentence(x),currentSentence(x)])));", encoding="utf-8")
    result = subprocess.run([node, str(checker)], input=json.dumps(inputs + extra), capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stderr
    outputs = json.loads(result.stdout)
    assert outputs[:len(inputs)] == [[old["output"], new["output"]] for old, new in
                                     zip(results["legacy"]["cases"], results["current"]["cases"])]
    assert [row[1] for row in outputs[len(inputs):]] == [copy_quality.complete_sentence(text) for text in extra]


@pytest.mark.skipif(not shutil.which("git"), reason="git is required")
def test_failure_log_reproduction_matches_the_published_result(tmp_path: Path):
    folder = Path(shutil.copytree(FAILURE, tmp_path / "failure", ignore=shutil.ignore_patterns("__pycache__")))
    result = run(folder, "reproduce.py", "--json", "mine.json")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (folder / "mine.json").read_bytes() == (FAILURE / "expected.json").read_bytes()


def test_failure_article_states_the_recorded_outcomes():
    expected = json.loads((FAILURE / "expected.json").read_text(encoding="utf-8"))
    page = FAILURE_PAGE.read_text(encoding="utf-8")
    shown = {row[0]: list(row[1:]) for row in re.findall(
        r'<tr data-method="(\w+)">.*?<td data-later>(.*?)</td>\s*<td data-missing>(.*?)</td>\s*<td data-human>(.*?)</td>', page, re.S)}
    recorded = {}
    for method, result in expected.items():
        days, human = result["three_days"], result["human_commit"]
        later = {row["generated"] and row["published"] for row in days["days"][1:]}
        assert len(later) == 1
        recorded[method] = ["公開できた" if later.pop() else "始まらない",
                            {0: "なし", 1: "1日目の分", 3: "3日分すべて"}[len(days["missing_notes"])],
                            "上書きして進む" if human["shared_edit_overwritten"] else "止まる"]
    assert shown == recorded


@pytest.mark.parametrize("page", [LAB_PAGE, FAILURE_PAGE])
def test_article_links_and_anchors_exist(page: Path):
    text = page.read_text(encoding="utf-8")
    for href in re.findall(r'href="([^"]+)"', text):
        if href.startswith(("http", "mailto:")):
            continue
        path, _, anchor = href.partition("#")
        target = (page.parent / path.split("?")[0]).resolve() if path else page
        target = target / "index.html" if target.is_dir() else target
        assert target.is_file(), href
        if anchor and target.suffix == ".html":
            assert f'id="{anchor}"' in target.read_text(encoding="utf-8"), href
