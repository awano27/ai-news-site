"""同じ入力で、旧処理・現行処理・自作の処理を比べる。標準ライブラリだけで動く。

    python run.py legacy
    python run.py current
    python run.py starter
    python run.py legacy current --json results.json
    python run.py current --text "調べたい文"

終了コード: 0 = fix と keep がすべて合格、1 = 不合格あり、2 = 使い方かデータの誤り。
limit は限界の記録なので、終了コードには影響しない。
"""
import argparse
import hashlib
import importlib
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
REQUIRED = ("fix", "keep")


def comparable(text: str) -> str:
    return text.strip().rstrip("。！？.!?")


def evaluate(function, cases: list[dict]) -> list[dict]:
    rows = []
    for case in cases:
        try:
            output, error = function(case["input"]), None
        except Exception as exc:
            output, error = None, f"{type(exc).__name__}: {exc}"
        if error is None and not isinstance(output, str):
            output, error = None, "文字列が返りませんでした"
        rows.append({
            "id": case["id"], "group": case["group"], "output": output, "error": error,
            "passed": error is None and comparable(output) == comparable(case["expected"]),
        })
    return rows


def totals(rows: list[dict], groups) -> dict:
    return {group: {"passed": sum(row["passed"] for row in rows if row["group"] == group),
                    "total": sum(row["group"] == group for row in rows)} for group in groups}


def show(name: str, rows: list[dict], data: dict) -> None:
    expected = {case["id"]: case["expected"] for case in data["cases"]}
    print(f"[{name}]")
    for row in rows:
        print(f"  {'OK' if row['passed'] else 'NG'}  {row['group']:<5} {row['id']}")
        if not row["passed"]:
            print(f"        期待: {expected[row['id']]}")
            print(f"        出力: {row['output'] if row['error'] is None else row['error']}")
    summary = totals(rows, data["groups"])
    print("  合計  " + " / ".join(f"{g} {n['passed']}/{n['total']}" for g, n in summary.items()))
    print()


def main() -> int:
    parser = argparse.ArgumentParser(description="文の切り出しを同じ入力で比べる")
    parser.add_argument("names", nargs="+", choices=["legacy", "current", "starter"])
    parser.add_argument("--json", type=Path, help="結果を保存するファイル")
    parser.add_argument("--text", help="cases.json の代わりに、この文を1件だけ処理する")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")
    sys.path.insert(0, str(HERE))
    try:
        functions = {name: importlib.import_module(name).first_sentence for name in args.names}
        raw = (HERE / "cases.json").read_bytes()
        data = json.loads(raw)
    except (OSError, ValueError, ImportError, AttributeError, SyntaxError) as exc:
        print(f"読み込めません: {exc}", file=sys.stderr)
        return 2

    if args.text is not None:
        for name, function in functions.items():
            print(f"{name}: {function(args.text)}")
        return 0

    results = {}
    for name, function in functions.items():
        rows = evaluate(function, data["cases"])
        show(name, rows, data)
        results[name] = {"totals": totals(rows, data["groups"]), "cases": rows}
    if args.json:
        record = {"schema_version": 1, "cases_sha256": hashlib.sha256(raw).hexdigest(), "results": results}
        args.json.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    failed = any(not row["passed"] and row["group"] in REQUIRED
                 for result in results.values() for row in result["cases"])
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
