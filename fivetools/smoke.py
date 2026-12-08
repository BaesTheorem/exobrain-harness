"""Browser smoke test for the 2014-only 5etools server: what a visitor actually sees.

Run through `fivetools smoke [--base URL]`. It loads the list pages, the search page and the Loot
Generator in headless Chromium (no window), and checks:
  - no list row and no search result links to a 2024 source;
  - no page shows the name of a 2024 book ("(2024)") or a 2024 tab ("('24)");
  - known 2014 entries are visible with the default filters (Fireball PHB, Goblin MM, Fighter PHB);
  - 2014 species keep their ability score increases (the 2024 style used to remove them);
  - the encounter builder offers no 2024 rule set, and the Loot Generator no 2024 generator;
  - every installed brew has rows that show with the default filters (none hidden as "Reprinted");
  - a browser that stored a 2024-edition brew still shows the installed brews, and not the 2024 brew;
  - no data or script request fails, no error toast shows, and no script error occurs.

INVARIANTS
- Read-only: it never clicks a control that saves settings, and it opens no visible window.
"""

from __future__ import annotations

import json
import urllib.parse
from pathlib import Path

LIST_PAGES = [
    "spells", "bestiary", "items", "classes", "races", "feats", "backgrounds", "optionalfeatures",
    "conditionsdiseases", "variantrules", "actions", "deities", "rewards", "trapshazards", "vehicles",
    "objects", "languages", "recipes", "cultsboons", "tables", "decks", "charcreationoptions",
    "books", "adventures",
]
# Pages with no list: (page, text that shows when the page is ready)
TOOL_PAGES = [("lootgen", "Random Treasure by CR")]
# Text that only a 2024 book or tool shows: the full name of a 2024 book ends in "(2024)".
TEXT_2024 = ["(2024)", "('24)"]
# Script errors that unmodified upstream (2.26.1) also raises: (page, start of the message).
KNOWN_UPSTREAM_ERRORS = [("recipes", "Could not find or create element!")]
# (page, row hash that must be visible with default filters)
MUST_SHOW = [
    ("spells", "fireball_phb"),
    ("bestiary", "goblin_mm"),
    ("classes", "fighter_phb"),
    ("items", "longsword_phb"),
    ("books", "phb"),
]
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
# A 2024-edition brew of the kind a browser can keep from before the strip. Like real brews, it names the book of
# its copies in _meta.dependencies. The stripped site cannot load that 2024 book, and upstream's loader then drops
# every brew (a copy without the dependency fails only for its own entry). The smoke run serves the brew from a
# route, so nothing is written to the site.
BREW_2024_PATH = "/fivetools-smoke-2024-brew.json"
BREW_2024 = {
    "_meta": {
        "sources": [{"json": "FivetoolsSmoke24", "abbreviation": "FS24", "full": "fivetools smoke 2024 brew",
                     "version": "1.0", "authors": ["fivetools"], "convertedBy": ["fivetools"]}],
        "edition": "one",
        "dependencies": {"monster": ["XMM"]},
    },
    "race": [{"name": "Smoke Race", "source": "FivetoolsSmoke24", "size": ["M"], "speed": 30, "entries": ["Test."]}],
    "monster": [{"name": "Smoke Copy", "source": "FivetoolsSmoke24", "_copy": {"name": "Goblin Warrior", "source": "XMM"}}],
}


def row_source(page: str, href: str) -> str:
    hash_ = urllib.parse.unquote(href.split("#", 1)[1]).split(",")[0].lower()
    if page in ("books", "adventures"):
        return hash_
    return hash_.rsplit("_", 1)[-1]


def run(base: str, sources2024: list[str], brew_checks: list[tuple[str, str, str]]) -> list[str]:
    """Returns failure lines; an empty list is a pass. brew_checks = [(page, source json, brew file)]."""
    from playwright.sync_api import sync_playwright

    mod = {s.lower() for s in sources2024}
    fails: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(user_agent=UA)
        for page_name, ready_text in TOOL_PAGES:
            pg = ctx.new_page()
            bad_requests: list[str] = []
            page_errors: list[str] = []
            watch(pg, base, bad_requests, page_errors)
            pg.goto(f"{base}/{page_name}.html", wait_until="networkidle", timeout=120000)
            try:
                pg.get_by_text(ready_text).first.wait_for(timeout=60000)
            except Exception:  # a page that never renders is itself the failure
                fails.append(f"{page_name}: never showed {ready_text!r}")
            pg.wait_for_timeout(1000)
            fails += page_checks(pg, page_name, bad_requests, page_errors)
            print(f"  {page_name:20} checked")
            pg.close()
        for page_name in [*LIST_PAGES, "search"]:
            pg = ctx.new_page()
            bad_requests = []
            page_errors = []
            watch(pg, base, bad_requests, page_errors)
            url = f"{base}/search.html?q=fireball" if page_name == "search" else f"{base}/{page_name}.html"
            pg.goto(url, wait_until="networkidle", timeout=120000)
            container = ".pg-search__wrp" if page_name == "search" else "#listcontainer"
            try:
                pg.wait_for_function(
                    f"document.querySelectorAll('{container} a[href*=\"#\"]').length > 0", timeout=60000)
            except Exception:  # a page that never fills is itself the failure
                fails.append(f"{page_name}: no rows rendered")
            pg.wait_for_timeout(500)
            hrefs = pg.eval_on_selector_all(f"{container} a[href*='#']", "els => els.map(e => e.getAttribute('href'))")
            srcs = [row_source(page_name, h) for h in hrefs if "#" in h]
            leaked = sorted({s for s in srcs if s in mod})
            if leaked:
                fails.append(f"{page_name}: rows from 2024 sources {leaked}")
            hashes = {urllib.parse.unquote(h.split("#", 1)[1]).split(",")[0].lower() for h in hrefs if "#" in h}
            for need_page, need in MUST_SHOW:
                if need_page == page_name and urllib.parse.unquote(need) not in hashes:
                    fails.append(f"{page_name}: {need} is not visible with the default filters")
            if page_name == "search" and "fireball_phb" not in hashes:
                fails.append("search: no Fireball (PHB) result for 'fireball'")
            if page_name == "races":
                elf = pg.eval_on_selector_all(
                    "#listcontainer a[href$='#elf_phb']", "els => els.map(e => e.innerText)")
                if not elf or "Dex +2" not in elf[0]:
                    fails.append(f"races: Elf (PHB) does not show Dex +2 (got {elf[:1]})")
            if page_name == "bestiary":
                rules = pg.evaluate(
                    "() => window.bestiaryPage?._encounterBuilder?._rulesComps?.map(c => c.rulesId) ?? null")
                if rules is None or "one" in rules:
                    fails.append(f"bestiary: encounter builder rule sets are {rules}, expected no 'one' (2024)")
            for need_page, src, brew in brew_checks:
                if need_page == page_name and src.lower() not in srcs:
                    fails.append(f"{page_name}: no rows from brew {brew} ({src}) with the default filters")
            fails += page_checks(pg, page_name, bad_requests, page_errors)
            print(f"  {page_name:20} {len(hrefs):5} rows")
            pg.close()
        fails += stored_2024_brew(browser, base, brew_checks)
        browser.close()
    return fails


def stored_2024_brew(browser, base: str, brew_checks: list[tuple[str, str, str]]) -> list[str]:
    """A browser that stored a 2024-edition brew still shows the server's brews, and not the 2024 brew.

    The service worker is blocked in this context, so the route serves the brew and every script."""
    want = sorted({src.lower() for page, src, _ in brew_checks if page == "races"})
    if not want:
        print("  stored 2024 brew     skipped: no installed brew has races")
        return []
    ctx = browser.new_context(user_agent=UA, service_workers="block")
    ctx.route(f"{base}{BREW_2024_PATH}", lambda r: r.fulfill(
        status=200, content_type="application/json", body=json.dumps(BREW_2024)))
    pg = ctx.new_page()
    page_errors: list[str] = []
    # sw-injector.js raises an error when no service worker can start, which is what the block does.
    pg.on("pageerror", lambda exc: None if "sw-injector.js" in (exc.stack or "") else page_errors.append(str(exc)[:200]))
    rows = "document.querySelectorAll('#listcontainer a[href*=\"#\"]').length > 0"
    pg.goto(f"{base}/races.html", wait_until="networkidle", timeout=120000)
    pg.wait_for_function(rows, timeout=60000)
    stored = pg.evaluate("async (u) => (await BrewUtil2.pAddBrewFromUrl(u)).length", f"{base}{BREW_2024_PATH}")
    pg.reload(wait_until="networkidle", timeout=120000)
    fails = []
    try:
        pg.wait_for_function(rows, timeout=60000)
    except Exception:  # a page that never fills is itself the failure
        fails.append("stored 2024 brew: races page rendered no rows")
    pg.wait_for_timeout(2000)
    hrefs = pg.eval_on_selector_all("#listcontainer a[href*='#']", "els => els.map(e => e.getAttribute('href'))")
    srcs = {row_source("races", h) for h in hrefs if "#" in h}
    if not stored:
        fails.append("stored 2024 brew: the browser did not store the test brew, so the check proves nothing")
    missing = [s for s in want if s not in srcs]
    if missing:
        fails.append(f"stored 2024 brew: the server's brew races are gone ({missing}); one 2024 brew broke every brew")
    if BREW_2024["_meta"]["sources"][0]["json"].lower() in srcs:
        fails.append("stored 2024 brew: the 2024 brew's race shows")
    fails += [f"stored 2024 brew: script error {e}" for e in page_errors]
    print(f"  {'stored 2024 brew':20} {len(hrefs):5} rows")
    ctx.close()
    return fails


def watch(pg, base: str, bad_requests: list[str], page_errors: list[str]) -> None:
    """Records failed requests to the server (images excepted) and uncaught script errors."""
    pg.on("response", lambda r: bad_requests.append(f"{r.status} {r.url}")
          if r.status >= 400 and "/img/" not in r.url and r.url.startswith(base) else None)
    pg.on("pageerror", lambda exc: page_errors.append(str(exc)[:200]))


def page_checks(pg, page_name: str, bad_requests: list[str], page_errors: list[str]) -> list[str]:
    """The checks that apply to every page: 2024 text, error toasts, failed requests, script errors."""
    fails = []
    text = pg.inner_text("body")
    for needle in TEXT_2024:
        if needle in text:
            ix = text.index(needle)
            fails.append(f"{page_name}: shows {needle!r}: ...{text[max(0, ix - 80):ix + 20]!r}")
    toasts = pg.locator(".toast--type-danger").count()
    if toasts:
        fails.append(f"{page_name}: {toasts} error toasts")
    fails += [f"{page_name}: request failed {r}" for r in bad_requests]
    fails += [f"{page_name}: script error {e}" for e in page_errors
              if not any(page_name == p and e.startswith(msg) for p, msg in KNOWN_UPSTREAM_ERRORS)]
    return fails


def brew_checks(root: Path) -> list[tuple[str, str, str]]:
    """(page, source json, brew file) for each installed brew entity type that has its own list page."""
    out = []
    index = json.loads((root / "homebrew" / "index.json").read_text())
    for name in index.get("toImport", []):
        path = root / "homebrew" / name
        if not path.exists():
            continue
        brew = json.loads(path.read_text(encoding="utf-8"))
        for prop, page in (("item", "items"), ("monster", "bestiary"), ("race", "races"), ("spell", "spells"),
                           ("feat", "feats"), ("background", "backgrounds")):
            srcs = {e.get("source") for e in brew.get(prop, []) if isinstance(e, dict)}
            out += [(page, src, name) for src in sorted(s for s in srcs if s)]
    return out
