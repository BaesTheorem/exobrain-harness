"""The shared edition: Top Stories and Kansas City of the day's news note, as data for other readers.

The news note has one reader. Two of its sections hold nothing that is his alone, and other people read them
on a public page. This module reads those two sections into typed data that a page or a feed can show. It
leaves out each line that speaks to the reader of the note.

INVARIANTS
- The words of the edition are the words of the note. Only the form changes: a framing table becomes rows,
  a labeled line becomes a label and its text, a Sources line becomes links.
- A line that is marked "For you", that speaks in the second person outside a quotation, that links a
  vault note, that is in an Obsidian callout, or that has one of the caller's private terms is never in the
  edition. Each such line is in Edition.left_out, so the caller can show it. When the title of a story is
  such a line, the story is left out.
  as_dict() gives the edition without left_out, so data that goes to a page or a feed cannot carry such a line.
- Only the sections in SHARED are read. No text of another section can be in the edition.
- shared_hash() changes when a character of a shared section changes, and only then. The gate records it, so
  a later reader can tell whether the text is the text that the gate tested.
- No network and no file writes.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field, fields

import news_note as nn
from news_paths import note_path, read_json, share_config_path, today

SHARED = ("top", "kc")      # the two sections that other people read
SCHEMA = 1                  # the form of as_dict(). from_dict() refuses a larger number
LEANS = ("Left", "Lean Left", "Center", "Lean Right", "Right")   # the AllSides scale, in order

FOR_YOU = re.compile(r"^\s*(?:[-*>]\s+)?\*\*For you\b[^*\n]*\*\*", re.I)
SECOND_PERSON = re.compile(r"\b(?:you|your|yours|yourself|yourselves)\b", re.I)
WIKILINK = re.compile(r"!?\[\[([^\]|\n]+)(?:\|([^\]\n]+))?\]\]")
CALLOUT = re.compile(r"^\s*>\s*\[!")                        # "> [!alex] correction": a person writes these in the note by hand
QUOTED = re.compile(r"\"[^\"\n]*\"|“[^”\n]*”|‘[^’\n]*’")
RULE = re.compile(r"^(?:-{3,}|\*{3,}|_{3,})$")
NO_MARKET = re.compile(r"^\*No open market on this story\.\*$")
LABELED = re.compile(r"^\*\*([^*\n]+?):\*\*\s*(.*)$")       # "**Epistemic note:** text", and "**How it is framed:**"
DIVERGENCE = re.compile(r"^>\s*\*\*Framing divergence\*\*:\s*(Low|Medium|High)\b\.?\s*(.*)$", re.I)
NUMBER = re.compile(r"^\d+\.\s+")                           # the number that the note gives a story
LEAD = re.compile(r"^\*\*(.+?)\*\*\s*(.*)$")                # the bold headline that starts a Kansas City item
TAIL_LINK = re.compile(r"(?:\s*[|·,]\s*|\s+)(" + nn.LINK.pattern + r")\s*$")
GATE_LINE = re.compile(r"^\*Verification:")
# The line that news-markets writes: [question](url) on Polymarket: 12.5% (-2 points in 24 h, -3 in 7 d). Thin market.
MARKET = re.compile(
    r"^\[(?P<q>(?:[^\[\]]|\[[^\[\]]*\])*)\]\((?P<url>https?://(?:[^\s()]|\([^\s()]*\))+)\)"
    r"(?:\s*\((?P<side>[^)]*)\))?\s+on\s+(?P<venue>[A-Z][A-Za-z ]*?):\s*(?P<pct>\d{1,3}(?:\.\d+)?)\s?%"
    r"(?:\s*\((?P<change>[^)]*)\))?\.?\s*(?P<thin>Thin market\.?)?\s*$")


@dataclass
class LeftOut:
    line: int       # line number in the note, from 1
    why: str
    text: str


@dataclass
class Frame:
    """One outlet in a framing table."""
    outlet: str
    headline: str       # the outlet's own words, without the quote marks that wrap them in the note
    url: str            # "" when the note gives no link
    lean: str           # the rating as the note gives it. "" when the outlet has none


@dataclass
class Market:
    text: str                       # the line as the note has it, in Markdown
    question: str = ""              # "" when the line does not have the shape that news-markets writes
    url: str = ""
    venue: str = ""
    percent: float | None = None
    change: str = ""                # "-2 points in 24 h, -3 in 7 d"
    thin: bool = False


@dataclass
class Note:
    """A labeled line of a story ("Epistemic note"), or a paragraph that comes after the framing (label "")."""
    label: str
    text: str           # Markdown


@dataclass
class Story:
    n: int                                              # position in the edition, from 1
    title: str
    text: list[str] = field(default_factory=list)       # the paragraphs under the title, in Markdown
    frames: list[Frame] = field(default_factory=list)
    divergence: str = ""                                # "Low", "Medium" or "High"
    divergence_text: str = ""
    market: Market | None = None
    notes: list[Note] = field(default_factory=list)
    sources: list[tuple[str, str]] = field(default_factory=list)    # (name, url)


@dataclass
class Item:
    """One Kansas City item."""
    headline: str       # "" when the item starts with no bold text
    text: str           # Markdown, without the headline and without the links at its end
    sources: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Checks:
    """What the gate stamp of the note says. All of it is counts and times, with no text of the note."""
    passed: bool = False
    at: str = ""                        # "08:44", the local time of the last gate run
    dead_links: int | None = None
    second_reader: bool | None = None   # True: a second model compared the claims. False: none did. None: no word


@dataclass
class Edition:
    day: str
    verified: str = ""      # the gate stamp of the note, "" when it has none
    checks: Checks = field(default_factory=Checks)
    stories: list[Story] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    left_out: list[LeftOut] = field(default_factory=list)


# ---------------------------------------------------------------- what stays with the one reader

def named(line: str, private: tuple[str, ...]) -> str:
    """Why a line has a word that the caller keeps private (a name, a street). "" when it has none."""
    for term in private:
        word = term.strip()
        if word and re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", line, re.I):
            return "has a private term"
    return ""


def personal(line: str, private: tuple[str, ...] = ()) -> str:
    """Why one line of a shared section is for the reader of the note alone. "" when all readers can have it."""
    if FOR_YOU.match(line):
        return "marked For you"
    if CALLOUT.match(line):
        return "is a callout"
    if WIKILINK.search(line):
        return "links a vault note"
    if named(line, private):
        return named(line, private)
    own = QUOTED.sub(" ", nn.LINK.sub(" ", line))     # a headline and a quotation are the words of other people
    if SECOND_PERSON.search(own):
        return "speaks to the reader"
    return ""


# ---------------------------------------------------------------- the parts of a story

def _frame(cells: list[str]) -> Frame:
    found = nn.links(cells[1])
    words = found[0][0] if found else nn.link_text(cells[1])
    return Frame(outlet=nn.link_text(cells[0]), headline=nn.strip_quotes(words),
                 url=found[0][1] if found else "", lean=nn.link_text(cells[-1]))


def _market(text: str) -> Market:
    m = MARKET.match(text)
    if not m:
        return Market(text=text)
    question = m.group("q") + (f" ({m.group('side')})" if m.group("side") else "")
    return Market(text=text, question=question, url=m.group("url"), venue=m.group("venue").strip(),
                  percent=float(m.group("pct")), change=(m.group("change") or "").strip(), thin=bool(m.group("thin")))


def _sources(text: str) -> list[tuple[str, str]]:
    found = nn.links(text)
    if found:
        return [(nn.link_text(name) or url, url) for name, url in found]
    return [(text, "")] if text else []


def _story(lines: list[str], a: int, b: int, n: int, left: list[LeftOut], private: tuple[str, ...] = ()) -> Story | None:
    """Lines a to b of the note, where line a is the "### " line. None when the story is not for other readers:
    its title is a personal line, or it has no text under the title."""
    why = personal(lines[a], private)
    if why:
        left.append(LeftOut(a + 1, f"{why}, and its story goes with it", lines[a].strip()))
        return None
    head = nn.H3.match(lines[a].strip())
    st = Story(n=n, title=NUMBER.sub("", head.group(1) if head else lines[a]).strip())
    tabs = {t.start: t for t in nn.tables(lines, a + 1, b)}
    para: list[str] = []
    after = False                                     # the framing or a labeled line came before this point
    callout = False                                   # the line above was in a callout that was left out

    def flush() -> None:
        if para:
            text = " ".join(para)
            if after:
                st.notes.append(Note("", text))
            else:
                st.text.append(text)
            para.clear()

    i = a + 1
    while i < b:
        if i in tabs:
            flush()
            t = tabs[i]
            for r in t.rows:
                raw = lines[r.line]
                framing = nn.is_framing(t) and len(r.cells) >= 3
                # A headline is the words of its outlet, so "you" in a framing row is not the note's voice.
                why = ("links a vault note" if WIKILINK.search(raw) else named(raw, private)) if framing else personal(raw, private)
                if why:
                    left.append(LeftOut(r.line + 1, why, raw.strip()))
                elif framing:
                    st.frames.append(_frame(r.cells))
                else:
                    st.notes.append(Note("", " · ".join(c for c in r.cells if c)))
            after = True
            callout = False
            i = t.end
            continue
        s = lines[i].strip()
        i += 1                                        # from here, i is the line number of `s`
        if callout and s.startswith(">"):
            left.append(LeftOut(i, "part of a callout that was left out", s))
            continue
        callout = False
        if not s or RULE.match(s):
            flush()
            continue
        why = personal(s, private)
        if why:
            flush()
            left.append(LeftOut(i, why, s))
            callout = bool(CALLOUT.match(s))
            continue
        if NO_MARKET.match(s):
            flush()
            continue
        m = DIVERGENCE.match(s)
        if m:
            flush()
            st.divergence, st.divergence_text = m.group(1).capitalize(), m.group(2).strip()
            after = True
            continue
        m = LABELED.match(s)
        if m:
            flush()
            after = True
            label, text = m.group(1).strip(), m.group(2).strip()
            if label.lower() == "sources":
                st.sources += _sources(text)
            elif label.lower().startswith("prediction market") and st.market is None and text:
                st.market = _market(text)
            elif text:
                st.notes.append(Note(label, text))
            continue                                  # a label with no text names the table under it
        para.append(s.lstrip(">").strip() if s.startswith(">") else s)
    flush()
    return st if st.text else None


def _item(md: str) -> Item:
    m = LEAD.match(md)
    headline, rest = (m.group(1).strip(), m.group(2).strip()) if m else ("", md.strip())
    sources: list[tuple[str, str]] = []
    while True:                                       # the links at the end of an item are its sources
        t = TAIL_LINK.search(" " + rest)
        if not t:
            break
        name, url = nn.links(t.group(1))[0]
        sources.insert(0, (nn.link_text(name) or url, url))
        rest = (" " + rest)[:t.start()].strip()
    return Item(headline=headline, text=rest, sources=sources)


def _items(lines: list[str], a: int, b: int, left: list[LeftOut], private: tuple[str, ...] = ()) -> list[Item]:
    """The list of a section as items. A line outside the list is an item with no headline."""
    items: list[Item] = []
    cur: list[str] = []
    out = False                                       # the item above was left out: its indented lines go with it
    callout = False                                   # the line above was in a callout that was left out

    def close() -> None:
        if cur:
            items.append(_item(" ".join(cur)))
            cur.clear()

    for i in range(a, b):
        raw = lines[i]
        s = raw.strip()
        if not s or RULE.match(s) or nn.H3.match(s):
            callout = False
            continue
        if callout and s.startswith(">"):
            left.append(LeftOut(i + 1, "part of a callout that was left out", s))
            continue
        callout = False
        indented = raw.startswith((" ", "\t"))
        if indented and out:
            left.append(LeftOut(i + 1, "part of an item that was left out", s))
            continue
        if not indented:
            close()
        why = personal(s, private)
        if why:
            left.append(LeftOut(i + 1, why, s))
            out = not indented
            callout = bool(CALLOUT.match(s))
            continue
        if not indented:
            out = False
        cur.append(re.sub(r"^[-*]\s+", "", s))
    close()
    return items


def _checks(lines: list[str]) -> Checks:
    stamp = nn.fm_value(lines, "verified") or ""
    m = re.match(r"\d{4}-\d\d-\d\d (\d\d:\d\d) \((pass)?", stamp)
    gate = next((ln for ln in reversed(lines) if GATE_LINE.match(ln)), "")
    dead = re.search(r"\b(\d+) dead\b", gate)
    reader = True if "A second reader" in gate else False if "No second reader" in gate else None
    return Checks(passed=bool(m and m.group(2)), at=m.group(1) if m else "",
                  dead_links=int(dead.group(1)) if dead else None, second_reader=reader)


# ---------------------------------------------------------------- the edition

def render(lines: list[str], day: str, private: tuple[str, ...] = ()) -> Edition:
    """The edition of one note: its stories and local items, and each line that stays with the one reader.
    `private` holds words that must not be in the edition (a name, a street): a line with one is left out."""
    ed = Edition(day=day, verified=nn.fm_value(lines, "verified") or "", checks=_checks(lines))
    top = nn.section(lines, "top")
    if top:
        for a, b, _title in nn.stories(lines, top):
            st = _story(lines, a, b, len(ed.stories) + 1, ed.left_out, private)
            if st:
                ed.stories.append(st)
    kc = nn.section(lines, "kc")
    if kc:
        ed.items = _items(lines, kc.start + 1, kc.end, ed.left_out, private)
    return ed


def edition(day: str | None = None, private: tuple[str, ...] = ()) -> Edition:
    day = day or today()
    return render(note_path(day).read_text(encoding="utf-8").splitlines(), day, private)


def private_terms() -> tuple[str, ...]:
    """The words that the share config keeps off the public page (a name, a street). () with no config."""
    cfg = read_json(share_config_path(), {}) or {}
    terms = cfg.get("private_terms") if isinstance(cfg, dict) else None
    return tuple(str(t) for t in terms or [] if str(t).strip())


def shared_lines(lines: list[str]) -> list[str]:
    """The lines of the shared sections, in the order of SHARED."""
    out: list[str] = []
    for key in SHARED:
        sec = nn.section(lines, key)
        if sec:
            out += lines[sec.start:sec.end]
    return out


def shared_hash(lines: list[str]) -> str:
    """A hash of the text of the shared sections. Space at the end of a line does not change it."""
    text = "\n".join(ln.rstrip() for ln in shared_lines(lines))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def as_dict(ed: Edition) -> dict:
    """The edition as plain data, for a page or a feed. The lines that were left out are not in it."""
    data = asdict(ed)
    del data["left_out"]
    return {"schema": SCHEMA, **data}


def _pick(cls, data: dict) -> dict:
    """The keys of `data` that are fields of the dataclass, so data with a key from a later version still loads."""
    return {f.name: data[f.name] for f in fields(cls) if f.name in data}


def _pairs(found: list) -> list[tuple[str, str]]:
    return [(str(a), str(b)) for a, b in found]


def from_dict(data: dict) -> Edition:
    """The edition from its plain data. ValueError when the data has a schema that this version does not know."""
    if not isinstance(data, dict) or not isinstance(data.get("day"), str) or int(data.get("schema", 1)) > SCHEMA:
        raise ValueError("not edition data of a schema that this version reads")
    stories: list[Story] = []
    for s in data.get("stories", []):
        st = Story(**{**_pick(Story, s), "frames": [], "market": None, "notes": [], "sources": []})
        st.text = [str(t) for t in s.get("text", [])]
        st.frames = [Frame(**_pick(Frame, f)) for f in s.get("frames", [])]
        st.market = Market(**_pick(Market, s["market"])) if s.get("market") else None
        st.notes = [Note(**_pick(Note, n)) for n in s.get("notes", [])]
        st.sources = _pairs(s.get("sources", []))
        stories.append(st)
    items = [Item(headline=str(i.get("headline", "")), text=str(i.get("text", "")), sources=_pairs(i.get("sources", [])))
             for i in data.get("items", [])]
    return Edition(day=data["day"], verified=str(data.get("verified", "")),
                   checks=Checks(**_pick(Checks, data.get("checks") or {})), stories=stories, items=items)
