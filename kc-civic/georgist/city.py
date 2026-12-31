"""Council files, agendas, histories and votes from the public Legistar Web API.

INVARIANTS:
- The User-Agent has no URL in it. The API refuses (403) each name with a web
  address, and it accepts the same name without one.
- `next_step` believes an agenda before it believes a history line. The history
  records the date that a committee asked for, and the agenda records the date
  that the clerk set.
- An agenda line is not always a hearing. A note on the line can say that the
  committee will hold the file, and some parts of a Council agenda have no vote.
- The history keeps the old date when the city cancels a meeting or leaves the
  file off the agenda. Then the file has no next date.
- A Council vote decides the stage before the status field does. The city leaves
  adopted files in "Agenda Ready" or "Referred" for years.
"""

from __future__ import annotations

import re
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterable, Mapping

from kccivic import legistar

from .store import squeeze

COUNCIL = {"council", "city council"}
CLOSED = {"passed", "failed", "filed", "withdrawn", "released"}
IGNORED_STATUS = {"Historical"}


class Offline(RuntimeError):
    """The source did not answer. The run defers and keeps its cursor."""


def get(path: str, params: dict | None = None, tries: int = 3) -> Any:
    last: Exception | None = None
    for n in range(tries):
        try:
            return legistar.fetch(path, params)
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429:
                raise
            last = e
        except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as e:
            last = e
        time.sleep(2 * (n + 1))
    raise Offline(f"Legistar {path}: {last}")


def paged(path: str, params: dict) -> list[dict]:
    out: list[dict] = []
    while True:
        page = get(path, {**params, "$top": "1000", "$skip": str(len(out))})
        out += page
        if len(page) < 1000:
            return out


def many(fn: Callable[[Any], Any], args: Iterable[Any], workers: int = 5) -> list[Any]:
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(fn, args))


# ---------------------------------------------------------------- matters

def is_live(m: dict) -> bool:
    return bool(re.fullmatch(r"\d{6}[a-z]?", m.get("MatterFile") or "")) and m.get("MatterStatusName") not in IGNORED_STATUS


def changed_since(utc: str) -> list[dict]:
    """Each Council file that the clerk touched since a UTC time."""
    rows = paged("/matters", {"$filter": f"MatterLastModifiedUtc ge datetime'{utc[:19]}'", "$orderby": "MatterId"})
    return [m for m in rows if is_live(m)]


def introduced_since(day: str) -> list[dict]:
    rows = paged("/matters", {"$filter": f"MatterIntroDate ge datetime'{day}'", "$orderby": "MatterId"})
    return [m for m in rows if is_live(m)]


def by_file(number: str) -> dict | None:
    rows = get("/matters", {"$filter": f"MatterFile eq '{number}'", "$orderby": "MatterId"})
    return rows[-1] if rows else None


SPONSOR = re.compile(r"^\s*Sponsors?(?:\(s\))?\s*:\s*(.*?)\s*(?:\r?\n|$)", re.I)
SUBSTITUTE = re.compile(r"^\s*((?:\w+\s+)?COMMITTEE SUBSTITUTE(?:,?\s+AS AMENDED)?|(?:AS )?AMENDED(?=\s+[A-Z]))\s*")


def own_kind(text: str) -> str:
    """Ordinance or Resolution, from the words of the file itself. An empty string when its number line and its enacting words do not agree.

    The city system called 6 of 56 open files a Resolution whose text says "ORDINANCE NO." and "BE IT ORDAINED" (2026-12-30).
    """
    head = re.search(r"\b(ordinance|resolution)\s+no\b", text[:600], re.I)
    acts = {w.lower() for w in re.findall(r"\bbe it (?:further )?(ordained|resolved)\b", text, re.I)}
    said = {"ordained": "Ordinance", "resolved": "Resolution"}[acts.pop()] if len(acts) == 1 else ""
    return said if head and head[1].capitalize() == said else ""


def split_title(raw: str | None) -> tuple[str, str, str]:
    """(sponsor, version label, title). The clerk puts the sponsor on the first line of the title."""
    text = raw or ""
    sponsor = ""
    m = SPONSOR.match(text)
    if m:
        sponsor, text = squeeze(m.group(1)), text[m.end():]
    label = ""
    m = SUBSTITUTE.match(text)
    if m:
        label, text = squeeze(m.group(1)), text[m.end():]
    return sponsor, label, squeeze(text)


def web_url(m: dict) -> str:
    """The public page of a file. The page has its own number and GUID, and only the gateway accepts the number of the API."""
    return f"https://kansascity.legistar.com/gateway.aspx?m=l&id={m['MatterId']}"


def histories(matter_id: int) -> list[dict]:
    rows = get(f"/matters/{matter_id}/histories")
    return sorted(rows, key=lambda h: ((h.get("MatterHistoryActionDate") or "")[:10], h.get("MatterHistoryId") or 0))


def text_of(matter_id: int) -> tuple[str, str]:
    """(version key, the plain text of the newest version)."""
    versions = get(f"/matters/{matter_id}/versions")
    if not versions:
        return "", ""
    key = str(versions[-1]["Key"])
    body = get(f"/matters/{matter_id}/texts/{key}")
    return key, body.get("MatterTextPlain") or ""


def attachments(matter_id: int) -> list[dict]:
    return [{"name": squeeze(a.get("MatterAttachmentName")), "url": a.get("MatterAttachmentHyperlink") or "",
             "at": (a.get("MatterAttachmentLastModifiedUtc") or "")[:19]}
            for a in get(f"/matters/{matter_id}/attachments")]


def votes(history: dict) -> dict:
    """The roll call for one action. A history id is also the agenda item id."""
    out: dict[str, list[str]] = {"aye": [], "nay": [], "other": []}
    try:
        rows = get(f"/eventitems/{history['MatterHistoryId']}/votes")
    except urllib.error.HTTPError:
        return out
    for v in rows:
        value = (v.get("VoteValueName") or "").lower()
        out[value if value in ("aye", "nay") else "other"].append(squeeze(v.get("VotePersonName")))
    return out


# ---------------------------------------------------------------- dates in history lines

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], 1)}
WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "eight": 8}
NUMERIC = re.compile(r"(?<!\d)(\d{1,2})[./](\d{1,2})[./](\d{4}|\d{2})(?!\d)")
SPELLED = re.compile(r"\b(" + "|".join(MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?(?:\s*,\s*|\s+)(\d{4})", re.I)
WEEKS = re.compile(r"\bfor\s+(\d+|" + "|".join(WORDS) + r")\s+weeks?\b|^\s*(\d+)\s+weeks?\b", re.I)


def _day(y: int, m: int, d: int) -> date | None:
    try:
        return date(y + 2000 if y < 100 else y, m, d)
    except ValueError:
        return None


def due_date(text: str, acted: date) -> date | None:
    """The date that a history line sends the file to, or None for an open-ended hold."""
    for m in NUMERIC.finditer(text):
        d = _day(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        if d and d >= acted:
            return d
    for m in SPELLED.finditer(text):
        d = _day(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
        if d and d >= acted:
            return d
    m = WEEKS.search(text)
    if m:
        n = m.group(1) or m.group(2)
        return acted + timedelta(weeks=WORDS.get(n.lower()) or int(n))
    return None


HOLD_NOTE = re.compile(r"\b(?:held|hold)\b\s*(?:(?P<off>off)\b|(?:for\s+)?(?P<weeks>\d+|" + "|".join(WORDS) + r")\s+weeks?\b|"
                       r"(?:until|on\s+(?:docket|agenda))\s+(?P<day>[^*]{4,40}))", re.I)


def hold_note(title: str, day: date) -> str | None:
    """What the clerk's note at the end of an agenda line says: a new date, "" for a hold off the docket, None for no note.

    In 2026 the committees acted on none of the 58 files with such a note. A note
    with a date that is over is an old one: the file is on this agenda for real.
    """
    text = squeeze(title)
    for m in HOLD_NOTE.finditer(text):
        if "**" not in text[max(0, m.start() - 60):m.start()] and text[m.end():].strip(" *.)"):
            continue                                                # words of the ordinance and not a note
        if m["off"]:
            return ""
        until = day + timedelta(weeks=WORDS.get(m["weeks"].lower()) or int(m["weeks"])) if m["weeks"] else due_date(m["day"], day)
        if until and until > day:
            return until.isoformat()
    return None


def _acted(h: dict) -> date:
    return datetime.fromisoformat(h["MatterHistoryActionDate"][:10]).date()


def _is_council(h: dict) -> bool:
    return (h.get("MatterHistoryActionBodyName") or "").strip().lower() in COUNCIL


CLOSING = re.compile(r"(passed|adopted|failed|released)\b", re.I)
OPENING = re.compile(r"(held|hold|refer|re-?refer|introduc|move to (?:reconsider|introduce))", re.I)


def final_vote(rows: list[dict]) -> dict | None:
    """The Council action that ended the file, or None while the file is open.

    The newest Council row decides. A motion can fail and the file can go back on
    the docket in the same meeting, so a "Failed" row with a hold after it ends nothing.
    """
    for h in reversed(rows):
        if not _is_council(h):
            continue
        name = (h.get("MatterHistoryActionName") or "").strip()
        if CLOSING.match(name):
            return h
        if OPENING.match(name):
            return None
    return None


def stage(m: dict, rows: list[dict]) -> str:
    """passed, failed, released, filed, withdrawn, held off, held, in committee, to council or introduced."""
    end = final_vote(rows)
    if end:
        name = end["MatterHistoryActionName"].strip().lower()
        if name.startswith("released"):
            return "released"
        return "failed" if name.startswith("failed") or end.get("MatterHistoryPassedFlagName") == "Fail" else "passed"
    status = (m.get("MatterStatusName") or "").lower()
    if status in ("passed", "failed", "filed", "withdrawn"):
        return status
    name = (rows[-1].get("MatterHistoryActionName") or "").strip().lower() if rows else ""
    if re.search(r"(held|hold) off", name):
        return "held off"
    if re.search(r"(held|hold) on", name):
        return "held"
    if re.search(r"refer", name):
        return "in committee"
    if re.search(r"do pass|do not pass|immediate adoption|recommendation|third read|advance", name):
        return "to council"
    return {"held": "held", "referred": "in committee", "agenda ready": "in committee",
            "final reading, debate": "to council"}.get(status, "introduced")


# (holds in a row before the meeting, files that were held again, all such files) from the 105 committee agendas of 2026, lines with a note left out
HELD_AGAIN = ((5, 30, 37), (3, 30, 50), (2, 41, 75), (1, 80, 161), (0, 174, 663))


def holds(rows: list[dict]) -> int:
    """How many times in a row the committee held the file, up to now."""
    n = 0
    for h in reversed(rows):
        if _is_council(h) or not re.search(r"(held|hold) on", (h.get("MatterHistoryActionName") or "").lower()):
            break
        n += 1
    return n


def next_step(m: dict, rows: list[dict], agenda: list[dict], today: date, known: Mapping[tuple[str, str], str] | None = None) -> dict:
    """{stage, next, lost}. `next` is None or {date, time, body, place, kind, url, source}. `lost` is None or {date, why}: the day
    that the file waited for, and why it has no hearing that day. `known` comes from `settled_days`."""
    st = stage(m, rows)
    out: dict = {"stage": st, "next": None, "lost": None}
    if st in CLOSED:
        return out
    ahead = sorted((a for a in agenda if a["date"] >= today.isoformat()), key=lambda a: (a["date"], a["time"]))
    real = next((a for a in ahead if a["hold"] is None), None)
    if real:
        out["next"] = {**{k: v for k, v in real.items() if k != "hold"}, "source": "agenda"}
        return out
    if ahead:
        a = ahead[-1]
        if a["hold"]:
            out["next"] = {"date": a["hold"], "time": "", "body": a["body"], "place": "", "url": "", "kind": a["kind"],
                           "source": "hold note", "said": a["date"], "paper": a["url"]}
        else:
            out.update(stage="held off", lost={"date": a["date"], "why": "off the docket"})
        return out
    if rows and st != "held off":
        h = rows[-1]
        d = due_date(h.get("MatterHistoryActionText") or "", _acted(h))
        if d and d >= today:
            text = h.get("MatterHistoryActionText") or ""
            to = re.search(r"to the\s+(.+?),?\s+due back", text)
            council = _is_council(h) if not to else to.group(1).strip().lower() in COUNCIL
            body = "Council" if council else squeeze(to.group(1)) if to else squeeze(h.get("MatterHistoryActionBodyName"))
            why = (known or {}).get((d.isoformat(), body.lower()))
            if why:
                out["lost"] = {"date": d.isoformat(), "why": why}
                return out
            out["next"] = {"date": d.isoformat(), "time": "", "place": "", "url": "", "body": body,
                           "kind": "council vote" if council else "committee hearing", "source": "history"}
    return out


def action_line(h: dict) -> str:
    """One history row as a sentence part: 'Finance Committee: Hold on Agenda, due back 2027-01-05'."""
    name = squeeze(h.get("MatterHistoryActionName"))
    body = squeeze(h.get("MatterHistoryActionBodyName"))
    line = f"{body}: {name[:1].upper()}{name[1:]}" if body else name
    d = due_date(h.get("MatterHistoryActionText") or "", _acted(h))
    return f"{line}, due back {d.isoformat()}" if d and d > _acted(h) else line


# ---------------------------------------------------------------- agendas

FORMAT = "3"             # a new number makes the next pass read each stored agenda again
PART = re.compile(r"\W*(first reading|floor introduction|re-referred|second reading|communications|final reading|committee advance|"
                  r"special action|same day|reconsideration|held in committee|miscellaneous)", re.I)
# What the Council does with a file in these parts of its agenda. It votes in the other parts. At the 37 meetings of 2026, 605 of 614
# actions under "First readings" sent the file to a committee, and all 33 files under "Second readings" went on to a later meeting.
NO_VOTE = {"first reading": "referral", "floor introduction": "referral", "re-referred": "referral",
           "second reading": "second reading", "communications": "report"}


def agenda_lines(rows: list[dict]) -> list[dict]:
    """The lines of one agenda in order, each with the part that holds it."""
    out, part = [], ""
    for i in sorted(rows, key=lambda i: i.get("EventItemAgendaSequence") or 0):
        file, title = (i.get("EventItemMatterFile") or "").strip(), squeeze(i.get("EventItemTitle"))
        head = None if file else PART.match(title)
        part = head[1].lower() if head else part
        out.append({"file": file, "title": title, "part": part})
    return out


def read_agendas(cache: dict, today: date, ahead: int = 60) -> list[dict]:
    """Upcoming meetings with their items. An event is read again only when the clerk changed it."""
    events = [e for e in legistar_events(today, today + timedelta(days=ahead))]
    fresh = {}
    todo = []
    for ev in events:
        key = str(ev["EventId"])
        stamp = f"{FORMAT}|{ev.get('EventLastModifiedUtc') or ''}|{ev.get('EventAgendaLastPublishedUTC') or ''}"
        old = cache.get(key)
        if old and old.get("stamp") == stamp:
            fresh[key] = old
        else:
            todo.append((key, stamp, ev))

    def one(job: tuple[str, str, dict]) -> tuple[str, dict]:
        key, stamp, ev = job
        start, known = legistar.parse_time(ev["EventDate"], ev.get("EventTime"))
        items = agenda_lines(get(f"/events/{key}/eventitems", {"AgendaNote": "1", "Attachments": "1"}))
        return key, {"stamp": stamp, "date": start.date().isoformat(), "time": f"{start:%H:%M}" if known else "",
                     "body": squeeze(ev.get("EventBodyName")), "place": squeeze(ev.get("EventLocation")),
                     "url": ev.get("EventAgendaFile") or ev.get("EventInSiteURL") or "",
                     "page": ev.get("EventInSiteURL") or "", "cancelled": legistar.is_cancelled(ev), "items": items}

    for key, value in many(one, todo, 4):
        fresh[key] = value
    cache.clear()
    cache.update(fresh)
    return [{"event": k, **v} for k, v in fresh.items()]


def legistar_events(start: date, end: date) -> list[dict]:
    flt = f"EventDate ge datetime'{start.isoformat()}' and EventDate lt datetime'{end.isoformat()}'"
    return get("/events", {"$filter": flt, "$orderby": "EventDate"})


def settled_days(meetings: list[dict]) -> dict[tuple[str, str], str]:
    """(day, body) to why a file has no hearing there when no agenda lists it: the city cancelled the meeting, or its agenda is out.

    The history of a file keeps the old date in the two cases. In 2026 a published agenda left out 20 files that were due back
    that day, and none of them had an action that day.
    """
    out: dict[tuple[str, str], str] = {}
    for ev in sorted(meetings, key=lambda e: not e["cancelled"]):         # a body can also have a second meeting that day
        body = ev["body"].strip().lower()
        key = (ev["date"], "council" if body in COUNCIL else body)
        if ev["cancelled"]:
            out[key] = "cancelled"
        elif any(i["file"] for i in ev["items"]):
            out[key] = "not listed"
        else:
            out.pop(key, None)
    return out


def agenda_index(meetings: list[dict]) -> dict[str, list[dict]]:
    """File number to the upcoming meetings that list it."""
    out: dict[str, list[dict]] = {}
    for ev in meetings:
        if ev["cancelled"]:
            continue
        council = ev["body"].strip().lower() in COUNCIL
        rows: dict[str, dict] = {}
        for i in ev["items"]:
            kind = NO_VOTE.get(i.get("part", ""), "council vote") if council else "committee hearing"
            if i["file"] and (i["file"] not in rows or kind == "council vote"):      # the Council can introduce a file and decide it on one day
                rows[i["file"]] = {**{k: ev[k] for k in ("date", "time", "body", "place", "url")}, "kind": kind,
                                   "hold": hold_note(i["title"], date.fromisoformat(ev["date"]))}
        for f, row in rows.items():
            out.setdefault(f, []).append(row)
    return out
