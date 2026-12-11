"""The public page of the shared edition: one HTML file for one day.

The page shows the stories and the local items of an Edition (news_share). A style sheet that is not part of
this module gives it its look, so one page can be shown in more than one look.

INVARIANTS
- The page holds the text and the links of the edition, and the fixed words of this module (labels, the
  method note, the credits). It reads no other part of the note.
- Each piece of note text is escaped before it goes into the page, and a link is http or https only. The
  note can put no tag, no script and no style on the page.
- The page shows all its text with scripts off. Its one script sets the color theme.
- No network and no file writes: page() returns text.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime

import news_note as nn
import news_share as ns

SAFE_URL = re.compile(r"^https?://[^\s<>\"']+$")
BOLD = re.compile(r"\*\*(.+?)\*\*")
ITALIC = re.compile(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])")

ALLSIDES = "https://www.allsides.com/media-bias/ratings"
CC_BY_NC = "https://creativecommons.org/licenses/by-nc/4.0/"

# The mark of the site that carries the page (a Penrose triangle), and the two icons of the theme button.
BRAND_MARK = ('<svg class="brand-mark" width="30" height="26" viewBox="0 0 280 243" aria-hidden="true">'
              '<path class="m1" d="M55.06 182.44 80.69 182.56 151.22 59.84 252.22 228.15 264.77 205.26 151.56 13.25Z"/>'
              '<path class="m2" d="M15.63 206.06 27.5 228.44 252.3 228.28 151.23 59.86 138.55 81.93 211.73 205.93Z"/>'
              '<path class="m3" d="M124.06 12.99 15.64 206.03 211.76 205.97 197.88 182.51 54.95 182.53 151.67 13.25Z"/></svg>')
MOON = ('<svg class="icon-moon" width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">'
        '<path d="M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5a8.5 8.5 0 1 0 11 11Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg>')
SUN = ('<svg class="icon-sun" width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">'
       '<circle cx="12" cy="12" r="4.4" stroke="currentColor" stroke-width="1.8"/>'
       '<path d="M12 2.5v2.4M12 19.1v2.4M2.5 12h2.4M19.1 12h2.4M5.3 5.3l1.7 1.7M17 17l1.7 1.7M18.7 5.3 17 7M7 17l-1.7 1.7" '
       'stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>')

# The theme is the one that the reader set on the site ("bs-theme"), then the one of the device.
THEME_FIRST = ("(function(){var t=null,q=/[?&]theme=(dark|light)/.exec(location.search);"
               "try{t=localStorage.getItem('bs-theme')}catch(e){}if(q)t=q[1];"
               "if(t!=='dark'&&t!=='light')t=window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light';"
               "document.documentElement.setAttribute('data-theme',t);})();")
THEME_LAST = ("(function(){var r=document.documentElement,b=document.body;"
              "function set(t,save){r.setAttribute('data-theme',t);b.classList.remove('light','dark');b.classList.add(t);"
              "if(save){try{localStorage.setItem('bs-theme',t)}catch(e){}}}"
              "set(r.getAttribute('data-theme')||'light',false);"
              "var k=document.getElementById('theme-toggle');"
              "if(k)k.addEventListener('click',function(){set(r.getAttribute('data-theme')==='dark'?'light':'dark',true)});"
              "if(window.matchMedia)matchMedia('(prefers-color-scheme: dark)').addEventListener('change',function(e){"
              "var s=null;try{s=localStorage.getItem('bs-theme')}catch(x){}"
              "if(s!=='dark'&&s!=='light')set(e.matches?'dark':'light',false)});})();")


@dataclass
class Site:
    """The fixed words and addresses of the page. An address that is "" leaves its link off the page."""
    name: str = "MIST News"
    kicker: str = "Daily edition"
    motto: str = ""
    promise: str = ("The day's largest stories, the headlines that outlets on the left and on the right gave them, "
                    "and the odds from prediction markets. Then Kansas City.")
    css: str = "news.css"
    home_name: str = "Becoming Stronger"
    home: str = "https://becomingstronger.github.io/"
    archive: str = ""       # the list of earlier editions
    url: str = ""           # the public address of this page, for the link preview
    report: str = ""        # where a reader reports an error
    counter: str = ""       # the GoatCounter address of the site. "" counts no visit (a draft)


# ---------------------------------------------------------------- text of the note into HTML

def esc(text: str) -> str:
    return html.escape(text, quote=True)


def _emph(text: str) -> str:
    s = html.escape(text, quote=False)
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


def clock(at: str) -> str:
    """ "08:44" as "8:44 a.m." """
    try:
        t = datetime.strptime(at, "%H:%M")
    except ValueError:
        return at
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'a.m.' if t.hour < 12 else 'p.m.'}"


# ---------------------------------------------------------------- the parts of the page

def lean_class(lean: str) -> str:
    return "l-" + lean.lower().replace(" ", "-") if lean in ns.LEANS else "l-none"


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


def _spectrum(frames: list[ns.Frame]) -> str:
    """How many of the compared outlets have each lean. The list of headlines under it says the same in words."""
    cells = []
    for lean in ns.LEANS:
        names = [f.outlet for f in frames if f.lean == lean]
        cells.append(f'<li class="{lean_class(lean)}{"" if names else " empty"}"><span class="seg-name">{esc(lean)}</span>'
                     f'<span class="seg-n">{len(names)}</span><span class="seg-outlets">{esc(", ".join(names))}</span></li>')
    return f'<ol class="spectrum" aria-hidden="true">{"".join(cells)}</ol>'


def _frame(f: ns.Frame) -> str:
    words = f"“{_emph(f.headline)}”"
    lean = f.lean or "Not rated"
    headline = link(f.url, words, "headline")
    if headline == words:                             # no link that the page can carry
        headline = f'<span class="headline">{words}</span>'
    return (f'<li class="frame {lean_class(f.lean)}"><span class="outlet">{esc(f.outlet)}</span>'
            f'<span class="lean chip">{_scale(f.lean)}<span class="lean-name">{esc(lean)}</span></span>'
            f"{headline}</li>")


def _market(m: ns.Market) -> str:
    if m.percent is None or not m.question:
        return f'<p class="market plain"><span class="label">Prediction market</span> {inline(m.text)}</p>'
    pct = max(0.0, min(100.0, m.percent))
    shown = f"{m.percent:g}%"
    bits = [f'<span class="venue">{esc(m.venue)}</span>']
    if m.change:
        bits.append(f'<span class="change">{esc(m.change)}</span>')
    if m.thin:
        bits.append('<span class="thin">Thin market</span>')
    return ('<div class="market"><span class="label">Prediction market</span>'
            f'<span class="pct">{shown}</span>'
            f'<progress class="meter" value="{pct:g}" max="100">{shown}</progress>'
            f'<span class="question">{link(m.url, _emph(m.question))}</span>'
            f'<span class="market-meta">{" ".join(bits)}</span></div>')


def _sources(found: list[tuple[str, str]], label: str = "Sources") -> str:
    if not found:
        return ""
    links = "".join(f"<li>{link(url, esc(name))}</li>" for name, url in found)
    return f'<div class="sources"><span class="label">{label}</span><ul>{links}</ul></div>'


def _paragraphs(texts: list[str]) -> str:
    return "".join(f"<p>{inline(t)}</p>" for t in texts)


def _story(st: ns.Story) -> str:
    out = [f'<article class="story border" id="s{st.n}">',
           f'<div class="story-head"><span class="num" aria-hidden="true">{st.n}</span><h2>{_emph(st.title)}</h2></div>',
           f'<div class="story-text">{_paragraphs(st.text)}</div>']
    if st.frames or st.divergence:
        out.append('<section class="framing"><h3 class="label">How it is framed</h3>')
        if st.frames:
            out.append(_spectrum(st.frames))
            out.append(f'<ul class="frames">{"".join(_frame(f) for f in st.frames)}</ul>')
        if st.divergence:
            out.append(f'<p class="divergence d-{st.divergence.lower()}"><span class="label">Framing divergence</span>'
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
    parts = ["no link is dead"] if c.dead_links == 0 else []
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


def page(ed: ns.Edition, site: Site | None = None) -> str:
    """The HTML page of one edition."""
    site = site or Site()
    date = long_date(ed.day)
    title = f"{site.name}: {date}"
    lead = "; ".join(plain(st.title) for st in ed.stories)
    desc = lead if len(lead) <= 280 else lead[:277].rsplit(" ", 1)[0] + "..."
    head = ["<!DOCTYPE html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>{esc(title)}</title>",
            f'<meta name="description" content="{esc(desc)}">',
            '<meta property="og:type" content="article">',
            f'<meta property="og:site_name" content="{esc(site.name)}">',
            f'<meta property="og:title" content="{esc(title)}">',
            f'<meta property="og:description" content="{esc(desc)}">']
    if SAFE_URL.match(site.url):
        head += [f'<meta property="og:url" content="{esc(site.url)}">', f'<link rel="canonical" href="{esc(site.url)}">']
    head += ['<meta name="color-scheme" content="light dark">']
    if SAFE_URL.match(site.counter):
        head.append(f'<script data-goatcounter="{esc(site.counter)}" async src="//gc.zgo.at/count.js"></script>')
    head += [f"<script>{THEME_FIRST}</script>", f'<link rel="stylesheet" href="{esc(site.css)}">', "</head>", "<body>"]

    bar = ['<header class="bar"><div class="bar-in">',
           f'<a class="brand" href="{esc(site.home)}">{BRAND_MARK}<span>{esc(site.home_name)}</span></a>',
           '<div class="bar-links">']
    if site.archive:
        bar.append(f'<a href="{esc(site.archive)}">Earlier editions</a>')
    bar += ['<a href="#method">How it is made</a>',
            f'<button class="theme-toggle circle transparent" id="theme-toggle" type="button" aria-label="Change between light and dark">{MOON}{SUN}</button>',
            "</div></div></header>"]

    motto = f'<span class="motto">{esc(site.motto)}</span>' if site.motto else ""
    mast = ['<div class="mast">', f'<p class="kicker">{esc(site.kicker)}</p>',
            f'<h1 class="nameplate">{esc(site.name)}</h1>',
            f'<p class="dateline"><time datetime="{esc(ed.day)}">{esc(date)}</time>{motto}</p>',
            f'<p class="promise">{esc(site.promise)}</p>',
            f'<p class="tested{"" if ed.checks.passed else " failed"}">Written by an AI model. {esc(tested(ed.checks))} '
            '<a href="#method">How it is made</a></p>', "</div>"]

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
    body = ['<main class="responsive">', *mast, *toc, f'<div class="front">{"".join(front)}</div>', _method(site), "</main>"]

    foot = ['<footer class="foot"><div class="foot-in">',
            f'<p>{esc(site.name)} is a public service of <a href="{esc(site.home)}">{esc(site.home_name)}</a>. '
            "It carries no advertising.</p>", "</div></footer>", f"<script>{THEME_LAST}</script>", "</body>", "</html>"]
    return "\n".join(head + bar + body + foot) + "\n"
