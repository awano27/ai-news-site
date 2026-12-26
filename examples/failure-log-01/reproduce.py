"""公開に失敗した翌日も処理が止まる障害を、使い捨てのGitリポジトリで再現する。

    python reproduce.py
    python reproduce.py --json my-result.json

必要なもの: Python 3.10以上と git コマンド。通信はしない。
一時フォルダーの中に「共有リポジトリ」「クラウド」「手元PC」の3つを作り、3日分を動かす。
日付とファイル名は教材用。元の処理（PowerShellとPython）の骨組みだけを書き直している。

終了コード: 0 = expected.json と一致、1 = 不一致、2 = 準備の失敗。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DAYS = ("2026-01-05", "2026-01-06", "2026-01-07")
LEFTOVER = re.compile(r"^local report (\d{4}-\d{2}-\d{2})$")
METHODS = {
    "rebase": "前日のコミットを載せ替えてから始める（7月25日より前の処理）",
    "theirs": "衝突したら手元のコミットを優先して載せ替える（7月25日の修正に含まれ、8月2日に外した設定だけを試す）",
    "discard": "自動生成のコミットだけ選んで捨てる（7月25日の修正）",
    "rescue": "退避してから捨て、その日にしかないファイルを戻す（11月1日の修正）",
}
ENV = {**os.environ, "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
       "GIT_AUTHOR_NAME": "example", "GIT_AUTHOR_EMAIL": "example@example.invalid",
       "GIT_COMMITTER_NAME": "example", "GIT_COMMITTER_EMAIL": "example@example.invalid"}


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["git", "-C", str(repo), *args], env=ENV, capture_output=True, text=True, encoding="utf-8")
    if check and result.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result


def ok(repo: Path, *args: str) -> bool:
    return git(repo, *args, check=False).returncode == 0


def commit(repo: Path, message: str, files: dict[str, str]) -> None:
    for name, body in files.items():
        (repo / name).write_text(body, encoding="utf-8", newline="\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", message)


def setup(root: Path) -> tuple[Path, Path, Path]:
    origin, cloud, pc = root / "origin.git", root / "cloud", root / "pc"
    git(root, "init", "--bare", "-b", "main", str(origin))
    git(root, "clone", str(origin), str(cloud))
    git(cloud, "checkout", "-B", "main")
    commit(cloud, "start", {"latest.txt": "start\n", "notes.txt": "start\n"})
    git(cloud, "push", "-u", "origin", "main")
    git(root, "clone", str(origin), str(pc))
    return origin, cloud, pc


def cloud_publish(cloud: Path, day: str) -> None:
    git(cloud, "pull", "--ff-only")
    commit(cloud, f"cloud report {day}", {"latest.txt": f"{day} cloud\n"})
    git(cloud, "push")


def rebase(pc: Path, *options: str) -> bool:
    if ok(pc, "rebase", *options, "origin/main"):
        return True
    git(pc, "rebase", "--abort", check=False)
    return False


def start(pc: Path, method: str) -> bool:
    """朝の開始処理。生成に進めるなら True を返す。"""
    git(pc, "fetch", "origin")
    leftovers = git(pc, "log", "--reverse", "--format=%H %s", "origin/main..HEAD").stdout.splitlines()
    if not leftovers:
        git(pc, "merge", "--ff-only", "origin/main")
        return True
    if method == "theirs":
        return rebase(pc, "-X", "theirs")
    generated = [(sha, LEFTOVER.match(subject)) for sha, subject in (line.split(" ", 1) for line in leftovers)]
    if method == "rebase" or not all(match for _, match in generated):
        return rebase(pc)

    if method == "rescue":
        for sha, match in generated:
            git(pc, "update-ref", f"refs/backup/{match[1]}-{sha[:10]}", sha)
    git(pc, "reset", "--hard", "origin/main")
    if method == "rescue":
        for sha, match in generated:
            added = git(pc, "diff-tree", "--no-commit-id", "--name-only", "-r", "--diff-filter=A", sha).stdout.split()
            only_copy = [name for name in added if match[1] in name and not (pc / name).exists()]
            if only_copy:
                git(pc, "checkout", sha, "--", *only_copy)
                git(pc, "commit", "-m", f"local report {match[1]}")
    return True


def three_days(method: str, root: Path) -> dict:
    """1日目の公開だけ、生成中に割り込んだクラウドの更新で失敗させる。"""
    origin, cloud, pc = setup(root)
    log = []
    for number, day in enumerate(DAYS):
        if number:
            cloud_publish(cloud, day)
        if not start(pc, method):
            log.append({"day": day, "generated": False, "published": False})
            continue
        commit(pc, f"local report {day}", {"latest.txt": f"{day} local\n", f"notes-{day}.txt": f"{day} only on this PC\n"})
        if number == 0:
            cloud_publish(cloud, day)
        log.append({"day": day, "generated": True, "published": ok(pc, "push", "origin", "HEAD:main")})
    shared = git(origin, "ls-tree", "--name-only", "main").stdout.split()
    return {"days": log, "latest": git(origin, "show", "main:latest.txt").stdout.strip(),
            "missing_notes": [day for day in DAYS if f"notes-{day}.txt" not in shared]}


def human_commit(method: str, root: Path) -> dict:
    """人が書いたコミットが残り、共有側と同じ行を変えている場合。"""
    _, cloud, pc = setup(root)
    commit(pc, "edit notes by hand", {"notes.txt": "written by hand\n"})
    commit(cloud, "edit shared notes", {"notes.txt": "written in the shared repository\n"})
    git(cloud, "push")
    generated = start(pc, method)
    ready_to_push = (pc / "notes.txt").read_text(encoding="utf-8").strip()
    return {"generated": generated,
            "hand_edit_kept": "edit notes by hand" in git(pc, "log", "--format=%s", "origin/main..HEAD").stdout,
            "shared_edit_overwritten": generated and ready_to_push == "written by hand"}


def main() -> int:
    parser = argparse.ArgumentParser(description="公開失敗が翌日へ波及する障害の再現")
    parser.add_argument("--json", type=Path, help="結果を保存するファイル")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")
    results = {}
    try:
        for method in METHODS:
            results[method] = {}
            for name, scenario in (("three_days", three_days), ("human_commit", human_commit)):
                with tempfile.TemporaryDirectory() as folder:
                    results[method][name] = scenario(method, Path(folder))
        expected = json.loads((HERE / "expected.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"実行できません: {exc}", file=sys.stderr)
        return 2

    for method, result in results.items():
        days, human = result["three_days"], result["human_commit"]
        print(f"[{method}] {METHODS[method]}")
        for number, row in enumerate(days["days"], 1):
            print(f"  {number}日目  生成={'した' if row['generated'] else '始まらない'}  公開={'成功' if row['published'] else '失敗'}")
        print(f"  共有側にない日別メモ: {', '.join(days['missing_notes']) or 'なし'}")
        print(f"  人の変更と衝突したとき: {'止まる' if not human['generated'] else '共有側の変更を上書きして進む'}")
        print()
    if args.json:
        args.json.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    same = results == expected
    print("expected.json と一致しました。" if same else "expected.json と違う結果です。")
    return int(not same)


if __name__ == "__main__":
    sys.exit(main())
