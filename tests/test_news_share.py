"""Tests for news/news_share.py and news/news_page.py: the shared edition of the news note and its page.

The note is planted text. It has lines that are for the one reader of the note (a "For you" line, lines in
the second person, a vault link) next to lines that only quote the word "you". No test reaches the network.
"""

import json
import os
import re
import subprocess
import sys
from html.parser import HTMLParser

import pytest

from conftest import REPO, load_script

npg = load_script("news/news_page.py")
ns = npg.ns                     # the module object that the page reads, so the two agree on each class

DAY = "2026-12-11"
AP = "https://apnews.com/article/portals-b545"
WAPO = "https://www.washingtonpost.com/business/2026/12/09/portals/"
BREIT = "https://www.breitbart.com/tech/2026/12/10/ai-powered/"
DW = "https://www.dw.com/en/portals/a-1"
HILL = "https://thehill.com/homenews/house/1-war-powers/"
MARKET = "https://polymarket.com/event/a/b"
KCUR = "https://www.kcur.org/2026-12-10/portal-down"
BEACON = "https://thebeaconnews.org/stories/2026/12/10/zones/"
KSHB = "https://www.kshb.com/news/local-news/streetcar"
ORBIT = "https://www.bbc.co.uk/news/articles/c1"
REGISTER = "https://www.federalregister.gov/d/1"

NOTE = f"""---
date: {DAY}
verified: "{DAY} 08:44 (pass)"
generated: "{DAY} 07:20"
---

# News Briefing: Friday, December 11, 2026

*Generated 07:20 CST. 11-minute read.*

---

## Top Stories

### 1. Cyberattacks take down unemployment portals in at least 17 states
Attackers hit state systems, and a governor said "you cannot file a claim today" on Tuesday.

**How it is framed:**

| Outlet | Headline | Lean |
|--------|----------|------|
| AP | ["Cyberattacks are affecting claims: what you need to know"]({AP}) | Lean Left |
| The Washington Post | ["Unemployment sites in more than a dozen states hit"]({WAPO}) | Lean Left |
| Breitbart | ["AI-Powered Cyberattacks Disrupt Unemployment Systems"]({BREIT}) | Right |
| The Local Sheet | "Portals are down" | Not rated |

> **Framing divergence**: Medium. Breitbart's headline states "AI-powered" as fact.

*No open market on this story.*

**Epistemic note:** If you file a claim, examine your account for changes.

**For you:** Your weekly claim is due on Sunday.

**Sources:** [AP]({AP}) | [The Washington Post]({WAPO}) | [Breitbart]({BREIT}) | [DW]({DW})

---

### 2. House passes a fourth Iran war powers resolution, 213-208
Four Republicans voted yes. The resolution goes to the Senate.

It is the first such vote since the midterms.

**Prediction market context:** [Congress passes the resolution by March 31, 2027?]({MARKET}) on Polymarket: 68.5% (-4.5 points in 24 h, +3.5 in 7 d). Thin market.

**Epistemic note:** The outlets do not agree on the count of absent members.

**Sources:** [The Hill]({HILL}) | [AP]({AP})

---

### 3. What the new rule does to your paycheck
The rule starts in January.

**Sources:** [AP]({AP})

---

### 4. Car bomb in central Kyiv kills at least four
A blast on Velyka Street killed at least four people.

| Region | Count |
|--------|-------|
| Kyiv | 4 |
| Near you | 0 |

**Sources:** [DW]({DW})

---

## In Your Orbit
*Stories in your fields.*

- **A private item.** It matters because of the interview on Tuesday. [BBC]({ORBIT})

---

## Washington

- **One rule is final.** It binds agencies from January 8. [Federal Register]({REGISTER})

---

## Kansas City

- **Kansas unemployment portal is down after a cyberattack.** Kansans cannot file claims until it returns. [KCUR]({KCUR})
- **A zone vote is near your street.** The city can vote next week. [The Beacon]({BEACON})
  It is two blocks from the house.
- **Streetcar derailed after a semi ran a red light.** See [[Streetcar reports]]. [KSHB]({KSHB})
- **KC plans large incentive zones.** Kansas City Public Schools asked officials to halt one zone. [The Beacon]({BEACON}) | [KCUR]({KCUR})
- **Council moves the vote.** The council moved the vote to Thursday.
  The clerk posted the agenda. [KSHB]({KSHB})

---

## Blind Spots

- **A story that few outlets carried.** Text. [DW]({DW})

---

*Verification: 70 links tested: 69 answer, 1 behind a bot wall, 0 dead. 13 quoted headlines match their article or feed. A second reader (a model) tested 133 claims against the cited pages: 1 corrected, 0 dismissed after a second look, 0 open. No open finding. news-gate, {DAY} 08:44.*
"""

# Text that must stay with the one reader of the note: personal lines, and the sections that are not shared.
PRIVATE = ("examine your account", "weekly claim", "your paycheck", "The rule starts in January", "Near you",
           "near your street", "two blocks from the house", "Streetcar reports", "Streetcar derailed",
           "A private item", "the interview on Tuesday", "One rule is final", "few outlets carried", ORBIT, REGISTER)


def render(text: str = NOTE, private: tuple[str, ...] = ()):
    return ns.render(text.splitlines(), DAY, private)


def line_of(fragment: str, text: str = NOTE) -> int:
    found = [i + 1 for i, ln in enumerate(text.splitlines()) if fragment in ln]
    assert len(found) == 1, (fragment, found)
    return found[0]


def flat(ed) -> str:
    return json.dumps(ns.as_dict(ed), ensure_ascii=False)


# ---------------------------------------------------------------- the edition

def test_edition_holds_only_the_two_shared_sections_without_the_personal_lines():
    text = flat(render())
    for words in PRIVATE:
        assert words not in text, words


def test_each_line_that_is_left_out_is_recorded_with_its_line_number_and_reason():
    got = [(lo.line, lo.why) for lo in render().left_out]
    assert got == [
        (line_of("examine your account"), "speaks to the reader"),
        (line_of("weekly claim"), "marked For you"),
        (line_of("your paycheck"), "speaks to the reader, and its story goes with it"),
        (line_of("Near you"), "speaks to the reader"),
        (line_of("near your street"), "speaks to the reader"),
        (line_of("two blocks from the house"), "part of an item that was left out"),
        (line_of("Streetcar reports"), "links a vault note"),
    ]
    assert render().left_out[1].text == "**For you:** Your weekly claim is due on Sunday."


def test_story_keeps_the_words_of_other_people_that_have_the_word_you():
    st = render().stories[0]
    assert st.n == 1
    assert st.title == "Cyberattacks take down unemployment portals in at least 17 states"
    assert st.text == ['Attackers hit state systems, and a governor said "you cannot file a claim today" on Tuesday.']
    assert [(f.outlet, f.headline, f.url, f.lean) for f in st.frames] == [
        ("AP", "Cyberattacks are affecting claims: what you need to know", AP, "Lean Left"),
        ("The Washington Post", "Unemployment sites in more than a dozen states hit", WAPO, "Lean Left"),
        ("Breitbart", "AI-Powered Cyberattacks Disrupt Unemployment Systems", BREIT, "Right"),
        ("The Local Sheet", "Portals are down", "", "Not rated"),
    ]
    assert (st.divergence, st.divergence_text) == ("Medium", 'Breitbart\'s headline states "AI-powered" as fact.')
    assert st.market is None                    # "No open market on this story" is not a market
    assert st.notes == []                       # its one labeled line spoke to the reader
    assert st.sources == [("AP", AP), ("The Washington Post", WAPO), ("Breitbart", BREIT), ("DW", DW)]


def test_story_with_a_market_two_paragraphs_and_a_labeled_line():
    st = render().stories[1]
    assert st.text == ["Four Republicans voted yes. The resolution goes to the Senate.",
                       "It is the first such vote since the midterms."]
    assert st.frames == [] and st.divergence == ""
    m = st.market
    assert (m.question, m.url, m.venue, m.percent, m.change, m.thin) == (
        "Congress passes the resolution by March 31, 2027?", MARKET, "Polymarket", 68.5,
        "-4.5 points in 24 h, +3.5 in 7 d", True)
    assert [(n.label, n.text) for n in st.notes] == [
        ("Epistemic note", "The outlets do not agree on the count of absent members.")]
    assert st.sources == [("The Hill", HILL), ("AP", AP)]


def test_story_with_a_personal_title_is_left_out_and_the_next_story_takes_its_number():
    ed = render()
    assert [(st.n, st.title) for st in ed.stories] == [
        (1, "Cyberattacks take down unemployment portals in at least 17 states"),
        (2, "House passes a fourth Iran war powers resolution, 213-208"),
        (3, "Car bomb in central Kyiv kills at least four"),
    ]


def test_table_that_is_not_a_framing_table_becomes_notes_without_its_personal_row():
    st = render().stories[2]
    assert st.frames == []
    assert [(n.label, n.text) for n in st.notes] == [("", "Kyiv · 4")]


def test_story_with_no_text_under_its_title_is_not_in_the_edition():
    text = NOTE.replace("A blast on Velyka Street killed at least four people.\n", "")
    assert [st.title for st in render(text).stories][-1].startswith("House passes")


def test_market_line_shapes():
    m = ns._market("[Will X happen?](https://polymarket.com/event/x) on Polymarket: 12.5% (-2 points in 24 h, -3 in 7 d).")
    assert (m.question, m.venue, m.percent, m.change, m.thin) == ("Will X happen?", "Polymarket", 12.5, "-2 points in 24 h, -3 in 7 d", False)
    m = ns._market("[Will X happen?](https://manifold.markets/u/x) (Yes) on Manifold: 7%")
    assert (m.question, m.url, m.venue, m.percent, m.change) == ("Will X happen? (Yes)", "https://manifold.markets/u/x", "Manifold", 7.0, "")
    free = "Traders on two sites put it near 40%."
    m = ns._market(free)
    assert (m.text, m.question, m.percent) == (free, "", None)


def test_kansas_city_items_and_their_sources():
    got = [(it.headline, it.text, it.sources) for it in render().items]
    assert got == [
        ("Kansas unemployment portal is down after a cyberattack.", "Kansans cannot file claims until it returns.", [("KCUR", KCUR)]),
        ("KC plans large incentive zones.", "Kansas City Public Schools asked officials to halt one zone.",
         [("The Beacon", BEACON), ("KCUR", KCUR)]),
        ("Council moves the vote.", "The council moved the vote to Thursday. The clerk posted the agenda.", [("KSHB", KSHB)]),
    ]


def test_private_terms_remove_each_line_that_has_one():
    ed = render(private=("breitbart", "Velyka"))
    text = flat(ed)
    assert "breitbart" not in text.lower() and "Velyka" not in text
    first = ed.stories[0]
    assert [f.outlet for f in first.frames] == ["AP", "The Washington Post", "The Local Sheet"]
    assert first.divergence == "" and first.sources == []       # those two lines named the term
    assert [st.title for st in ed.stories] == [first.title, "House passes a fourth Iran war powers resolution, 213-208"]
    assert {lo.why for lo in ed.left_out} >= {"has a private term"}


def test_private_term_is_a_whole_word_and_an_empty_term_does_nothing():
    ed = render(private=("port", "  ", ""))
    assert len(ed.stories) == 3 and len(ed.stories[0].frames) == 4
    assert [lo.why for lo in ed.left_out] == [lo.why for lo in render().left_out]


@pytest.mark.parametrize("line, why", [
    ("**For you:** The filing is due on Friday.", "marked For you"),
    ("- **For you (Kansas claimants):** The portal is down.", "marked For you"),
    ("The change matters to your claim.", "speaks to the reader"),
    ("See [[Unemployment log]] for the dates.", "links a vault note"),
    ('The governor said "you must wait" on Tuesday.', ""),
    ("AP asks [what you need to know](https://apnews.com/a).", ""),
    ("The portal is down in 17 states.", ""),
])
def test_personal(line, why):
    assert ns.personal(line) == why


def test_checks_read_the_gate_stamp_and_the_gate_line():
    c = render().checks
    assert (c.passed, c.at, c.dead_links, c.second_reader) == (True, "08:44", 0, True)
    failed = render(NOTE.replace("08:44 (pass)", "09:10 (fail: 2 errors)")).checks
    assert (failed.passed, failed.at) == (False, "09:10")
    none = render(re.sub(r"A second reader \(a model\) tested .*? 0 open", "No second reader tested the prose against the cited pages", NOTE)).checks
    assert none.second_reader is False
    bare = render("\n".join(ln for ln in NOTE.splitlines() if not ln.startswith(("verified:", "*Verification:")))).checks
    assert (bare.passed, bare.at, bare.dead_links, bare.second_reader) == (False, "", None, None)


def test_note_with_no_shared_section_gives_an_empty_edition():
    ed = render("---\ndate: 2026-12-11\n---\n\n## Washington\n\n- **One rule.** Text.\n")
    assert (ed.stories, ed.items, ed.left_out) == ([], [], [])
    assert 'id="kc"' not in npg.page(ed) and "toc-local" not in npg.page(ed)


# ---------------------------------------------------------------- the page

VOID = {"meta", "link", "br", "hr", "img", "input"}
TAGS = {"html", "head", "meta", "title", "link", "script", "body", "header", "div", "a", "svg", "path", "circle", "span",
        "button", "main", "p", "h1", "h2", "h3", "time", "nav", "ol", "ul", "li", "section", "article", "i", "strong",
        "em", "progress", "footer"}


class Walk(HTMLParser):
    """Reads a page: its tags in order, each attribute name, each link, the text that a reader sees."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.errors: list[str] = []
        self.tags: list[str] = []
        self.names: list[str] = []
        self.hrefs: list[str] = []
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.names += [k for k, _ in attrs]
        self.hrefs += [v for k, v in attrs if k == "href" and v]
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.tags.append(tag)
        self.names += [k for k, _ in attrs]

    def handle_endtag(self, tag):
        if self.stack and self.stack[-1] == tag:
            self.stack.pop()
        else:
            self.errors.append(f"</{tag}> while {self.stack[-3:]} is open")

    def handle_data(self, data):
        if "script" not in self.stack:
            self.text.append(data)


def walk(page: str) -> Walk:
    w = Walk()
    w.feed(page)
    w.close()
    return w


def test_page_has_no_personal_line_and_no_text_of_another_section():
    page = npg.page(render())
    for words in PRIVATE:
        assert words not in page, words


def test_page_tags_are_balanced_and_from_the_known_set():
    w = walk(npg.page(render()))
    assert w.errors == [] and w.stack == []
    assert set(w.tags) <= TAGS, set(w.tags) - TAGS
    assert w.tags.count("script") == 2          # the two theme scripts. A draft counts no visit
    assert not [n for n in w.names if n.startswith("on")]


def test_each_link_of_the_page_is_a_link_of_the_shared_sections_or_a_fixed_address():
    site = npg.Site()
    ed = render()
    shared = {url for st in ed.stories for _n, url in st.sources} | {f.url for st in ed.stories for f in st.frames if f.url}
    shared |= {st.market.url for st in ed.stories if st.market} | {url for it in ed.items for _n, url in it.sources}
    fixed = {site.home, site.css, npg.ALLSIDES, npg.CC_BY_NC}
    hrefs = walk(npg.page(ed, site)).hrefs
    assert {AP, WAPO, BREIT, DW, HILL, MARKET, KCUR, BEACON, KSHB} <= set(hrefs)
    for h in hrefs:
        assert h.startswith("#") or h in shared or h in fixed, h


def test_page_shows_the_parts_of_a_story():
    page = npg.page(render())
    assert "<title>MIST News: Friday, December 11, 2026</title>" in page
    assert '<time datetime="2026-12-11">Friday, December 11, 2026</time>' in page
    assert page.count('<article class="story border" id="s') == 3 and page.count('<li class="item">') == 3
    assert (page.count('class="frame l-lean-left"'), page.count('class="frame l-right"'), page.count('class="frame l-none"')) == (2, 1, 1)
    cells = re.findall(r'<li class="(l-[a-z-]+)( empty)?"><span class="seg-name">[^<]+</span><span class="seg-n">(\d+)</span>', page)
    assert cells == [("l-left", " empty", "0"), ("l-lean-left", "", "2"), ("l-center", " empty", "0"),
                     ("l-lean-right", " empty", "0"), ("l-right", "", "1")]
    assert '<span class="headline">“Portals are down”</span>' in page        # no link in the note, so none on the page
    assert f'<a class="headline" href="{AP}" rel="noopener">“Cyberattacks are affecting claims: what you need to know”</a>' in page
    assert 'class="divergence d-medium"' in page and '<strong class="level">Medium</strong>' in page
    assert '<span class="pct">68.5%</span><progress class="meter" value="68.5" max="100">68.5%</progress>' in page
    assert '<span class="change">-4.5 points in 24 h, +3.5 in 7 d</span> <span class="thin">Thin market</span>' in page
    assert '<p class="note"><span class="label">Epistemic note</span> The outlets do not agree' in page
    assert '<a class="toc-local" href="#kc">Kansas City: 3 local stories</a>' in page
    assert "Tested at 8:44 a.m. Central: no link is dead" in page and 'class="tested"' in page


def test_market_line_of_another_shape_is_shown_as_the_note_has_it():
    free = "Traders on two sites put it near 40%."
    page = npg.page(render(re.sub(r"(?m)^(\*\*Prediction market context:\*\*) .*$", rf"\1 {free}", NOTE)))
    assert f'<p class="market plain"><span class="label">Prediction market</span> {free}</p>' in page
    assert "<progress" not in page


HOSTILE = NOTE.replace(
    "### 4. Car bomb in central Kyiv kills at least four\nA blast on Velyka Street killed at least four people.",
    '### 4. <script>alert(1)</script> & <b>bold</b>\n'
    'Text <img src=x onerror=alert(1)> with [a link](https://evil.example/"onmouseover="alert(1)) '
    "and [a script link](javascript:alert(1)) and [a good link](https://ok.example/a?b=1&c=2).\n\n"
    "| Outlet | Headline | Lean |\n|---|---|---|\n"
    '| <i>Evil</i> Outlet | ["<script>x()</script> headline"](https://ok.example/h) | <u>Center</u> |',
).replace("**Sources:** [DW]({0})\n\n---\n\n## In Your Orbit".format(DW),
          "**Sources:** [<b>Src</b>](https://ok.example/s)\n\n---\n\n## In Your Orbit",
).replace("- **Council moves the vote.**", '- **<u>Council</u> "moves" the vote.** <script>y()</script>')


def test_text_of_the_note_cannot_put_a_tag_a_script_or_a_bad_link_on_the_page():
    ed = render(HOSTILE)
    assert ed.stories[-1].title == "<script>alert(1)</script> & <b>bold</b>"      # the edition keeps the words
    page = npg.page(ed)
    w = walk(page)
    assert w.errors == [] and w.stack == []
    assert set(w.tags) <= TAGS and w.tags.count("script") == 2
    assert "img" not in w.tags and "b" not in w.tags and "u" not in w.tags
    assert not [n for n in w.names if n.startswith("on")]
    for raw in ("<script>alert", "<script>x()", "<script>y()", "<img", "<b>", "<u>", "<i>Evil", "javascript:alert(1)\"", "evil.example"):
        assert raw not in page, raw
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; &lt;b&gt;bold&lt;/b&gt;" in page
    assert '<a href="https://ok.example/a?b=1&amp;c=2" rel="noopener">a good link</a>' in page
    assert "https://ok.example/a?b=1&c=2" in w.hrefs and not [h for h in w.hrefs if "evil" in h or h.startswith("javascript")]
    assert "<title>MIST News: Friday, December 11, 2026</title>" in page
    assert 'content="Cyberattacks take down' in page and "&lt;script&gt;alert(1)&lt;/script&gt;" in page.split("</head>")[0]


def test_link_takes_only_http_addresses_without_quotes():
    assert npg.link("https://a.example/x?y=1&z=2", "t") == '<a href="https://a.example/x?y=1&amp;z=2" rel="noopener">t</a>'
    for bad in ("javascript:alert(1)", "data:text/html,x", "//a.example/x", "https://a.example/\"x", "https://a.example/<x>",
                "https://a.example/ x", "", "ftp://a.example/x"):
        assert npg.link(bad, "t") == "t", bad


def test_site_addresses_go_on_the_page_only_when_they_are_safe():
    site = npg.Site(name="The Base Rate Times", motto="Update your priors.", url="https://site.example/news/2026-12-11/",
                    counter="https://site.goatcounter.com/count", report="https://github.com/o/r/issues", archive="../")
    page = npg.page(render(), site)
    assert '<h1 class="nameplate">The Base Rate Times</h1>' in page and '<span class="motto">Update your priors.</span>' in page
    assert '<link rel="canonical" href="https://site.example/news/2026-12-11/">' in page
    assert '<script data-goatcounter="https://site.goatcounter.com/count" async src="//gc.zgo.at/count.js"></script>' in page
    assert '<a href="https://github.com/o/r/issues" rel="noopener">Report it here</a>' in page
    assert '<a href="../">Earlier editions</a>' in page
    bad = npg.page(render(), npg.Site(url="javascript:x", counter='https://x.example/"><script>', report="mailto:a@b.example"))
    assert "canonical" not in bad and "goatcounter" not in bad and "Report it here" not in bad
    assert walk(bad).tags.count("script") == 2


@pytest.mark.parametrize("checks, words", [
    (dict(passed=True, at="08:44", dead_links=0, second_reader=True),
     "Tested at 8:44 a.m. Central: no link is dead, each quoted headline was compared with the outlet's page or feed, "
     "and a second model compared each statement with the pages that it cites."),
    (dict(passed=True, at="13:05", dead_links=0, second_reader=False),
     "Tested at 1:05 p.m. Central: no link is dead, and each quoted headline was compared with the outlet's page or feed. "
     "No second model read the text today."),
    (dict(passed=True, at="00:07", dead_links=None, second_reader=None),
     "Tested at 12:07 a.m. Central: each quoted headline was compared with the outlet's page or feed."),
    (dict(passed=False, at="08:44", dead_links=2, second_reader=True), "This edition did not pass its tests."),
])
def test_tested_says_only_what_the_gate_stamp_says(checks, words):
    assert npg.tested(ns.Checks(**checks)) == words


def test_page_of_a_note_that_did_not_pass_says_so():
    page = npg.page(render(NOTE.replace("08:44 (pass)", "08:44 (fail: 1 error)")))
    assert '<p class="tested failed">Written by an AI model. This edition did not pass its tests.' in page


def test_small_helpers():
    assert [npg.lean_class(x) for x in ("Left", "Lean Left", "Center", "Lean Right", "Right", "Not rated", "")] == [
        "l-left", "l-lean-left", "l-center", "l-lean-right", "l-right", "l-none", "l-none"]
    assert npg.long_date("2026-12-01") == "Tuesday, December 1, 2026"
    assert npg.clock("12:00") == "12:00 p.m." and npg.clock("soon") == "soon"
    assert npg.plain("**Bold** and [a link](https://a.example/x) and *more*") == "Bold and a link and more"
    assert npg.inline("**Bold** <b> [a *link*](https://a.example/x)") == (
        '<strong>Bold</strong> &lt;b&gt; <a href="https://a.example/x" rel="noopener">a <em>link</em></a>')


# ---------------------------------------------------------------- the command

@pytest.fixture
def notes(tmp_path):
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / f"{DAY}.md").write_text(NOTE)
    return tmp_path


def run(notes, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "NEWS_NOTES_DIR": str(notes / "notes"), "NEWS_STATE_DIR": str(notes / "state"), "NEWS_OFFLINE": "1"}
    return subprocess.run([sys.executable, str(REPO / "news/bin/news-share"), *args], env=env, capture_output=True, text=True, timeout=60)


def test_command_render_shows_the_edition_and_the_lines_that_it_leaves_out(notes):
    r = run(notes, "render", "--day", DAY)
    assert r.returncode == 0, r.stderr
    assert f"{DAY}: 3 stories, 3 Kansas City items. Gate stamp: {DAY} 08:44 (pass)." in r.stdout
    assert f"LEFT OUT line {line_of('weekly claim')} (marked For you): **For you:** Your weekly claim is due on Sunday." in r.stdout
    assert r.stdout.count("LEFT OUT line") == 7


def test_command_render_json_is_the_edition_as_data(notes):
    r = run(notes, "render", "--day", DAY, "--json")
    data = json.loads(r.stdout)
    assert data["day"] == DAY and [st["n"] for st in data["stories"]] == [1, 2, 3]
    assert data["stories"][1]["market"]["percent"] == 68.5 and data["checks"]["passed"] is True
    assert "left_out" not in data and len(data["items"]) == 3
    for words in PRIVATE:
        assert words not in r.stdout, words


def test_command_page_writes_one_local_file(notes):
    out = notes / "out" / "index.html"
    out.parent.mkdir()
    r = run(notes, "page", "--day", DAY, "--out", str(out), "--css", "look.css", "--name", "The Base Rate Times", "--motto", "Update your priors.")
    assert r.returncode == 0, r.stderr
    assert "3 stories, 3 local items, 7 lines of the note left out" in r.stdout
    page = out.read_text()
    assert '<link rel="stylesheet" href="look.css">' in page and '<h1 class="nameplate">The Base Rate Times</h1>' in page
    assert [p.name for p in out.parent.iterdir()] == ["index.html"]            # no temporary file stays
    for words in PRIVATE:
        assert words not in page, words


def test_command_says_when_the_day_has_no_note(notes):
    r = run(notes, "render", "--day", "2026-12-12")
    assert r.returncode == 1 and "no news note for 2026-12-12" in r.stderr
    r = run(notes, "page", "--day", "2026-12-12", "--out", str(notes / "x.html"))
    assert r.returncode == 1 and not (notes / "x.html").exists()
