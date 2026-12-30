"""Offline regressions for the curated catalog's visible tool counts.

Runs the page's real filtering JavaScript against a minimal DOM adapter.
No network calls or package installation are needed (Python + Node.js).
"""

from collections import Counter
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
        cls.scripts = re.findall(r"<script>(.*?)</script>", cls.html, re.S)

    def run_filter(self, query=None, purpose=None, url="", click=(), layout=None,
                   then=(), cards=None, broken=False, unparsable=False):
        """Load the page at `url`, then type `query`, press `purpose` and click the ids in `click`.

        `layout` places the stuck finder and the result line, in viewport pixels.
        `then` lists further actions: ("type", query), ("purpose", key), ("click", id) or ("press", card name).
        `cards` replaces the page's cards. `broken` makes startup fail at its last step.
        `unparsable` puts a syntax error into the catalog script.
        """
        actions = [("type", query)] if query is not None else []
        actions += [("purpose", purpose)] if purpose is not None else []
        actions += [*(("click", id) for id in click), *then]
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js is required to execute the catalog JavaScript")
        # Only the browser boundary is adapted. The page's unmodified inline
        # scripts run, including the search index, event handlers and URL sync.
        adapter = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
let focused = null;
function classList() {
  const names = new Set();
  return {
    add(name) { names.add(name); },
    remove(name) { names.delete(name); },
    contains(name) { return names.has(name); },
    toggle(name, on) { if (on) names.add(name); else names.delete(name); }
  };
}
function element(extra) {
  return {textContent: '', value: '', hidden: false, style: {setProperty() {}}, attributes: {}, handlers: {},
    classList: classList(), offsetHeight: 0, rect: {},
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
const cards = input.cards.map(card => {
  const heading = element({
    textContent: card.name, toggle: null,
    replaceChildren(child) {
      this.toggle = child;
      this.textContent = child.textContent;
      child.replaceWith = text => { this.toggle = null; this.textContent = text; };
    }
  });
  return {
    name: card.name, heading, classList: classList(),
    textContent: card.text, dataset: {tags: card.tags}, style: {},
    querySelector(selector) {
      if (selector === 'h3') return heading;
      return selector === '.archive-note' && card.note ? {textContent: card.note} : null;
    }
  };
});
const toggles = () => cards.map(card => card.heading.toggle).filter(Boolean);
const document = {
  documentElement: element(),
  handlers: {},
  addEventListener(event, callback) { this.handlers[event] = callback; },
  createElement() {
    return element({closest(selector) { return selector === '.' + this.className ? this : null; }});
  },
  getElementById(id) { return ids[id] || null; },
  querySelector() { return element(); },
  querySelectorAll(selector) {
    return {'.tool-card': cards, '#purposeRow .filter-btn': buttons, '.card-toggle': toggles()}[selector] || [];
  }
};
const location = new URL(input.url, 'https://visionhub.jp/presentations/recommended_tools/');
const history = {state: null, written: null, replaceState(state, title, url) { this.written = url; }};
let timer = null;
const scrolls = [];
const page = vm.createContext({
  document, location, history, URLSearchParams,
  window: {scrollBy(options) { scrolls.push(options.top); }},
  setTimeout(callback) { timer = callback; return 1; },
  clearTimeout() { timer = null; },
  getComputedStyle(target) { return {top: (target === ids.finder ? finderTop : 0) + 'px'}; },
  ResizeObserver: class { observe() { if (input.broken) throw new Error('startup failed'); } }
});
// As in a browser, a script that fails does not stop the scripts after it.
const failures = [];
input.scripts.forEach(script => {
  try {
    vm.runInContext(script, page);
  } catch (error) {
    failures.push(error.name + ': ' + error.message);
  }
});
const act = {
  type(query) {
    ids.searchInput.value = query;
    ids.searchInput.handlers.input();
  },
  purpose(key) {
    ids.purposeRow.handlers.click({target: buttons.find(button => button.dataset.filter === key)});
  },
  click(id) { ids[id].handlers.click(); },
  press(name) { document.handlers.click({target: cards.find(card => card.name === name).heading.toggle}); }
};
input.actions.forEach(([kind, value]) => act[kind](value));
if (timer) timer();
const failure = failures.join('; ') || null;
const shown = cards.filter(card => card.style.display !== 'none');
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
  visible: shown.length,
  failure,
  js: document.documentElement.classList.contains('js'),
  toggles: toggles().length,
  headings: cards.map(card => card.heading.textContent),
  shown: shown.map(card => card.name),
  open: shown.filter(card => card.classList.contains('is-open')).map(card => card.name),
  expanded: shown.filter(card => card.heading.toggle?.attributes['aria-expanded'] === 'true').map(card => card.name),
  expandAll: {label: ids.expandAll.textContent, hidden: ids.expandAll.hidden}
}));
"""
        scripts = [")" + script if unparsable and "getElementById('searchInput')" in script else script
                   for script in self.scripts]
        result = subprocess.run(
            [node, "-e", adapter],
            input=json.dumps({"scripts": scripts, "html": self.html,
                              "cards": self.cards if cards is None else cards,
                              "buttons": self.buttons, "url": url, "actions": actions, "broken": broken,
                              "layout": {"finderTop": 0, "finderHeight": 0, "resultTop": 0, **(layout or {})}}),
            text=True, encoding="utf-8", capture_output=True, check=True,
        )
        return json.loads(result.stdout)

    def test_catalog_is_preserved_in_a_normal_visible_section(self):
        self.assertNotIn('<details', self.html)
        self.assertRegex(self.html, r'<section\b[^>]*id="catalogHistory"[^>]*>')
        self.assertNotIn('209ツール', self.html)
        self.assertIn('直近確認: 18候補', self.html)
        self.assertIn('>全222種類<', self.html)
        historical = [card for card in self.cards if 'historical' in card['tags'].split(',')]
        self.assertEqual(len(historical), 202)
        self.assertEqual(len(self.cards), 222)
        for card in historical:
            self.assertEqual(card['text'].count(NOTE), 1)
        for card in self.cards:
            self.assertTrue(card['text'].strip().startswith(card['name'].strip()), card['name'])

    def test_each_tool_has_one_card(self):
        names = Counter(card['name'].strip() for card in self.cards)
        self.assertEqual([name for name, count in names.items() if count > 1], [])

    def test_default_shows_all_tools(self):
        result = self.run_filter()
        self.assertEqual(result["visible"], 222)
        self.assertEqual(result['historicalVisible'], 202)
        self.assertEqual(result["summary"], "表示ツール: 222種類")
        self.assertEqual(result["emptyDisplay"], "none")
        self.assertEqual(result['historyDisplay'], '')
        self.assertEqual(result['recentDisplay'], '')

    def test_old_search_finds_results_without_an_extra_action(self):
        result = self.run_filter(query="Agent Plugins")
        self.assertGreater(result['visible'], 0)
        self.assertEqual(result['historicalVisible'], result['visible'])
        self.assertEqual(result['historyDisplay'], '')
        self.assertEqual(result['recentDisplay'], 'none')
        self.assertEqual(result['emptyDisplay'], 'none')

    def test_history_count_covers_only_the_archive(self):
        result = self.run_filter()
        self.assertEqual(result['historySummary'], 'この一覧の表示: 202種類')

    def test_new_candidates_remain_searchable(self):
        for name in ['Google Colab', 'Strata']:
            result = self.run_filter(query=name)
            self.assertEqual(result['visible'], 1)
            self.assertEqual(result['historicalVisible'], 0)
            self.assertEqual(result['historyDisplay'], 'none')
            self.assertEqual(result['recentDisplay'], '')

    def test_current_candidate_filter_excludes_archive(self):
        result = self.run_filter(purpose='public-candidate')
        self.assertEqual(result['visible'], 18)
        self.assertEqual(result['historicalVisible'], 0)

    def test_purpose_filter_keeps_real_card_visibility(self):
        result = self.run_filter(purpose="docs")
        matching = [card for card in self.cards if "docs" in card["tags"].split(",")]
        self.assertEqual(result["visible"], len(matching))
        self.assertEqual(result["summary"], f"表示ツール: {len(matching)}種類")

    def test_unmatched_search_shows_zero_and_empty_state(self):
        result = self.run_filter(query="not-a-real-tool-catalog-fixture-2026")
        self.assertEqual(result["summary"], "表示ツール: 0種類")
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
        self.assertEqual(result["visible"], 222)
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
        self.assertEqual(cleared["visible"], 222)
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

    def assert_open(self, result, names):
        self.assertEqual(result["open"], names)
        self.assertEqual(result["expanded"], names)

    def test_default_page_lists_every_card_closed(self):
        result = self.run_filter()
        self.assertEqual(result["visible"], 222)
        self.assertEqual(result["toggles"], 222)
        self.assertTrue(result["js"])
        self.assert_open(result, [])
        self.assertEqual(result["headings"], [card["name"] for card in self.cards])
        self.assertEqual(result["expandAll"], {"label": "すべて開く", "hidden": False})

    def test_up_to_three_filtered_results_are_shown_open(self):
        cards = [{"name": f"Tool {n}", "text": f"Tool {n}", "tags": "dev", "note": ""} for n in range(4)]
        names = [card["name"] for card in cards]
        self.assert_open(self.run_filter(cards=cards[:3]), [])
        for narrowed in ({"query": "tool"}, {"purpose": "dev"}, {"url": "?q=tool"}):
            with self.subTest(**narrowed):
                three = self.run_filter(cards=cards[:3], **narrowed)
                self.assert_open(three, names[:3])
                self.assertTrue(three["expandAll"]["hidden"])
                four = self.run_filter(cards=cards, **narrowed)
                self.assertEqual(four["visible"], 4)
                self.assert_open(four, [])
                self.assertFalse(four["expandAll"]["hidden"])
        self.assert_open(self.run_filter(cards=cards[:3], query="tool", then=[("press", "Tool 1")]),
                         ["Tool 0", "Tool 2"])

    def test_pressing_a_name_opens_and_closes_only_that_card(self):
        self.assert_open(self.run_filter(then=[("press", "Obsidian")]), ["Obsidian"])
        both = [("press", "Obsidian"), ("press", "Claude Code")]
        self.assert_open(self.run_filter(then=both), ["Claude Code", "Obsidian"])
        self.assert_open(self.run_filter(then=[*both, ("press", "Obsidian")]), ["Claude Code"])

    def test_expand_all_opens_every_card_and_one_press_closes_one(self):
        everything = self.run_filter(click=["expandAll"])
        self.assert_open(everything, everything["shown"])
        self.assertEqual(len(everything["open"]), 222)
        self.assertEqual(everything["expandAll"], {"label": "すべて閉じる", "hidden": False})
        one_closed = [("press", "Obsidian")]
        self.assert_open(self.run_filter(click=["expandAll"], then=one_closed),
                         [name for name in everything["shown"] if name != "Obsidian"])
        closed = self.run_filter(click=["expandAll"], then=[*one_closed, ("click", "expandAll")])
        self.assert_open(closed, [])
        self.assertEqual(closed["expandAll"]["label"], "すべて開く")

    def test_filter_change_forgets_pressed_cards_but_keeps_expand_all(self):
        press = ("press", "Claude Code")
        for change in (("purpose", "dev"), ("type", "claude")):
            with self.subTest(change=change):
                filtered = self.run_filter(then=[press, change])
                self.assertIn("Claude Code", filtered["shown"])
                self.assert_open(filtered, [])
                expanded = self.run_filter(click=["expandAll"], then=[press, change])
                self.assertIn("Claude Code", expanded["shown"])
                self.assert_open(expanded, expanded["shown"])
        self.assert_open(self.run_filter(then=[press, ("purpose", "all")]), ["Claude Code"])

    def test_open_state_is_never_written_to_the_url(self):
        opened = [("press", "Claude Code"), ("click", "expandAll"), ("press", "Obsidian")]
        self.assertIsNone(self.run_filter(then=opened)["written"])
        self.assertEqual(self.run_filter(purpose="dev", then=opened)["written"],
                         "/presentations/recommended_tools/?use=dev")

    def test_failed_startup_leaves_full_cards(self):
        result = self.run_filter(broken=True)
        self.assertEqual(result["failure"], "Error: startup failed")
        self.assertFalse(result["js"])
        self.assertEqual(result["toggles"], 0)
        self.assertEqual(result["headings"], [card["name"] for card in self.cards])
        self.assertEqual(result["visible"], 222)

    def test_script_that_does_not_parse_leaves_full_cards(self):
        result = self.run_filter(unparsable=True)
        self.assertTrue(result["failure"].startswith("SyntaxError"))
        self.assertFalse(result["js"])
        self.assertEqual(result["toggles"], 0)


if __name__ == "__main__":
    unittest.main()
