"""Add marked notes to finished editions without re-rendering their articles."""
from __future__ import annotations

import re
from html import unescape

from .dedup import canonical_url
from .story_threads import ANCHOR_PREFIX, story_anchor

STYLESHEET = "/assets/css/news-notes.css"
_NOTE = re.compile(r"[ \t]*<!-- news-note:start -->.*?<!-- news-note:end -->\r?\n", re.S)
_ANCHOR = re.compile(rf' id="{ANCHOR_PREFIX}[0-9a-f]{{12}}"')
_CARD = re.compile(r'<article class="card[^>]*>.*?</article>', re.S)
_ROW = re.compile(r'<div class="row"[^>]*>.*?\n</div>', re.S)
_HREF = re.compile(r'href="(https?://[^"]+)"')


def strip_notes(markup: str) -> str:
    return _NOTE.sub("", markup)


def as_published(markup: str) -> str:
    """The edition without later notes or anchors, for comparing its own text."""
    return _ANCHOR.sub("", strip_notes(markup))


def _note(body: str) -> str:
    return f"<!-- news-note:start -->{body}<!-- news-note:end -->\n"


def _article_urls(block: str) -> list[str]:
    """Links in the article itself. The first is the headline of a daily card."""
    return list(dict.fromkeys(canonical_url(unescape(url)) for url in _HREF.findall(block)))


def annotate_page(markup: str, notes: dict[str, str], *, daily: bool) -> str:
    """Place each article's note once. A second run gives the same page."""
    markup = as_published(markup)
    pattern, before = (_CARD, '  <div class="card-foot">') if daily else (_ROW, '  <div class="row-detail">')
    placed = set()

    def add(match: re.Match) -> str:
        block = match[0]
        urls = _article_urls(block)
        # A related source can be another story. Match the card's own headline
        # first, then coverage folded inside the same card.
        folded = re.findall(r'<div class="secondary-coverage">.*?<h3 class="card-title"><a href="([^"]+)"', block, re.S)
        own = urls[:1] if daily else [canonical_url(unescape(url)) for url in
                                      re.findall(r'<div class="d-url"><a href="([^"]+)"', block)]
        keys = [key for key in dict.fromkeys(own + [canonical_url(unescape(url)) for url in folded])
                if key in notes and key not in placed]
        if not keys:
            return block
        placed.update(keys)
        anchors = ""
        if daily:
            for key in keys:
                if key == own[0]:
                    block = block.replace("<article ", f'<article id="{story_anchor(key)}" ', 1)
                else:
                    anchors += f'<span id="{story_anchor(key)}"></span>'
        body = anchors + "".join(notes[key] for key in keys)
        head, separator, tail = block.rpartition(before)
        if not separator:
            raise ValueError("news notes: article layout is not recognised")
        return head + _note(body) + separator + tail

    result = pattern.sub(add, markup)
    if placed and STYLESHEET not in result:
        result = result.replace("</head>", _note(f'<link rel="stylesheet" href="{STYLESHEET}">') + "</head>", 1)
    return result
