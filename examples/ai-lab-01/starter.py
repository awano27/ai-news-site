"""自分の実装を試すファイル。first_sentence の中身だけを書き換える。

最初は旧処理と同じ動きをする。確認は次のコマンドで行う。
    python run.py starter
"""
import re


def first_sentence(text: str) -> str:
    """text の先頭にある1文を、途中で切らずに返す。"""
    return re.split(r"[。！？.!?]\s*", text, maxsplit=1)[0].strip()[:90]
