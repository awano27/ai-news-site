"""現行処理。日報の一覧と順位表の入力作成で使う complete_sentence の写し。

出所: src/auto_collect/copy_quality.py
      e56239ddca4098add04af9d1e7b1fd84c6bdc3bf（2026-12-26）
リポジトリでは tests/test_ai_lab.py が本体との一致を検査する。
"""
import re

_END = re.compile(r'[。！？!?]+[」』”）)]*|(?<!\b[A-Za-z])\.(?=\s|$)')
_OPEN = ("「」", "『』", "（）", "()", "【】", "“”", "[]")


def complete_sentence(value: str) -> str:
    text = " ".join((value or "").split())
    for match in _END.finditer(text):
        part = text[:match.end()]
        if all(part.count(left) == part.count(right) for left, right in _OPEN):
            return part
    return text


first_sentence = complete_sentence
