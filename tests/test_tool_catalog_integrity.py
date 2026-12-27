"""Offline regressions for the curated catalog's visible tool counts.

Runs the page's real filtering JavaScript against a minimal DOM adapter.
No network calls or package installation are needed (Python + Node.js).
"""

from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "presentations/recommended_tools/index.html"


NOTE = "2026年8月掲載・最新情報は未確認"


class CatalogParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cards = []
        self.buttons = []
        self.card = None
        self.button = None
        self.in_name = False
        self.in_note = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "article" and "tool-card" in attrs.get("class", "").split():
            self.card = {
                "name": "",
                "text": "",
                "note": "",
                "tags": attrs.get("data-tags", ""),
            }
            self.cards.append(self.card)
        elif tag == "h3" and self.card is not None:
            self.in_name = True
        elif tag == "p" and self.card is not None:
            self.in_note = "archive-note" in attrs.get("class", "").split()
        elif tag == "button" and "data-filter" in attrs:
            self.button = {"key": attrs["data-filter"], "label": ""}
            self.buttons.append(self.button)

    def handle_endtag(self, tag):
        if tag == "article":
            self.card = None
        elif tag == "h3":
            self.in_name = False
        elif tag == "p":
            self.in_note = False
        elif tag == "button":
            self.button = None

    def handle_data(self, data):
        if self.card is not None:
            self.card["text"] += data
            if self.in_name:
                self.card["name"] += data
            if self.in_note:
                self.card["note"] += data
        elif self.button is not None:
            self.button["label"] += data


class ToolCatalogIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = CATALOG.read_text(encoding="utf-8")
        parser = CatalogParser()
        parser.feed(cls.html)
        cls.cards = parser.cards
        cls.buttons = parser.buttons
        cls.script = next(
            script for script in re.findall(r"<script>(.*?)</script>", cls.html, re.S)
            if "getElementById('searchInput')" in script
        )

    def run_filter(self, query=None, purpose=None, url="", click=(), layout=None):
        """Load the page at `url`, then type `query`, press `purpose` and click the ids in `click`.

        `layout` places the stuck finder and the result line, in viewport pixels.
        """
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is required to execute the catalog JavaScript")
        # Only the browser boundary is adapted. The entire unmodified page
        # script runs, including the search index, event handlers and URL sync.
        adapter = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
let focused = null;
function element(extra) {
  return {textContent: '', value: '', hidden: false, style: {setProperty() {}}, attributes: {}, handlers: {},
    classList: {toggle() {}}, offsetHeight: 0, rect: {},
    setAttribute(name, value) { this.attributes[name] = value; },
    addEventListener(event, callback) { this.handlers[event] = callback; },
    getBoundingClientRect() { return {top: 0, bottom: 0, left: 0, right: 0, height: 0, ...this.rect}; },
    focus() { focused = this; }, ...extra};
}
const ids = Object.fromEntries([...input.html.matchAll(/\bid="([^"]+)"/g)].map(match => [match[1], element()]));
const {finderTop, finderHeight, resultTop} = input.layout;
ids.finder.offsetHeight = finderHeight;
ids.finder.rect = {bottom: finderTop + finderHeight};
ids.resultMeta.rect = {top: resultTop};
const buttons = input.buttons.map(button => element({
  textContent: button.label, dataset: {filter: button.key}, closest() { return this; }
}));
const cards = input.cards.map(card => ({
  textContent: card.text, dataset: {tags: card.tags}, style: {},
  querySelector(selector) {
    if (selector === 'h3') return {textContent: card.name};
    return selector === '.archive-note' && card.note ? {textContent: card.note} : null;
  }
}));
const document = {
  documentElement: element(),
  getElementById(id) { return ids[id] || null; },
  querySelector() { return element(); },
  querySelectorAll(selector) {
    return {'.tool-card': cards, '#purposeRow .filter-btn': buttons}[selector] || [];
  }
};
const location = new URL(input.url, 'https://visionhub.jp/presentations/recommended_tools/');
const history = {state: null, written: null, replaceState(state, title, url) { this.written = url; }};
let timer = null;
const scrolls = [];
vm.runInNewContext(input.script, {
  document, location, history, URLSearchParams,
  window: {scrollBy(options) { scrolls.push(options.top); }},
  setTimeout(callback) { timer = callback; return 1; },
  clearTimeout() { timer = null; },
  getComputedStyle(target) { return {top: (target === ids.finder ? finderTop : 0) + 'px'}; },
  ResizeObserver: class { observe() {} }
});
if (input.query !== null) {
  ids.searchInput.value = input.query;
  ids.searchInput.handlers.input();
}
if (input.purpose !== null) {
  ids.purposeRow.handlers.click({target: buttons.find(button => button.dataset.filter === input.purpose)});
}
input.click.forEach(id => ids[id].handlers.click());
if (timer) timer();
process.stdout.write(JSON.stringify({
  summary: ids.resultMeta.textContent,
  count: ids.resultCount.textContent,
  historySummary: ids.historyResultMeta.textContent,
  historyDisplay: ids.catalogHistory.style.display,
  recentDisplay: ids.recentTools.style.display,
  emptyDisplay: ids.emptyState.style.display,
  widen: ids.emptyWiden.hidden ? null : ids.emptyWiden.textContent,
  hintHidden: ids.emptyHint.hidden,
  clearHidden: ids.clearFilters.hidden,
  contextHidden: ['catalogInfo', 'recordGuide', 'historyIntro', 'historyResultMeta'].map(id => ids[id].hidden),
  scrolls,
  focused: focused && focused.dataset ? focused.dataset.filter : null,
  input: ids.searchInput.value,
  pressed: buttons.filter(button => button.attributes['aria-pressed'] === 'true').map(button => button.dataset.filter),
  buttonLabels: Object.fromEntries(buttons.map(button => [button.dataset.filter, button.textContent])),
  written: history.written,
  historicalVisible: cards.filter(card => card.dataset.tags.includes('historical') && card.style.display !== 'none').length,
  visible: cards.filter(card => card.style.display !== 'none').length
}));
"""
        result = subprocess.run(
            [node, "-e", adapter],
            input=json.dumps({"script": self.script, "html": self.html, "cards": self.cards,
                              "buttons": self.buttons, "query": query, "purpose": purpose,
                              "url": url, "click": list(click),
                              "layout": {"finderTop": 0, "finderHeight": 0, "resultTop": 0, **(layout or {})}}),
            text=True, encoding="utf-8", capture_output=True, check=True,
        )
        return json.loads(result.stdout)

    def test_catalog_is_preserved_in_a_normal_visible_section(self):
        self.assertNotIn('<details', self.html)
        self.assertRegex(self.html, r'<section\b[^>]*id="catalogHistory"[^>]*>')
        self.assertNotIn('209ツール', self.html)
        self.assertIn('直近確認: 7候補', self.html)
        self.assertIn('全211種類・230カード', self.html)
        historical = [card for card in self.cards if 'historical' in card['tags'].split(',')]
        self.assertEqual(len(historical), 221)
        self.assertEqual(len({card['name'].strip() for card in historical}), 202)
        self.assertEqual(len(self.cards), 230)
        self.assertEqual(len({card['name'].strip() for card in self.cards}), 211)
        for card in historical:
            self.assertEqual(card['text'].count(NOTE), 1)
        for card in self.cards:
            self.assertTrue(card['text'].strip().startswith(card['name'].strip()), card['name'])

    def test_default_shows_all_tools(self):
        result = self.run_filter()
        self.assertEqual(result["visible"], 230)
        self.assertEqual(result['historicalVisible'], 221)
        self.assertEqual(result["summary"], "表示ツール: 211種類（230カード）")
        self.assertEqual(result["emptyDisplay"], "none")
        self.assertEqual(result['historyDisplay'], '')
        self.assertEqual(result['recentDisplay'], '')

    def test_search_counts_repeated_tool_once(self):
        result = self.run_filter(query="Agent Plugins")
        matching = [card for card in self.cards if "agent plugins" in card["text"].lower()]
        unique = len({card["name"].strip() for card in matching})
        self.assertGreater(len(matching), unique)
        self.assertEqual(result["summary"], f"表示ツール: {unique}種類（{len(matching)}カード）")
        self.assertEqual(result['historySummary'], f"この一覧の表示: {unique}種類（{len(matching)}カード）")

    def test_old_search_finds_results_without_an_extra_action(self):
        result = self.run_filter(query="Agent Plugins")
        self.assertGreater(result['visible'], 0)
        self.assertEqual(result['historicalVisible'], result['visible'])
        self.assertEqual(result['historyDisplay'], '')
        self.assertEqual(result['recentDisplay'], 'none')
        self.assertEqual(result['emptyDisplay'], 'none')

    def test_history_count_distinguishes_tool_names_and_cards(self):
        result = self.run_filter()
        self.assertEqual(result['historySummary'], 'この一覧の表示: 202種類（221カード）')

    def test_new_candidates_remain_searchable(self):
        for name in ['Google Colab', 'Strata']:
            result = self.run_filter(query=name)
            self.assertEqual(result['visible'], 1)
            self.assertEqual(result['historicalVisible'], 0)
            self.assertEqual(result['historyDisplay'], 'none')
            self.assertEqual(result['recentDisplay'], '')

    def test_current_candidate_filter_excludes_archive(self):
        result = self.run_filter(purpose='public-candidate')
        self.assertEqual(result['visible'], 7)
        self.assertEqual(result['historicalVisible'], 0)

    def test_purpose_filter_keeps_real_card_visibility(self):
        result = self.run_filter(purpose="docs")
        matching = [card for card in self.cards if "docs" in card["tags"].split(",")]
        unique = len({card["name"].strip() for card in matching})
        self.assertEqual(result["visible"], len(matching))
        self.assertEqual(result["summary"], f"表示ツール: {unique}種類（{len(matching)}カード）")

    def test_unmatched_search_shows_zero_and_empty_state(self):
        result = self.run_filter(query="not-a-real-tool-catalog-fixture-2026")
        self.assertEqual(result["summary"], "表示ツール: 0種類（0カード）")
        self.assertEqual(result["visible"], 0)
        self.assertEqual(result["emptyDisplay"], "block")
        self.assertIsNone(result["widen"])
        self.assertFalse(result["hintHidden"])

    def test_full_width_query_equals_half_width(self):
        half = self.run_filter(query="chatgpt")
        self.assertGreater(half["visible"], 0)
        self.assertEqual(self.run_filter(query="ｃｈａｔｇｐｔ")["summary"], half["summary"])

    def test_readings_and_translations_find_the_same_tools(self):
        for reading, word in [("クロード", "claude"), ("ｸﾛｰﾄﾞ", "claude"), ("えーじぇんと", "エージェント"),
                              ("ぎじろく", "議事録")]:
            with self.subTest(reading=reading):
                expected = self.run_filter(query=word)
                self.assertGreater(expected["visible"], 0)
                self.assertEqual(self.run_filter(query=reading)["summary"], expected["summary"])
        phrase = self.run_filter(query="open　 source")
        self.assertGreater(phrase["visible"], 0)
        self.assertEqual(phrase["summary"], self.run_filter(query="oss")["summary"])
        both = self.run_filter(query="open source claude")
        self.assertEqual(both["summary"], self.run_filter(query="claude oss")["summary"])
        written = sum("無料" in card["text"] for card in self.cards)
        self.assertGreater(written, 0)
        self.assertGreaterEqual(self.run_filter(query="free")["visible"], written)

    def test_every_word_must_match(self):
        both = self.run_filter(query="claude 議事録")["visible"]
        self.assertGreater(both, 0)
        self.assertLess(both, self.run_filter(query="claude")["visible"])
        self.assertLess(both, self.run_filter(query="議事録")["visible"])

    def test_archive_note_is_not_searchable(self):
        result = self.run_filter(query=NOTE)
        self.assertEqual(result["visible"], 0)
        self.assertEqual(result["emptyDisplay"], "block")

    def test_url_restores_the_same_result_as_typing_and_clicking(self):
        opened = self.run_filter(url="?q=Agent%20Plugins&use=agent")
        chosen = self.run_filter(query="Agent Plugins", purpose="agent")
        self.assertGreater(opened["visible"], 0)
        self.assertEqual(opened["input"], "Agent Plugins")
        self.assertEqual(opened["pressed"], ["agent"])
        self.assertIsNone(opened["written"])
        self.assertEqual(opened["scrolls"], [])
        ignored = {"written": None, "scrolls": None}
        self.assertEqual({**opened, **ignored}, {**chosen, **ignored})

    def test_unknown_purpose_in_url_shows_everything(self):
        result = self.run_filter(url="?use=no-such-purpose")
        self.assertEqual(result["visible"], 230)
        self.assertEqual(result["pressed"], ["all"])

    def test_change_is_written_to_the_url(self):
        path = "/presentations/recommended_tools/"
        self.assertEqual(self.run_filter(query=" Agent Plugins ", purpose="agent")["written"],
                         path + "?q=Agent+Plugins&use=agent")
        self.assertEqual(self.run_filter(purpose="oss", url="#catalogHistory")["written"],
                         path + "?use=oss#catalogHistory")

    def test_clearing_restores_the_default_page_and_url(self):
        filtered = self.run_filter(url="?q=claude&use=agent")
        self.assertFalse(filtered["clearHidden"])
        self.assertEqual(filtered["contextHidden"], [True] * 4)
        cleared = self.run_filter(url="?q=claude&use=agent", click=["clearFilters"])
        self.assertEqual(cleared["visible"], 230)
        self.assertEqual(cleared["input"], "")
        self.assertTrue(cleared["clearHidden"])
        self.assertEqual(cleared["contextHidden"], [False] * 4)
        self.assertEqual(cleared["focused"], "all")
        self.assertEqual(cleared["written"], "/presentations/recommended_tools/")

    def test_filtering_moves_the_result_line_to_8px_under_the_finder(self):
        below = {"finderTop": 60, "finderHeight": 100, "resultTop": 400}
        self.assertEqual(self.run_filter(purpose="docs", layout=below)["scrolls"], [232])
        self.assertEqual(self.run_filter(query="claude", purpose="docs", layout=below)["scrolls"], [232, 232])

    def test_clearing_scrolls_only_when_the_result_line_is_out_of_view(self):
        below = {"finderTop": 60, "finderHeight": 100, "resultTop": 400}
        self.assertEqual(self.run_filter(url="?use=docs", click=["clearFilters"], layout=below)["scrolls"], [])
        above = {"finderTop": 60, "finderHeight": 100, "resultTop": -500}
        self.assertEqual(self.run_filter(url="?use=docs", click=["clearFilters"], layout=above)["scrolls"], [-668])

    def test_empty_purpose_offers_the_same_words_everywhere(self):
        stuck = self.run_filter(query="Agent Plugins", purpose="meeting")
        everywhere = self.run_filter(query="Agent Plugins")
        self.assertEqual(stuck["emptyDisplay"], "block")
        self.assertEqual(stuck["widen"], f"「Agent Plugins」を全用途で探す（{everywhere['count']}）")
        self.assertTrue(stuck["hintHidden"])
        widened = self.run_filter(query="Agent Plugins", purpose="meeting", click=["emptyWiden"])
        self.assertEqual(widened["summary"], everywhere["summary"])
        self.assertEqual(widened["pressed"], ["all"])
        self.assertEqual(widened["focused"], "all")

    def test_button_count_is_what_pressing_it_shows(self):
        labels = self.run_filter(query="claude")["buttonLabels"]
        for button in self.buttons:
            with self.subTest(purpose=button["key"]):
                pressed = self.run_filter(query="claude", purpose=button["key"])
                self.assertEqual(labels[button["key"]] + "種類", f"{button['label']} {pressed['count']}")

    def test_every_card_and_every_button_is_reachable(self):
        keys = {button["key"] for button in self.buttons} - {"all"}
        used = set()
        for card in self.cards:
            tags = set(card["tags"].split(","))
            self.assertTrue(tags & keys, card["name"])
            used |= tags & keys
        self.assertEqual(used, keys)
        self.assertNotIn("roleRow", self.html)


if __name__ == "__main__":
    unittest.main()
