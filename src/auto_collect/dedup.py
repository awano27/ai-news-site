"""Merge matching URLs and high-confidence announcements, retaining other sources."""

from __future__ import annotations

import difflib
import re
import unicodedata
from functools import lru_cache
from typing import Dict, List, Tuple, Optional
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse

from .quality import valid_article_url
from .copy_quality import complete_sentence

TITLE_THRESHOLD = 0.85
SAME_DOMAIN_THRESHOLD = 0.78
CROSS_SECTION_TITLE_THRESHOLD = 0.78

_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "mc_cid", "mc_eid", "ref", "referrer", "ref_src",
    "igshid", "spm", "from", "_hsenc", "_hsmi",
}

_STOP_TOKENS = {
    # Common Japanese filler that appears in many headlines
    "について", "ました", "という", "として", "こと", "ため", "もの",
    "発表", "公開", "リリース", "ニュース", "提供", "登場", "新しい",
    "向け", "場合", "可能", "可能性", "対応", "対応中",
    # Generic English / brand-agnostic tech jargon
    "the", "and", "for", "from", "with", "that", "this", "into", "what",
    "ai", "llm", "api", "open", "model", "data",
}

_HF_QUANT_SUFFIX_RE = re.compile(
    r"[-._](GGUF|AWQ|GPTQ|EXL2|MLX|FP16|FP8|INT8|INT4|GPTQ-Int[48]|bnb[-_]?\w*)"
    r"(?:[-._]\S*)?$",
    re.IGNORECASE,
)


@lru_cache(maxsize=4096)
def canonical_url(url: str) -> str:
    if not url:
        return ""
    try:
        p = urlparse(url.strip())
    except Exception:
        return url.strip().lower()
    if not p.scheme:
        return url.strip().lower()
    netloc = p.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    path = p.path or "/"
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    query = urlencode(sorted((k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
                             if k.lower() not in _TRACKING_PARAMS and not k.lower().startswith("utm_")))
    if (p.scheme.lower() == "https" and netloc.endswith(":443")) or (p.scheme.lower() == "http" and netloc.endswith(":80")):
        netloc = netloc.rsplit(":", 1)[0]
    return urlunparse((p.scheme.lower(), netloc, path, "", query, ""))


@lru_cache(maxsize=4096)
def _norm_title(t: str) -> str:
    t = unicodedata.normalize("NFKC", t or "").casefold()
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"[\W_]+", " ", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip()


_ACTIONS = [(key, re.compile(pattern, re.I)) for key, pattern in [
    ("acquire", r"買収|acquir|acquisition|\bbuys\b"),
    ("price", r"価格|値上げ|値下げ|料金改定|pricing|price cut"),
    ("fund", r"資金調達|出資|調達ラウンド|funding|raises?\s+\$"),
    ("stop", r"終了|廃止|停止|中止|撤回|discontinu|shuts? down|cancel"),
    ("delay", r"延期|遅延|delay|postpone"),
    ("integrate", r"搭載|連携|統合|対応|に追加|で(?:も)?利用可能|integrat|adds? support|available (?:in|on)"),
    ("test", r"ベンチマーク|テスト|比較|検証|評価|benchmark|\btests?\b"),
    ("launch", r"公開|発表|発売|リリース|提供(?:を)?開始|introduc|launch|releas|announc|unveil"),
]]
_ENTITY = re.compile(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9]*(?:[-.][A-Za-z0-9]+)*")
_GENERIC = _STOP_TOKENS | {
    "a", "an", "new", "launches", "announces", "releases", "introducing", "its", "on", "in",
    "is", "to", "of", "at", "by", "or", "as", "s", "vs", "how", "now", "ai", "gpt", "beta",
    "preview", "available", "update", "release", "global", "pro", "max", "flash", "mini", "lite",
}
_VARIANT = re.compile(r"\b(?:pro|max|flash|mini|lite|ultra|nano|turbo|plus)\b", re.I | re.ASCII)
_TOPICS = [re.compile(rx, re.I) for rx in (
    r"音声|音響|\b(?:voice|audio)\b", r"画像|\bimage\b", r"動画|映像|\bvideo\b",
    r"画像編集|動画編集|\bediting\b", r"検索|\bsearch\b", r"翻訳|translat",
    r"記憶|メモリ|\bmemory\b", r"コーディング|コード生成|\bcoding\b",
    r"日本(?:向け|語|で|国内)|\bjapan(?:ese)?\b", r"米国|アメリカ|\bU\.?S\.?\b",
    r"欧州|\bEU\b", r"英国|\bUK\b", r"中国|\bChina\b",
)]


@lru_cache(maxsize=4096)
def _topics(title: str):
    return frozenset(i for i, pattern in enumerate(_TOPICS) if pattern.search(title))


@lru_cache(maxsize=4096)
def story_signals(title: str):
    """Names without an action are insufficient evidence of the same announcement."""
    title = unicodedata.normalize("NFKC", title).replace("‑", "-").replace("‐", "-")
    action = next((kind for kind, pattern in _ACTIONS if pattern.search(title)), "")
    names = {s.lower() for s in _ENTITY.findall(title)
             if s.lower() not in _GENERIC and (not s.islower() or any(c.isdigit() for c in s))}
    ids = {w for w in names if any(c.isdigit() for c in w)}
    versions = set(re.findall(r"\d+(?:\.\d+)+|(?<=[A-Za-z] )\d+", title)) | {s.lower() for s in _VARIANT.findall(title)}
    return action, frozenset(names), frozenset(ids), frozenset(versions)


def _url(item: dict) -> str:
    return item.get("url") or (item.get("links") or {}).get("official") or ""


def event_signals(row: dict):
    title = row.get("title") or row.get("name") or ""
    action, names, ids, variants = story_signals(title)
    if not action and ids:
        sentence = complete_sentence(row.get("summary") or row.get("blurb") or "")
        verb, actors, refs, versions = story_signals(sentence)
        if verb and refs == ids and versions == variants:
            return verb, names | actors, ids, variants
    return action, names, ids, variants


_RELEASE_ACTIONS = {"launch", "integrate", "stop", "delay"}
_RELEASE_END = re.compile(
    r"(?:プレビュー|ベータ|正式版?|一般|先行|限定|試験)?"
    r"(?:発表|公開|提供|発売|登場|リリース|搭載|統合|対応|追加|プレビュー|ベータ|開始|延期|中止|撤回|終了|廃止|停止)"
    r"(?:を?(?:開始|延期|中止|終了|予定|計画))?(?:(?:し|され)(?:た|ました))?(?=$|[\s、。])")
_EN_RELEASE_WORDS = {
    "a", "an", "the", "and", "for", "from", "in", "on", "of", "to", "its", "with", "new", "now",
    "introduces", "introducing", "unveils", "launch", "launches", "launched", "announces", "announced",
    "release", "releases", "released", "adds", "support", "feature", "features", "available", "availability",
    "general", "public", "preview", "beta", "officially",
}


@lru_cache(maxsize=4096)
def _feature_terms(text: str) -> tuple[str, ...]:
    """Keep what was released after factoring out the names and rollout wording."""
    text = unicodedata.normalize("NFKC", text).replace("‐", "-")
    # Strip the rollout phrase, not a word inside the object (e.g. ファイル公開機能).
    text = _RELEASE_END.split(text, maxsplit=1)[0].replace("新しい", "").replace("新たに", "")
    terms = []
    for word in re.findall(r"[一-鿿ぁ-ゖァ-ヺー]+|[A-Za-z][A-Za-z0-9]*(?:[-.][A-Za-z0-9]+)*", text):
        if word.isascii():
            # The ordinary entity/version checks handle names and model IDs.
            if word.lower() in _EN_RELEASE_WORDS or (not word.islower() and word not in {"API", "SDK", "CLI"}):
                continue
        else:
            word = word.strip("はがのをでにと").removesuffix("機能").removesuffix("の")
            if not word:
                continue
        terms.append(word.casefold())
    return tuple(terms)


def same_release_subject(left: dict, right: dict) -> bool:
    """A shared vendor and product do not identify the feature being rolled out."""
    def subject(row):
        title = row.get("title") or row.get("name") or ""
        action, names, ids, _ = story_signals(title)
        terms = _feature_terms(title)
        if not action and ids and event_signals(row)[0]:
            # As in event_signals, use the sentence that actually announces this model.
            return _feature_terms(complete_sentence(row.get("summary") or row.get("blurb") or ""))
        if not terms and names:
            sentence = complete_sentence(row.get("summary") or row.get("blurb")
                                         or row.get("description") or row.get("tagline") or "")
            verb, actors, _, _ = story_signals(sentence)
            if verb in _RELEASE_ACTIONS and names <= actors:
                # In "映像を扱うModel-1を発表", the object is Model-1 itself.
                # In "Model-1の会議要約を発表", the feature follows the model name.
                for ref in _ENTITY.finditer(sentence):
                    if ref[0].casefold() in names and sentence.startswith("を", ref.end()):
                        if not _feature_terms(sentence[ref.end():]):
                            return ()
                return _feature_terms(sentence)
        return terms

    return subject(left) == subject(right)


def same_story(left: dict, right: dict, *, threshold: float = CROSS_SECTION_TITLE_THRESHOLD) -> bool:
    """Conservative cross-language match. Do not conflate two releases or an integration."""
    url = canonical_url(_url(left))
    if url and url == canonical_url(_url(right)):
        return True
    events = [(r.get("reviewed_summary") or {}).get("event") for r in (left, right)]
    if all(events):
        return events[0] == events[1]
    identity = (left.get("editorial") or {}).get("story_id")
    if identity and identity == (right.get("editorial") or {}).get("story_id"):
        return True
    ta, tb = (r.get("title") or r.get("name") or "" for r in (left, right))
    if not ta or not tb:
        return False
    a, b = _norm_title(ta), _norm_title(tb)
    if a and a == b:
        if story_signals(ta)[0] in _RELEASE_ACTIONS:
            return same_release_subject(left, right)
        return True
    original = (left.get("copy_check") or {}).get("title_hash")
    if original and original == (right.get("copy_check") or {}).get("title_hash"):
        return True  # Same source headline translated differently.
    act, names, ids, variants = event_signals(left)
    other, theirs, other_ids, other_variants = event_signals(right)
    if (act and other and act != other) or ids != other_ids or variants != other_variants:
        return False
    if names and theirs and not names.intersection(theirs):
        return False
    if _topics(ta) != _topics(tb) and (not ids or (_topics(ta) and _topics(tb))):
        return False
    # Apply this veto before *both* the entity shortcut and fuzzy matching.
    if (act in _RELEASE_ACTIONS or other in _RELEASE_ACTIONS) and not same_release_subject(left, right):
        return False
    if act and act == other:
        if act == "acquire" and len(names & theirs) >= 2:
            return True
        if (act in _RELEASE_ACTIONS and names == theirs
                and (ids or len(names) >= 2) and re.findall(r"\d+", a) == re.findall(r"\d+", b)):
            return True
    # Short numbered or templated headlines are too easy to conflate.
    if (min(len(a), len(b)) < 12 or re.findall(r"\d+", a) != re.findall(r"\d+", b)
            or (names and theirs and names != theirs)):
        return False
    return difflib.SequenceMatcher(None, a, b).ratio() >= threshold


def merge_sources(winner: dict, other: dict) -> dict:
    """Keep the original link as published, even when matching a normalized variant."""
    record = dict(winner)
    seen = {canonical_url(_url(winner))}
    sources = []
    for item in (winner, other):
        entries = list(item.get("related_sources") or (item.get("editorial") or {}).get("related_sources") or [])
        if item is other:
            entries.insert(0, {"url": _url(item), "source": item.get("rss_source") or item.get("source", "")})
        for ref in entries:
            url = ref.get("url")
            if not valid_article_url(url) or canonical_url(url) in seen:
                continue
            seen.add(canonical_url(url))
            name = ref.get("source")
            sources.append({"url": url, "source": name if isinstance(name, str) and name else _domain_of(url)})
    if sources:
        record["related_sources"] = sources
        if record.get("editorial"):
            record["editorial"] = {**record["editorial"], "related_sources": sources}
    return record


def _score_for_priority(article: Dict) -> Tuple[int, int, int]:
    """Sort key that picks the best representative within a cluster."""
    score = int(article.get("score", 0) or 0)
    src_rank = -int(article.get("source_rank", 99) or 99)  # smaller = better
    desc_len = len(article.get("description", "") or article.get("tagline", "") or "")
    return (score, src_rank, desc_len)


def _domain_of(url: str) -> str:
    if not url:
        return ""
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return ""
    return host[4:] if host.startswith("www.") else host


def huggingface_model_key(url: str) -> str:
    """Collapse HuggingFace base model + community quantizations into one key.

    Examples:
        Qwen/Qwen3.6-35B-A3B           -> qwen3.6-35b-a3b
        unsloth/Qwen3.6-35B-A3B-GGUF   -> qwen3.6-35b-a3b
        bartowski/Qwen3.6-35B-A3B-AWQ  -> qwen3.6-35b-a3b
        Qwen/Qwen3.6-35B-A3B-Instruct  -> qwen3.6-35b-a3b-instruct  (kept distinct)
    """
    if not url or "huggingface.co/" not in url:
        return ""
    try:
        path = urlparse(url).path.strip("/")
    except Exception:
        return ""
    parts = path.split("/")
    if len(parts) < 2:
        return ""
    repo = parts[1]
    repo = _HF_QUANT_SUFFIX_RE.sub("", repo)
    return repo.lower()


def deduplicate(
    articles: List[Dict],
    title_threshold: float = TITLE_THRESHOLD,
    same_domain_threshold: float = SAME_DOMAIN_THRESHOLD,
) -> List[Dict]:
    """Return articles with duplicates collapsed.

    Order of input is preserved among survivors (the kept article keeps the
    position of the first one encountered in its cluster). `merged_from` on
    each survivor lists the sources of the duplicates that were dropped.

    Title fuzzy match uses `same_domain_threshold` (default 0.78) when the
    two articles share a hostname, and `title_threshold` (default 0.85)
    otherwise. The relaxed same-domain threshold catches feed-burst
    duplicates where one outlet republishes the same story with a slightly
    edited headline.
    """
    if not articles:
        return []

    seen_urls: Dict[str, int] = {}      # canonical url -> index in `survivors`
    survivors: List[Dict] = []

    for article in articles:
        a_url = article.get("links", {}).get("official", "") or article.get("url", "")
        canon = canonical_url(a_url)
        a_domain = _domain_of(a_url)
        idx = None

        if canon and canon in seen_urls:
            idx = seen_urls[canon]
        else:
            # Title fuzzy match against existing survivors
            title_norm = _norm_title(article.get("name", ""))
            if title_norm:
                for i, s in enumerate(survivors):
                    s_norm = _norm_title(s.get("name", ""))
                    if not s_norm:
                        continue
                    s_url = s.get("links", {}).get("official", "") or s.get("url", "")
                    threshold = (
                        same_domain_threshold
                        if a_domain and a_domain == _domain_of(s_url)
                        else title_threshold
                    )
                    if same_story(article, s, threshold=threshold):
                        idx = i
                        break

        if idx is None:
            new_idx = len(survivors)
            survivors.append(dict(article))
            if canon:
                seen_urls[canon] = new_idx
            continue

        # Merge into existing survivor; pick the better representative.
        existing = survivors[idx]
        better = max(existing, article, key=_score_for_priority)
        loser = existing if better is article else article
        merged_sources = list(dict.fromkeys(better.get("merged_from", []) + loser.get("merged_from", [])))
        loser_src = loser.get("rss_source") or loser.get("source") or ""
        if loser_src and loser_src not in merged_sources:
            merged_sources.append(loser_src)
        new_record = merge_sources(better, loser)
        new_record["merged_from"] = merged_sources
        survivors[idx] = new_record
        if canon:
            seen_urls[canon] = idx

    return survivors


def dedup_across_sections(
    *,
    headlines: Optional[List[Dict]] = None,
    funding: Optional[List[Dict]] = None,
    models: Optional[List[Dict]] = None,
    github: Optional[List[Dict]] = None,
) -> Tuple[List[Dict], List[Dict], List[Dict], List[Dict]]:
    """Post-LLM cross-section dedup. Section priority: headlines > funding > models > github.

    Catches three cases the in-section dedup cannot:
      1. Canonical-URL match across sections (Bloomberg story landing in
         both `headlines` and `funding`).
      2. Same event reported by different outlets, with consistent product versions.
      3. HuggingFace base model + community quantizations
         (Qwen/Qwen3-X + unsloth/Qwen3-X-GGUF -> drop the latter).

    Returns the four lists in the same order: (headlines, funding, models, github).
    Order within each section is preserved.
    """
    sections = [
        ("headlines", headlines or []),
        ("funding", funding or []),
        ("models", models or []),
        ("github", github or []),
    ]

    # Fuzzy title and event matching only apply to journalistic sections —
    # `models` (HuggingFace) and `github` use machine-generated titles like
    # "Qwen/Qwen3.6-27B" or "f/prompts.chat" where token overlap with a
    # related model (e.g. Qwen 35B) creates false positives. They are
    # deduped purely via canonical URL + HF base-model key.
    TITLE_DEDUP_SECTIONS = {"headlines", "funding"}

    seen_urls: Dict[str, Tuple[str, int]] = {}  # canonical URL -> representative
    seen_hf: Dict[str, str] = {}        # hf_model_key -> section name
    stories: List[Tuple[str, int]] = []

    out: Dict[str, List[Dict]] = {name: [] for name, _ in sections}

    for sec_name, items in sections:
        title_dedup_active = sec_name in TITLE_DEDUP_SECTIONS
        for item in items:
            if not item:
                continue
            url = item.get("url", "") or ""
            cu = canonical_url(url)
            hk = huggingface_model_key(url)
            title = item.get("title") or item.get("name") or ""

            # Layer A: canonical URL across sections
            if cu and cu in seen_urls:
                key, n = seen_urls[cu]
                prior = out[key][n]
                if (prior.get("processing_status") in {"fallback", "unverified"}
                        and item.get("processing_status") not in {"fallback", "unverified"}):
                    out[key][n] = merge_sources(item, prior)
                continue

            # Layer B: HuggingFace base/quant collapse
            if hk and hk in seen_hf:
                continue

            # Preserve every inherited URL. An invalid response must never
            # displace a publishable article from another source.
            if title_dedup_active and title:
                match = next(((key, n) for key, n in stories if same_story(item, out[key][n])
                              and not (item.get("summary_model") and out[key][n].get("summary_model"))
                              and item.get("processing_status") != "fallback"
                              and out[key][n].get("processing_status") != "fallback"), None)
                if match:
                    key, n = match
                    first = out[key][n]
                    if item.get("summary_model"):
                        first, item = item, first
                    out[key][n] = merge_sources(first, item)
                    if cu:
                        seen_urls[cu] = (key, n)
                    continue

            out[sec_name].append(item)
            if cu:
                seen_urls[cu] = (sec_name, len(out[sec_name]) - 1)
            if hk:
                seen_hf[hk] = sec_name
            if title_dedup_active and title:
                stories.append((sec_name, len(out[sec_name]) - 1))

    return out["headlines"], out["funding"], out["models"], out["github"]
