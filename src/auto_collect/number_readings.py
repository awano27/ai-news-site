"""How to read a figure in a lead story, with the passage that supports it.

Claims reuse the claim-evidence schema and its fingerprints. A source also
records how far it was opened, so a link alone never reads as a checked passage.
"""
from __future__ import annotations

import json
from html import escape
from pathlib import Path

from .claim_evidence import BASIS_LABELS, STATUS_LABELS, validate_bundle
from .dedup import canonical_url
from .quality import valid_article_url

READINGS_PATH = "config/number_readings.json"
ROLES = {"primary": "一次資料", "institution": "研究機関の発表", "reporting": "報道"}
ACCESS = {"full_text": "全文を確認", "passage": "該当箇所を確認", "excerpt": "抜粋のみ確認", "unavailable": "開けず未確認"}
OPENED = ("full_text", "passage")
FIELDS = (("publisher", "発表者"), ("compared", "比べたもの"), ("scope", "対象と分母"), ("conditions", "測定条件"),
          ("shows", "分かったこと"), ("limits", "この数字では判断できないこと"), ("next_step", "次に確認する手順"))


def validate_reading(record: dict) -> list[str]:
    errors = validate_bundle(record.get("evidence")) or ([] if record.get("evidence") else ["evidence required"])
    if errors:
        return errors
    if not valid_article_url(record.get("article_url")) or not str(record.get("question") or "").strip():
        errors.append("article_url and question required")
    if any(not str(record.get(key) or "").strip() for key in ("publisher", "shows", "limits", "next_step")):
        errors.append("publisher, shows, limits and next_step required")
    sources = {source["id"]: source for source in record["evidence"]["sources"]}
    for source in sources.values():
        if source.get("role") not in ROLES or source.get("access") not in ACCESS:
            errors.append(f"source {source['id']}: role and access required")
        if source.get("access") == "unavailable" and not source.get("access_note"):
            errors.append(f"source {source['id']}: explain why it was not read")
    if errors:
        return errors
    for claim in record["evidence"]["claims"]:
        opened = [sources[ref["source_id"]]["access"] for ref in claim["source_refs"]]
        if "unavailable" in opened:
            errors.append(f"claim {claim['id']}: an unread source cannot support a claim")
        if claim["status"] == "matched" and not any(access in OPENED for access in opened):
            errors.append(f"claim {claim['id']}: matched requires a passage that was read")
    return errors


def load_readings(root: Path) -> dict[str, dict]:
    path = root / READINGS_PATH
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("version") != 1 or not isinstance(payload.get("readings"), list):
        raise ValueError("number readings: unsupported registry")
    readings = {}
    for record in payload["readings"]:
        errors = validate_reading(record)
        key = canonical_url(record.get("article_url") or "")
        if key in readings:
            errors.append("duplicate article")
        if errors:
            raise ValueError(f"number readings: {record.get('article_url')}: " + "; ".join(errors))
        readings[key] = record
    return readings


def primary_checked(record: dict) -> bool:
    return any(s["role"] == "primary" and s["access"] in OPENED for s in record["evidence"]["sources"])


def render_reading(record: dict) -> str:
    rows = "".join(f"<div><dt>{label}</dt><dd>{escape(record[key])}</dd></div>"
                   for key, label in FIELDS if record.get(key))
    sources = {source["id"]: source for source in record["evidence"]["sources"]}

    def link(source: dict) -> str:
        return (f'<a href="{escape(source["url"])}" target="_blank" rel="noopener noreferrer">'
                f'{escape(source["publisher"])}「{escape(source["title"])}」</a>')

    claims = "".join(
        f'<li>{escape(claim["statement"])}<br><small>{escape(BASIS_LABELS[claim["basis"]])}・'
        f'{escape(STATUS_LABELS[claim["status"]])}（{escape(claim["verification"]["checked_at"])}）　'
        + "、".join(f'{link(sources[ref["source_id"]])} {escape(ref["section"])}' for ref in claim["source_refs"])
        + "</small></li>" for claim in record["evidence"]["claims"])
    opened = "".join(
        f'<li>{ROLES[s["role"]]}　{link(s)}　{ACCESS[s["access"]]}'
        + (f'（{escape(s["access_note"])}）' if s.get("access_note") else "") + "</li>" for s in sources.values())
    return (f'<details class="number-reading"><summary>数字の読み方　{escape(record["question"])}</summary>'
            f'<dl>{rows}</dl><p>どの主張を何で確かめたか</p><ul>{claims}</ul>'
            f'<p>資料をどこまで読んだか</p><ul>{opened}</ul></details>')
