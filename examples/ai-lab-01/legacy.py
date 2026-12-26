"""旧処理。日報の一覧で、短い説明が空のときに要約の先頭を取り出していた部分。

出所: src/auto_collect/html_report_renderer.py の _render_news_row
      修正直前の版 df3588475341a1df42f8333e5c696b88380ca2aa
導入: 20c400f4d（2026-04-25）
修正: e56239ddca4098add04af9d1e7b1fd84c6bdc3bf（2026-12-26）

正規表現、分割回数、90文字の上限は履歴のまま。
教材用に変えたのは、関数として切り出し、結果を return で返す部分だけ。
"""
import re


def first_sentence(s: str) -> str:
    m = re.split(r"[。！？.!?]\s*", s, maxsplit=1)
    return (m[0] if m else s).strip()[:90]
