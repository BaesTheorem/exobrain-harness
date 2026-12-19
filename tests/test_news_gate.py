"""Tests for the news gate (news/news_gate.py).

The gate runs here against a planted web: a dict of pages, a planted market
API and a planted headline bank. NEWS_OFFLINE=1 stays set, so a request that
the fakes do not catch fails closed instead of leaving the machine.

The note fixture holds one of each error that the audit of 2026-12-11 found in
real notes: a lean label that is not the table's, a quoted headline with no
link, a link to a home page, a dead market link built from a market slug, a
figure for the other outcome, and a figure that is not on the cited page.
"""

import ast
import json
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conftest import load_script

ng = load_script("news/news_gate.py")
nf, nm, nn, net, reg = ng.nf, ng.nm, ng.nn, ng.net, ng.reg

DAY = "2026-12-11"
GOOD_PM = "https://polymarket.com/event/government-shutdown-by/government-shutdown-by-december-12"
DEAD_PM = "https://polymarket.com/event/government-shutdown-by-december-12"
NPR_URL = "https://npr.org/2026/12/10/senate-stopgap"
BBC_URL = "https://bbc.com/news/articles/c1shutdown"
FOX_URL = "https://foxnews.com/politics/senate-stopgap-shutdown"
ROHINGYA = "https://www.aljazeera.com/news/2026/12/10/rohingya-camps-report"

ARTICLE = "<html><head><title>{t} | Site</title><meta property=\"og:title\" content=\"{t}\"></head><body><h1>{h1}</h1><p>{body}</p></body></html>"
FILL = " More text so that the page is long enough to count as an article that a reader can check." * 30
PAGES = {
    NPR_URL: (200, ARTICLE.format(t="Senate votes to avert shutdown with stopgap spending bill", h1="Senate votes to avert shutdown",
                                  body="The Senate voted 62-33 for the bill." + FILL)),
    BBC_URL: (200, ARTICLE.format(t="US Senate passes stopgap to avert shutdown", h1="Notice: your browser is old",
                                  body="Senators passed it." + FILL)),
    FOX_URL: (200, ARTICLE.format(t="Senate passes stopgap bill, averting government shutdown", h1="Senate passes stopgap bill", body=FILL)),
    "https://thehill.com/": (200, "<html><title>The Hill</title><body>" + FILL + "</body></html>"),
    ROHINGYA: (200, ARTICLE.format(t="Rohingya camps report", h1="Rohingya camps report", body="About 750,000 people live in the camps." + FILL)),
    "https://example.com/news/2026/dead-article-here-now": (404, ""),
    "https://dead.example/alex-own-link-2026": (404, ""),
    "https://walled.example/2026/12/10/story-behind-wall": (403, ""),
    GOOD_PM: (200, "<html><title>Polymarket</title></html>"),
    DEAD_PM: (404, ""),
    "https://www.metaculus.com/questions/46453/": (200, "<html><title>Metaculus</title></html>"),
}

MARKET = {"slug": "government-shutdown-by-december-12", "question": "Government shutdown by December 12?", "groupItemTitle": "December 12",
          "outcomes": '["Yes", "No"]', "outcomePrices": '["0.065", "0.935"]', "oneDayPriceChange": -0.085, "oneWeekPriceChange": -0.11,
          "lastTradePrice": 0.07, "bestBid": 0.06, "bestAsk": 0.07, "volume24hr": 140000, "volumeNum": 740000, "liquidityNum": 52000,
          "endDate": "2099-12-13T04:59:00Z", "closed": False, "active": True, "clobTokenIds": '["1", "2"]'}
EVENT = {"slug": "government-shutdown-by", "title": "Government shutdown by...?", "closed": False,
         "markets": [MARKET, dict(MARKET, slug="government-shutdown-by-december-31", question="Government shutdown by December 31?",
                                  outcomePrices='["0.09", "0.91"]', endDate="2099-12-31T00:00:00Z")]}


def fake_fetch(url, timeout=15.0):
    status, text = PAGES.get(url, (0, ""))
    r = net.Resp(url, status, text if status == 200 else "", url, error="" if status else "planted: no answer")
    r.walled = status in net.WALLED
    return r


def fake_many(urls, workers=6, per_host=2, timeout=15.0, fn=None):
    return {u: fake_fetch(u) for u in dict.fromkeys(urls)}


def fake_api(url, timeout=15.0, tries=2):
    if "/events?slug=government-shutdown-by" in url and "december" not in url:
        return [EVENT]
    if "/markets?slug=government-shutdown-by-december-12" in url:
        return [dict(MARKET, events=[{"slug": "government-shutdown-by", "title": EVENT["title"]}])]
    return []


def _item(outlet, title, url, intl=False):
    o = reg.by_name(outlet)
    lean = reg.lean_of(o)
    return {"outlet": outlet, "lean": lean, "side": reg.side(lean), "intl": intl, "lanes": ["world"], "rank": 2,
            "title": title, "url": url, "summary": "", "published": "2026-12-10T12:00:00+00:00"}


def lean(outlet):
    return reg.lean_of(reg.by_name(outlet))


NOTE = f"""---
date: {DAY}
tldr:
  - "One."
  - "Two."
  - "Three."
summary:
  - "Top: the Senate passed the stopgap. [NPR]({NPR_URL}) [[News Briefings/{DAY}#Top Stories|more]]"
  - "Washington: one rule. [NPR]({NPR_URL})"
  - "Kansas City: one item. [NPR]({NPR_URL})"
  - "Orbit: one item. [NPR]({NPR_URL})"
  - "Blind spot: one item. [Al Jazeera]({ROHINGYA})"
---

# News Briefing

## Top Stories

### 1. Senate passes the stopgap
The Senate passed the bill with 62 votes. [NPR]({NPR_URL})

| Outlet | Headline | Lean |
|--------|----------|------|
| NPR | "Senate votes to avert shutdown with stopgap spending bill" | Center-left |
| The Hill | ["Senate passes stopgap"](https://thehill.com/) | Center |
| BBC | ["Lawmakers strike a late deal on the budget"]({BBC_URL}) | Center |

**Prediction market context:** [Shutdown by Dec 12]({DEAD_PM}) on Polymarket at 93.5%.

> [!alex] correction
> My own link stays: https://dead.example/alex-own-link-2026

A dead source: [gone](https://example.com/news/2026/dead-article-here-now). A walled one: [wall](https://walled.example/2026/12/10/story-behind-wall).

## In Your Orbit

- **Item** -- text. [NPR]({NPR_URL})

## Washington

- **Item** -- text. [NPR]({NPR_URL})

## Kansas City

- **Item** -- text. [NPR]({NPR_URL})

## Blind Spots

- **Camps** -- At least 730,000 Rohingya live in the camps. [Al Jazeera]({ROHINGYA})

## Market Watch

| Market | Platform | Current | 7-day Trend | Related Story |
|--------|----------|---------|-------------|---------------|
| Government shutdown by December 12? | [Polymarket]({DEAD_PM}) | 13.5% | down from 20% | #1 |
| Shutdown before February? | [Metaculus](https://www.metaculus.com/questions/46453/) | 40% | flat | #1 |

## Epistemic Health Check

- **Claim**: text.

---

*Generated by Alex's Exobrain. All headlines linked to sources. Cross-reference before acting.*
"""


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWS_OFFLINE", "1")
    monkeypatch.setenv("NEWS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("NEWS_NOTES_DIR", str(tmp_path / "notes"))
    monkeypatch.setattr(net, "offline", lambda: False)
    monkeypatch.setattr(net, "fetch", fake_fetch)
    monkeypatch.setattr(net, "fetch_many", fake_many)
    monkeypatch.setattr(net, "api_json", fake_api)
    monkeypatch.setattr(ng.time, "sleep", lambda s: None)
    (tmp_path / "notes").mkdir()
    bank = nf.assemble([
        _item("NPR", "Senate votes to avert shutdown with stopgap spending bill", NPR_URL),
        _item("The Hill", "Senate passes stopgap spending bill to avert government shutdown", "https://thehill.com/homenews/1-senate-stopgap"),
        _item("Fox News", "Senate passes stopgap bill, averting government shutdown", FOX_URL),
    ], [{"outlet": "x", "url": "u", "status": 200, "raw": 3, "items": 3, "error": ""}], 30, datetime(2026, 12, 11, 12, tzinfo=timezone.utc))
    assert bank["clusters"], "the three planted headlines are one story"
    nf.save_bank(bank)
    note = tmp_path / "notes" / f"{DAY}.md"
    note.write_text(NOTE)
    return note


def codes(rep, level):
    return [f.code for f in rep.findings if f.level == level]


def test_plain_check_finds_the_audit_errors_and_writes_nothing(world, tmp_path):
    before = world.read_bytes()
    rep = ng.Gate(world, fix=False).run()
    assert rep.result == "fail"
    fails = codes(rep, "FAIL")
    for code in ("dead-link", "lean-label", "headline-link-not-article", "headline-differs", "framing-missing-side",
                 "market-link", "market-figure", "market-unverifiable"):
        assert code in fails, code
    assert world.read_bytes() == before
    assert not (tmp_path / "state" / "gate").exists() and not nm.published_path().exists()
    assert "figure-not-found" in codes(rep, "WARN")
    assert rep.counts["links_walled"] == 1 and rep.counts["links_dead"] >= 2


def test_fix_repairs_what_needs_no_judgment_and_leaves_the_rest_to_the_editor(world):
    rep = ng.Gate(world, fix=True).run()
    text = world.read_text()
    lines = text.splitlines()

    # the lean label comes from the outlet table, and the unlinked headline gets its article from the feed bank
    assert f'| NPR | ["Senate votes to avert shutdown with stopgap spending bill"]({NPR_URL}) | {lean("NPR")} |' in lines
    assert "Center-left" not in text
    # a paraphrase is replaced by the publisher's declared title, not by the banner in the h1
    assert f'| BBC | ["US Senate passes stopgap to avert shutdown"]({BBC_URL}) | {lean("BBC")} |' in lines
    assert "Notice: your browser" not in text
    # the story has right-leaning coverage in the bank, so the table gets it
    assert f'| Fox News | ["Senate passes stopgap bill, averting government shutdown"]({FOX_URL}) | {lean("Fox News")} |' in lines
    assert "No right-leaning outlet" not in text

    # a home page behind a quoted headline needs the editor
    fails = codes(rep, "FAIL")
    assert "headline-link-not-article" in fails and "dead-link" in fails
    assert rep.result == "fail" and 'verified: "' in text and "open)" in nn.fm_value(lines, "verified")

    # markets: the table is rebuilt from the API, the unreadable platform goes, the context line gets the right outcome
    sec = nn.section(lines, "markets")
    table = nn.tables(lines, sec.start, sec.end)[0]
    assert lines[table.start] == nm.table_header()[0] and len(table.rows) == 1
    assert GOOD_PM in lines[table.rows[0].line] and nn.percents(table.rows[0].cells[1]) == [6.5]
    assert table.rows[0].cells[-1] == "#1"
    assert "metaculus" not in text.lower() and DEAD_PM not in text
    context = next(ln for ln in lines if ln.startswith(ng.CONTEXT))
    assert "6.5%" in context and "93.5%" not in context and GOOD_PM in context

    # Alex's callout is byte-identical and its dead link is not a finding
    assert "> My own link stays: https://dead.example/alex-own-link-2026" in lines
    assert not any("alex-own-link" in f.msg for f in rep.findings)

    # the false claim in the old footer is replaced by counts
    assert "All headlines linked to sources" not in text
    footer = next(ln for ln in lines if ln.startswith("*Verification:"))
    assert "1 behind a bot wall" in footer and "still open" in footer

    # every repair is on record with the text it replaced
    fixed = [f for f in rep.findings if f.level == "FIXED"]
    assert any("Center-left" in f.was for f in fixed) and any("13.5%" in f.was for f in fixed)
    assert json.loads(ng.report_path(DAY).read_text())["result"] == "fail"
    assert nm.last_published("pm:government-shutdown-by-december-12", before_day="2026-12-12")["price"] == 0.065


def test_second_run_repairs_nothing_more(world):
    ng.Gate(world, fix=True).run()
    body = [ln for ln in world.read_text().splitlines() if not ln.startswith(("verified:", "*Verification:"))]
    rep = ng.Gate(world, fix=True).run()
    again = [ln for ln in world.read_text().splitlines() if not ln.startswith(("verified:", "*Verification:"))]
    assert again == body
    assert codes(rep, "FIXED") == []


def test_a_clean_note_passes_and_is_stamped(world):
    ng.Gate(world, fix=True).run()
    text = world.read_text()
    text = text.replace("| The Hill | [\"Senate passes stopgap\"](https://thehill.com/) | Center |\n", "")
    text = text.replace("A dead source: [gone](https://example.com/news/2026/dead-article-here-now). ", "")
    world.write_text(text)
    rep = ng.Gate(world, fix=True).run()
    assert rep.result == "pass", [f for f in rep.findings if f.level == "FAIL"]
    assert "(pass)" in nn.fm_value(world.read_text().splitlines(), "verified")
    assert "No open finding." in world.read_text()
    assert "GATE PASS" in ng.render(rep)


def test_no_network_is_a_deferral_not_a_verdict(world, monkeypatch):
    monkeypatch.setattr(net, "fetch_many", lambda urls, **kw: {u: net.Resp(u, 0, error="down") for u in urls})
    before = world.read_bytes()
    rep = ng.Gate(world, fix=True).run()
    assert rep.result == "offline" and world.read_bytes() == before
    assert "DEFERRED" in ng.render(rep)


def test_a_note_from_before_dawn_is_not_the_morning_note(world, tmp_path, monkeypatch):
    """2026-08-14: the summary of an early manual run stood in the daily note all day. The routine writes the note again."""
    nothing = tmp_path / "nothing.lock"
    monkeypatch.setattr(ng, "ROUTINE_LOCK", nothing)
    ng.Gate(world, fix=True).run()

    def made_at(clock):
        lines = [f'generated: "{DAY} {clock}"' if ln.startswith("generated:") else ln for ln in world.read_text().splitlines()]
        world.write_text("\n".join(lines) + "\n")

    made_at("01:10")
    assert ng.status(DAY, datetime(2026, 12, 11, 3, 0))[0] == "FRESH", "at 03:00 the note of 01:10 is the newest that can exist"
    state, detail = ng.status(DAY, datetime(2026, 12, 11, 7, 30))
    assert state == "STALE" and "01:10" in detail
    lock = tmp_path / "news-briefing.lock"
    lock.mkdir()
    monkeypatch.setattr(ng, "ROUTINE_LOCK", lock)
    assert ng.status(DAY, datetime(2026, 12, 11, 7, 35))[0] == "RUNNING", "the routine writes the morning note: wait for it"
    monkeypatch.setattr(ng, "ROUTINE_LOCK", nothing)
    assert ng.status(DAY, datetime(2026, 12, 12, 9, 0))[0] == "FRESH", "the state of a past day does not change"
    made_at("05:10")
    assert ng.status(DAY, datetime(2026, 12, 11, 7, 30))[0] == "FRESH", "a note from 05:10 is a morning note"


def test_the_command_file_has_an_exit_code_for_each_state():
    src = (Path(ng.__file__).parent / "bin" / "news-gate").read_text()
    found_codes = re.search(r"^STATUS_CODES = (\{.*\})$", src, flags=re.M)
    assert found_codes, "the command file names its exit codes in one line"
    codes = ast.literal_eval(found_codes.group(1))
    assert set(codes) == {"FRESH", "STALE", "UNVERIFIED", "RUNNING", "MISSING"}, "a state with no code stops `news-gate status`"
    assert codes["FRESH"] == 0 and len(set(codes.values())) == 5


def test_missing_note_is_reported(world, tmp_path):
    rep = ng.Gate(tmp_path / "notes" / "2026-01-01.md", fix=True).run()
    assert rep.result == "missing"


def test_status_states(world, tmp_path, monkeypatch):
    monkeypatch.setattr(ng, "ROUTINE_LOCK", tmp_path / "nothing.lock")
    monkeypatch.setattr(ng, "today", lambda: DAY)
    assert ng.status(DAY)[0] == "UNVERIFIED"
    ng.Gate(world, fix=True).run()
    assert ng.status(DAY)[0] == "FRESH"
    assert ng.status("2026-01-02")[0] == "MISSING"
    lock = tmp_path / "news-briefing.lock"
    lock.mkdir()
    monkeypatch.setattr(ng, "ROUTINE_LOCK", lock)
    assert ng.status("2026-01-02")[0] == "RUNNING"
    assert ng.wait_status("2026-01-02", 0)[0] == "RUNNING"


def test_an_old_lock_with_a_live_run_is_running(tmp_path, monkeypatch):
    """2026-12-19: the Mac slept through the news run (07:41 to 10:51). Age alone said MISSING, so a second run could start."""
    lock = tmp_path / "news-briefing.lock"
    lock.mkdir()
    monkeypatch.setattr(ng, "ROUTINE_LOCK", lock)
    old = time.time() - 3 * 3600
    os.utime(lock, (old, old))
    assert ng.status("2026-01-02")[0] == "MISSING", "an old lock with no pid file is a crashed run"
    (lock / "pid").write_text(f"{os.getpid()}\n")
    os.utime(lock, (old, old))
    assert ng.status("2026-01-02")[0] == "RUNNING", "a live pid is a live run at any lock age"
    dead = subprocess.Popen(["true"])
    dead.wait()
    (lock / "pid").write_text(f"{dead.pid}\n")
    assert ng.status("2026-01-02")[0] == "MISSING", "a dead pid is a crashed run, even in a new lock"


# ---------------------------------------------------------------- the small judges

def test_page_kind_tells_an_article_from_a_front_page():
    assert ng.page_kind("https://www.kcur.org/news/2026-12-10/some-story") == "article"
    assert ng.page_kind("https://www.thefp.com/p/a-long-title-with-words") == "article"
    assert ng.page_kind("https://www.bbc.com/news/articles/c0k1x2y3z4o") == "article"
    assert ng.page_kind("https://www.foxnews.com/politics") == "section"
    assert ng.page_kind("https://apnews.com/") == "home"
    assert ng.page_kind("https://www.theguardian.com/world/live/2026/dec/10/europe-live") == "live"
    assert ng.page_kind("https://thehill.com/homenews/6270681-live-updates-trump-congress/") == "live"


def test_headline_similarity_and_slug_evidence():
    assert ng.similar("Senate passes stopgap to avert shutdown", "Senate passes stopgap to avert shutdown | The Hill") >= 0.85
    assert ng.similar("Lawmakers strike a late deal on the budget", "US Senate passes stopgap to avert shutdown") < 0.5
    assert ng.slug_conf("Senate passes stopgap to avert shutdown", "https://x.com/2026/senate-passes-stopgap-to-avert-shutdown") >= 0.7
    assert ng.slug_conf("Short one", "https://x.com/short-one") == 0.0, "a short headline is not evidence"


def test_declared_title_beats_a_banner_h1():
    pg = ng.Page("u", "ok", 200, "u", og="House passes short-term funding bill", h1="Notice Your web browser is not fully supported",
                 title="House passes short-term funding bill - CBS News")
    cands = ng.page_headlines(pg)
    assert cands[0] == "House passes short-term funding bill"
    assert all("Notice" not in c for c in cands)
    assert ng.site_suffix_cut("Trump orders review | First Thing") == "Trump orders review"
    assert ng.site_suffix_cut("A headline - with a long second half that is part of it") == "A headline - with a long second half that is part of it"
    assert ng.page_meta('<meta content="Real Title" property="og:title"><h1 class="x">Head <b>line</b></h1><title>T</title>') == ("Real Title", "Head line", "T")


def test_news_figures_are_found_or_not_on_the_cited_page():
    """730,000 in the note, 750,000 on the page: one of the five unsupported figures the audit found by hand."""
    page = ng.visible_text("<p>About 750,000 people. The vote was 62-33. It cost $2 million. Thirteen states.</p>")
    assert ng.present("750000", page) and not ng.present("730000", page)
    assert ng.present("62", page) and ng.present("2000000", page) and ng.present("13", page)
    assert [n for n, _ in ng.figures_in("At least 730,000 Rohingya fled in 2026, by Dec 10, under H.R. 2913 and § 705.")] == ["730000"]
    assert ng.figures_in("Polymarket has the odds at 43.5% today.") == []
    assert ng.distinctive("12") is None and ng.distinctive("2026") is None and ng.distinctive("3.7%") == "3.7"


# ---------------------------------------------------------------- the errors of the first note (2026-12-11)
#
# The first note that the new pipeline wrote passed the gate of that hour and still held these errors. Each
# one is planted in the second note below: a headline with one mark of a quotation pair gone, an item with no
# link, a "Generated" time that the writer typed, a claim that no US outlet carried a story that the New York
# Times carried in other words, "right-only" for a story that a center outlet covered, a name that no cited
# page has, and a claim that rests on a live page.

NBC_URL = "https://nbcnews.com/politics/congress/lawmakers-respond-huang-testimony-rcna1"
AFD_BBC = "https://bbc.com/news/articles/afd1"
AFD_DW = "https://dw.com/en/afd-takes-power/a-1"
AFD_NYT = "https://nytimes.com/2026/12/11/world/europe/afd-cabinet.html"
ABA_FOX = "https://foxnews.com/politics/aba-accreditor"
ABA_BB = "https://breitbart.com/politics/2026/12/10/aba-recognition"
ABA_REASON = "https://reason.com/volokh/2026/12/10/aba-accreditor"
H1B_DW = "https://dw.com/en/h1b-salary/a-2"
H1B_AJ = "https://aljazeera.com/news/2026/12/10/h1b-salary"
SNOW_AP = "https://apnews.com/article/storm-snow-plains-1"
LIVE_F24 = "https://www.france24.com/en/europe/20261211-live-kyiv-attack-updates"
KC_URL = "https://www.kcur.org/2026-12-10/kansas-portal-down-after-cyberattack"
TEASER = "https://www.washingtonpost.com/immigration/2026/12/10/court-hears-challenge/"


def _page(title, body):
    return 200, ARTICLE.format(t=title, h1=title, body=body + FILL)


PAGES2 = {
    NPR_URL: PAGES[NPR_URL], FOX_URL: PAGES[FOX_URL],
    "https://thehill.com/homenews/1-senate-stopgap": _page("Senate passes stopgap spending bill to avert government shutdown", "The Senate passed it."),
    NBC_URL: _page("&#x27;Counterintelligence catastrophe&#x27;: Lawmakers respond to Huang testimony | NBC News", "Federal prosecutors in New York unsealed an indictment."),
    AFD_BBC: _page("What can Germany's far-right AfD do with its new power in east?", "Ulrich Siegmund is the premier of Saxony-Anhalt."),
    ABA_BB: _page("Trump administration revokes recognition of American Bar Association", "The Education Department ended the recognition."),
    H1B_DW: _page("New H-1B visa salary requirements could hit Indian workers", "The Labor Department set new wage levels."),
    LIVE_F24: _page("Live: Kyiv attack", "Moscow hit Kyiv and Dnipro."),
    KC_URL: _page("Kansas unemployment portal down after cyberattack", "The Kansas Department of Labor disabled public access on Tuesday."),
    TEASER: (200, "<html><title>Court hears challenge</title><body><p>The administration told a court Thursday.</p></body></html>"),
}

NOTE2 = f"""---
date: {DAY}
tldr:
  - "One."
  - "Two."
  - "Three."
summary:
  - "**Top:** the Senate passed the stopgap. [NPR]({NPR_URL})"
  - "**Washington:** one rule. [NPR]({NPR_URL})"
  - "**Kansas City:** the portal is down. [KCUR]({KC_URL})"
  - "**Orbit:** one item. [NBC News]({NBC_URL})"
  - "**Blind spot:** a German state. [BBC]({AFD_BBC})"
---

# News Briefing

*Generated 07:30 CST. 11-minute read.*

## Top Stories

### 1. Senate passes the stopgap
The Senate passed the bill. [NPR]({NPR_URL})

| Outlet | Headline | Lean |
|--------|----------|------|
| NPR | ["Senate votes to avert shutdown with stopgap spending bill"]({NPR_URL}) | {lean("NPR")} |
| Fox News | ["Senate passes stopgap bill, averting government shutdown"]({FOX_URL}) | {lean("Fox News")} |

### 2. Lawmakers respond to the testimony
A federal indictment unsealed in Manhattan names a company. [NBC News]({NBC_URL})

| Outlet | Headline | Lean |
|--------|----------|------|
| NBC News | ["Counterintelligence catastrophe’: Lawmakers respond to Huang testimony"]({NBC_URL}) | {lean("NBC News")} |

## In Your Orbit

- **A roster note.** A player is out this week.
- **A linked item.** The text of the item is on one line,
  and its link is on the next line. [NPR]({NPR_URL})

## Washington

- **A court case.** The court sits in Oklahoma, the note says. [The Washington Post]({TEASER}) | [NPR]({NPR_URL})

## Kansas City

- **The portal is down.** The Kansas Department of Labor disabled public access. [KCUR]({KC_URL})
- **A strike.** Moscow hit Kyiv. [France 24]({LIVE_F24})

## Blind Spots

- **The AfD now runs a German state.** Ulrich Siegmund is premier of Saxony-Anhalt. *Blind spot: no US outlet that this briefing reads carried it.* [BBC]({AFD_BBC})
- **The ABA lost its accreditor role.** The Education Department ended it. *Blind spot: right-only coverage.* [Breitbart]({ABA_BB})
- **H-1B wage floors rise.** The Labor Department set new wage levels. *Blind spot: no US outlet that this briefing reads carried it.* [DW]({H1B_DW})

## Market Watch

{nm.table_header()[0]}
{nm.table_header()[1]}

## Epistemic Health Check

- **Claim**: text.
"""


def _bank2(extra=()):
    def it(outlet, title, url, intl=False, summary=""):
        row = _item(outlet, title, url, intl=intl)
        row["summary"] = summary
        return row
    return nf.assemble([it(*x) for x in extra] + [
        it("BBC", "What can Germany's far-right AfD do with its new power in east?", AFD_BBC, intl=True),
        it("DW", "Jewish voices sound alarm as far-right AfD takes power in German state", AFD_DW, intl=True),
        it("The New York Times", "Who Are the Leaders of Germany's 1st Far-Right State Government Since 1945?", AFD_NYT,
           summary="The AfD premier named ministers for finance, schools, police and farms, and several have ties to banned groups."),
        it("Fox News", "Education Department ends recognition of ABA as law school accreditor", ABA_FOX),
        it("Breitbart", "Trump administration revokes recognition of American Bar Association as law school accreditor", ABA_BB),
        it("Reason", "The Department of Education and the ABA: what the loss of accreditor recognition means", ABA_REASON),
        it("NPR", "Senate votes to avert shutdown with stopgap spending bill", NPR_URL),
        it("The Hill", "Senate passes stopgap spending bill to avert government shutdown", "https://thehill.com/homenews/1-senate-stopgap"),
        it("Fox News", "Senate passes stopgap bill, averting government shutdown", FOX_URL),
        it("DW", "New H-1B visa salary requirements could hit Indian workers", H1B_DW, intl=True),
        it("Al Jazeera", "India's tech workers face higher H-1B visa salary requirements", H1B_AJ, intl=True),
        it("AP", "Storm brings heavy snow to the northern Plains", SNOW_AP),
        it("NBC News", "'Counterintelligence catastrophe': Lawmakers respond to Huang testimony", NBC_URL),
    ], [{"outlet": "x", "url": "u", "status": 200, "raw": 3, "items": 3, "error": ""}], 30, datetime(2026, 12, 11, 12, tzinfo=timezone.utc))


class _Clock(datetime):
    at = datetime(2026, 12, 11, 7, 20)

    @classmethod
    def now(cls, tz=None):
        return cls.at


@pytest.fixture
def world2(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWS_OFFLINE", "1")
    monkeypatch.setenv("NEWS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("NEWS_NOTES_DIR", str(tmp_path / "notes"))
    monkeypatch.setattr(net, "offline", lambda: False)

    def fetch(url, timeout=15.0):
        status, text = PAGES2.get(url, (0, ""))
        r = net.Resp(url, status, text if status == 200 else "", url, error="" if status else "planted: no answer")
        r.walled = status in net.WALLED
        return r
    monkeypatch.setattr(net, "fetch", fetch)
    monkeypatch.setattr(net, "fetch_many", lambda urls, **kw: {u: fetch(u) for u in dict.fromkeys(urls)})
    monkeypatch.setattr(net, "api_json", lambda url, timeout=15.0, tries=2: [])
    monkeypatch.setattr(ng.time, "sleep", lambda s: None)
    monkeypatch.setattr(_Clock, "at", datetime(2026, 12, 11, 7, 20))
    monkeypatch.setattr(ng, "datetime", _Clock)
    (tmp_path / "notes").mkdir()
    nf.save_bank(_bank2())
    note = tmp_path / "notes" / f"{DAY}.md"
    note.write_text(NOTE2)
    return note


def found(rep, level, code):
    return [f for f in rep.findings if f.level == level and f.code == code]


def test_plain_check_finds_the_errors_of_the_first_note(world2):
    rep = ng.Gate(world2, fix=False).run()
    lines = world2.read_text().splitlines()

    # an item with no link, and an item whose link is on its second line
    no_link = found(rep, "FAIL", "item-no-link")
    assert len(no_link) == 1 and "A roster note" in lines[no_link[0].line - 1]

    # "no US outlet": the Times has the story in other words, so the editor must read that headline first
    maybe = found(rep, "WARN", "blind-spot-check")
    assert len(maybe) == 1 and "The AfD now runs" in lines[maybe[0].line - 1]
    assert "The New York Times" in maybe[0].msg and "Who Are the Leaders" in maybe[0].msg
    # "right-only": Reason is a center outlet in the same story group, so the claim is false
    false_claim = found(rep, "FAIL", "blind-spot-claim")
    assert len(false_claim) == 1 and "Reason" in false_claim[0].msg and "The ABA lost" in lines[false_claim[0].line - 1]
    # the H-1B claim is true for the bank, so it gets no finding
    assert not any("H-1B" in lines[f.line - 1] for f in maybe + false_claim)
    assert rep.counts["coverage_claims"] == 3

    # a name that no cited page has
    names = found(rep, "WARN", "name-not-found")
    assert [f.msg.split('"')[1] for f in names] == ["Manhattan"]
    # "Oklahoma" is on no page either, but one page of that item came back as a teaser: no verdict
    assert not any("Oklahoma" in f.msg for f in rep.findings)
    assert rep.counts["names_not_found"] == 1 and rep.counts["names_found"] >= 5

    # a source that is a live page
    live = found(rep, "WARN", "live-page-source")
    assert len(live) == 1 and LIVE_F24 in live[0].msg
    # the 24 of "France 24" is part of an outlet's name, not a figure of the news
    assert not found(rep, "WARN", "figure-not-found")

    # the headline differs from the feed only by a quote mark: a repair for --fix, not a failure
    assert not found(rep, "FAIL", "headline-differs")
    assert world2.read_text() == NOTE2, "a plain check writes nothing"


def test_each_finding_names_its_line_in_the_note_as_it_is_written(world2):
    """The stamp adds two frontmatter keys and a repair adds table rows. A finding made before those must still name its line."""
    rep = ng.Gate(world2, fix=True).run()
    lines = world2.read_text().splitlines()
    assert len(lines) > len(NOTE2.splitlines()) + 4, "the gate added lines above most findings"

    def at(level, code):
        hits = found(rep, level, code)
        assert len(hits) == 1, (code, hits)
        return lines[hits[0].line - 1]
    assert "A roster note" in at("FAIL", "item-no-link")
    assert "The ABA lost" in at("FAIL", "blind-spot-claim")
    assert "The AfD now runs" in at("WARN", "blind-spot-check")
    assert "unsealed in Manhattan" in at("WARN", "name-not-found")
    assert LIVE_F24 in at("WARN", "live-page-source")
    assert at("FIXED", "framing-side-added").startswith("| The Hill |")
    assert at("FIXED", "framing-absent-note") == "*No right-leaning outlet is in this table.*"
    assert at("FIXED", "framing-row").startswith("| NBC News |")

    # the second run adds no line, and it reports the same lines
    again = ng.Gate(world2, fix=True).run()
    assert world2.read_text().splitlines()[found(again, "FAIL", "item-no-link")[0].line - 1] == at("FAIL", "item-no-link")


def test_fix_writes_the_feed_headline_and_the_time_of_the_first_gate_run(world2):
    ng.Gate(world2, fix=True).run()
    lines = world2.read_text().splitlines()
    assert f"| NBC News | [\"'Counterintelligence catastrophe': Lawmakers respond to Huang testimony\"]({NBC_URL}) | {lean('NBC News')} |" in lines

    # the time is the gate's, not the time that the writer typed
    assert nn.fm_value(lines, "generated") == "2026-12-11 07:20"
    gen = [ln for ln in lines if ln.startswith("*Generated")]
    assert len(gen) == 1 and gen[0].startswith("*Generated 07:20 ") and gen[0].endswith("-minute read.*") and "07:30" not in gen[0]
    assert nn.fm_value(lines, "verified") == "2026-12-11 07:20 (2 open)"

    # a later run keeps the time of the first run and moves only the time of the test
    _Clock.at = datetime(2026, 12, 11, 7, 45)
    ng.Gate(world2, fix=True).run()
    lines = world2.read_text().splitlines()
    assert nn.fm_value(lines, "generated") == "2026-12-11 07:20"
    assert nn.fm_value(lines, "verified").startswith("2026-12-11 07:45")
    assert [ln for ln in lines if ln.startswith("*Generated")] == gen


def test_a_note_stamped_before_the_generated_key_keeps_its_first_time(world2):
    text = NOTE2.replace(f"date: {DAY}\n", f"date: {DAY}\nverified: \"2026-12-11 06:50 (pass)\"\n").replace("*Generated 07:30 CST. 11-minute read.*\n\n", "")
    world2.write_text(text)
    ng.Gate(world2, fix=True).run()
    lines = world2.read_text().splitlines()
    assert nn.fm_value(lines, "generated") == "2026-12-11 06:50"
    title = next(i for i, ln in enumerate(lines) if ln.startswith("# "))
    assert lines[title + 2].startswith("*Generated 06:50 "), "a note with no such line gets one under its title"


def test_second_reader_findings_are_warnings_until_the_sentence_changes(world2):
    reply = ("CLAIMS: 40\nSUPPORTED: 38\n"
             "FINDING | NOT ON PAGE | A federal indictment unsealed in Manhattan names a company. | \"Federal prosecutors in New York unsealed an indictment\" | " + NBC_URL + "\n"
             "FINDING | CONTRADICTED | The Kansas Department of Labor disabled public access. | the page gives the same words | " + KC_URL + "\n")
    lines = world2.read_text().splitlines()
    ng.nc.record(DAY, reply, lines)
    rep = ng.Gate(world2, fix=True).run()
    open_now = found(rep, "WARN", "claim-unsupported")
    assert len(open_now) == 2 and "finding 1 (NOT ON PAGE)" in open_now[0].msg and "claims --dismiss 1" in open_now[0].msg
    assert "unsealed in Manhattan" in world2.read_text().splitlines()[open_now[0].line - 1]
    assert "tested 40 claims against the cited pages: 0 corrected, 0 dismissed after a second look, 2 open" in world2.read_text()

    # the editor reads the two pages: one sentence was wrong, one finding was wrong
    world2.write_text(world2.read_text().replace("unsealed in Manhattan names", "unsealed in New York names"))
    ng.nc.dismiss(DAY, 2, "KCUR: the department disabled public access on Tuesday")
    rep = ng.Gate(world2, fix=True).run()
    assert not found(rep, "WARN", "claim-unsupported") and not found(rep, "WARN", "name-not-found")
    assert "tested 40 claims against the cited pages: 1 corrected, 1 dismissed after a second look, 0 open" in world2.read_text()


def footer_of(note):
    return next(ln for ln in reversed(note.read_text().splitlines()) if ln.startswith("*Verification:"))


def test_a_note_that_no_reader_tested_says_so(world2):
    rep = ng.Gate(world2, fix=True).run()
    assert len(found(rep, "WARN", "no-second-reader")) == 1
    assert not found(rep, "FAIL", "no-second-reader"), "a warning: it stops no note"
    assert "No second reader tested the prose against the cited pages. " in footer_of(world2)
    assert "A second reader" not in footer_of(world2)

    # the readers reply: the warning goes, and the footer gives their counts
    ng.nc.record(DAY, "CLAIMS: 40\nSUPPORTED: 40\n", world2.read_text().splitlines())
    rep = ng.Gate(world2, fix=True).run()
    assert not found(rep, "WARN", "no-second-reader")
    assert "A second reader (a model) tested 40 claims against the cited pages: 0 corrected" in footer_of(world2)
    assert "No second reader" not in footer_of(world2)


def test_summary_block_is_the_note_s_own_lines(world2, monkeypatch):
    block = ng.summary_block(DAY).splitlines()
    assert block[0] == "#### News" and block[1] == f"*Full briefing: [[News Briefings/{DAY}|Today's news briefing]]*"
    assert len(block) == 7 and block[2] == f"- **Top:** the Senate passed the stopgap. [NPR]({NPR_URL})"
    assert ng.summary_block("2026-01-01") is None
    # a note from before the summary lines: the three tldr lines stand in
    old = "\n".join(ln for ln in NOTE2.splitlines() if not ln.startswith(("summary:", '  - "**')))
    world2.write_text(old)
    assert ng.summary_block(DAY).splitlines()[2:] == ["- One.", "- Two.", "- Three."]
    world2.write_text("# no frontmatter\n")
    assert ng.summary_block(DAY) is None


def test_an_unstamped_note_is_running_while_the_routine_holds_its_lock(world2, tmp_path, monkeypatch):
    lock = tmp_path / "news-briefing.lock"
    monkeypatch.setattr(ng, "ROUTINE_LOCK", lock)
    assert ng.status(DAY)[0] == "UNVERIFIED"
    lock.mkdir()
    assert ng.status(DAY)[0] == "RUNNING", "the routine wrote the note and its gate has not run yet: wait, do not start a second run"
    ng.Gate(world2, fix=True).run()
    assert ng.status(DAY)[0] == "FRESH"


def test_a_context_line_gets_the_api_figures_of_the_minute(world):
    ng.Gate(world, fix=True).run()
    text = world.read_text()
    line = next(ln for ln in text.splitlines() if ln.startswith(ng.CONTEXT))
    world.write_text(text.replace(line, f"{ng.CONTEXT} [Shutdown by Dec 12]({GOOD_PM}) on Polymarket at 6.5%, down a little."))
    rep = ng.Gate(world, fix=True).run()
    assert len(found(rep, "FIXED", "market-line")) == 1
    assert line in world.read_text().splitlines()


def test_names_are_read_from_prose_and_found_in_other_forms():
    line = "- **KCPD forum.** The forum is at MCC Penn Valley on MLK Blvd, and Ra’am backs Israeli plans. [NPR](https://npr.org/x)"
    names = [n for n, _ in ng.names_in(line)]
    assert names == ["MCC", "Penn", "Valley", "MLK", "Blvd", "Ra'am", "Israeli"], "link text and the first word of a sentence are not names"
    page = "the forum is at metropolitan community college penn valley on martin luther king, jr. boulevard. ra'am and israel agree."
    assert all(ng.name_present(n, page) for n in names)
    assert not ng.name_present("Manhattan", "federal prosecutors in new york unsealed an indictment")
    assert not ng.name_present("Sotomayor", "the request goes first to justice elena kagan")
    assert ng.name_present("Democratic", "democrats said") and ng.name_present("Kansans", "kansas residents")
    assert not ng.name_present("DOJ", "the department said") and ng.name_present("DOJ", "the department of justice said")


def test_page_kind_reads_the_forms_that_the_first_note_met():
    assert ng.page_kind("https://abcnews.com/Politics/nvidia-ceo-jensen-huang-returning-house-classified-hearing/story?id=138757435") == "article"
    assert ng.page_kind("https://abcnews.com/US/story?id=138813621") == "article", "a number in the query is an article id"
    assert ng.page_kind("https://www.france24.com/en/europe/20261211-live-french-fm-calls-on-china") == "live"
    assert ng.page_kind("https://www.dw.com/en/india-news-new-h-1b-visa-salary-requirements/live-80196014") == "live"
    assert ng.page_kind("https://example.com/business/live-nation-settles-antitrust-case-2026") == "article"


# The feed of an outlet and its article page can carry two wordings of one headline (NBC News and ABC News on
# 2026-12-11). A reader who follows the link sees the page, so the page's wording is the one that the table quotes.
ABC_URL = "https://abcnews.com/Politics/counterintelligence-catastrophe-lawmakers-huang/story?id=138813621"
ABC_FEED = "'Counterintelligence catastrophe': Lawmakers criticize Huang after hearing"
ABC_PAGE = "'Counterintelligence catastrophe': Republicans and Dems speak out after Jensen Huang's classified hearing"
ABC_ROW = f'| ABC News | ["{ABC_FEED}"]({ABC_URL}) | {lean("ABC News")} |'
NBC_ROW_START = "| NBC News | "


def _with_abc(world2, monkeypatch, page):
    """The second story gets an ABC News row that quotes the feed. `page` is what the article URL answers."""
    monkeypatch.setitem(PAGES2, ABC_URL, page)
    nf.save_bank(_bank2(extra=[("ABC News", ABC_FEED, ABC_URL)]))
    lines = NOTE2.splitlines()
    at = next(i for i, ln in enumerate(lines) if ln.startswith(NBC_ROW_START))
    lines.insert(at + 1, ABC_ROW)
    world2.write_text("\n".join(lines) + "\n")


def abc_row(world2):
    return next(ln for ln in world2.read_text().splitlines() if ln.startswith("| ABC News |"))


def test_the_page_headline_wins_when_the_gate_can_read_the_page(world2, monkeypatch):
    _with_abc(world2, monkeypatch, _page(ABC_PAGE + " - ABC News", "Lawmakers spoke."))
    rep = ng.Gate(world2, fix=False).run()
    warn = found(rep, "WARN", "headline-page-differs")
    assert len(warn) == 1 and "Republicans and Dems speak out" in warn[0].msg
    assert not found(rep, "FAIL", "headline-differs"), "the feed's text is the outlet's own text too: a warning, not a failure"

    rep = ng.Gate(world2, fix=True).run()
    assert abc_row(world2) == f'| ABC News | ["{ABC_PAGE}"]({ABC_URL}) | {lean("ABC News")} |'
    fixed = [f for f in found(rep, "FIXED", "framing-row") if "ABC News" in f.msg]
    assert len(fixed) == 1 and "text on the page" in fixed[0].msg and "Lawmakers criticize Huang" in fixed[0].msg
    assert fixed[0].was == ABC_ROW

    # the next run meets a wall on that page: the row keeps the wording that the earlier run read
    monkeypatch.setitem(PAGES2, ABC_URL, (403, ""))
    rep = ng.Gate(world2, fix=True).run()
    assert abc_row(world2) == f'| ABC News | ["{ABC_PAGE}"]({ABC_URL}) | {lean("ABC News")} |'
    assert not [f for f in found(rep, "FIXED", "framing-row") if "ABC News" in f.msg]


def test_the_feed_headline_stays_when_the_page_is_a_wall_or_a_notice(world2, monkeypatch):
    for page in ((403, ""), _page("Just a moment...", "Checking your browser."), _page("ABC News: Breaking News and Videos", "Sign in to read.")):
        _with_abc(world2, monkeypatch, page)
        rep = ng.Gate(world2, fix=True).run()
        assert abc_row(world2) == ABC_ROW, page[1][:60]
        assert not found(rep, "WARN", "headline-page-differs") and not [f for f in found(rep, "FIXED", "framing-row") if "ABC News" in f.msg]


def test_a_wording_that_is_neither_the_page_s_nor_the_feed_s_fails_a_plain_check(world2, monkeypatch):
    _with_abc(world2, monkeypatch, _page(ABC_PAGE, "Lawmakers spoke."))
    world2.write_text(world2.read_text().replace(ABC_FEED, "Lawmakers furious at Nvidia chief after secret hearing"))
    rep = ng.Gate(world2, fix=False).run()
    fail = found(rep, "FAIL", "headline-differs")
    assert len(fail) == 1 and "The page of ABC News has" in fail[0].msg
    ng.Gate(world2, fix=True).run()
    assert ABC_PAGE in abc_row(world2)


def test_a_plain_check_writes_no_headline_store(world2, monkeypatch):
    _with_abc(world2, monkeypatch, _page(ABC_PAGE, "Lawmakers spoke."))
    ng.Gate(world2, fix=False).run()
    assert not ng.page_heads_path(DAY).exists()
    ng.Gate(world2, fix=True).run()
    assert ng.read_json(ng.page_heads_path(DAY)) == {ABC_URL: ABC_PAGE}


# ---------------------------------------------------------------- the two sections that go to the public page

def test_personal_line_in_a_shared_section_gets_a_warning_and_a_marked_line_gets_none(world2, tmp_path):
    text = world2.read_text()
    text = text.replace(f"The Senate passed the bill. [NPR]({NPR_URL})\n",
                        f"The Senate passed the bill. [NPR]({NPR_URL})\n\n**For you:** Your filing is due on Friday.\n\n"
                        "See [[Shutdown log]] for the dates.\n\n> [!alex] correction\n> You were at the vote.\n")
    text = text.replace("- **A strike.** Moscow hit Kyiv.", "- **A strike near your street.** Moscow hit Kyiv.")
    text = text.replace("- **A roster note.** A player is out this week.", "- **A roster note.** Your player is out this week.")
    world2.write_text(text)
    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "share-config.json").write_text(json.dumps({"private_terms": ["Kansas Department of Labor"]}))
    rep = ng.Gate(world2, fix=True).run()
    lines = world2.read_text().splitlines()
    got = sorted((lines[f.line - 1][:34], f.msg.split(",")[0]) for f in found(rep, "WARN", "shared-personal"))
    assert got == [
        ("- **A strike near your street.** M", "This line speaks to the reader"),
        ("- **The portal is down.** The Kans", "This line has a private term"),
        ("See [[Shutdown log]] for the dates", "This line links a vault note"),
    ]
    # The marked line, the callout and the line of another section are left out of the page or are not in it, with no warning.
    assert rep.counts["shared_left_out"] == 6
    assert "Kansas Department of Labor" not in " ".join(f.msg for f in found(rep, "WARN", "shared-personal"))
    assert "> [!alex] correction" in lines and "> You were at the vote." in lines          # a callout is never changed


def test_fix_records_the_hash_of_the_shared_sections_and_a_plain_check_records_nothing(world2):
    rep = ng.Gate(world2, fix=False).run()
    assert "shared_sha" not in rep.counts and not ng.report_path(DAY).exists()
    rep = ng.Gate(world2, fix=True).run()
    lines = world2.read_text().splitlines()
    assert rep.counts["shared_sha"] == ng.ns.shared_hash(lines) and len(rep.counts["shared_sha"]) == 64
    assert json.loads(ng.report_path(DAY).read_text())["counts"]["shared_sha"] == rep.counts["shared_sha"]
    world2.write_text(world2.read_text().replace("The Senate passed the bill.", "The Senate passed the bill on Friday."))
    assert ng.ns.shared_hash(world2.read_text().splitlines()) != rep.counts["shared_sha"]
