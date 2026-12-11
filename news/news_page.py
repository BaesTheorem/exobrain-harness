"""The public pages of the shared edition: the page of one day, the list of all days, and the feed.

A page shows the stories and the local items of an Edition (news_share). A style sheet that is not part of
this module gives it its look: news/page/news.css, and news/DESIGN.md has the rules of that look.

INVARIANTS
- A page holds the text and the links of its editions, and the fixed words of this module (labels, the
  method note, the credits). It reads no other part of a note.
- Each piece of note text is escaped before it goes into a page or the feed, and a link is http or https
  only. The note can put no tag, no script and no style on a page.
- A page shows all its text with scripts off. Its scripts set the color theme, and one more counts the visit
  when the site has a counter.
- The same editions and the same Site give the same text: no clock and no random value is read.
- No network and no file writes: each function returns text.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import news_note as nn
import news_share as ns

SAFE_URL = re.compile(r"^https?://[^\s<>\"']+$")
SAFE_REF = re.compile(r"^(?:https?://[^\s<>\"']+|/(?!/)[^\s<>\"']*)$")    # a URL, or a path from the root of the site
BASE = re.compile(r"^/(?:[A-Za-z0-9._-]+/)*$")
ORIGIN = re.compile(r"^https?://[A-Za-z0-9.-]+(?::\d+)?$")
DAY = re.compile(r"^\d{4}-\d\d-\d\d$")
BOLD = re.compile(r"\*\*(.+?)\*\*")
ITALIC = re.compile(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
ZONE = ZoneInfo("America/Chicago")      # the gate stamps a note in this zone
FEED_DAYS = 30
UNIT = re.compile(r"(\d) (h|d)\b")     # "24 h", "7 d": a number and the unit of its time span

ALLSIDES = "https://www.allsides.com/media-bias/ratings"
CC_BY_NC = "https://creativecommons.org/licenses/by-nc/4.0/"
GENERATED = "<!-- A script makes this page from the data of its edition. A change that is made here is lost at the next run. -->"

# The two icons of the theme button. The mark of the site is not here: it is a file of the look (Site.mark).
MOON = ('<svg class="icon-moon" width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">'
        '<path d="M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5a8.5 8.5 0 1 0 11 11Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg>')
SUN = ('<svg class="icon-sun" width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">'
       '<circle cx="12" cy="12" r="4.4" stroke="currentColor" stroke-width="1.8"/>'
       '<path d="M12 2.5v2.4M12 19.1v2.4M2.5 12h2.4M19.1 12h2.4M5.3 5.3l1.7 1.7M17 17l1.7 1.7M18.7 5.3 17 7M7 17l-1.7 1.7" '
       'stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>')

# The theme is the one that the reader set on the site (the localStorage key Site.theme_key), then the one of the device.
THEME_KEY = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
THEME_FIRST = ("(function(){var t=null,q=/[?&]theme=(dark|light)/.exec(location.search);"
               "try{t=localStorage.getItem('THEME_KEY')}catch(e){}if(q)t=q[1];"
               "if(t!=='dark'&&t!=='light')t=window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light';"
               "document.documentElement.setAttribute('data-theme',t);})();")
THEME_LAST = ("(function(){var r=document.documentElement;"
              "function set(t,save){r.setAttribute('data-theme',t);if(save){try{localStorage.setItem('THEME_KEY',t)}catch(e){}}}"
              "var k=document.getElementById('theme-toggle');"
              "if(k)k.addEventListener('click',function(){set(r.getAttribute('data-theme')==='dark'?'light':'dark',true)});"
              "if(window.matchMedia)matchMedia('(prefers-color-scheme: dark)').addEventListener('change',function(e){"
              "var s=null;try{s=localStorage.getItem('THEME_KEY')}catch(x){}"
              "if(s!=='dark'&&s!=='light')set(e.matches?'dark':'light',false)});})();")
# On a wide screen the local items are a rail at the side. A rail that is shorter than the window gets the class "short".
RAIL_FIT = ("(function(){var r=document.querySelector('.local');if(!r)return;"
            "function fit(){r.classList.toggle('short',r.offsetHeight+32<=window.innerHeight)}"
            "fit();window.addEventListener('resize',fit);"
            "if(document.fonts&&document.fonts.ready)document.fonts.ready.then(fit);})();")


@dataclass
class Site:
    """The fixed words and addresses of the pages. An address that is "" or not safe leaves its link off the page."""
    name: str = "MIST News"
    kicker: str = "Daily edition"
    motto: str = ""
    promise: str = ("The day's largest stories, the headlines that outlets on the left and on the right gave them, "
                    "and the odds from prediction markets. Then Kansas City.")
    css: str = "news.css"   # the style sheet of a page that stands alone. With `base`, the sheet is base + "news.css"
    css_tag: str = ""       # letters and digits that change when the sheet changes, so a browser gets the new sheet
    home_name: str = ""     # the site that the pages are a part of. "" names no owner
    home: str = ""          # the address of that site
    mark: str = ""          # the SVG markup of that site's mark, from the look folder. It is not note text
    theme_key: str = "theme"    # the localStorage key of the reader's theme. A site that has one gives its own key
    origin: str = ""        # "https://site.example". With it, a page gives its public address and the site has a feed
    base: str = ""          # "/news/": the folder of the pages on the site. "" is one page that stands alone
    icon: str = ""          # the address of the site icon
    report: str = ""        # where a reader reports an error
    counter: str = ""       # the GoatCounter address of the site. "" counts no visit (a draft)
    noindex: bool = False   # ask search engines to keep the pages out of their index


def _base(site: Site) -> str:
    return site.base if BASE.match(site.base) else ""


def _origin(site: Site) -> str:
    return site.origin if _base(site) and ORIGIN.match(site.origin) else ""


def day_path(site: Site, day: str) -> str:
    """The address of one day's page, from the root of the site. "" for a page that stands alone."""
    return f"{_base(site)}{day}/" if _base(site) and DAY.match(day) else ""


def public(site: Site, path: str) -> str:
    """The full public address of a path of the site. "" when the site has no origin."""
    return _origin(site) + path if _origin(site) and path else ""


# ---------------------------------------------------------------- text of the note into HTML

def esc(text: str) -> str:
    return html.escape(CONTROL.sub("", text), quote=True)


def _emph(text: str) -> str:
    s = html.escape(CONTROL.sub("", text), quote=False)
    return ITALIC.sub(r"<em>\1</em>", BOLD.sub(r"<strong>\1</strong>", s))


def link(url: str, inner: str, cls: str = "") -> str:
    """A link to another site. An address that is not http or https gives the inner text with no link."""
    if not SAFE_URL.match(url):
        return inner
    c = f' class="{cls}"' if cls else ""
    return f'<a{c} href="{esc(url)}" rel="noopener">{inner}</a>'


def inline(md: str) -> str:
    """One line of Markdown as HTML: links, bold and italic. All other characters are text."""
    out: list[str] = []
    pos = 0
    for m in nn.LINK.finditer(md):
        out.append(_emph(md[pos:m.start()]))
        out.append(link(m.group(2), _emph(m.group(1))))
        pos = m.end()
    out.append(_emph(md[pos:]))
    return "".join(out)


def plain(md: str) -> str:
    """The visible words of a line of Markdown, for a title or a link preview."""
    return re.sub(r"\*+", "", nn.LINK.sub(lambda m: m.group(1), md)).strip()


def long_date(day: str) -> str:
    d = datetime.strptime(day, "%Y-%m-%d")
    return f"{d.strftime('%A, %B')} {d.day}, {d.year}"


def short_date(day: str) -> str:
    d = datetime.strptime(day, "%Y-%m-%d")
    return f"{d.strftime('%A, %B')} {d.day}"


def clock(at: str) -> str:
    """ "08:44" as "8:44 a.m." """
    try:
        t = datetime.strptime(at, "%H:%M")
    except ValueError:
        return at
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'a.m.' if t.hour < 12 else 'p.m.'}"


def summary(ed: ns.Edition) -> str:
    """The titles of the stories in one line, for a link preview and the feed."""
    lead = "; ".join(plain(st.title) for st in ed.stories)
    return lead if len(lead) <= 280 else lead[:277].rsplit(" ", 1)[0] + "..."


def stamp(ed: ns.Edition) -> str:
    """The time of the gate stamp of an edition, in the form of an Atom feed. Noon when the edition has no time."""
    try:
        t = datetime.strptime(f"{ed.day} {ed.checks.at or '12:00'}", "%Y-%m-%d %H:%M")
    except ValueError:
        t = datetime.strptime(ed.day, "%Y-%m-%d").replace(hour=12)
    return t.replace(tzinfo=ZONE).isoformat(timespec="seconds")


# ---------------------------------------------------------------- the parts of a story

def _scale(lean: str) -> str:
    """Five marks from left to right, with the mark of this lean set. It shows the lean with no color."""
    if lean not in ns.LEANS:
        return ""
    on = ns.LEANS.index(lean)
    marks = "".join('<i class="on"></i>' if k == on else "<i></i>" for k in range(len(ns.LEANS)))
    return f'<span class="scale" aria-hidden="true">{marks}</span>'


def _bars(level: str) -> str:
    """Three marks, with one, two or three set for Low, Medium and High."""
    n = {"low": 1, "medium": 2, "high": 3}.get(level.lower(), 0)
    marks = "".join('<i class="on"></i>' if k < n else "<i></i>" for k in range(3))
    return f'<span class="bars" aria-hidden="true">{marks}</span>'


def _frame(f: ns.Frame) -> str:
    words = f"“{_emph(f.headline)}”"
    headline = link(f.url, words, "headline")
    if headline == words:                             # no link that the page can carry
        headline = f'<span class="headline">{words}</span>'
    return (f'<li class="frame"><span class="outlet">{esc(f.outlet)}</span>'
            f'<span class="lean">{_scale(f.lean)}<span class="lean-name">{esc(f.lean or "Not rated")}</span></span>'
            f"{headline}</li>")


def _units(text: str) -> str:
    """Put a no-break space between a number and the unit of its time span, so that no line starts with the unit."""
    return UNIT.sub("\\1\u00a0\\2", text)


def _market(m: ns.Market) -> str:
    if m.percent is None or not m.question:
        return f'<p class="market plain"><span class="label">Prediction market</span> {inline(m.text)}</p>'
    bits = [f'<span class="venue">{esc(m.venue)}</span>']
    if m.change:
        bits.append(f'<span class="change">{_units(esc(m.change))}</span>')
    if m.thin:
        bits.append('<span class="thin">Thin market</span>')
    return ('<div class="market"><span class="label">Prediction market</span>'
            f'<span class="pct">{m.percent:g}%</span>'
            f'<span class="question">{link(m.url, _emph(m.question))}</span>'
            f'<span class="market-meta">{" ".join(bits)}</span></div>')


def _sources(found: list[tuple[str, str]], label: str = "Sources") -> str:
    if not found:
        return ""
    links = "".join(f"<li>{link(url, esc(name))}</li>" for name, url in found)
    return f'<div class="sources"><span class="label">{label}</span><ul>{links}</ul></div>'


def _story(st: ns.Story) -> str:
    out = [f'<article class="story" id="s{st.n}">',
           f'<div class="story-head"><span class="num" aria-hidden="true">{st.n}</span><h2>{_emph(st.title)}</h2></div>',
           f'<div class="story-text">{"".join(f"<p>{inline(t)}</p>" for t in st.text)}</div>']
    if st.frames or st.divergence:
        out.append('<section class="framing"><h3 class="label">How it is framed</h3>')
        if st.frames:
            out.append(f'<ul class="frames">{"".join(_frame(f) for f in st.frames)}</ul>')
        if st.divergence:
            out.append('<p class="divergence"><span class="label">Framing divergence</span>'
                       f'{_bars(st.divergence)}<strong class="level">{esc(st.divergence)}</strong> '
                       f'<span class="why">{inline(st.divergence_text)}</span></p>')
        out.append("</section>")
    if st.market:
        out.append(_market(st.market))
    for n in st.notes:
        label = f'<span class="label">{esc(n.label)}</span> ' if n.label else ""
        out.append(f'<p class="note">{label}{inline(n.text)}</p>')
    out.append(_sources(st.sources))
    out.append("</article>")
    return "".join(out)


def _item(it: ns.Item) -> str:
    head = f"<h3>{_emph(it.headline)}</h3>" if it.headline else ""
    text = f"<p>{inline(it.text)}</p>" if it.text else ""
    return f'<li class="item">{head}{text}{_sources(it.sources, "Source")}</li>'


def tested(c: ns.Checks) -> str:
    """One or two sentences on what was tested, from the gate stamp of the note. They say no more than the stamp."""
    if not c.passed:
        return "This edition did not pass its tests."
    parts = ["the link test found no dead link"] if c.dead_links == 0 else []
    parts.append("each quoted headline was compared with the outlet's page or feed")
    if c.second_reader:
        parts.append("a second model compared each statement with the pages that it cites")
    words = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + ", and " + parts[-1]
    none = " No second model read the text today." if c.second_reader is False else ""
    return f"Tested at {clock(c.at)} Central: {words}.{none}"


def _method(site: Site) -> str:
    report = (f' <a href="{esc(site.report)}" rel="noopener">Report it here</a>.' if SAFE_URL.match(site.report) else "")
    return ('<section class="about" id="method"><h2>How this page is made</h2>'
            "<p>An AI model reads the feeds of news outlets across the political spectrum each morning and writes "
            "this page. No person edits it before it goes out.</p>"
            "<ul>"
            "<li><strong>Tested by script.</strong> Each link is tested, and a dead link stops the edition. Each quoted "
            "headline is compared with the outlet's own page, or with its feed when the page gives no answer. Each market "
            "figure must agree with the market's API. A number or a name that is on no cited page gets a warning.</li>"
            "<li><strong>Tested by a second model.</strong> It compares each statement with the pages that the statement "
            "cites, and the writer corrects what it finds. It decreases the number of errors. It does not find all of them.</li>"
            "<li><strong>Not tested.</strong> Which stories lead, and how the framing of an outlet is described, "
            "are the model's judgment.</li>"
            "</ul>"
            f"<p>The page can be wrong.{report or ' If a line is wrong, the cited pages are the authority.'}</p>"
            '<p class="credits">The lean of each outlet is its rating from AllSides, not ours. '
            f'<a href="{ALLSIDES}" rel="noopener">AllSides Media Bias Ratings</a>&trade; by AllSides.com are licensed under a '
            f'<a href="{CC_BY_NC}" rel="noopener license">Creative Commons Attribution-NonCommercial 4.0 International License</a>. '
            "Market odds come from the Polymarket and Manifold APIs at the time of writing.</p>"
            "</section>")


# ---------------------------------------------------------------- the parts that each page has

def _theme(site: Site, script: str) -> str:
    return script.replace("THEME_KEY", site.theme_key if THEME_KEY.match(site.theme_key) else "theme")


def _head(site: Site, title: str, desc: str, path: str, kind: str) -> list[str]:
    base, url = _base(site), public(site, path)
    css = f"{base}news.css" if base else site.css
    if re.fullmatch(r"[A-Za-z0-9]+", site.css_tag):
        css += f"?v={site.css_tag}"
    out = ["<!DOCTYPE html>", *([GENERATED] if base else []), '<html lang="en">', "<head>", '<meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           f"<title>{esc(title)}</title>", f'<meta name="description" content="{esc(desc)}">']
    if site.noindex:
        out.append('<meta name="robots" content="noindex, noarchive">')
    out += [f'<meta property="og:type" content="{kind}">',
            f'<meta property="og:site_name" content="{esc(site.home_name or site.name)}">',
            f'<meta property="og:title" content="{esc(title)}">',
            f'<meta property="og:description" content="{esc(desc)}">']
    if url:
        out += [f'<meta property="og:url" content="{esc(url)}">', f'<link rel="canonical" href="{esc(url)}">']
    if _origin(site):
        out.append(f'<link rel="alternate" type="application/atom+xml" title="{esc(site.name)}" href="{base}feed.xml">')
    if SAFE_REF.match(site.icon):
        out.append(f'<link rel="icon" href="{esc(site.icon)}">')
    out.append('<meta name="color-scheme" content="light dark">')
    if SAFE_URL.match(site.counter):
        out.append(f'<script data-goatcounter="{esc(site.counter)}" async src="//gc.zgo.at/count.js"></script>')
    return out + [f"<script>{_theme(site, THEME_FIRST)}</script>", f'<link rel="stylesheet" href="{esc(css)}">', "</head>", "<body>"]


def _bar(site: Site, method: str, archive_link: bool = True) -> list[str]:
    base = _base(site)
    # The mark is a file of the look folder, so it goes into the page as it is. A site with no name shows no mark.
    mark = site.mark.strip() if site.mark.lstrip().startswith("<svg") and site.home_name else ""
    brand = f"{mark}<span>{esc(site.home_name)}</span>" if site.home_name else ""
    out = ['<a class="skip" href="#main">Go to the text</a>', '<header class="bar"><div class="bar-in">',
           f'<a class="brand" href="{esc(site.home)}">{brand}</a>' if SAFE_REF.match(site.home) and site.home_name
           else f'<span class="brand">{brand}</span>',
           '<div class="bar-links">']
    if base and archive_link:
        out.append(f'<a href="{base}archive/">Earlier editions</a>')
    return out + [f'<a href="{method}">How it is made</a>',
                  '<button class="theme-toggle" id="theme-toggle" type="button" aria-label="Change between light and dark">'
                  f"{MOON}{SUN}</button>", "</div></div></header>"]


def _mast(site: Site, kicker: str, dateline: str, under: list[str]) -> list[str]:
    base = _base(site)
    name = f'<a href="{base}">{esc(site.name)}</a>' if base else esc(site.name)
    motto = f'<span class="motto">{esc(site.motto)}</span>' if site.motto else ""
    return ['<div class="mast">', f'<p class="kicker">{esc(kicker)}</p>', f'<h1 class="nameplate">{name}</h1>',
            f'<p class="dateline">{dateline}{motto}</p>', *under, "</div>"]


def _pager(site: Site, prev: str, nxt: str) -> str:
    """The links to the days next to this one, and to the list of all days. "" for a page that stands alone."""
    base = _base(site)
    if not base:
        return ""
    parts = []
    if DAY.match(prev):
        parts.append(f'<a rel="prev" href="{base}{prev}/">Earlier: {esc(short_date(prev))}</a>')
    parts.append(f'<a href="{base}archive/">All editions</a>')
    if DAY.match(nxt):
        parts.append(f'<a rel="next" href="{base}{nxt}/">Later: {esc(short_date(nxt))}</a>')
    return f'<nav class="pager" aria-label="Other editions">{"".join(parts)}</nav>'


def _foot(site: Site, script: str = "") -> list[str]:
    owner = f'<a href="{esc(site.home)}">{esc(site.home_name)}</a>' if SAFE_REF.match(site.home) else esc(site.home_name)
    feed = f' <a href="{_base(site)}feed.xml">Atom feed</a>.' if _origin(site) else ""
    words = (f"{esc(site.name)} is a public service of {owner}. It carries no advertising." if site.home_name
             else f"{esc(site.name)} carries no advertising.")
    return ['<footer class="foot"><div class="foot-in">', f"<p>{words}{feed}</p>",
            "</div></footer>", f"<script>{_theme(site, THEME_LAST)}{script}</script>", "</body>", "</html>"]


# ---------------------------------------------------------------- the pages

def page(ed: ns.Edition, site: Site | None = None, prev: str = "", nxt: str = "") -> str:
    """The HTML page of one edition. `prev` and `nxt` are the days of the editions next to it ("" for none)."""
    site = site or Site()
    date = long_date(ed.day)
    mast = _mast(site, site.kicker, f'<time datetime="{esc(ed.day)}">{esc(date)}</time>', [
        f'<p class="promise">{esc(site.promise)}</p>',
        f'<p class="tested{"" if ed.checks.passed else " failed"}">Written by an AI model. {esc(tested(ed.checks))} '
        '<a href="#method">How it is made</a></p>'])

    toc = ['<nav class="toc" aria-label="In this edition"><ol>']
    toc += [f'<li><a href="#s{st.n}">{_emph(st.title)}</a></li>' for st in ed.stories]
    toc.append("</ol>")
    if ed.items:
        n = len(ed.items)
        toc.append(f'<a class="toc-local" href="#kc">Kansas City: {n} local {"story" if n == 1 else "stories"}</a>')
    toc.append("</nav>")

    # The stories and the local items are in one block, so that a style sheet can put them side by side.
    front = [f'<section class="stories" aria-label="Top stories">{"".join(_story(st) for st in ed.stories)}</section>']
    if ed.items:
        front.append(f'<section class="local" id="kc"><h2>Kansas City</h2><ul class="items">{"".join(_item(it) for it in ed.items)}</ul></section>')
    body = ['<main id="main">', *mast, *toc, f'<div class="front">{"".join(front)}</div>', _pager(site, prev, nxt),
            _method(site), "</main>"]
    head = _head(site, f"{site.name}: {date}", summary(ed), day_path(site, ed.day), "article")
    return "\n".join(head + _bar(site, "#method") + body + _foot(site, RAIL_FIT if ed.items else "")) + "\n"


def archive(editions: list[ns.Edition], site: Site | None = None) -> str:
    """The page that names each edition, the newest first, with the titles of its stories."""
    site = site or Site()
    base = _base(site)
    rows = []
    for ed in sorted(editions, key=lambda e: e.day, reverse=True):
        date = f'<time datetime="{esc(ed.day)}">{esc(long_date(ed.day))}</time>'
        href = day_path(site, ed.day)
        head = f'<a href="{href}">{date}</a>' if href else date
        titles = "".join(f"<li>{_emph(st.title)}</li>" for st in ed.stories)
        rows.append(f'<article class="edition"><h2>{head}</h2><ol>{titles}</ol></article>')
    n = len(rows)
    listing = (f'<section class="editions" aria-label="All editions">{"".join(rows)}</section>' if rows
               else '<p class="promise">No edition is out yet.</p>')
    mast = _mast(site, "All editions", f"<span>{n} edition{'' if n == 1 else 's'}</span>", [f'<p class="promise">{esc(site.promise)}</p>'])
    body = ['<main id="main">', *mast, listing, "</main>"]
    top = _head(site, f"{site.name}: all editions", site.promise, f"{base}archive/" if base else "", "website")
    return "\n".join(top + _bar(site, f"{base}#method", archive_link=False) + body + _foot(site)) + "\n"


def feed(editions: list[ns.Edition], site: Site) -> str:
    """The Atom feed of the newest editions. "" when the site has no public address."""
    origin = _origin(site)
    if not origin:
        return ""
    days = sorted(editions, key=lambda e: e.day, reverse=True)[:FEED_DAYS]
    home = origin + _base(site)
    out = ['<?xml version="1.0" encoding="utf-8"?>', '<feed xmlns="http://www.w3.org/2005/Atom">',
           f"<title>{esc(site.name)}</title>", f"<subtitle>{esc(site.promise)}</subtitle>",
           f'<link href="{esc(home)}"/>', f'<link rel="self" type="application/atom+xml" href="{esc(home)}feed.xml"/>',
           f"<id>{esc(home)}</id>", f"<updated>{stamp(days[0]) if days else '1970-01-01T00:00:00+00:00'}</updated>",
           f"<author><name>{esc(site.name)}</name></author>"]
    for ed in days:
        url = origin + day_path(site, ed.day)
        out += ["<entry>", f"<title>{esc(long_date(ed.day))}</title>", f'<link href="{esc(url)}"/>', f"<id>{esc(url)}</id>",
                f"<updated>{stamp(ed)}</updated>", f"<summary>{esc(summary(ed))}</summary>", "</entry>"]
    return "\n".join(out + ["</feed>"]) + "\n"
