"""Select news from grounded copy. No network, model calls or reader tracking."""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from .claim_evidence import article_fingerprint
from .copy_quality import fingerprint, source_kind, text_issues
from .dedup import canonical_url, merge_sources, same_release_subject, same_story, story_signals
from .quality import article_source, is_japanese, is_japanese_summary, narrative_title, valid_article_url
from .reviewed_summaries import INDIRECT_REVIEWS, apply_reviewed_summary, load_reviewed_summaries, normalize_source_url

LOOKBACK = 7
# GitHubTrendingCollector lists repositories up to this age, so each appears once.
REPOSITORY_LOOKBACK = 30
STATUS_LABELS = {"new": "新規", "followup": "続報", "repeat": "再掲", "related": "同日の関連記事", "unknown": ""}
_DISCLOSURE = re.compile(
    r"(?:【|\[)(?:広告|PR|提供記事|Sponsored(?: Content)?)(?:】|\])"
    r"|(?:％|%)オフ.{0,80}キャンペーン|タイアップ記事|協賛記事"
    r"|^(?:Sponsored(?: Content| Post)?|PR|広告)\s*[:：|｜]", re.I)
PRIMARY = ("openai.com", "anthropic.com", "deepmind.google", "blog.google", "research.google",
           "microsoft.com", "nvidia.com", "ai.meta.com", "mistral.ai", "arxiv.org",
           # The github.blog feeds link to blog.github.com.
           "github.blog", "blog.github.com", "sakana.ai")
_MEDIA = ("itmedia.co.jp", "technologyreview.com", "theverge.com", "techcrunch.com", "gigazine.net",
          "reuters.com", "wired.com", "nikkei.com", "impress.co.jp", "zdnet.com", "ascii.jp",
          "the-decoder.com", "arstechnica.com", "publickey1.jp")
_CATEGORIES = [
    ("Business", r"買収|調達|出資|売上|訴訟|広告|法案|政府|規制|雇用|退社|退任|提携|投資|著作権|経営"),
    ("Hardware", r"半導体|チップ|GPU|CPU|データセンター|ロボット|プロセッサ"),
    ("Research", r"研究|論文|ベンチマーク|実験結果|手法|数学|解法|学会|検証結果"),
    ("Product", r"アプリ|プラグイン|拡張機能|CLI|SDK|API|Copilot|開発ツール|ブラウザ|OS向け|エディタ"),
    ("AI Model", r"モデル|LLM|学習済み|重みを公開|GPT-|Claude |Gemini |Mistral "),
]
_IMPACT = re.compile(r"利用料|従量|料金|価格|提供終了|廃止|移行|契約|上限|規約|商用|ライセンス|"
                     r"プライバシー|個人情報|設定|共有|認証|脆弱性|セキュリティ|API|SDK|CLI|運用|開発者|"
                     r"連携|互換|ワークフロー|デプロイ|データ保護|業務|コードレビュー|プルリクエスト|参考文献|"
                     r"導入|ローカル|開発支援|問い合わせ|振り分け|課題設定")
_CHANGE = re.compile(r"発表|提供|追加|改善|変更|改定|公開|発売|停止|廃止|撤回|解決|リリース|配布|開始|終了|"
                     r"延期|利用可能|使える|対応|導入|開発(?!者|元|環境|チーム|会社)|並列実行|移行|買収|出資|調達|規制|"
                     r"報告|(?:実測値|効果|性能|結果|方針)を示し|比較|実証|披露|退社|提案|訴え|提訴|機能拡張|使い分け|指摘し|"
                     r"[\d万億千]+(?:件|人|社|本|％|%)と推計")
_OPEN_QUESTION = re.compile(
    r"(?:使える|選べる|利用できる|利用可能|提供できる|公開できる)(?:の)?か(?=どうか|[はをがや、？?。]|$)"
    r"|(?:無料|無償)(?:での提供|化)を(?=検討|考察)")
_ACCESS = re.compile(r"利用可能|使える|選べる|提供開始|一般公開|配布|入手可能|オープンソース|早期アクセス|"
                     r"提供(?:し始め|を始め)|順次(?:導入|展開|提供)|利用を開始|オープンウェイト|"
                     r"プレビュー|試せる|無[料償]|従量課金|利用でき|先行提供|ダウンロード|対応環境|初期設定|対象プラン|"
                     r"試験提供|限定提供|提供を開始|利用申請|ベータ版|非商用|ライセンス|(?:重み|コード)を公開")
_JAPAN = re.compile(r"日本(?:語|国内|企業|向け|で|の|法人|市場|は(?:未|対象外)|を除く)|国内(?:向け|企業|で|の法人)|東京|[0-9]円")
_TRANSITIONS = [
    (r"プレビュー|限定公開|先行提供|ベータ", r"一般公開|一般提供(?:を)?開始|正式版を公開", "限定・試験提供", "一般提供"),
    (r"提供予定|公開予定|計画中|導入予定", r"提供を開始|公開|導入を開始", "予定", "提供開始"),
    (r"提供予定|公開予定|開始予定|計画", r"中止を発表|撤回|中止", "計画", "中止"),
    (r"提供予定|公開予定|開始予定|計画", r"延期を発表|延期", "予定", "延期"),
]
_PENDING = re.compile(r"かもしれ|可能性|予定|見通し|未定|検討|目指|方針|計画|予告|意向|"
                      r"せず|しない|しなかった|していな|していません|されていな|されていません|"
                      r"しません|できず|見送|取り消|というわけでは|との噂|未確認|[?？]")


def _match_domain(host: str, domains) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def primary_source(url: str) -> bool:
    return valid_article_url(url) and _match_domain(urlsplit(url).hostname or "", PRIMARY)


def _publisher(row: dict) -> str:
    """Keep a publisher's different desks together in placement and history."""
    url = row.get("url", "")
    host = urlsplit(url).hostname if valid_article_url(url) else ""
    for domain in PRIMARY + _MEDIA:
        if host and (host == domain or host.endswith("." + domain)):
            return domain
    return (row.get("source") or host or "").casefold()


def _story_urls(item: dict):
    yield item.get("url")
    for ref in item.get("related_sources") or (item.get("editorial") or {}).get("related_sources") or []:
        if isinstance(ref, dict):
            yield ref.get("url")


@dataclass
class History:
    days: int
    by_url: dict
    by_title: dict
    by_entity: dict
    # Listings have no story to follow, so they stay out of by_url and only
    # answer whether a repository was shown recently.
    repositories: set = field(default_factory=set)

    def published(self, row: dict) -> bool:
        """Whether a recent edition carried this collected row or a source merged into it."""
        urls = [row.get("url") or (row.get("links") or {}).get("official"),
                *(ref["url"] for ref in row.get("related_sources") or [])]
        keys = {canonical_url(url) for url in urls if url}
        return any(key in self.by_url or key in self.repositories for key in keys)


def load_history(root: Path, today: date) -> History:
    """Only preceding editions count. A gap cannot manufacture a NEW badge."""
    history = History(0, {}, {}, defaultdict(list))
    for back in range(1, REPOSITORY_LOOKBACK + 1):
        stamp = (today - timedelta(days=back)).isoformat()
        path = root / "public-pages/news/daily" / f"{stamp}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("date") != stamp or not isinstance(data.get("items"), list):
            continue
        history.days += back <= LOOKBACK
        for item in data["items"]:
            if not isinstance(item, dict) or item.get("type") == "x":
                continue
            if article_source(item) == "GitHub Trending" and valid_article_url(item.get("url")):
                history.repositories.add(canonical_url(item["url"]))
            if back > LOOKBACK or not narrative_title(item):
                continue
            if not valid_article_url(item.get("url")) or not isinstance(item.get("title"), str):
                continue
            entry = (stamp, item)
            for url in _story_urls(item):
                if valid_article_url(url):
                    history.by_url.setdefault(canonical_url(url), entry)
            for key in _title_keys(item):
                history.by_title.setdefault(key, entry)
            for name in story_signals(item["title"])[1]:
                history.by_entity[name].append(entry)
    return history


def _title_keys(row):
    event = (row.get("reviewed_summary") or {}).get("event")
    if event:
        yield "event:" + event
    for digest in ((row.get("copy_check") or {}).get("title_hash"), (row.get("editorial") or {}).get("story_id")):
        if digest:
            yield digest
    title = row.get("title", "")
    if len(title) >= 12:
        yield fingerprint(title)


def _text(row):
    return " ".join(str(row.get(k) or "") for k in ("title", "summary"))


def _delta(old, row):
    # A recorded previous_event with an explicit delta is handled in _enrich.
    if (old.get("reviewed_summary") or {}).get("event") and (row.get("reviewed_summary") or {}).get("event"):
        return ""
    if (not (row.get("copy_check") or row.get("reviewed_summary"))
            or (row.get("copy_check") or {}).get("issues")):
        return ""
    before, after = _text(old), _text(row)
    if _PENDING.search(after):
        return ""
    _, names, ids, variants = story_signals(row["title"])
    _, previous, prev_ids, versions = story_signals(old["title"])
    if (ids != prev_ids or versions != variants or names != previous
            or not (ids or len(names) >= 2) or not same_release_subject(old, row)):
        return ""
    for prior, change, old_label, new_label in _TRANSITIONS:
        completed = rf"(?:{change})(?:し|され)(?:た|ました)(?:。|$)"
        if re.search(prior, before) and not re.search(completed, before) and re.search(completed, row.get("summary", "")):
            if "プレビュー" in before and "一般公開" in after:
                return "プレビューから一般公開に変わりました。"
            return f"{old_label}から{new_label}に変わりました。"
    return ""


def _previous(row: dict, history: History):
    review = row.get("reviewed_summary") or {}
    # A reviewed event identifies a specific release, not merely a product.
    if review.get("event"):
        known = history.by_title.get("event:" + review["event"])
        if known:
            return known
        if review.get("previous_event"):
            prior = history.by_title.get("event:" + review["previous_event"])
            if prior:
                return prior
    matches = [history.by_url.get(canonical_url(url)) for url in _story_urls(row) if valid_article_url(url)]
    for key in _title_keys(row):
        prior = history.by_title.get(key)
        if prior and same_story(prior[1], row):
            matches.append(prior)
    _, names, _, _ = story_signals(row["title"])
    for name in sorted(names):
        for pair in history.by_entity.get(name, []):
            _, old = pair
            if same_story(old, row) or _delta(old, row):
                matches.append(pair)
    return max(filter(None, matches), key=lambda pair: pair[0], default=None)


def _category(row: dict) -> str:
    for text in (row["title"], row.get("summary", "")):
        for category, rx in _CATEGORIES:
            if re.search(rx, text, re.I):
                return category
    # Avoid assigning every editorial, news roundup and opinion piece to models.
    raw = row.get("category_raw") or row.get("category") or "その他"
    return "その他" if raw == "AI Model" else raw


def _advice(text: str) -> tuple[str, str]:
    """Only questions for a matched task. No assumptions of access or test results."""
    for pattern, audience, question in [
        (r"広告|個人情報|プライバシー", "業務データの取り扱いを決めるIT担当者", "設定を変更した後も、すでに共有した情報が利用されるかを確認してください。"),
        (r"提供終了|廃止|移行期限", "既存の連携を保守する開発者", "使っているバージョンと移行期限を突き合わせ、切り戻し手順を確認してください。"),
        (r"従量|月額|料金|価格改定", "導入費用を見積もるPM・IT担当者", "自社の利用件数で月額を試算し、上限を設定できるか確認してください。"),
        (r"ライセンス|商用", "製品への組み込みを検討する開発者", "商用利用と再配布の条件を分けて確認してください。"),
        (r"API|SDK", "サービスを組み込む開発者", "既存のリクエストで応答形式とエラー処理が変わらないか、検証環境で確認してください。"),
        (r"ベンチマーク|精度|評価指標", "モデルを選定する開発者", "比較相手と測定条件をそろえ、自社の入力例でも差が出るか確認してください。"),
    ]:
        if re.search(pattern, text):
            return audience, question
    return "", ""


def _criteria(row: dict, status: str, host: str, reviewed: dict) -> dict:
    """One point per observable criterion. Equal weights, no outlet or model bonus."""
    copy = _text(row) + " " + reviewed.get("conditions", "")
    # A proposal to investigate whether something can be used isn't a
    # product change or an available feature. Keep separate concrete clauses.
    statements = _OPEN_QUESTION.sub("", copy.strip())
    return {
        "業務や開発への具体的な影響": bool(_IMPACT.search(copy)),
        "直近7日で初出または変更あり": status in {"new", "followup"},
        "発表元・論文または出典を特定できる報道": _match_domain(host, PRIMARY + _MEDIA),
        "変更や発表の内容が具体的": bool(_CHANGE.search(statements)),
        "利用できる範囲や条件に言及": bool(_ACCESS.search(statements)),
        "日本語対応・国内利用への言及": bool(_JAPAN.search(copy)),
    }


def _enrich(item: dict, history: History, registry: dict) -> dict:
    row = apply_reviewed_summary(item, registry)
    url = row.get("url", "")
    record = registry.get(normalize_source_url(url), {}) if row.get("reviewed_summary") else {}
    host = urlsplit(url).hostname if valid_article_url(url) else ""
    title, copy = row["title"], _text(row)
    previous = _previous(row, history)
    story_id = fingerprint(canonical_url(url) or title)[:20]
    status, stamp, delta = ("new" if history.days == LOOKBACK else "unknown"), "", ""
    if previous:
        stamp, previous_item = previous
        story_id = ((previous_item.get("editorial") or {}).get("story_id")
                    or fingerprint(canonical_url(previous_item["url"]))[:20])
        delta = _delta(previous_item, row)
        status = "followup" if delta else "repeat"
    if record.get("event"):
        story_id = fingerprint("event:" + record["event"])[:20]
        if previous:
            prior_event = (previous_item.get("reviewed_summary") or {}).get("event")
            if prior_event == record["event"]:
                status, delta = "repeat", ""
            elif record.get("previous_event") and prior_event == record["previous_event"]:
                status, delta = "followup", record["delta"]
    # A publisher can reissue old copy at a new URL outside our lookback.
    # Only use this designation after the reviewed copy has matched the input.
    if record.get("kind") == "過去記事の再掲載":
        status, delta = "repeat", ""
    if record.get("verification_url"):
        row = merge_sources(row, {"url": record["verification_url"], "source": "照合に使った資料"})
    check = row.get("copy_check") or {}
    if record:
        check = {**check, "scope": record["review_method"], "reviewed_at": record["reviewed_at"],
                 "corrections": sorted(set(check.get("corrections", []) + check.get("issues", []))), "issues": []}
        row["copy_check"] = check
    issues = text_issues(title, headline=True) + text_issues(row.get("summary", ""))
    if check.get("issues") or row.get("integrity_status") == "pending_fact_check":
        issues.append("source_check")
    if not (record or (check.get("scope") == "feed_excerpt" and check.get("source_hash"))):
        issues.append("no_source_check")
    if check.get("scope") in INDIRECT_REVIEWS:
        # Indirect coverage can fix the archive, but cannot qualify a lead.
        issues.append("indirect_source")
    # The public basic edition omits the untranslated headline. Keep the
    # disclosure with its source fingerprint through an extended edition.
    if _DISCLOSURE.search(str(row.get("title_en") or "").strip()):
        row["copy_check"] = check = {**check, "sponsored": True}
    if record.get("promotion_hold"):
        issues.append(record["promotion_hold"])
    elif check.get("sponsored") or _DISCLOSURE.search(copy + " " + record.get("kind", "")):
        issues.append("sponsored")
    if (not host or not row.get("source") or not narrative_title(row) or row.get("type") == "x"
            or not is_japanese(title) or not is_japanese_summary(row.get("summary"))
            or row.get("processing_status") in ("unverified", "fallback")):
        issues.append("ineligible_source")
    if row.get("integrity_warning") and not record:
        issues.append("integrity_warning")
    criteria = _criteria(row, status, host or "", record)
    model_score = (row.get("editorial") or {}).get("model_score", row.get("score"))
    score = round(100 * sum(criteria.values()) / len(criteria))
    audience, question = _advice(copy)
    kind = record.get("kind") or row.get("kind") or (row.get("editorial") or {}).get("kind") or source_kind(copy, copy)
    if primary_source(url) and re.search(r"自社|向上|上回|削減|達成|高速|を実現|短縮", copy) and kind in ("報道・解説", "発表"):
        kind = "発表元の主張"
    editorial = {
        "story_id": story_id, "status": status, "previous_date": stamp, "delta": delta,
        "kind": kind, "eligible": not issues and status != "repeat",
        "issues": list(dict.fromkeys(issues)), "criteria": criteria,
        "score": score, "model_score": model_score, "reasons": [k for k, v in criteria.items() if v],
        "audience": record.get("impact", audience), "conditions": record.get("conditions", ""),
        "check": record.get("check", question),
        "related_sources": row.get("related_sources") or (row.get("editorial") or {}).get("related_sources") or [],
        "copy_hash": article_fingerprint(row),
    }
    category = record.get("category") or _category(row)
    row.update(editorial=editorial, score=score, category=category, category_raw=category)
    return row


def _reserve_promotion(row: dict, occupied: set[str]) -> None:
    """Use the homepage's display keys without merging distinct events."""
    e = row["editorial"]
    if not e["eligible"]:
        return
    title = unicodedata.normalize("NFKC", row["title"]).lower()
    keys = {"title:" + re.sub(r"[\s、。「」『』“”\"'，,]+", "", title), "story:" + e["story_id"]}
    keys.update(url for source in [row, *e["related_sources"]]
                if (url := canonical_url(source.get("url", ""))))
    if not occupied.isdisjoint(keys):
        e.update(eligible=False, issues=[*e["issues"], "promotion_overlap"])
    else:
        occupied.update(keys)


def curate(items: list[dict], history: History, registry=None, *, occupied: set[str] | None = None) -> list[dict]:
    """Order by evidence first. Use a new outlet for each lead when possible."""
    registry = load_reviewed_summaries() if registry is None else registry
    rows = [_enrich(row, history, registry) for row in items]
    # Large feeds should not win every tie simply because their domain sorts
    # first. Count each archive URL once, excluding links to other coverage.
    exposure = Counter(_publisher(item)
                       for key, (_, item) in history.by_url.items()
                       if key == canonical_url(item["url"]))
    rows.sort(key=lambda r: (not r["editorial"]["eligible"], -r["score"],
                            not bool(r["editorial"]["check"]), exposure[_publisher(r)],
                            canonical_url(r.get("url"))))
    unique, by_id = [], {}
    # The extended report must retain the basic edition's URL. Pick that
    # representative before grouping its other coverage, even if an added
    # account scores higher. This order is for identity, not headline rank.
    for row in sorted(rows, key=lambda r: (not r["editorial"]["eligible"], not r.get("summary_model"))):
        # Keep the inventory of inherited and archived URLs. The digest and
        # the homepage share one representative and links to its other sources.
        e = row["editorial"]
        match = by_id.get(e["story_id"])
        if not match and row.get("summary_model"):
            match = next((r for r in unique if r.get("summary_model") and same_story(r, row)), None)
        if match:
            match.update(merge_sources(match, row))
            e.update(eligible=False, issues=e["issues"] + ["same_day_duplicate"],
                     status="repeat" if e["previous_date"] else "related",
                     story_id=match["editorial"]["story_id"], delta="")
            e["criteria"] = _criteria(row, e["status"], urlsplit(row["url"]).hostname or "",
                                      registry.get(normalize_source_url(row["url"]), {}) if row.get("reviewed_summary") else {})
            e["reasons"] = [reason for reason, met in e["criteria"].items() if met]
            e["score"] = row["score"] = round(100 * len(e["reasons"]) / len(e["criteria"]))
            continue
        unique.append(row)
        by_id[e["story_id"]] = row
    # Distinct features can receive an identical generic headline. Preserve
    # both in the archive, but only offer one such title to the homepage.
    if occupied is None:
        occupied = set()
    for row in rows:
        _reserve_promotion(row, occupied)
    leads, rest, used = [], [], set()
    for row in rows:
        outlet = _publisher(row)
        if (row["editorial"]["eligible"] and len(leads) < 3 and outlet not in used
                and (not rest or not rest[0]["editorial"]["eligible"] or row["score"] >= rest[0]["score"])):
            used.add(outlet)
            leads.append(row)
        else:
            rest.append(row)
    placed = sorted(leads + rest, key=lambda r: not r["editorial"]["eligible"])
    # Keep a second publication in the three leads if another one has a
    # concrete, relevant change. This affects placement, never the score.
    if len(placed) > 3 and len({_publisher(r) for r in placed[:3]}) == 1:
        other = next((n for n,r in enumerate(placed[3:], 3) if r["editorial"]["eligible"]
                      and _publisher(r) != _publisher(placed[0])
                      and r["editorial"]["criteria"]["業務や開発への具体的な影響"]
                      and r["editorial"]["criteria"]["変更や発表の内容が具体的"]), None)
        if other is not None:
            placed.insert(2, placed.pop(other))
    return placed


def select_report(articles: list[dict], limit: int) -> list[dict]:
    """Protect the morning URLs but retain the editorial order for the display."""
    protected = {row["url"] for row in articles if row.get("summary_model")}
    if len(protected) > limit:
        raise ValueError("More inherited headlines than report slots")
    extra = [row["url"] for row in articles if row["url"] not in protected][:limit - len(protected)]
    selected = protected.union(extra)
    return [row for row in articles if row["url"] in selected]


def can_feature(row: dict, *, require_editorial: bool = False) -> bool:
    if (row.get("integrity_status") == "pending_fact_check" or (row.get("copy_check") or {}).get("issues")
            or (row.get("copy_check") or {}).get("scope") in INDIRECT_REVIEWS
            or (row.get("reviewed_summary") or {}).get("review_method") in INDIRECT_REVIEWS
            or (row.get("copy_check") or {}).get("sponsored")
            or row.get("processing_status") in {"fallback", "unverified"}):
        return False
    metadata = row.get("editorial")
    if metadata is None:
        return not require_editorial
    return bool(isinstance(metadata, dict) and metadata.get("eligible") is True
                and metadata.get("status") in ("new", "followup", "unknown")
                and (metadata.get("status") != "followup" or metadata.get("delta"))
                and not metadata.get("issues")
                and metadata.get("copy_hash") == article_fingerprint(row)
                and valid_article_url(row.get("url")))
