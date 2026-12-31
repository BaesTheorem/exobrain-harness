"""The notes and the base in Obsidian, and what the owner wrote in them.

INVARIANTS:
- Only the text between START and END belongs to the program. All other text stays
  letter for letter, and each `> [!alex]` callout inside the block moves with its heading.
- The owner's fields are `my_position`, `track` and `testified`. A change that the owner
  makes to `mechanism` or `importance` also wins from then on. The city facts always update.
- The testimony inside the block is the owner's from the first change (testimony.take).
- A run can take an hour. So each note is read again just before it is written, and an
  edit that came in between counts. A note that went away in that time stays away.
- A note is found by the `key` in its frontmatter, so the owner can rename or move it.
- A note that the owner deletes means "do not track this". When many notes are gone at
  the same time, the folder is at fault and nothing is dropped.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from typing import Callable

from . import addresses, city, papers, store, testimony

FOLDER = "Areas/Contribution & Impact/KC Civic/Georgist Watch"
BASE = "KC Georgist Watch.base"
START = "%% georgist-watch:start (the program writes this part again; put your text below it or in an alex callout) %%"
END = "%% georgist-watch:end %%"
BLOCK = re.compile(r"%% georgist-watch:start.*?%%\n(.*?)%% georgist-watch:end %%\n?", re.S)
NOTES = "#### 📝 Alex's Notes\n"
POSITIONS = {"support", "oppose", "amend", "watch"}
OWNED = ("my_position", "track", "testified")
MANY = 5
MEETINGS = ("Meeting Prep", "Testimony")               # the owner's folders next to this one. The program only reads them.
NUMBER = re.compile(r"(?<![\w-])(?:\d{6}|[A-Z]{2}-[A-Z]{2,6}-\d{4}-\d{5})(?![\w-])")


def root() -> Path:
    """GEORGIST_VAULT points a test or a replay at a different folder."""
    return Path(os.environ.get("GEORGIST_VAULT") or Path.home() / "Exobrain")


def folder() -> Path:
    return root() / FOLDER


# ---------------------------------------------------------------- read

def split_note(text: str) -> tuple[dict[str, list[str]], str]:
    """(frontmatter as key to raw lines, the body)."""
    m = re.match(r"---\n(.*?)\n---\n?", text, re.S)
    if not m:
        return {}, text
    front: dict[str, list[str]] = {}
    key = ""
    for line in m.group(1).split("\n"):
        k = re.match(r"([A-Za-z_][\w .-]*):(?:\s|$)", line)
        if k:
            key = k.group(1).strip()
            front[key] = [line]
        elif key:
            front[key].append(line)
    return front, text[m.end():]


def value(front: dict[str, list[str]], key: str) -> str:
    raw = (front.get(key) or [f"{key}:"])[0].split(":", 1)[1].strip()
    if raw[:1] == '"' and raw[-1:] == '"' and len(raw) > 1:
        try:
            return str(json.loads(raw))
        except ValueError:
            pass
    return raw.strip("'\"")


def owner_text(body: str) -> str:
    """What the owner wrote: the text outside the block, and the alex callouts inside it."""
    inside = "\n".join(c for _, c in callouts(body))
    outside = BLOCK.sub("", body).replace(NOTES.strip(), "").strip()
    return "\n\n".join(x for x in (inside, outside) if x)


CALLOUT = re.compile(r"(?:^|\n)(> ?\[!alex\][^\n]*(?:\n>[^\n]*)*)", re.I)


def callouts(body: str) -> list[tuple[str, str]]:
    """(the heading that holds it, the callout) for each alex callout in the program's block."""
    m = BLOCK.search(body)
    if not m:
        return []
    text = m.group(1)
    out = []
    for c in CALLOUT.finditer(text):
        heads = re.findall(r"^#{3,5} .+$", text[: c.start(1)], re.M)
        out.append((heads[-1] if heads else "", c.group(1)))
    return out


def note_of(p: Path) -> dict:
    """What the program and the owner wrote in one note."""
    text = p.read_text(encoding="utf-8")
    front, body = split_note(text)
    mine = value(front, "my_position").lower()
    return {"key": value(front, "key"), "path": p, "text": text, "my_position": mine if mine in POSITIONS else "",
            "track": value(front, "track").lower() not in ("false", "no", "0"), "testified": value(front, "testified").lower() in ("true", "yes", "1"),
            "mechanism": value(front, "mechanism"), "importance": value(front, "importance"),
            "owner": owner_text(body), "draft": testimony.in_note(body)}


def scan() -> dict[str, dict]:
    """Each note in the folder, by key."""
    return {n["key"]: n for p in sorted(folder().rglob("*.md")) if (n := note_of(p))["key"]}


def apply_owner(items: dict[str, dict], notes: dict[str, dict], today: str) -> list[str]:
    """Move the owner's edits from the notes into the items. Returns lines for the log."""
    log = []
    gone = [k for k, it in items.items() if it.get("note") and it.get("track", True) and k not in notes]
    live = sum(1 for it in items.values() if it.get("note") and it.get("track", True))
    if gone and len(gone) >= MANY and len(gone) * 3 > live:
        log.append(f"{len(gone)} of {live} notes are not in the vault folder. Nothing was dropped. Look at the folder.")
        gone = []
    for k in gone:
        items[k].update(track=False, dropped=today)
        log.append(f"{k}: the note was deleted, so the item is no longer tracked")
    for k, n in notes.items():
        if k in items:
            log += take(items[k], n, today)
    return log


def take(it: dict, n: dict, today: str) -> list[str]:
    """Move the owner's edits from one note into its item."""
    for field in ("my_position", "track", "testified", "owner"):
        it[field] = n[field]
    wrote = it.get("wrote") or {}
    for field in ("mechanism", "importance"):
        now = n[field]
        if now and str(wrote.get(field, "")) and now != str(wrote[field]):
            it.setdefault("fixed", {})[field] = int(now) if field == "importance" and now.isdigit() else now
    line = testimony.take(it, n["draft"], today)
    return [line] if line else []


def meeting_notes() -> dict[str, list[str]]:
    """File number or case number to the owner's meeting notes and testimony that name it, newest first."""
    out: dict[str, list[str]] = {}
    papers = [p for sub in MEETINGS for p in (folder().parent / sub).glob("*") if p.suffix in (".md", ".pdf")]
    for p in sorted(papers, key=lambda p: p.name, reverse=True):
        note = p.suffix == ".md"
        for n in set(NUMBER.findall(p.read_text(encoding="utf-8") if note else p.stem)):
            out.setdefault(n, []).append(p.stem if note else p.name)
    return out


SENT = re.compile(r"(?ims)^#{2,5} (?:written )?testimony sent *\n(.*?)(?=^#{1,5} |\Z)")


def own_words(key: str) -> tuple[str, str]:
    """(what the meeting notes say that the owner sent on a file, the text of the owner's own papers on it).

    A paper in the Testimony folder can be one that never went out, so the two are not the same evidence.
    """
    base = folder().parent
    lines = [ln for p in sorted((base / MEETINGS[0]).glob("*.md")) for part in SENT.findall(p.read_text(encoding="utf-8"))
             for ln in part.split("\n") if key in NUMBER.findall(ln)]
    pdfs = [papers.to_text(p.read_bytes())[0] for p in sorted((base / MEETINGS[1]).glob("*.pdf")) if key in NUMBER.findall(p.stem)]
    return "\n".join(lines), "\n\n".join(x for x in pdfs if x.strip())


def voice() -> str:
    """The owner's guide to their own style of writing."""
    p = root() / "Writing Voice.md"
    return split_note(p.read_text(encoding="utf-8"))[1].strip() if p.exists() else ""


def pick(it: dict, field: str) -> object:
    return (it.get("fixed") or {}).get(field, it.get(field))


def position(it: dict) -> str:
    return it.get("my_position") or it.get("position") or "watch"


# ---------------------------------------------------------------- write

def _yaml(v: object) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is None or v == "":
        return ""
    if isinstance(v, int):
        return str(v)
    s = str(v)
    if s.lower() in {"yes", "no", "true", "false", "null", "on", "off", "y", "n"}:
        return json.dumps(s)
    return s if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) or re.fullmatch(r"[A-Za-z][A-Za-z ]*", s) else json.dumps(s, ensure_ascii=False)


def nice(day: str, clock: str = "") -> str:
    d = date.fromisoformat(day)
    out = f"{d:%a, %b} {d.day}, {d.year}"
    if clock:
        t = datetime.strptime(clock, "%H:%M")
        out += f", {t.hour % 12 or 12}:{t:%M} {'PM' if t.hour >= 12 else 'AM'}"
    return out


PREFIX = {"Port KC": "Port KC", "EDC board": "EDC board", "EDC paper": "EDC paper", "city engagement": "SpeakEasy", "zoning code page": "Zoning code",
          "board agenda": "Board"}


def file_name(it: dict) -> str:
    """The Council number or the case number leads a name. The program's own keys do not mean anything to a reader, so the source leads there."""
    short = re.sub(r'[\\/:*?"<>|#^\[\]%]+', " ", it.get("short") or it["title"][:60])
    return re.sub(r"\s+", " ", f"{PREFIX.get(it.get('source', ''), it['key'])} {short}").strip()[:110].rstrip(" .") + ".md"


def new_path(it: dict, taken: set[Path]) -> Path:
    path = folder() / file_name(it)
    return path.with_name(f"{path.stem} ({it['key']}).md") if path in taken or path.exists() else path


NO_ACTION = ("referral", "report")                      # Council dates with nothing for a resident to do
REMARK = {"referral": "first reading, with no vote", "second reading": "second reading, with no vote yet", "report": "a report for the record"}


def when(n: dict) -> str:
    """One step in words: the date, the body and, for a Council date with no vote, what occurs."""
    remark = f" ({REMARK[n['kind']]})" if n["kind"] in REMARK else ""
    return f"{nice(n['date'], n.get('time', ''))}, {n['body']}{remark}"


def odds(it: dict) -> tuple[int, int, int]:
    """(holds in a row, files with so many holds that were held again in 2026, all such files)."""
    n = it.get("holds") or 0
    _, again, of = next(row for row in city.HELD_AGAIN if n >= row[0])
    return n, again, of


def chance(it: dict) -> str:
    """What the holds of 2026 say on the next committee date."""
    if it.get("source") != "council" or (it.get("next") or {}).get("kind") != "committee hearing":
        return ""
    n, again, of = odds(it)
    if not n:
        return f"This is the first hearing. In 2026 the committees decided {of - again} of {of} files at the first hearing, so there can be no second one."
    line = f"The committee held this file {'one time' if n == 1 else f'{n} times in a row'}. In 2026, {again} of {of} such files were held again."
    return f"{line} A written comment stays on the file, so it does not depend on the day." if again * 2 > of else line


HOW = {
    "committee hearing": "Speak for 2 minutes at the hearing, or send written testimony to {mail} with the file number. The clerk adds it to the public record.",
    "council vote": "The full Council usually takes no testimony on an ordinance. Write to the members before the vote.",
    "referral": "The Council only sends it to a committee that day. The committee holds the hearing later.",
    "second reading": "The Council does not vote that day. The vote comes at a later meeting, so write to the members before that one.",
    "report": "The Council only puts it in the record that day.",
    "plan commission": "Speak for 2 minutes at the hearing, or send written testimony to {mail} at least 24 hours before it.",
    "open house": "Go to the meeting, or write a comment on the page. City staff collect the comments before the Council gets a text.",
    "comment deadline": "Write a comment on the page before this date. The city asks for an account. The Council gets the text later, with a hearing of its own.",
    "Port KC": "Speak for 3 minutes at the meeting, or write to {mail} at least 3 hours before it.",
}


def how_to_act(it: dict) -> str:
    n, mail = it.get("next") or {}, (it.get("send") or {}).get("mail") or addresses.COUNCIL
    how = HOW.get(n.get("kind", "")) or (HOW["Port KC"] if it.get("source") == "Port KC" and n else "")
    return how.replace("{mail}", f"[{mail}]({testimony.mail_link(mail, testimony.subject(it))})")


def front_values(it: dict) -> dict[str, object]:
    n = it.get("next") or {}
    return {
        "key": it["key"], "aliases": None, "type": "georgist-watch", "kind": it.get("kind"), "source": it.get("source"),
        "my_position": it.get("my_position"), "mist_position": it.get("position"), "confidence": it.get("confidence"),
        **draft_values(it),
        "importance": pick(it, "importance"), "mechanism": pick(it, "mechanism"), "open": not it.get("closed"),
        "stage": it.get("stage"), "next_date": n.get("date"), "next_step": n.get("kind"), "next_body": n.get("body"),
        "decided": it.get("decided"), "introduced": it.get("introduced"), "sponsor": it.get("sponsor"),
        "read": it.get("read"), "changed": it.get("changed"), "url": it.get("url"), "track": it.get("track", True),
    }


def draft_values(it: dict) -> dict[str, object]:
    """`send_to` holds one address and no other word, because Obsidian then makes a mail link of it."""
    if not testimony.shown(it):
        return {}
    return {"testimony": testimony.status(it), "send_to": (it.get("send") or {}).get("mail", "").split(",")[0], "testified": bool(it.get("testified"))}


def block(it: dict) -> str:
    """The program's part of the note."""
    n = it.get("next") or {}
    out = []
    if n.get("source") == "hold note":
        out.append(f"**Next**: {when(n)}. The [agenda of {nice(n['said'])}]({n['paper']}) says that the committee will hold it until this date, "
                   "so it has no hearing before.")
        out.append(f"**How to act**: {how_to_act(it)}")
    elif n:
        where = f", {n['place']}" if n.get("place") else ""
        name = "page" if n.get("kind") in ("open house", "comment deadline") else "agenda"
        agenda = f" ([{name}]({n['url']}))" if n.get("url") else ""
        sure = "" if n.get("source") == "agenda" else " The city has not published this agenda yet."
        out.append(f"**Next**: {when(n)}{where}{agenda}.{sure}")
        if how_to_act(it):
            out.append(f"**How to act**: {how_to_act(it)}")
    elif it.get("closed"):
        out.append(f"**Result**: {it.get('result') or it.get('stage', '')}")
    else:
        out.append(f"**Next**: no date. {it.get('last_line', '')}".strip())
        if it.get("board_next"):
            b = it["board_next"]
            out.append(f"**Next meeting of this board**: {nice(b['date'], b['time'])} ([EDC calendar]({b['url']})). No published agenda lists this item now.")
    if chance(it) and not it.get("closed"):
        out.append(f"**Chance of a decision**: {chance(it)}")
    if it.get("my_notes"):
        out.append(f"**Your notes**: {', '.join(f'[[{x}]]' for x in it['my_notes'])}")
    if it.get("comments") and n.get("kind") != "comment deadline" and not it.get("closed"):
        out.append(f"**Comments**: {it['comments']} ([page]({it['url']})).")
    if it.get("docket_note") and not it.get("closed"):
        out.append(f"**Old file**: {it['docket_note']}")
    view = f"{(it.get('position') or 'watch').capitalize()}"
    out.append(f"**MIST's view**: {view} ({it['confidence']} confidence)" if it.get("confidence")
               else f"**MIST's view**: {view} (from the title only)")
    idea = it.get("ask") if not it.get("closed") else ""
    if idea and not testimony.shown(it):
        out.append(f"**What to ask for**: {idea}")
    if it.get("sent"):
        letters = ", ".join(f"[{a['name']}]({a['url']})" for a in it["sent"])
        out.append(f"**Your testimony on the file**: {letters}")
    if testimony.shown(it):
        out.append(testimony.section(it))
    elif testimony.why_not(it):
        out.append(f"**Testimony**: {testimony.why_not(it)}.")
    if it.get("summary"):
        out.append(f"### What it does\n{it['summary']}")
        out.append(f"### Who gets the land value\n{it.get('effect', '')}\n**At stake**: {it.get('at_stake', '')}")
        out.append(f"### Why\n{it.get('why', '')}\n**Against this view**: {it.get('against', '')}\n**What would change it**: {it.get('would_change', '')}"
                   + (f"\n**MIST's first idea for the ask**: {idea}" if idea and testimony.shown(it) else ""))      # the letter above has its own ask
    else:
        out.append(f"### Why it is here\n{it.get('reason', '')}")
    if it.get("numbers"):
        rows = []
        for x in it["numbers"]:
            tail = f"({x['source']})" if x["verified"] else "(**not found in the papers, so do not use it**)"
            rows.append(f"- {x['claim'].rstrip('. ')}: \"{x['quote']}\" {tail}")
        out.append("### Numbers\n" + "\n".join(rows))
    if it.get("unbacked"):
        out.append(f"> [!warning] Amounts in this note that the program did not find in the papers\n> {', '.join(it['unbacked'])}")
    if it.get("unopened"):
        out.append(f"> [!warning] Papers that did not open, so this view does not use them\n> {', '.join(it['unopened'])}")
    if it.get("injection"):
        out.append(f"> [!warning] The record contains text that gives an order to its reader. It was not obeyed.\n> \"{it['injection']}\"")
    if it.get("votes"):
        v = it["votes"]
        line = f"{v['line']}"
        if v["nay"]:
            line += f"\n**No**: {', '.join(v['nay'])}"
        if v["other"]:
            line += f"\n**Absent, out or abstained**: {', '.join(v['other'])}"
        if v["nay"]:
            line += f"\n**Yes**: {', '.join(v['aye'])}"
        out.append(f"### Council vote\n{line}")
    if it.get("parts"):
        out.append(f"### Other files of the same plan\n{', '.join(it['parts'])}")
    if it.get("links"):
        out.append("### Papers\n" + "\n".join(f"- [{x['name']}]({x['url']})" for x in it["links"][:14]))
    if it.get("log"):
        out.append("### History\n" + "\n".join(f"- {x['date']}: {x['text']}" for x in reversed(it["log"][-25:])))
    out.append(f"[City record]({it['url']})" if it.get("url") else "")
    return "\n".join(x for x in out if x) + "\n"


def with_callouts(text: str, kept: list[tuple[str, str]]) -> str:
    """Put the owner's callouts back under the headings that held them."""
    for head, note in kept:
        lines = text.rstrip("\n").split("\n")
        at = len(lines)
        if head in lines:
            i = lines.index(head)
            at = next((j for j in range(i + 1, len(lines)) if re.match(r"#{3,5} ", lines[j])), len(lines))
        elif head == "":
            at = next((j for j, ln in enumerate(lines) if re.match(r"#{3,5} ", ln)), len(lines))
        lines[at:at] = [*([""] if at and lines[at - 1].startswith(">") else []), note, ""]       # two callouts with no line between them become one
        text = "\n".join(lines) + "\n"
    return text


def render(it: dict, old: str | None) -> str:
    front, body = split_note(old) if old else ({}, "")
    lines = []
    values = front_values(it)
    for k, v in values.items():
        if k in OWNED and k in front:
            lines += front[k]
        elif k == "aliases":
            lines += front.get("aliases") or ["aliases:", f"  - {json.dumps(it['key'])}"]
        else:
            lines.append(f"{k}: {_yaml(v)}".rstrip())
    for k, raw in front.items():
        if k not in values and k not in ("testimony", "send_to"):         # these two go away with the draft
            lines += raw
    new = f"{START}\n{with_callouts(block(it), callouts(body))}{END}\n"
    if BLOCK.search(body):
        body = BLOCK.sub(lambda _: new, body, count=1)
    else:
        body = f"{new}\n{body}" if body.strip() else f"{new}\n{NOTES}\n"
    return "---\n" + "\n".join(lines) + "\n---\n" + body


def write_notes(items: dict[str, dict], notes: dict[str, dict], today: str = "", log: Callable[[str], None] = print) -> int:
    """Write each tracked item that has a note, and return how many files changed."""
    changed = 0
    taken = {n["path"] for n in notes.values()}
    mine = meeting_notes()
    for k, it in items.items():
        if not it.get("track", True) and k not in notes:
            continue
        if not it.get("wants_note") and k not in notes:
            continue
        old = notes.get(k)
        if old:
            if not old["path"].exists():
                continue
            now = note_of(old["path"])
            if now["text"] != old["text"]:
                for line in take(it, now, today):
                    log(line)
                old = notes[k] = now
        path = old["path"] if old else new_path(it, taken)
        taken.add(path)
        it["my_notes"] = mine.get(k, [])[:6]
        if store.write_text(path, render(it, old["text"] if old else None)):
            changed += 1
        it["note"] = str(path.relative_to(root()))
        it["wrote"] = {f: pick(it, f) for f in ("mechanism", "importance")}
        if it.get("draft"):
            it["draft"]["wrote"] = it["draft"]["text"] if testimony.shown(it) else ""
    return changed


# ---------------------------------------------------------------- the base and the two tables

BASE_TEXT = f'''filters:
  and:
    - file.inFolder("{FOLDER}")
    - type == "georgist-watch"
    - track != false
formulas:
  position: if(my_position, my_position, mist_position)
  days: if(next_date, (date(next_date) - today()).days, "")
  record: link(url, "city record")
properties:
  file.name:
    displayName: Item
  formula.position:
    displayName: Position
  formula.days:
    displayName: Days
  formula.record:
    displayName: Record
  my_position:
    displayName: My position
  mist_position:
    displayName: MIST's view
  importance:
    displayName: Weight
  mechanism:
    displayName: Mechanism
  next_date:
    displayName: Next date
  next_step:
    displayName: Next step
  next_body:
    displayName: Body
  stage:
    displayName: Stage
  decided:
    displayName: Decided
  introduced:
    displayName: Introduced
  sponsor:
    displayName: Sponsor
  changed:
    displayName: Last change
  testimony:
    displayName: Testimony
  send_to:
    displayName: Send to
  testified:
    displayName: Sent
views:
  - type: table
    name: Act Now
    filters:
      and:
        - open == true
        - next_date >= today()
        - next_date <= today() + "21d"
        - or:
            - formula.position != "watch"
            - next_step == "comment deadline"
            - next_step == "open house"
        - next_step != "referral"
        - next_step != "report"
    order:
      - file.name
      - formula.position
      - importance
      - next_date
      - formula.days
      - testimony
      - next_step
      - next_body
      - mechanism
    sort:
      - property: next_date
        direction: ASC
      - property: importance
        direction: DESC
    columnSize:
      file.name: 420
  - type: table
    name: Testimony
    filters:
      and:
        - open == true
        - file.hasProperty("testimony")
    order:
      - file.name
      - testimony
      - formula.position
      - next_date
      - formula.days
      - send_to
      - testified
      - importance
    sort:
      - property: next_date
        direction: ASC
      - property: importance
        direction: DESC
    columnSize:
      file.name: 420
      note.send_to: 260
  - type: table
    name: Support
    filters:
      and:
        - open == true
        - or:
            - formula.position == "support"
            - formula.position == "amend"
    order:
      - file.name
      - formula.position
      - importance
      - stage
      - next_date
      - mechanism
      - sponsor
      - my_position
    sort:
      - property: importance
        direction: DESC
      - property: next_date
        direction: ASC
    columnSize:
      file.name: 420
  - type: table
    name: Oppose
    filters:
      and:
        - open == true
        - formula.position == "oppose"
    order:
      - file.name
      - importance
      - stage
      - next_date
      - mechanism
      - sponsor
      - my_position
    sort:
      - property: importance
        direction: DESC
      - property: next_date
        direction: ASC
    columnSize:
      file.name: 420
  - type: table
    name: Watching
    filters:
      and:
        - open == true
        - formula.position == "watch"
    order:
      - file.name
      - importance
      - stage
      - next_date
      - mechanism
      - sponsor
      - my_position
    sort:
      - property: importance
        direction: DESC
      - property: next_date
        direction: ASC
    columnSize:
      file.name: 420
  - type: table
    name: Decided
    filters:
      and:
        - open == false
    order:
      - file.name
      - stage
      - decided
      - formula.position
      - importance
      - mechanism
      - sponsor
    sort:
      - property: decided
        direction: DESC
    columnSize:
      file.name: 420
  - type: table
    name: All
    order:
      - file.name
      - formula.position
      - importance
      - stage
      - next_date
      - mechanism
      - introduced
      - changed
      - formula.record
    sort:
      - property: changed
        direction: DESC
    columnSize:
      file.name: 420
'''


def write_base() -> bool:
    """Create the base one time. After that the views belong to the owner."""
    p = root() / BASE
    return False if p.exists() else store.write_text(p, BASE_TEXT)


def votes_note(items: dict[str, dict]) -> str:
    """How each member voted on the tracked files that divided the Council."""
    split = [it for it in items.values() if (it.get("votes") or {}).get("nay") and position(it) in ("support", "oppose")]
    good, bad = Counter(), Counter()
    rows = []
    for it in sorted(split, key=lambda x: x.get("decided") or "", reverse=True):
        v, want = it["votes"], position(it)
        for who in v["aye"]:
            (good if want == "support" else bad)[who] += 1
        for who in v["nay"]:
            (good if want == "oppose" else bad)[who] += 1
        name = f"[[{Path(it['note']).stem}]]" if it.get("note") else f"{it['key']} {it['short']}"
        rows.append(f"| {it.get('decided', '')} | {name} | {want} | {it['stage']} | {', '.join(v['nay'])} |")
    people = sorted(set(good) | set(bad), key=lambda w: (-(good[w] / (good[w] + bad[w])), w))
    out = [f"{START}", "Only votes with one No or more count here, because a unanimous vote does not separate the members. "
           "The position is yours when you set one, else it is MIST's view.",
           "### Members", "| Member | With the position | Against it |", "| --- | --- | --- |"]
    out += [f"| {w} | {good[w]} | {bad[w]} |" for w in people]
    out += ["### Divided votes", "| Date | Item | Position | Result | No votes |", "| --- | --- | --- | --- | --- |", *rows, END, ""]
    return "\n".join(out)


def write_table(name: str, text: str) -> bool:
    """A generated note that keeps what the owner wrote outside the block."""
    p = folder() / name
    if p.exists():
        old = p.read_text(encoding="utf-8")
        if BLOCK.search(old):
            text = BLOCK.sub(lambda _: text, old, count=1)
    return store.write_text(p, text)
