"""One short testimony for each item that has a position: the text, the checks, the mail link and its part of the note.

The model writes the middle of the letter. The program writes the greeting, the name,
the neighborhood and the thanks, from data/speaker.md.

INVARIANTS:
- Nothing here sends a mail. The link opens a mail window, and the owner sends it.
- The letter is public record in the owner's name. So each number in it needs a quote
  that code found in the papers, a second call that did not write the letter compares each
  statement with the papers, and a text that fails a check shows the fault above it.
- The letter says nothing about the owner that data/speaker.md does not say.
- A text that the owner changed or sent belongs to the owner. No step writes over it, also
  not when the record changes. Then the note says that the text can be out of date.
- No name, home or voice sample is in this repo. They come from data/speaker.md and from
  the vault at run time, and they go only to the draft call, which has no tools.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
from typing import Callable

from . import judge, papers, speak
from .store import LENS, ROOT, plain, squeeze

SPEAKER = ROOT / "data" / "speaker.md"
LIMIT = 250              # words with the greeting and the name: two minutes at a microphone
PACE = 125               # words in a minute
TRIES = 3
ROOM = 60_000            # characters of the papers that one call gets. The writer and the reader of the letter get the same ones
HEAD = "### Testimony"
START = "%% testimony:start (change this text freely, because the program keeps your version) %%"
END = "%% testimony:end %%"
AREA = re.compile(r"%% testimony:start.*?%%\n(.*?)\n?%% testimony:end %%", re.S)
CALLOUT = re.compile(r"(?m)^> ?\[!alex\][^\n]*(?:\n>[^\n]*)*\n?", re.I)
MINE = re.compile(r"\*\*(?:Send it|Or mail it|Members|Sent|After you send it|Your text|Read it aloud)\*\*|%%|>")

TASK = """You write one short testimony for a resident of Kansas City, Missouri. The resident sends it by e-mail or reads it aloud in two minutes. It becomes public record in the resident's name, and a false or loose statement there hurts the resident. When you know less, write less.

You get the facts of the record, the position, an analysis from an earlier reading, the city's papers, and how the resident writes.

`text` is only the middle of the letter. A program puts the greeting and "My name is ..., and I live in ..." in front of it, and the thanks and the name after it. Do not write those parts.

What to say:
- 90 to 190 words, in 2 to 4 short paragraphs.
- The first sentence gives the position and names the record by kind and number, with a few words on what it does.
- Then one argument: the strongest one for a public official who does not share the resident's philosophy. Build it on one or two facts from the papers, and say in plain words where they come from ("the docket memo says").
- When the other side has a fair point, give it one sentence and answer it.
- End with one ask that these readers can act on. When the ask changes the text of the record, name the section and give the words.
- The analysis helps you to choose the argument. Take the facts from the papers.
- When the resident already sent testimony on this record, read it. Say in a few words that this adds to it, make the next point, and do not repeat or contradict it.
- When you get an older letter that the resident perhaps never sent, use its argument, and do not say that it was sent.

What to leave out:
- The resident's own life, work, home, travel and past, except what the notes about the resident say.
- The names of officials and residents, and guesses about motives. Name a company only for what the papers say that it does.
- Hearing dates and words such as "today" or "this week", because the text can wait for months.
- Numbers that you worked out yourself. You can round a number from the papers, with "about".
- "There is no ..." about something that you only did not see. Write "the papers on the file don't show ...", and only when you have the whole paper. "[...]" marks a place where the program left text out of a paper. Then do not say that something is missing from it, or that something in it is the highest or the only one.
- The words Georgist, Henry George and effective altruism, and each slogan.
- Links, e-mail addresses, brackets, headings, lists and bold or italic marks.

How it sounds:
- Like the resident's own letter and the email gear of the voice guide: polite, direct and concrete, with plain verbs and natural contractions. It is said to a committee, so no jokes and no emoji, and one exclamation mark at most.
- Sentences of different lengths. One idea in each.
- No set phrases: "It's fair to say", "I understand that", "My concern is", "I'd ask you to". Say the point of the other side as a plain fact ("Small owners would pay too").
- No long dash and no semicolon. Never "not X, it's Y" or "not just X". No row of three parallel things. No stock words such as crucial, ensure, robust, leverage, highlight, meaningful, common sense.
- Say what a technical term does the first time ("tax increment financing, which sends the new taxes back to the project").

`numbers`: one entry for each number, amount, percentage and year in `text`, but not for the number of the file or of a section. `quote` is 5 to 30 words from the papers that hold it. A program looks for each quote, so copy it letter for letter."""

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["text", "numbers"],
    "properties": {
        "text": {"type": "string", "maxLength": 1800},
        "numbers": {"type": "array", "maxItems": 10, "items": {
            "type": "object", "additionalProperties": False, "required": ["number", "quote"],
            "properties": {"number": {"type": "string", "maxLength": 80}, "quote": {"type": "string", "maxLength": 300}}}}},
}

CHECK_TASK = """A resident of Kansas City, Missouri will sign the letter below, and it becomes public record. You did not write it. Find each statement in it that can embarrass the resident because the papers do not support it.

You get the facts that a program read from the city system, the city's papers, and the letter. "[...]" marks a place where a program left text out of a paper.

Go through the letter one sentence at a time. For each statement about the record, a law, a place, a person, money or time, look for the passage that shows it. Report it when:
- no passage shows it, or a passage shows something different,
- it says more than the passage: a proposal as a decision, a maximum as the amount, one table row as the total, one case as the rule,
- it is true for a different item, project or year,
- it says that the papers do not show something, and they do, or a part of that paper is left out,
- it gives the wrong kind of record, section, body or reader, or it asks these readers for something that they cannot do.

Do not report opinions, the request itself, a prediction that says "could" or "may", general knowledge about housing or taxes that a council member would not dispute, the style, or what the resident says about their own name, home and earlier letters.

`faults`: one entry for each statement. `sentence` is the sentence from the letter, letter for letter. `why` says in one short sentence what the papers show. An empty list is the correct answer for a letter with no such statement."""

CHECK_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["faults"],
    "properties": {"faults": {"type": "array", "maxItems": 8, "items": {
        "type": "object", "additionalProperties": False, "required": ["sentence", "why"],
        "properties": {"sentence": {"type": "string", "maxLength": 500}, "why": {"type": "string", "maxLength": 300}}}}},
}

STANCE = {
    "support": "The position is SUPPORT. The resident asks for a yes vote.",
    "oppose": "The position is OPPOSE. The resident asks for a no vote. When one change would fix the record, say which.",
    "amend": "The position is AMEND. The resident asks for one change before the vote, and says so in the first sentence. Say what is good in the rest of the record when that is true.",
    "comment": "There is no vote yet. This is a comment on a city page about a draft plan or a survey. The resident asks the staff for one thing in it, and says so in the first sentence. Do not write that the resident supports or opposes it.",
}
READERS = {
    "council": "The readers are the Council committee that hears the file, and then the full Council. They can amend, hold, pass or reject it.",
    "plan case": "The readers are the City Plan Commission and the city's planners. They judge land use: the area plan, the zoning code and the site. They do not decide taxes or subsidies, "
                 "so do not argue those. You have only a short case record. Write 60 to 110 words, and claim nothing about the site or the plan that the record does not say.",
    "to council": "The City Plan Commission already heard this case. The readers are the Council committee that gets it next, and then the full Council. They can pass, amend, hold or reject it. "
                  "You have only a short case record. Write 60 to 110 words, and claim nothing about the site or the plan that the record does not say. Do not quote the status of the case.",
    "zoning board": "The readers are the Board of Zoning Adjustment. It decides if the site has a good reason for a variance from the zoning code. You have only a short case record. "
                    "Write 60 to 110 words, and claim nothing about the site that the record does not say.",
    "Port KC": "The readers are the commissioners of Port KC, the port authority. They can approve, change or reject the deal.",
    "EDC board": "The readers are the commissioners of this board. They recommend a plan to the City Council, or approve payments and contracts under it.",
    "city engagement": "The readers are the city staff who write the plan. They collect comments before the Council gets a text.",
}


# ---------------------------------------------------------------- who speaks

def speaker() -> dict[str, str]:
    """{name, neighborhood, about} from the private file. Without the file the letter has blanks, and the note says so."""
    text = SPEAKER.read_text(encoding="utf-8") if SPEAKER.exists() else ""
    head, _, about = text.partition("\n\n")
    out = {m[1]: m[2].strip() for m in re.finditer(r"(?m)^(name|neighborhood):[ \t]*(\S.*)$", head)}
    return {"name": out.get("name") or "[your name]", "neighborhood": out.get("neighborhood") or "[your neighborhood]", "about": about.strip()}


def letters(links: list[dict]) -> list[dict]:
    """The papers from the public among the papers of a file, by name. A paper with the owner's full name is one too, because some names have no other word."""
    me = speaker()["name"].lower()
    return [a for a in links if papers.TESTIMONY.search(a["name"]) or me in a["name"].lower()]


def own(letters: list[dict]) -> list[dict]:
    """The owner's letters among the public testimony on a file. The clerk puts the name of the sender in the name of the paper."""
    name = speaker()["name"].split()[-1]
    return [{"name": a["name"], "url": a["url"]} for a in letters if not name.endswith("]") and re.search(rf"\b{re.escape(name)}\b", a["name"], re.I)]


def letter(text: str, who: dict[str, str]) -> str:
    return f"Hello,\n\nMy name is {who['name']}, and I live in {who['neighborhood']}. {text.strip()}\n\nThank you!\n\n-{who['name']}"


# ---------------------------------------------------------------- when an item gets a draft

AFTER = "after a board meeting"
PAPER = "in a board paper"
WAITS = "waits for a new board meeting"


def over(it: dict) -> bool:
    """A board met on this item, and no agenda has it again. The boards publish no result, so a request for a vote can be too late."""
    return it.get("stage") in (AFTER, PAPER) and not it.get("next")


def stance(it: dict) -> str:
    """support, oppose, amend or comment. An empty string means no draft, and `why_not` says why."""
    view = it.get("my_position") or it.get("position") or "watch"
    if it.get("source") == "city engagement":                  # a draft plan has no vote, so a letter asks for a change and does not oppose the page
        opened = it.get("stage") == speak.OPEN and it.get("ask")
        return "" if not opened or it.get("my_position") == "watch" else view if view in ("support", "oppose") else "comment"
    return "" if view == "watch" or over(it) and not it.get("my_position") else view


def why_not(it: dict) -> str:
    """The reason for an open item with no draft, for the note."""
    if it.get("closed") or shown(it):
        return ""
    if it.get("source") == "city engagement" and it.get("stage") != speak.OPEN:
        return "no draft, because the city takes no comments on this page now"
    if over(it) and not it.get("my_position"):
        return ("no draft, because the board meeting is over and the board publishes no result. The program writes one when an agenda or a Council file has this item again. "
                "To get one now, set `my_position` to support, oppose or amend")
    if not stance(it):
        return "no draft, because the view is \"watch\". Set `my_position` to support, oppose or amend, and the next run writes one"
    return "the next run writes the draft"


def at_council(it: dict) -> bool:
    """A planning case that the Plan Commission heard. The Council has no number for it yet, and the letter has different readers."""
    return it.get("source") == "plan case" and it.get("stage") == "to council"


def record(it: dict) -> str:
    """Changes with the record itself: a new finding of a reading, new words in the case record, or a case that goes to the Council."""
    if it.get("source") != "plan case":
        return str(it.get("revision", 0))
    return f"{it.get('title')}|{it.get('request', '')}|{it.get('staff', '')}{'|council' if at_council(it) else ''}"


def basis(it: dict) -> str:
    """Changes when the letter must change: the position, the record, what the owner wrote about the item, or a board meeting that passed or came back."""
    return hashlib.sha256(f"{stance(it)}|{record(it)}|{squeeze(it.get('owner'))}{'|over' if over(it) else ''}".encode()).hexdigest()[:16]


def why_new(old: dict, it: dict) -> str:
    """What changed since the last draft, for the message."""
    if old.get("stance") != stance(it):
        return "the position changed"
    if old.get("record") != record(it):
        return "the record changed"
    if old.get("over", False) != over(it):
        return "the board met, and its result is not known" if over(it) else "the board has a new meeting on it"
    return "you wrote about it in the note"


def outdated(it: dict) -> bool:
    """The record changed after the owner wrote or sent the text. Only the owner can change that text."""
    d = it.get("draft")
    return bool(d and (d.get("mine") or sent(it)) and not it.get("closed") and d.get("record") != record(it))


def sent(it: dict) -> bool:
    """The owner marked the text as sent, or a new letter from the owner is on the file."""
    return bool(it.get("draft") and (it.get("testified") or it.get("filed")))


def status(it: dict) -> str:
    """ready, check (a check failed), yours (the owner changed it), sent, or an empty string when the note has no text."""
    if not shown(it):
        return ""
    return "sent" if sent(it) else "yours" if it["draft"].get("mine") else "check" if it["draft"].get("faults") else "ready"


def shown(it: dict) -> bool:
    """The note has the text. A draft that the owner did not use goes away with the item or with the position."""
    d = it.get("draft")
    return bool(d and d.get("text") and (d.get("mine") or sent(it) or not it.get("closed") and stance(it)))


def ask(it: dict) -> str:
    """What the letter in the note asks for, else the ask of the reading. The two differ when the owner already sent the first one."""
    lines = it["draft"]["text"].split("\n") if shown(it) else []
    return next((squeeze(x) for x in reversed(lines) if ASKS.search(x)), it.get("ask") or "")


def wanted(it: dict) -> bool:
    """This item needs a new text now."""
    if it.get("closed") or it.get("family") or not it.get("track", True) or not it.get("wants_note") or not stance(it) or it.get("testified") or it.get("filed"):
        return False
    if it.get("source") != "plan case" and (it.get("read") != "full" or it.get("reread")):
        return False                                    # the reading comes first
    d = it.get("draft")
    return not d or not d.get("mine") and d["basis"] != basis(it)


# ---------------------------------------------------------------- the checks

REFERENCE = re.compile(r"\b(?:sections?|sec|exhibits?|chapters?|phases?|projects?|areas?|tiers?|ordinances?|resolutions?|files?|cases?|items?|parts?|articles?|titles?|paragraphs?|"
                       r"conditions?|lots?|parcels?|districts?|tracts?|highways?|routes?|numbers?|rsmo|no\.)(?:(?<=\.)|\b)\.?\s*(?:no\.?\s*)?"
                       r"(?:\d[\w.()\-]*(?<!\W)(?!\w)(?!\s*(?:%|percent|million|billion|thousand|years?|months?|days?|homes?|units?|acres?|jobs?|feet|square)\b|\s*%|,\d)|[A-Z]{1,2}\d?\b)"
                       r"(?:(?:\s*,\s*|\s+(?:and|or|to|through)\s+)+\d[\w.()\-]*)*", re.I)     # a number with a unit is an amount, also after one of these words
NAMES = re.compile(r"\b[A-Z]{1,5}\d*(?:-[A-Z\d.]+)+\b|\b\d+(?:st|nd|rd|th)\b|\bI-\d+\b|\b[A-Z]{1,2}\d+(?:-\d[\d.]*)?\b")     # CD-CPC-2026-00137, B3-2, R-7.5, 91st, I-29
NUMBER = re.compile(r"\$?\s?\d[\d,]*(?:\.\d+)?(?:\s*(?:million|billion|thousand|percent|%))?")
FAULTS = [
    (re.compile(r"[\u2013\u2014;]|\s--?\s"), "it has a long dash or a semicolon"),
    (re.compile(r"[\[\]<>{}#*_|`]|https?:|www\.|\S@\S"), "it has a bracket, a link, an address or markup"),
    (re.compile(r"\b(?:today|tonight|tomorrow|yesterday|this (?:morning|afternoon|evening|week|month)|next (?:week|month)|last (?:week|month))\b", re.I), "it has a word that ties it to a day"),
    (re.compile(r"\bgeorgis|henry george|effective altruis", re.I), "it names a philosophy"),
    (re.compile(r"\bI(?:'ve|'m|'d| have| am| was| used to)?(?: also| often| already)? (?:own|rent|grew|ride|rode|drive|drove|walk|walked|bike|biked|commute|volunteer|bought|live|lived|pay|paid|"
                r"work|worked|attend|attended|shop|visited|spoke|talked|met|studied|read)\b|\bmy (?:family|wife|husband|partner|kids?|children|son|daughter|home|house|apartment|landlord|street|"
                r"block|neighbors?|neighborhood|commute|job|work|employer|tax(?:es)?|rent|car|bike|church|friends?)\b|"
                r"\bas an? (?:\w+ )?(?:homeowner|renter|parent|taxpayer|voter|cyclist|owner|neighbor|professional|worker)\b", re.I), "it says something about the resident's own life"),
    (re.compile(r"\bnot (?:just|only|merely|simply)\b|\b(?:isn't|aren't|wasn't|is not|are not)\b[^.?!]{1,70}[.,] (?:it|this|that|they|these)(?:'s|'re| is| are)\b", re.I), "it has the pattern \"not X, it's Y\""),
    (re.compile(r"\b(?:delve|leverag\w+|utiliz\w+|underscor\w+|showcas\w+|foster\w*|garner\w*|bolster\w*|streamlin\w+|crucial|pivotal|vital|robust|meticulous\w*|seamless\w*|holistic\w*|tapestry|"
                r"testament|synergy|paradigm|ensur\w+|enhanc\w+|align\w*|highlight\w*|meaningful\w*|common.sense|furthermore|moreover|additionally|in conclusion|honest\w*|"
                r"is the point|important to note|commitment to)\b", re.I), "it has a stock word"),
]
SAYS = {
    "support": re.compile(r"\bsupport|in favor|vote yes|\bplease (?:pass|approve|adopt)", re.I),
    "oppose": re.compile(r"\boppos|vote no|\bagainst\b|\breject|\b(?:not|n't) (?:to )?(?:pass|approve|adopt|support)|turn (?:it|this) down", re.I),
    "amend": re.compile(r"\bchang|\bamend|\bfix|\badd(?:s|ed|ing)?\b|\bbefore you (?:pass|vote|approve)|\bone condition", re.I),
    "comment": re.compile(r"\bask|\bplease|\brequest|\bplan\b", re.I),
}
ASKS = re.compile(r"\bplease\b|\bask(?:ing)?\b|\bvote\b|\burge|\bI'd like\b|\bhope you", re.I)
NAMED = re.compile(r"\b(ordinance|resolution|communication)s?(?: (?:no\.?|number))? (\d{6})\b", re.I)
WROTE = re.compile(r"\bI (?:wrote|sent|testified|submitted)|\bmy (?:earlier|first|last|previous|\w+ \d*,? ?)?(?:testimony|letter|comments?)\b", re.I)


def loose_numbers(text: str, it: dict, quotes: str) -> list[str]:
    """The numbers in the letter that no checked quote and no title holds."""
    rest = text
    for key in (it["key"], *(it.get("parts") or [])):
        rest = rest.replace(key, " ")
    rest = NAMES.sub(" ", REFERENCE.sub(" ", rest))
    body = f"{quotes} {it.get('title', '')} {it.get('short', '')}"
    return sorted({squeeze(m.group(0)).rstrip(",") for m in NUMBER.finditer(rest) if not judge.backed(m.group(0), body)})


def check(text: str, it: dict, quotes: str, who: dict[str, str], earlier: bool = False) -> list[str]:
    """Each rule that the letter breaks, in words that the model and the owner understand."""
    out = [f"{why}: \"{squeeze(m.group(0))}\"" for rx, why in FAULTS if (m := rx.search(text))]
    size = len(letter(text, who).split())
    if size > LIMIT:
        out.append(f"it has {size} words with the greeting, and {LIMIT} is the limit")
    if len(text.split()) < 45:
        out.append("it is too short to give a reason and an ask")
    first = text.split("\n\n", 1)[0]
    if it.get("source") in ("council", "plan case") and it["key"] not in first:
        out.append(f"the first paragraph does not name {it['key']}")
    out += sorted({f"it names \"{m[0]}\", but that file is of the kind \"{it['kind']}\"" for m in NAMED.finditer(text)
                   if m[2] == it["key"] and it.get("kind") in ("Ordinance", "Resolution", "Communication") and m[1].lower() != it["kind"].lower()})
    view = stance(it)
    if not SAYS[view].search(first):
        out.append(f"the first paragraph does not give the position ({view})")
    if not ASKS.search(text.strip().rsplit("\n", 1)[-1]):
        out.append("the last paragraph has no ask")
    if not earlier and WROTE.search(text):
        out.append("it names an earlier letter, but the resident sent none on this record")
    out += [f"no checked quote holds the number {n}" for n in loose_numbers(text, it, quotes)]
    return out


# ---------------------------------------------------------------- write

def frame(name: str, text: str) -> str:
    return judge.frame("--source", name[:80].replace('"', "'"), text=text)


def write(it: dict, sources: dict[str, str], *, voice: str = "", earlier: str = "", unsent: str = "",
          caller: Callable[..., tuple[dict, dict]] = judge.ask) -> tuple[dict, float]:
    """The draft for one item: {text, numbers, faults, stance, basis, mine}. It tries again with the faults, and keeps the best text.

    `earlier` is what the owner sent on this record, and `unsent` is a letter that perhaps never went out.
    """
    who, view = speaker(), stance(it)
    lens = LENS.read_text(encoding="utf-8") if LENS.exists() else ""
    system = "\n\n".join(x for x in [
        TASK, f"## About the resident\n{who['about']}" if who["about"] else "", f"## How the resident writes\n{voice}" if voice else "",
        f"## What the resident cares about (for your choice of the argument, not for the text)\n{lens}" if lens else "", judge.frame("--preamble")] if x)
    kind = "zoning board" if it["key"].startswith("CD-BZA") else "to council" if at_council(it) else "EDC board" if it.get("source") == "EDC paper" else it.get("source", "")
    facts = {k: it.get(k) for k in ("key", "kind", "short", "stage", "introduced", "parts", "staff") if it.get(k)}
    facts["next_body"] = (it.get("next") or {}).get("body", "")
    seen = {k: it.get(k) for k in ("summary", "effect", "why", "against", "ask", "at_stake", "reason") if it.get(k)}
    seen["numbers"] = [{"claim": n["claim"], "quote": n["quote"], "source": n["source"]} for n in it.get("numbers") or [] if n["verified"]]
    head = [STANCE[view], READERS.get(kind, "The readers are the members of this public board."),
            f"The facts that the program read from the city system: {json.dumps(facts, ensure_ascii=False)}",
            f"The analysis: {json.dumps(seen, ensure_ascii=False)}"]
    if it.get("source") not in ("council", "plan case"):
        head.append("The key is an internal number of the program. Do not write it. Name the plan or the deal by its name.")
    if it.get("parts"):
        head.append("The other files are parts of the same plan. Name the first one, and say that the text is for the related files too.")
    if over(it):
        head.append("The meeting that these papers are for is over, and the papers do not show the result. Do not ask for a vote at that meeting. "
                    "Ask for something that the board can still do: a condition, a report, or a later vote.")
    if it.get("owner"):
        head.append(f"The resident wrote this about the record. It is from the resident, so follow it:\n{it['owner'][:4000]}")
    if earlier:
        head.append(f"What the resident already sent on this record:\n{frame('an earlier letter', earlier[:9000])}")
    if unsent:
        head.append(f"An older letter of the resident on this record, which was perhaps never sent:\n{frame('an older letter', unsent[:9000])}")
    room, parts = ROOM, []
    focus = papers.words_of(it["short"]) if it.get("source") in judge.PART_OF_PAPER else frozenset()
    for name, text in sources.items():
        cut = papers.excerpt(text, min(room, 30_000 if not parts else 15_000), focus)
        if len(cut) >= 40:
            parts.append(frame(name, cut))
            room -= len(cut)
        if room < 1500:
            break
    prompt, best, usd = "\n\n".join(head + parts), None, 0.0
    for _ in range(TRIES):
        data, outer = caller(system, prompt, SCHEMA)
        usd += float(outer.get("total_cost_usd") or 0)
        text = "\n\n".join(squeeze(p) for p in re.split(r"\n\s*\n", data["text"].replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')) if p.strip())
        numbers = [{"number": squeeze(n["number"]), "quote": squeeze(n["quote"]), "source": source}
                   for n in data["numbers"] if (source := papers.find_quote(n["quote"], sources))]
        faults = check(text, it, " ".join(n["quote"] for n in numbers), who, bool(earlier))
        if not faults:                       # the second reader costs a call, so a text that fails here does not get one
            faults, more = proof(text, [f"The facts that the program read from the city system: {json.dumps(facts, ensure_ascii=False)}", READERS.get(kind, ""), *parts], caller)
            usd += more
        if best is None or len(faults) < len(best["faults"]):
            best = {"text": letter(text, who), "numbers": numbers, "faults": faults}
        if not faults:
            break
        prompt = "\n\n".join([*head, *parts, f"Your last text:\n{text}\n\nThese faults are in it. Write it again without them, and leave out what you cannot support:\n" + "\n".join(f"- {f}" for f in faults)])
    assert best is not None
    return {**best, "stance": view, "basis": basis(it), "record": record(it), "over": over(it), "mine": False}, usd


def proof(text: str, context: list[str], caller: Callable[..., tuple[dict, dict]] = judge.ask) -> tuple[list[str], float]:
    """The statements of a letter that the papers do not support, found by a call that did not write it."""
    data, outer = caller("\n\n".join([CHECK_TASK, judge.frame("--preamble")]), "\n\n".join([*context, f"The letter:\n{text}"]), CHECK_SCHEMA)
    found = [f"the papers do not support \"{squeeze(f['sentence']).rstrip('.')}\": {squeeze(f['why']).rstrip('.')}" for f in data.get("faults") or []
             if papers.find_quote(f["sentence"], {"letter": text})]
    return [plain(f) for f in found], float(outer.get("total_cost_usd") or 0)


# ---------------------------------------------------------------- the mail link

def subject(it: dict) -> str:
    """The number leads, because the clerk files a letter by it. The program's own keys mean nothing to a reader."""
    name = it.get("short") or it.get("title", "")[:60]
    return f"{it['key']} {name}: written testimony" if it.get("source") in ("council", "plan case") else f"{name}: written {'comment' if it.get('source') == 'city engagement' else 'testimony'}"


def mail_link(to: str, title: str, body: str = "") -> str:
    """A mailto address (RFC 6068). Each reserved character is coded, because a bracket would end a link in a note."""
    link = f"mailto:{urllib.parse.quote(to, safe='@,.-_+')}?subject={urllib.parse.quote(title, safe='')}"
    return f"{link}&body={urllib.parse.quote(body.replace(chr(10), chr(13) + chr(10)), safe='')}" if body else link


# ---------------------------------------------------------------- the note

def same(a: str | None, b: str | None) -> bool:
    """Two texts are the same when only spaces at the end of a line or the number of empty lines are different."""
    def bare(x: str | None) -> str:
        return re.sub(r"\n{3,}", "\n\n", "\n".join(ln.rstrip() for ln in (x or "").strip().split("\n")))
    return bare(a) == bare(b)


def in_note(body: str) -> str | None:
    """The letter in a note, without the owner's callouts. None when the note has no such part."""
    m = AREA.search(body)
    if m:
        return re.sub(r"\n{3,}", "\n\n", CALLOUT.sub("", m.group(1))).strip()
    if HEAD not in body:
        return None
    part = re.split(r"(?m)^#{1,5} |^%% georgist-watch:end", body.split(HEAD, 1)[1], maxsplit=1)[0]     # the owner removed a marker
    return "\n".join(ln for ln in CALLOUT.sub("", part).split("\n") if not MINE.match(ln)).strip()


def take(it: dict, text: str | None, today: str) -> str:
    """Compare the letter in the note with the last one that the program wrote there. Returns a line for the log, or an empty string."""
    d = it.get("draft")
    if d is None:
        if text:                     # the store is new and the note is old. The program cannot know who wrote this text, so it is the owner's
            it["draft"] = {"text": text, "wrote": text, "mine": True, "at": today, "basis": basis(it), "record": record(it), "stance": stance(it), "numbers": [], "faults": []}
        return ""
    if not text:
        if d.get("wrote"):
            it["draft"] = None
            it.pop("filed", None)
            return f"{it['key']}: the owner removed the testimony, so this item gets a new one"
        return ""
    if same(text, d.get("wrote")) or same(text, d["text"]):
        return ""
    d.update(text=text, mine=True, faults=[], numbers=[], record=record(it))
    d.pop("stale", None)
    return f"{it['key']}: the owner changed the testimony, so it stays as it is"


def aloud(text: str) -> str:
    n = len(text.split())
    seconds = round(n / PACE * 60 / 5) * 5
    return f"{n} words, approximately {seconds // 60} min {seconds % 60:02d} s"


def section(it: dict) -> str:
    """The part of the note with the address, the letter and the source of each number."""
    if not shown(it):
        return ""
    d, send = it["draft"], it.get("send") or {}
    title, text, mail, done = subject(it), d["text"], send.get("mail", ""), sent(it)
    out = [HEAD]
    link = f"[{mail.replace(',', ', ')}]({mail_link(mail, title, text)})" if mail else ""
    if done:
        why = "You set `testified`" if it.get("testified") else f"The city filed a letter from you on {it['filed']}"
        out.append(f"**Sent**: {why}, so this text stays as it is. To get a new draft, {'clear `testified`' if it.get('testified') else 'remove the text'}.")
    if it.get("closed"):
        pass
    elif send.get("page"):
        out.append(f"**Send it**: [open the page]({send['page']}). {send.get('rule', '')}")
        if link:
            out.append(f"**Or mail it** to {send.get('who', 'the staff')}: {link}. The link opens a mail with this text.")
    elif link:
        out.append(f"**Send it**: {link}. The link opens a mail with this text. {send.get('rule', '')}")
    else:
        out.append(f"**Send it**: {send.get('rule', '')}")
    if send.get("members") and not it.get("closed"):
        out.append(f"**Members**: [write to the offices of {len(send['members'])} Council members]({mail_link(','.join(send['members']), title, text)}). The page of the Mayor gives no address.")
    if not done and not it.get("closed"):
        out.append("**After you send it**: check the box `testified` at the top of this note. Then the reminders stop asking, and no new draft replaces this text.")
    if d.get("mine") and not done:
        out.append("**Your text**: the program keeps it and does not write over it. Remove the text to get a new draft.")
    elif mail and not done:
        out.append(f"**Read it aloud**: {aloud(text)}. If you change the text here, paste it into an [empty mail]({mail_link(mail, title)}), because the link above has your version only after the next run.")
    elif not done:
        out.append(f"**Read it aloud**: {aloud(text)}.")
    warn = [f"The record changed on {d['stale']}, after this text. Read the history below before you use it."] if d.get("stale") else []
    warn += [f"Correct this before you send it: {f}." for f in d.get("faults") or []]
    if warn and not it.get("closed"):
        out.append("> [!warning] Check this first\n" + "\n".join(f"> - {w}" for w in warn))
    out += [START, text, END]
    if d.get("numbers"):
        out.append("> [!check]- The source of each number in this text\n" + "\n".join(f"> - {n['number']}: \"{n['quote']}\" ({n['source']})" for n in d["numbers"]))
    return "\n".join(out)
