"""Verify the speed-limit feature page, its 年表 theme, and its home card in a real browser.

Usage: python scripts/verify_feature_page.py OUT_DIR
Serves the repo root on a random local port, drives Chromium with Playwright,
and writes verify.log plus screenshots to OUT_DIR. Exits 1 if any check fails.
"""
import functools
import re
import sys
import threading
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
SLUG = "ai-speed-limit-debate-2026"
FEATURE = f"presentations/hubs/{SLUG}.html"
CORE_DATES = ("2026-11-24", "2026-11-30", "2026-12-01", "2026-12-03", "2026-12-05")


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class Checks:
    def __init__(self, log_path: Path):
        self.log = log_path.open("w", encoding="utf-8")
        self.failed = 0

    def __call__(self, ok: bool, label: str, detail="") -> bool:
        line = f"{'PASS' if ok else 'FAIL'} {label}" + (f" | {detail}" if detail != "" else "")
        print(line)
        self.log.write(line + "\n")
        self.failed += not ok
        return ok


def status_of(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=10) as res:
            return res.status
    except urllib.error.HTTPError as err:
        return err.code


def watch(page, origin: str):
    errors, failed = [], []
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("requestfailed", lambda r: r.url.startswith(origin) and failed.append(f"{r.url} {r.failure}"))
    page.on("response", lambda r: r.url.startswith(origin) and r.status >= 400 and failed.append(f"{r.url} {r.status}"))
    return errors, failed


def check_feature(browser, base: str, out: Path, check: Checks):
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    errors, failed = watch(page, base)
    res = page.goto(base + FEATURE, wait_until="networkidle")
    check(res.status == 200, "feature page HTTP 200", res.status)

    dates = page.eval_on_selector_all(".timeline > li.event", "els => els.map(e => e.dataset.date)")
    check(len(dates) == 5, "timeline has exactly 5 events", dates)
    check(dates == sorted(dates), "timeline events ascend by date", dates)
    per_event = page.eval_on_selector_all(".timeline > li.event", """els => els.map(e => ({
        slides: e.querySelectorAll('a.slide-link[href*="day_slides/day_slide_"]').length,
        sources: [...e.querySelectorAll('a.source-link')].filter(a => a.href.startsWith('https://') && a.rel === 'noopener').length}))""")
    check(all(e["slides"] >= 1 and e["sources"] >= 1 for e in per_event),
          "every event has >=1 day-slide link and >=1 external https source (rel=noopener)", per_event)

    shape = page.evaluate("""() => {
        const t = document.querySelector('#positions table');
        return {cols: [...t.querySelectorAll('thead th[scope=col]')].slice(1).map(th => th.textContent),
                rows: [...t.querySelectorAll('tbody tr')].map(tr => [tr.querySelectorAll('th[scope=row]').length, tr.querySelectorAll('td').length])};
    }""")
    check(len(shape["rows"]) == 4 and all(r == [1, 3] for r in shape["rows"]) and len(shape["cols"]) == 3,
          "comparison table is 4 body rows x 3 actor columns with th scope", shape)
    check(page.locator(".summary li").count() == 3, "summary has 3 items", page.locator(".summary li").count())

    hrefs = page.eval_on_selector_all("a[href]", "els => els.map(a => a.href)")
    local = sorted({urlsplit(h)._replace(fragment="").geturl() for h in hrefs if h.startswith(base)})
    bad = [(u, s) for u in local if (s := status_of(u)) != 200]
    check(not bad, f"all {len(local)} same-origin links resolve 200", bad or "")

    for w, h in ((1280, 800), (375, 812)):
        page.set_viewport_size({"width": w, "height": h})
        page.wait_for_timeout(200)
        sw, iw = page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
        check(sw <= iw, f"no horizontal document scroll at {w}x{h}", f"scrollWidth={sw} innerWidth={iw}")
        shot = out / f"feature_{w}x{h}.png"
        page.screenshot(path=str(shot), full_page=True)
        check(shot.stat().st_size > 0, f"screenshot saved {shot.name}")

    check(not errors, "feature page has no console errors", errors or "")
    check(not failed, "feature page has no failed same-origin requests", failed or "")
    page.close()


def check_topics(browser, base: str, out: Path, check: Checks):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    errors, _ = watch(page, base)
    page.goto(base + "presentations/topics.html?topic=pace", wait_until="networkidle")
    page.wait_for_function("document.getElementById('count').textContent.includes('件')")
    count = page.text_content("#count")
    shown = page.eval_on_selector_all("#timeline time", "els => els.map(e => e.dateTime)")
    counted = re.match(r"(\d+)件中(\d+)件を表示", count)
    check(bool(counted) and counted.group(1) == counted.group(2) == str(len(shown)),
          "topics?topic=pace count matches the listed slides", f"{count} | listed={len(shown)}")
    missing = [d for d in CORE_DATES if d not in shown]
    check(not missing, "topics?topic=pace lists the 5 core dates", f"shown={shown} missing={missing}")
    link = page.locator('footer a[href="hubs/ai-speed-limit-debate-2026.html"]')
    check(link.count() == 1 and link.text_content() == "特集：AIの速度制限論争", "topics footer has the feature link",
          link.count())
    target = urljoin(page.url, "hubs/ai-speed-limit-debate-2026.html")
    check(status_of(target) == 200, "topics feature link resolves 200", target)
    check(not errors, "topics page has no console errors", errors or "")
    page.screenshot(path=str(out / "topics_pace.png"), full_page=True)
    page.close()


def check_home(browser, base: str, out: Path, check: Checks):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.goto(base + "index.html", wait_until="domcontentloaded")
    card = page.locator(f'[aria-labelledby="resources-research-title"] a.res-card[href="{FEATURE}"]')
    check(card.count() == 1, "home research group contains the feature card", card.count())
    check(status_of(base + FEATURE) == 200, "home card href resolves 200", FEATURE)
    card.scroll_into_view_if_needed()
    page.wait_for_function(
        "img => img.complete && img.naturalWidth > 0",
        arg=card.locator("img").element_handle(), timeout=10000,
    )
    width = card.locator("img").evaluate("img => img.naturalWidth")
    check(width > 0, "home card image loads", f"naturalWidth={width}")
    page.locator("#resources").screenshot(path=str(out / "home_resources.png"))
    page.close()


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: python scripts/verify_feature_page.py OUT_DIR", file=sys.stderr)
        return 2
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    check = Checks(out / "verify.log")
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(QuietHandler, directory=str(ROOT)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/"
    check(True, "static server started", base)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            check_feature(browser, base, out, check)
            check_topics(browser, base, out, check)
            check_home(browser, base, out, check)
            browser.close()
    finally:
        server.shutdown()
    check(check.failed == 0, "all checks passed", f"failures={check.failed}")
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(main())
