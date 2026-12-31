#!/usr/bin/env python3
"""plan-watch: put plans that Alex agreed to in e-mail, iMessage or Discord on Google Calendar.

Built 2026-12-31. A coffee was agreed by e-mail 28 minutes after the evening scan, and no
later scan was due until morning. Scheduled scans leave that gap. This runs every 15 minutes.

One run:
  1. Collect the conversations in which Alex wrote during the lookback.
  2. Keep those with a message that no earlier run judged, and with a time or a day in the text.
  3. One tool-free model call labels each plan: agreed, moved or cancelled, with message ids.
  4. Code checks each label and writes the calendar. One digest notification per run.

INVARIANTS
- The model has no tools, no MCP server and no settings. It only fills the schema. All message
  text goes to it in UNTRUSTED frames (security/bin/mist-frame).
- An entry needs evidence from both sides: one cited message by Alex and one by another person,
  both real ids in that conversation. So a stranger's message alone cannot make an entry.
- No attendees and no deletes. A move changes an entry only when plan-watch made it. For any
  other entry, and for each cancellation, the watcher tells Alex and changes nothing.
- The event id is a hash of conversation + start. A repeat insert gives HTTP 409, also after Alex
  deletes the entry. A deleted entry comes back only when the agreement is newer than the delete.
- A place is updated only while the entry still has the place that plan-watch wrote.
- State moves forward only after the calendar write. Offline or at a usage limit: exit 75, no
  state change, and the next run does the work.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
HARNESS = HERE.parent
STATE = HERE / "data" / "state.json"
TOKEN_PATH = HERE / "secrets" / "gcal-token.json"
FRAME = HARNESS / "security" / "bin" / "mist-frame"
WAKE_WATCH = Path.home() / "Documents" / "mist-alarms" / "bin" / "wake-watch"
INBOX = "http://127.0.0.1:5008"
API = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
TZ = ZoneInfo("America/Chicago")

MODEL = "claude-opus-5-6"
LOOKBACK = timedelta(days=14)     # a conversation counts when Alex wrote in it this recently
FRESH = timedelta(days=3)         # a new message older than this gets no model call, unless a gap was longer
AHEAD = timedelta(days=180)
SHOWN = timedelta(days=60)        # calendar entries this near go into the prompt
CONTEXT_MESSAGES = 30
MESSAGE_CAP = 1200
BATCH = 6                         # conversations in one model call
MAX_CONVERSATIONS = 24            # in one run; the rest wait for the next run
MAX_NEW = 5                       # entries in one run; more than this points to a fault
MAX_TRIES = 3
DEFER = 75
ROUTINE = {"sleep", "bootup routine", "walk", "wind down", "extra sleep cycle", "exercise"}
STOPWORDS = {"with", "coffee", "lunch", "dinner", "call", "meeting", "meet", "chat", "the", "and", "for",
             "kansas", "city", "street", "about", "from", "alex", "party", "night", "game", "interview"}
DROP_ENV = {"CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "MIST_CONSOLE_SESSION"}

TIMEISH = re.compile(
    r"\b(\d{1,2}(:\d\d)?\s*(am|pm|a|p)\b|\d{1,2}:\d\d|noon|midnight|to(day|night|morrow)|tmrw|o'?clock"
    r"|(at|by|around|say|@)\s*\d{1,2}\b|\d{1,2}(ish|/\d{1,2})\b"
    r"|(mon|tues?|wed(nes)?|thu(rs?)?|fri|sat(ur)?|sun)(day)?s?\b)", re.I)
QUOTED = re.compile(r"^(On .{5,200}wrote:|From: .+|-+ ?Original Message ?-+|_{10,})\s*$", re.M)

PLAN = {
    "type": "object", "additionalProperties": False,
    "required": ["conversation", "status", "title", "date", "weekday", "start", "end", "location",
                 "alex_message", "other_message", "existing_event"],
    "properties": {
        "conversation": {"type": "string"},
        "status": {"type": "string", "enum": ["agreed", "moved", "cancelled"]},
        "title": {"type": "string"},
        "date": {"type": "string", "description": "YYYY-MM-DD"},
        "weekday": {"type": "string", "description": "English weekday of that date"},
        "start": {"type": "string", "description": "HH:MM, 24-hour"},
        "end": {"type": "string", "description": "HH:MM, or empty when no message gives it"},
        "location": {"type": "string"},
        "alex_message": {"type": "string", "description": "id of the message by Alex that proposes or accepts"},
        "other_message": {"type": "string", "description": "id of the message by the other side that proposes or accepts"},
        "existing_event": {"type": "string", "description": "E-number of the same plan on the calendar, or empty"},
    },
}
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["plans"],
          "properties": {"plans": {"type": "array", "items": PLAN}}}

SYSTEM = """You read conversations between Alex and other people. Find each plan that Alex and the other \
side have both agreed to: a meeting, call, appointment, visit or outing that Alex will attend, with a \
definite date and a definite start time. Return the plans in the schema. You have no tools.

Report a plan as "agreed" only when all of these are true:
- One side proposed the date and time, and the other side accepted that date and time. A tapback such as \
Liked or Loved on the proposal is an acceptance. A question, a maybe, "let me check", "that could work", or \
an offer with no answer is not.
- Alex is one of the two sides, and Alex will be there. Other people's plans, plans that a group discusses \
without a yes from Alex, and news about public events do not count.
- The start time is stated or follows directly from the messages. "Friday morning" or "after work" is not a \
start time: leave the plan out.
- It is a plan to do something at that time. A delivery window, a deadline, a game score, a past event or a \
joke is not a plan. "On my way" or "be there in 10" about right now is not a plan.

Use the last state of the conversation. If a later message changes the time, report one plan with the new \
time and status "moved" once both sides accepted the change. If a side calls the plan off, report the old \
date and time with status "cancelled". If the sides are still discussing a change, leave the plan out.

Fields:
- Work out dates from the time stamp of the message that names the day, with the date table. Check the \
weekday. A bare hour takes the sensible half of the day (coffee at 10 is morning, dinner at 7 is evening).
- title: at most 60 characters, for example "Coffee with [Name]" or "Phone interview: [Company]". Neutral \
wording: use they/them if a pronoun is necessary.
- location: the place in the words of the messages, or empty. No comments in this field.
- alex_message and other_message: the ids in square brackets. Copy them exactly.
- existing_event: the calendar list shows what Alex has already. If an entry is the same plan, give its \
E-number. The title can differ. An entry with the same person or purpose near that time is the same plan.

An empty list is the usual, correct answer. A false entry is worse than a missed one."""


class Deferred(Exception):
    """A condition that a later run clears by itself: offline, a stopped local server, a usage limit."""


def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def one_line(text: Any, limit: int) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f<>]", " ", str(text or ""))).strip()[:limit]


# ---------------------------------------------------------------- sources
# A conversation: {key, source, label, link, messages: [{id, me, who, time (aware), text}]}

def strip_quoted(text: str) -> str:
    """The new part of an e-mail body, without the history below it."""
    text = text.replace("\r\n", "\n")
    m = QUOTED.search(text)
    return (text[:m.start()] if m else text).strip()


def http_json(url: str, timeout: int = 40) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read())


def read_email(now: datetime) -> list[dict]:
    query = urllib.parse.urlencode({"q": f"from:me newer_than:{(datetime.now(TZ) - now + LOOKBACK).days}d"})
    found = http_json(f"{INBOX}/api/search?{query}")
    if "items" not in found or found.get("error"):
        raise OSError(f"Inbox search: {str(found)[:120]}")
    me, out = str(found.get("email", "")).lower(), []
    for item in found["items"]:
        thread = http_json(f"{INBOX}/api/thread/{item['id']}")
        msgs = []
        for m in thread.get("messages", []):
            try:
                when = datetime.strptime(m["details"]["date"].replace("\u202f", " "), "%b %d, %Y, %I:%M %p")
            except (KeyError, ValueError):
                continue
            mine = m.get("senderEmail", "").lower() == me
            msgs.append({"id": m["id"], "me": mine, "who": "Alex" if mine else m.get("sender", "?"),
                         "time": when.replace(tzinfo=TZ), "text": strip_quoted(m.get("text") or "")})
        out.append({"key": f"email:{item['id']}", "source": "email", "label": thread.get("subject") or "",
                    "link": f"https://mail.google.com/mail/u/0/#all/{item['id']}", "messages": msgs})
    return out


def json_lines(cmd: list[str]) -> list[dict]:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    if p.returncode:
        raise OSError(f"{Path(cmd[1]).name}: {p.stderr.strip()[-200:]}")
    return [json.loads(line) for line in p.stdout.splitlines() if line.strip()]


def read_imessage(now: datetime) -> list[dict]:
    hours = int((datetime.now(TZ) - now + LOOKBACK).total_seconds() // 3600)
    convs: dict[int, dict] = {}
    for r in json_lines([sys.executable, str(HARNESS / "imessage" / "imessage-reader.py"), "json",
                         "--hours", str(hours), "--limit", "20000"]):
        c = convs.setdefault(r["chat_id"], {"key": f"imessage:{r['chat_id']}", "source": "imessage",
                                            "label": r["chat"], "link": "", "messages": []})
        c["messages"].append({"id": r["id"], "me": r["from_me"], "who": r["sender"],
                              "time": datetime.fromisoformat(r["time"]).replace(tzinfo=TZ), "text": r["text"]})
    return list(convs.values())


def read_discord(now: datetime) -> list[dict]:
    """The server channels from the bot's digest, plus what the desktop app has cached (DMs included)."""
    alex = env_value("DISCORD_ALEX_USERNAME") or ""
    convs: dict[str, dict] = {}
    seen: set[str] = set()

    def add(channel: str, label: str, mid: str, mine: bool, who: str, stamp: str, text: str) -> None:
        if mid in seen or not text:
            return
        seen.add(mid)
        c = convs.setdefault(channel, {"key": f"discord:{channel}", "source": "discord", "label": label,
                                       "link": "", "messages": []})
        c["messages"].append({"id": mid, "me": mine, "who": "Alex" if mine else who, "text": text,
                              "time": datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(TZ)})

    digest = json.loads((HARNESS / "discord" / "discord-digest.json").read_text(encoding="utf-8"))
    for cid, ch in digest.get("channels", {}).items():
        for sub, name, msgs in [(cid, ch["name"], ch["messages"]),
                                *((t["id"], t["name"], t["messages"]) for t in ch.get("threads", []))]:
            for m in msgs:
                add(sub, name, m["id"], m["is_alex"], m["author"], m["timestamp"], m["content"])
    since = (now - LOOKBACK).astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%d")
    for r in json_lines([sys.executable, str(HARNESS / "discord" / "bin" / "discord-cache-messages"), "--since", since]):
        add(r["channel_id"], "Discord", r["id"], bool(alex) and r["author"] == alex,
            r["author_name"] or r["author"] or "?", r["timestamp"], r["content"])
    return list(convs.values())


SOURCES = {"email": read_email, "imessage": read_imessage, "discord": read_discord}


def fresh_window(last_success: str | None, now: datetime) -> timedelta:
    """How far back a new message still counts: 3 days, or all of a longer gap up to the lookback."""
    gap = now - datetime.fromisoformat(last_success) + timedelta(days=1) if last_success else FRESH
    return min(max(FRESH, gap), LOOKBACK)


def candidate(conv: dict, seen: dict[str, str], now: datetime, fresh: timedelta = FRESH) -> bool:
    """True when this conversation can hold a new plan. Cheap: no model call."""
    msgs = conv["messages"] = sorted((m for m in conv["messages"] if m["time"] <= now), key=lambda m: m["time"])
    if not msgs or msgs[-1]["time"] < now - fresh or seen.get(conv["key"]) == msgs[-1]["id"]:
        return False
    if not any(m["me"] and m["time"] > now - LOOKBACK for m in msgs) or all(m["me"] for m in msgs):
        return False
    conv["messages"] = msgs[-CONTEXT_MESSAGES:]
    recent = [m for m in conv["messages"] if m["time"] > now - LOOKBACK]
    return any(TIMEISH.search(m["text"]) for m in recent)


# ---------------------------------------------------------------- calendar

def env_value(key: str) -> str | None:
    if os.environ.get(key):
        return os.environ[key]
    env = HARNESS / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip().strip("'\"") or None
    return None


def atomic_write(path: Path, text: str, mode: int = 0o600) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def access_token() -> str:
    tok = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
    if tok.get("access_token") and float(tok.get("expires_at", 0)) - time.time() > 300:
        return str(tok["access_token"])
    body = urllib.parse.urlencode({
        "client_id": env_value("GOOGLE_OAUTH_CLIENT_ID"), "client_secret": env_value("GOOGLE_OAUTH_CLIENT_SECRET"),
        "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"}).encode()
    with urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/token", data=body), timeout=30) as r:
        data = json.loads(r.read())
    tok |= {"access_token": data["access_token"], "expires_at": time.time() + float(data.get("expires_in", 0))}
    atomic_write(TOKEN_PATH, json.dumps(tok, indent=2))
    return str(tok["access_token"])


def gcal(method: str, path: str = "", params: dict | None = None, body: dict | None = None) -> dict:
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Authorization": f"Bearer {access_token()}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def read_events(now: datetime) -> list[dict]:
    """Timed, live, non-routine entries from yesterday to the horizon."""
    items: list[dict] = []
    params = {"timeMin": (now - timedelta(days=1)).isoformat(), "timeMax": (now + AHEAD).isoformat(),
              "singleEvents": "true", "orderBy": "startTime", "maxResults": "2500"}
    page: str | None = None
    while True:
        res = gcal("GET", params=params | ({"pageToken": page} if page else {}))
        items += res.get("items", [])
        page = res.get("nextPageToken")
        if not page:
            break
    return [e for e in items if "dateTime" in e.get("start", {}) and e.get("status") != "cancelled"
            and e.get("summary", "").strip().lower() not in ROUTINE]


def starts(e: dict) -> datetime:
    return datetime.fromisoformat(e["start"]["dateTime"].replace("Z", "+00:00")).astimezone(TZ)


def ends(e: dict) -> datetime:
    return datetime.fromisoformat(e["end"]["dateTime"].replace("Z", "+00:00")).astimezone(TZ)


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", text.lower()) if w not in STOPWORDS}


def same_plan(events: list[dict], start: datetime, about: str) -> dict | None:
    """The code's own duplicate check: starts within 45 minutes and shares a name with the plan."""
    for e in events:
        if abs(starts(e) - start) <= timedelta(minutes=45) and words(about) & words(e.get("summary", "")):
            return e
    return None


# ---------------------------------------------------------------- the model

def frame(text: str, source: str) -> str:
    return subprocess.run([str(FRAME), "--source", source], input=text, capture_output=True, text=True,
                          check=True, timeout=30).stdout.strip()


def build_prompt(convs: list[dict], events: list[dict], now: datetime) -> str:
    lead = subprocess.run([str(FRAME), "--preamble"], capture_output=True, text=True, check=True, timeout=30).stdout.strip()
    days = ", ".join(f"{now + timedelta(days=i):%a %Y-%m-%d}" for i in range(-7, 29))
    cal = "\n".join(f"E{i} {starts(e):%a %Y-%m-%d %H:%M} {one_line(e.get('summary'), 90)}"
                    f"{' @ ' + one_line(e['location'], 60) if e.get('location') else ''}" for i, e in enumerate(events) if starts(e) < now + SHOWN)
    # One line per message, so a message cannot fake a line by Alex below its own.
    parts = [lead, f"Now: {now:%A %Y-%m-%d %H:%M} (US Central).", f"Date table: {days}",
             "Alex's calendar:\n" + frame(cal or "(empty)", "calendar")]
    for i, c in enumerate(convs):
        body = "\n".join(f"[m{j}] {m['time']:%a %Y-%m-%d %H:%M} {one_line(m['who'], 40)}: {one_line(m['text'], MESSAGE_CAP)}"
                         for j, m in enumerate(c["messages"]))
        parts.append(f"Conversation C{i} ({c['source']}):\n"
                     + frame(f"Subject or chat name: {one_line(c['label'], 100)}\n{body}", c["source"]))
    return "\n\n".join(parts)


def ask(prompt: str, model: str) -> tuple[list[dict] | None, str, float]:
    """One headless call with no tools: (plans, error, cost). Raises Deferred at a usage limit."""
    tool = shutil.which("claude")
    if not tool:
        raise FileNotFoundError("the claude CLI is not on PATH")
    cmd = [tool, "-p", "--output-format", "json", "--tools", "", "--setting-sources", "", "--no-session-persistence",
           "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--permission-prompts", "none",
           "--model", model, "--system-prompt", SYSTEM, "--json-schema", json.dumps(SCHEMA)]
    env = {k: v for k, v in os.environ.items() if k not in DROP_ENV} | {"MIST_UNATTENDED": "1"}
    try:
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=300, env=env,
                           cwd=tempfile.gettempdir(), check=False)
    except subprocess.TimeoutExpired:
        return None, "timeout", 0.0
    try:
        outer = json.loads(p.stdout)
    except ValueError:
        return None, f"no JSON from the CLI (exit {p.returncode}): {(p.stderr or p.stdout)[:200]}", 0.0
    cost = float(outer.get("total_cost_usd") or 0)
    if outer.get("is_error"):
        text = str(outer.get("result") or outer.get("subtype"))[:200]
        if re.search(r"limit|overloaded|connect|network|credit|529|503", text, re.I):
            raise Deferred(f"model: {text}")
        return None, text, cost
    data = outer.get("structured_output")
    if not isinstance(data, dict) or not isinstance(data.get("plans"), list):
        return None, "the reply does not match the schema", cost
    return data["plans"], "", cost


# ---------------------------------------------------------------- checks and actions

def check_plan(raw: dict, convs: list[dict], events: list[dict], now: datetime) -> tuple[dict | None, str]:
    """A plan that code accepts, or None and the reason. The model's word alone is not sufficient."""
    try:
        conv = convs[int(raw["conversation"].strip().lstrip("Cc"))]
        cited = [conv["messages"][int(raw[k].strip().strip("[]").lstrip("m"))] for k in ("alex_message", "other_message")]
        day = date.fromisoformat(raw["date"])
        start = datetime.combine(day, datetime.strptime(raw["start"], "%H:%M").time(), TZ)
    except (KeyError, ValueError, IndexError):
        return None, "a field does not parse or cites no real message"
    if not cited[0]["me"] or cited[1]["me"]:
        return None, "no evidence from both sides"
    if day.strftime("%A").lower() != raw["weekday"].strip().lower():
        return None, f"{day} is not a {one_line(raw['weekday'], 12)}"
    if start < now or start > now + AHEAD:
        return None, "the start is in the past or too far ahead"
    end = start + timedelta(hours=1)
    known_end = False
    try:
        given = datetime.combine(day, datetime.strptime(raw["end"], "%H:%M").time(), TZ)
        given += timedelta(days=1) if given <= start else timedelta()
        if given - start <= timedelta(hours=14):
            end, known_end = given, True
    except ValueError:
        pass
    existing = None
    m = re.fullmatch(r"\s*E(\d+)\s*", raw.get("existing_event") or "")
    if m and int(m[1]) < len(events):
        existing = events[int(m[1])]
    title = one_line(raw["title"], 80) or f"Plan with {one_line(cited[1]['who'], 40)}"
    existing = existing or same_plan(events, start, f"{title} {cited[1]['who']}")
    return {"conv": conv, "status": raw["status"], "title": title, "start": start, "end": end, "known_end": known_end,
            "location": one_line(raw["location"], 150), "who": one_line(cited[1]["who"], 60),
            "agreed": max(cited, key=lambda x: x["time"]), "existing": existing}, ""


def event_id(conv_key: str, start: datetime) -> str:
    return "plan" + hashlib.sha256(f"{conv_key}|{start.isoformat()}".encode()).hexdigest()[:32]


def event_body(p: dict) -> dict:
    where = {"email": "e-mail", "imessage": "iMessage", "discord": "Discord"}[p["conv"]["source"]]
    lines = [f"Agreed by {where} with {p['who']}, {p['agreed']['time']:%Y-%m-%d %-I:%M %p}."]
    if not p["known_end"]:
        lines.append("The end time is an estimate.")
    if p["conv"]["link"]:
        lines.append(f"Source: {p['conv']['link']}")
    lines.append("Added by MIST (plan-watch).")
    return {"summary": p["title"], "location": p["location"], "description": "\n".join(lines),
            "start": {"dateTime": p["start"].isoformat(), "timeZone": str(TZ)},
            "end": {"dateTime": p["end"].isoformat(), "timeZone": str(TZ)},
            "extendedProperties": {"private": {"planWatch": p["conv"]["key"], "planWatchPlace": p["location"]}}}


def decide(p: dict) -> str:
    """create, move, place, tell-moved, tell-cancelled or none."""
    ex = p["existing"]
    private = (ex or {}).get("extendedProperties", {}).get("private", {})
    mine = private.get("planWatch") == p["conv"]["key"]
    if p["status"] == "cancelled":
        return "tell-cancelled" if ex else "none"
    if not ex:
        return "create"
    if starts(ex) == p["start"]:
        untouched = ex.get("location", "") == private.get("planWatchPlace")
        return "place" if mine and untouched and words(p["location"]) - words(ex.get("location", "")) else "none"
    if p["status"] != "moved":
        return "none"  # same plan at another time, without an agreed change: leave Alex's entry alone
    return "move" if mine else "tell-moved"


def act(p: dict, action: str, events: list[dict]) -> str:
    """Do the action. Returns the line for Alex, or an empty string when there is nothing to say."""
    when = f"{p['start']:%a %b %-d, %-I:%M %p}"
    if action == "create":
        clash = [e for e in events if starts(e) < p["end"] and ends(e) > p["start"] and e.get("transparency") != "transparent"]
        eid = event_id(p["conv"]["key"], p["start"])
        try:
            gcal("POST", body=event_body(p) | {"id": eid})
        except urllib.error.HTTPError as err:
            if err.code != 409:
                raise
            old = gcal("GET", "/" + eid)
            deleted = datetime.fromisoformat(old["updated"].replace("Z", "+00:00"))
            if old.get("status") != "cancelled" or p["agreed"]["time"] <= deleted:
                return ""  # made before, or Alex deleted it after the agreement
            gcal("PATCH", "/" + eid, body=event_body(p) | {"status": "confirmed"})
        note = f" It overlaps {one_line(clash[0].get('summary'), 60)}." if clash else ""
        return f"Added: {p['title']}, {when}{' at ' + p['location'] if p['location'] else ''}.{note}"
    if action in ("move", "place"):
        body = event_body(p)
        keys = ("start", "end") if action == "move" else ()
        place = ("location", "extendedProperties") if p["location"] else ()
        gcal("PATCH", "/" + p["existing"]["id"], body={k: body[k] for k in (*keys, *place)})
        if action == "place":
            return f"Place: {p['title']}, {when}, is at {p['location']}."
        return f"Moved: {p['title']} is now {when}."
    if action == "tell-moved":
        return f"Not changed: the calendar has {one_line(p['existing'].get('summary'), 60)} at " \
               f"{starts(p['existing']):%a %b %-d, %-I:%M %p}, but you agreed on {when}."
    if action == "tell-cancelled":
        return f"Not removed: {one_line(p['existing'].get('summary'), 60)} ({when}) looks cancelled."
    return ""


# ---------------------------------------------------------------- a run

def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"seen": {}, "tries": {}, "told": {}, "last_success": None}


def stale(state: dict, hours: float, now: datetime) -> bool:
    """True after `hours` without a full run. The Mac's own downtime does not count as a fault:
    the first run after a gap records `awake_since`."""
    marks = [state.get("last_success"), state.get("awake_since")]
    known = [datetime.fromisoformat(m) for m in marks if m]
    return bool(known) and now - max(known) > timedelta(hours=hours)


def collect(names: list[str], now: datetime) -> tuple[list[dict], list[str]]:
    """Conversations of each source that answers. One source that fails does not stop the others."""
    convs, down = [], []
    for name in names:
        try:
            convs += SOURCES[name](now)
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as err:
            down.append(name)
            log(f"{name}: not available ({type(err).__name__}: {one_line(err, 160)})")
    return convs, down


def notify(lines: list[str], link: str) -> None:
    cmd = [str(HARNESS / "mist-voice" / "bin" / "mist-notify"), "(o.o) " + "\n".join(lines), "Plans", "Purr", link,
           "--group", "watchers", "--discord", "--context", "plan-watch read these plans from Alex's messages:\n" + "\n".join(lines)]
    subprocess.run(cmd, check=False, timeout=60, capture_output=True)


def run(a: argparse.Namespace) -> int:
    replay = a.as_of is not None
    dry = a.dry_run or replay
    now = datetime.fromisoformat(a.as_of).replace(tzinfo=TZ) if replay else datetime.now(TZ)
    state = {"seen": {}, "tries": {}, "told": {}, "last_success": None} if replay else load_state()
    if not dry:
        last = state.get("last_run")
        if not last or now - datetime.fromisoformat(last) > timedelta(hours=2):
            state["awake_since"] = now.isoformat(timespec="seconds")
        state["last_run"] = now.isoformat(timespec="seconds")
        atomic_write(STATE, json.dumps(state, indent=1))
    convs, down = collect(a.source or list(SOURCES), now)
    fresh = fresh_window(state["last_success"], now)
    todo = [c for c in convs if candidate(c, state["seen"], now, fresh) and (not a.conversation or c["key"] == a.conversation)]
    todo.sort(key=lambda c: c["messages"][-1]["time"], reverse=True)
    waiting, todo = todo[MAX_CONVERSATIONS:], todo[:MAX_CONVERSATIONS]
    said: list[str] = []
    cost, made, failed = 0.0, 0, 0
    if todo:
        events = read_events(now)
        if replay:
            events = [e for e in events if datetime.fromisoformat(e["created"].replace("Z", "+00:00")) <= now]
        for i in range(0, len(todo), BATCH):
            batch = todo[i:i + BATCH]
            plans, error, spent = ask(build_prompt(batch, events, now), a.model)
            cost += spent
            if plans is None:
                failed += 1
                log(f"model call failed: {error}")
                for c in batch:
                    mark = c["messages"][-1]["id"]
                    state["tries"][mark] = state["tries"].get(mark, 0) + 1
                    if state["tries"][mark] >= MAX_TRIES:
                        state["seen"][c["key"]] = mark
                        log(f"gave up on {c['key']} after {MAX_TRIES} tries")
                if not dry:
                    atomic_write(STATE, json.dumps(state, indent=1))
                continue
            held: set[str] = set()
            for raw in plans:
                p, why = check_plan(raw, batch, events, now)
                if p is None:
                    log(f"refused: {why}")
                    continue
                action = decide(p)
                log(f"{'DRY ' if dry else ''}{action}: {p['conv']['key']} {p['start']:%Y-%m-%d %H:%M}"
                    + (f" | {p['title']} | {p['location']}" if dry else ""))
                if dry or action == "none":
                    continue
                if action == "create" and made >= MAX_NEW:
                    held.add(p["conv"]["key"])
                    continue
                told = f"{action}|{p['conv']['key']}|{p['start'].isoformat()}"
                if action.startswith("tell") and told in state["told"]:
                    continue
                line = act(p, action, events)
                state["told"][told] = now.isoformat(timespec="seconds")
                if line:
                    said.append(line)
                    made += action == "create"
            if not dry:
                for c in batch:
                    if c["key"] not in held:
                        state["seen"][c["key"]] = c["messages"][-1]["id"]
                atomic_write(STATE, json.dumps(state, indent=1))
    if not dry:
        if not failed and not down:
            state["last_success"] = now.isoformat(timespec="seconds")
        old = (now - timedelta(days=60)).isoformat()
        state["told"] = {k: v for k, v in state["told"].items() if v > old}
        state["tries"] = {k: v for k, v in state["tries"].items() if v < MAX_TRIES}
        atomic_write(STATE, json.dumps(state, indent=1))
        if said:
            notify(said, "https://calendar.google.com/calendar/r")
            if WAKE_WATCH.exists():
                subprocess.run([str(WAKE_WATCH)], check=False, timeout=180, capture_output=True)
    if todo or down or dry:
        log(f"conversations={len(convs)} judged={len(todo)} waiting={len(waiting)} told={len(said)} "
            f"down={','.join(down) or '-'} cost=${cost:.3f}")
    return DEFER if down or failed else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="plan-watch", description="Put plans agreed in messages on Google Calendar.")
    ap.add_argument("--dry-run", action="store_true", help="judge the new messages, but write nothing")
    ap.add_argument("--as-of", metavar="ISO", help="replay as if it were this local time (writes nothing)")
    ap.add_argument("--source", action="append", choices=list(SOURCES), help="read only this source (repeatable)")
    ap.add_argument("--conversation", metavar="KEY", help="judge only this conversation, for example email:1a2b")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--stale-hours", type=float, metavar="N",
                    help="only check the state: exit 1 when the last full run is older than N hours")
    a = ap.parse_args(argv)
    if a.stale_hours is not None:
        return int(stale(load_state(), a.stale_hours, datetime.now(TZ)))
    try:
        return run(a)
    except (Deferred, urllib.error.URLError, TimeoutError) as err:
        if isinstance(err, urllib.error.HTTPError) and err.code not in (429, 500, 502, 503, 504):
            raise
        log(f"deferred to the next run: {one_line(err, 200)}")
        return DEFER


if __name__ == "__main__":
    sys.exit(main())
