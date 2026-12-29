#!/usr/bin/env python3
"""otcap: read OpenTable availability out of a capture from your own browser.

A person makes the capture: Chrome DevTools, Network tab, "Export HAR", while that
person uses opentable.com or a restaurant's booking widget. This tool then prints each
time slot that OpenTable's server sent to that browser, so that you can compare the
server's answer with the slots that the page showed.

INVARIANTS
- No network. This module reads the file (or stdin) that you name and prints text.
  It imports no HTTP or socket library, and tests/test_otcap.py checks that.
- No booking. `link` prints the address of OpenTable's own booking page for one slot.
  A person opens that page and confirms there.
- No secrets in shared output. `report` never prints a cookie, a CSRF token, a slot
  token or a slot hash.

Response format: the `RestaurantsAvailability` GraphQL shape that the MIT-licensed
project chrischall/opentable-mcp recorded (src/parse-slots.ts, 2026-04-20), and the
booking page parameters from the same project (src/tools/reservations.ts). The
`/restref/client` link is the one omarshahine/restaurant-cli documents (2026-04-18).
"""

from __future__ import annotations

import argparse
import base64
import dataclasses
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

SITE = "https://www.opentable.com"
SECRET_HEADERS = frozenset({"cookie", "set-cookie", "authorization", "x-csrf-token"})
SLOT_KEYS = ("timeOffsetMinutes", "slotAvailabilityToken", "slotHash")
STATE_MARKERS = ("__INITIAL_STATE__", "__NEXT_DATA__", "primary-window-vars")
STATE_PATHS = ("/booking/", "/restref/", "/r/", "/restaurant/")
MAX_NOTE = 200


@dataclasses.dataclass(frozen=True)
class Slot:
    """One open slot that the server sent."""

    date: str | None  # YYYY-MM-DD
    time: str | None  # HH:MM, None when the capture gives no anchor time
    offset: int | None
    party: int | None
    rid: int | None
    kind: str  # Standard | Experience | POP
    seating: tuple[str, ...]  # default | bar | highTop | outdoor
    points: int | None
    slot_hash: str
    token: str
    experience_ids: tuple[int, ...]
    query: int

    @property
    def key(self) -> tuple[Any, ...]:
        return (self.rid, self.date, self.party, self.time, self.kind, self.seating)


@dataclasses.dataclass
class Query:
    """One availability answer found in the capture."""

    index: int
    started: str
    source: str
    rid: int | None
    date: str | None
    anchor: str | None
    party: int | None
    back: int | None
    fwd: int | None
    slots: list[Slot]
    closed: int
    notes: dict[str, Any]
    exchange: int = -1


@dataclasses.dataclass
class Exchange:
    url: str
    started: str
    request: Any
    response: Any
    html: str | None
    method: str = ""
    status: int | None = None

    @property
    def carries_data(self) -> bool:
        return self.response is not None or self.html is not None


@dataclasses.dataclass
class Capture:
    exchanges: list[Exchange]
    has_secrets: bool
    is_har: bool


# ---------------------------------------------------------------- time helpers


def parse_clock(text: str) -> str:
    """'6:30 PM', '6pm', '18:30' -> 'HH:MM'. Raises ValueError on anything else."""
    m = re.fullmatch(r"\s*(\d{1,2})(?::(\d{2}))?\s*([AaPp])?\.?[Mm]?\.?\s*", text)
    if not m:
        raise ValueError(f"not a clock time: {text!r}")
    hour, minute, half = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if half:
        if not 1 <= hour <= 12:
            raise ValueError(f"not a clock time: {text!r}")
        hour = hour % 12 + (12 if half == "p" else 0)
    if hour > 23 or minute > 59:
        raise ValueError(f"not a clock time: {text!r}")
    return f"{hour:02d}:{minute:02d}"


def to12(hhmm: str | None) -> str:
    if not hhmm:
        return "?"
    hour, minute = int(hhmm[:2]), int(hhmm[3:5])
    return f"{(hour - 1) % 12 + 1}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


def shift(date: str, hhmm: str, minutes: int, days: int = 0) -> tuple[str, str]:
    """Add minutes (and whole days) to a local date and time."""
    base = dt.datetime.strptime(f"{date} {hhmm}", "%Y-%m-%d %H:%M")
    moved = base + dt.timedelta(minutes=minutes, days=days)
    return moved.strftime("%Y-%m-%d"), moved.strftime("%H:%M")


def local_clock(iso: str) -> str:
    try:
        return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%H:%M:%S")
    except ValueError:
        return iso or "-"


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    return None


# ------------------------------------------------------------- capture loading


def _json_or_none(text: str | None) -> Any:
    if not text:
        return None
    stripped = text.lstrip()
    if not stripped or stripped[0] not in "{[":
        return None
    try:
        return json.loads(stripped)
    except ValueError:
        return None


def _body(content: dict[str, Any]) -> str | None:
    text = content.get("text")
    if not isinstance(text, str):
        return None
    if content.get("encoding") == "base64":
        try:
            return base64.b64decode(text).decode("utf-8", errors="replace")
        except ValueError:
            return None
    return text


def _holds_secret(headers: Any) -> bool:
    if not isinstance(headers, list):
        return False
    for header in headers:
        if isinstance(header, dict) and str(header.get("name", "")).lower() in SECRET_HEADERS and header.get("value"):
            return True
    return False


def load_capture(text: str) -> Capture:
    """Read a HAR file, or one pasted JSON response."""
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise SystemExit(f"otcap: the capture is not JSON ({exc}). Export a HAR file, or paste one response.") from exc
    log = doc.get("log") if isinstance(doc, dict) else None
    if not (isinstance(log, dict) and isinstance(log.get("entries"), list)):
        return Capture([Exchange("", "", None, doc, None)], has_secrets=False, is_har=False)
    exchanges: list[Exchange] = []
    secrets = False
    for entry in log["entries"]:
        if not isinstance(entry, dict):
            continue
        request = entry.get("request") or {}
        response = entry.get("response") or {}
        secrets = secrets or _holds_secret(request.get("headers")) or _holds_secret(response.get("headers"))
        url = str(request.get("url", ""))
        if "opentable" not in urlsplit(url).netloc:
            continue
        body = _body(response.get("content") or {})
        parsed = _json_or_none(body)
        html = None
        if parsed is None and body and any(mark in urlsplit(url).path for mark in STATE_PATHS):
            html = body
        post = (request.get("postData") or {}).get("text")
        exchanges.append(
            Exchange(url, str(entry.get("startedDateTime", "")), _json_or_none(post), parsed, html, str(request.get("method", "")), _as_int(response.get("status")))
        )
    return Capture(exchanges, has_secrets=secrets, is_har=True)


def embedded_states(html: str) -> list[Any]:
    """JSON objects that a server-rendered OpenTable page carries in its HTML."""
    found: list[Any] = []
    decoder = json.JSONDecoder()
    for marker in STATE_MARKERS:
        start = 0
        while (at := html.find(marker, start)) != -1:
            start = at + len(marker)
            brace = html.find("{", start, start + 200)
            if brace == -1:
                continue
            try:
                value, _ = decoder.raw_decode(html, brace)
            except ValueError:
                continue
            found.append(value)
    return found


# ------------------------------------------------------------ slot extraction


def _slotlike(item: dict[str, Any]) -> bool:
    return "isAvailable" in item or any(key in item for key in SLOT_KEYS) or ("dateTime" in item and "available" in item)


def _small(value: Any) -> bool:
    if isinstance(value, (dict, list)):
        return len(json.dumps(value)) <= MAX_NOTE
    return True


def _days(node: Any, rid: int | None, day: int, out: list[tuple[int | None, int, list[dict[str, Any]], dict[str, Any]]]) -> None:
    """Find each list of slots, with the restaurant and the day that own it."""
    if isinstance(node, dict):
        rid = _as_int(node.get("restaurantId", node.get("rid"))) or rid
        if isinstance(node.get("dayOffset"), int):
            day = node["dayOffset"]
        for name in ("slots", "times"):
            slots = node.get(name)
            if isinstance(slots, list) and slots and all(isinstance(s, dict) for s in slots) and any(_slotlike(s) for s in slots):
                notes = {k: v for k, v in node.items() if k not in (name, "__typename", "dayOffset") and v not in (None, [], {}) and _small(v)}
                out.append((rid, day, slots, notes))
                return
        for value in node.values():
            _days(value, rid, day, out)
    elif isinstance(node, list):
        for value in node:
            _days(value, rid, day, out)


def _seating(raw: Any) -> tuple[str, ...]:
    if isinstance(raw, list):
        return tuple(str(item) for item in raw if isinstance(item, str)) or ("default",)
    if isinstance(raw, dict):
        value = raw.get("category") or raw.get("diningArea")
        return (str(value),) if value else ("default",)
    return ("default",)


def _context(op: Any, url: str, defaults: dict[str, Any]) -> dict[str, Any]:
    """Date, anchor time, party size and restaurant for one answer."""
    ctx: dict[str, Any] = {"date": None, "anchor": None, "party": None, "rid": None, "back": None, "fwd": None}
    query = {k.lower(): v[0] for k, v in parse_qs(urlsplit(url).query).items() if v}
    stamp = query.get("datetime", "")
    if re.match(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", stamp):
        ctx["date"], ctx["anchor"] = stamp[:10], stamp[11:16]
    ctx["party"] = _as_int(query.get("covers")) or _as_int(query.get("partysize"))
    ctx["rid"] = _as_int(query.get("rid"))
    variables = op.get("variables") if isinstance(op, dict) else None
    if isinstance(variables, dict):
        if isinstance(variables.get("date"), str):
            ctx["date"] = variables["date"]
        if isinstance(variables.get("time"), str) and re.match(r"\d{2}:\d{2}", variables["time"]):
            ctx["anchor"] = variables["time"][:5]
        ctx["party"] = _as_int(variables.get("partySize")) or ctx["party"]
        rids = variables.get("restaurantIds")
        if isinstance(rids, list) and len(rids) == 1:
            ctx["rid"] = _as_int(rids[0]) or ctx["rid"]
        ctx["back"], ctx["fwd"] = _as_int(variables.get("backwardMinutes")), _as_int(variables.get("forwardMinutes"))
    for name in ("date", "anchor", "party", "rid"):
        if ctx[name] is None:
            ctx[name] = defaults.get(name)
    return ctx


def _query(index: int, started: str, source: str, payload: Any, ctx: dict[str, Any]) -> Query:
    days: list[tuple[int | None, int, list[dict[str, Any]], dict[str, Any]]] = []
    _days(payload, None, 0, days)
    query = Query(index, started, source, ctx["rid"], ctx["date"], ctx["anchor"], ctx["party"], ctx["back"], ctx["fwd"], [], 0, {})
    if isinstance(payload, dict) and payload.get("errors"):
        query.notes["errors"] = json.dumps(payload["errors"])[:MAX_NOTE]
    for rid, day, slots, notes in days:
        query.notes.update(notes)
        for raw in slots:
            if raw.get("isAvailable", raw.get("available", True)) is False or raw.get("isSoldOut") is True:
                query.closed += 1
                continue
            date, clock, offset = ctx["date"], None, _as_int(raw.get("timeOffsetMinutes"))
            stamp = raw.get("dateTime")
            if offset is not None and ctx["date"] and ctx["anchor"]:
                date, clock = shift(ctx["date"], ctx["anchor"], offset, day)
            elif isinstance(stamp, str) and re.match(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", stamp):
                date, clock = stamp[:10], stamp[11:16]
            elif isinstance(raw.get("time"), str) and re.match(r"\d{2}:\d{2}", raw["time"]):
                clock = raw["time"][:5]
            ids = raw.get("experienceIds")
            query.slots.append(
                Slot(
                    date=date,
                    time=clock,
                    offset=offset,
                    party=ctx["party"],
                    rid=rid or ctx["rid"],
                    kind=str(raw.get("type") or "Standard"),
                    seating=_seating(raw.get("attributes")),
                    points=_as_int(raw.get("pointsValue")),
                    slot_hash=str(raw.get("slotHash") or ""),
                    token=str(raw.get("slotAvailabilityToken") or ""),
                    experience_ids=tuple(i for i in ids if isinstance(i, int)) if isinstance(ids, list) else (),
                    query=index,
                )
            )
    if query.rid is None and query.slots:
        query.rid = query.slots[0].rid
    return query


def find_queries(capture: Capture, defaults: dict[str, Any] | None = None) -> list[Query]:
    """Each availability answer in the capture, in the order the browser received them."""
    defaults = defaults or {}
    found: list[Query] = []
    for position, exchange in enumerate(capture.exchanges):
        named = re.search(r"opname=(\w*Availability\w*)", exchange.url)
        pairs: list[tuple[Any, Any]]
        if isinstance(exchange.request, list) and isinstance(exchange.response, list) and len(exchange.request) == len(exchange.response):
            pairs = list(zip(exchange.request, exchange.response, strict=True))
        elif exchange.response is not None:
            pairs = [(exchange.request, exchange.response)]
        else:
            pairs = [(None, state) for state in embedded_states(exchange.html or "")]
        for op, payload in pairs:
            op_name = op.get("operationName") if isinstance(op, dict) else None
            is_named = bool(named) or (isinstance(op_name, str) and "Availability" in op_name)
            source = str(op_name or (named.group(1) if named else "") or urlsplit(exchange.url).path or "pasted response")
            query = _query(len(found) + 1, exchange.started, source, payload, _context(op, exchange.url, defaults))
            if query.slots or query.closed or is_named:
                query.exchange = position
                found.append(query)
    return found


def op_name(exchange: Exchange) -> str:
    """The GraphQL operation of a request, from its address or its body. Empty for other requests."""
    named = re.search(r"[?&]opname=(\w+)", exchange.url)
    if named:
        return named.group(1)
    ops = exchange.request if isinstance(exchange.request, list) else [exchange.request]
    return "+".join(op["operationName"] for op in ops if isinstance(op, dict) and isinstance(op.get("operationName"), str))


def inventory(capture: Capture, queries: list[Query]) -> tuple[dict[tuple[str, str, str], list[int]], int]:
    """Each OpenTable data request in the capture: (method, path, operation) -> [count, count read for slots].

    The second value is the number of requests with no data body (scripts, images, styles).
    Only the path is kept. A query string can hold a token, so it is never shown.
    """
    read = {query.exchange for query in queries}
    rows: dict[tuple[str, str, str], list[int]] = {}
    other = 0
    for position, exchange in enumerate(capture.exchanges):
        if not exchange.carries_data:
            other += 1
            continue
        parts = urlsplit(exchange.url)
        key = (exchange.method or "-", (parts.netloc + parts.path) or "(pasted response)", op_name(exchange))
        counts = rows.setdefault(key, [0, 0])
        counts[0] += 1
        counts[1] += position in read
    return rows, other


def render_requests(capture: Capture, queries: list[Query]) -> str:
    rows, other = inventory(capture, queries)
    lines = [f"{sum(c[0] for c in rows.values())} OpenTable data request(s) in the capture. READ = this tool took slots from the answer."]
    lines.append(f"  {'COUNT':<6} {'READ':<5} {'METHOD':<7} REQUEST")
    for (method, path, op), (count, hits) in sorted(rows.items(), key=lambda item: (-item[1][1], item[0][1], item[0][2])):
        lines.append(f"  {count:<6} {('yes' if hits else 'no'):<5} {method:<7} {path}{'  ' + op if op else ''}")
    lines.append(f"{other} other request(s) to OpenTable hosts had no data body (scripts, images, styles).")
    lines.append('If a request with READ "no" holds time slots, this tool does not know that format yet.')
    return "\n".join(lines)


def merged(queries: list[Query]) -> list[Slot]:
    """One row for each distinct slot. The newest answer wins, because its token is the freshest."""
    latest: dict[tuple[Any, ...], Slot] = {}
    for query in queries:
        for slot in query.slots:
            latest[slot.key] = slot
    return sorted(latest.values(), key=lambda s: (s.rid or 0, s.date or "", s.party or 0, s.time or "", s.kind, s.seating))


def select(slots: list[Slot], args: argparse.Namespace) -> list[Slot]:
    lo = parse_clock(args.start) if getattr(args, "start", None) else None
    hi = parse_clock(args.end) if getattr(args, "end", None) else None
    kept: list[Slot] = []
    for slot in slots:
        if args.date and slot.date != args.date:
            continue
        if args.party and slot.party != args.party:
            continue
        if args.rid and slot.rid != args.rid:
            continue
        if (lo or hi) and (slot.time is None or (lo and slot.time < lo) or (hi and slot.time > hi)):
            continue
        kept.append(slot)
    return kept


# -------------------------------------------------------------------- output


def _group_title(rid: int | None, date: str | None, party: int | None) -> str:
    day = dt.datetime.strptime(date, "%Y-%m-%d").strftime("%a %Y-%m-%d") if date else "date unknown"
    size = f"party of {party}" if party else "party size unknown"
    return f"{day}, {size}, restaurant {rid or '?'}"


def _query_line(query: Query) -> str:
    window = f", window -{query.back}/+{query.fwd} min" if query.back is not None and query.fwd is not None else ""
    return (
        f"q{query.index}  {local_clock(query.started)}  {query.source}: {query.date or 'date ?'}, "
        f"party {query.party or '?'}, anchor {to12(query.anchor)}{window} -> {len(query.slots)} open, {query.closed} closed"
    )


def _table(slots: list[Slot], sources: dict[tuple[Any, ...], list[int]]) -> list[str]:
    lines = [f"  {'TIME':<9} {'SEATING':<16} {'TYPE':<11} {'POINTS':<7} SEEN IN"]
    for slot in slots:
        clock = to12(slot.time) if slot.time else f"anchor{slot.offset:+d}m" if slot.offset is not None else "?"
        seen = " ".join(f"q{i}" for i in sources.get(slot.key, []))
        points = "" if slot.points is None else str(slot.points)
        lines.append(f"  {clock:<9} {','.join(slot.seating):<16} {slot.kind:<11} {points:<7} {seen}")
    return lines


def _sources(queries: list[Query]) -> dict[tuple[Any, ...], list[int]]:
    seen: dict[tuple[Any, ...], list[int]] = {}
    for query in queries:
        for slot in query.slots:
            if query.index not in seen.setdefault(slot.key, []):
                seen[slot.key].append(query.index)
    return seen


def _groups(slots: list[Slot]) -> dict[tuple[int | None, str | None, int | None], list[Slot]]:
    groups: dict[tuple[int | None, str | None, int | None], list[Slot]] = {}
    for slot in slots:
        groups.setdefault((slot.rid, slot.date, slot.party), []).append(slot)
    return groups


def render_slots(queries: list[Query], slots: list[Slot], with_notes: bool = True) -> str:
    lines = [f"{len(queries)} availability answer(s) in the capture:"]
    for query in queries:
        lines.append("  " + _query_line(query))
        if with_notes:
            lines.extend(f"      {name}: {json.dumps(value)}" for name, value in query.notes.items())
    sources = _sources(queries)
    if not slots:
        lines += ["", "No open slot matches. The server sent none for these filters."]
    for (rid, date, party), members in _groups(slots).items():
        lines += ["", f"{_group_title(rid, date, party)}: {len(members)} open slot(s)"]
        lines += _table(members, sources)
    if any(slot.time is None for slot in slots):
        lines += ["", "Some slots have no clock time: the capture has no request. Pass --date and --time (the time you searched for)."]
    return "\n".join(lines)


def split_shown(text: str) -> list[str]:
    return sorted({parse_clock(part) for part in re.split(r"[,;\n]+", text) if part.strip()})


def diff_slots(slots: list[Slot], shown: list[str]) -> tuple[list[Slot], list[str]]:
    """(slots the server sent that the page did not show, shown times that the capture lacks)."""
    sent = {slot.time for slot in slots if slot.time}
    hidden = [slot for slot in slots if slot.time and slot.time not in shown]
    return hidden, [clock for clock in shown if clock not in sent]


def booking_links(slot: Slot) -> tuple[str, str]:
    """(OpenTable's booking page for this exact slot, OpenTable's time picker for the same time)."""
    if not (slot.rid and slot.date and slot.time and slot.party):
        raise SystemExit("otcap: this slot lacks a restaurant, date, time or party size, so there is no link to build.")
    stamp = f"{slot.date}T{slot.time}"
    details: dict[str, str] = {
        "rid": str(slot.rid),
        "datetime": stamp,
        "covers": str(slot.party),
        "partySize": str(slot.party),
        "seating": slot.seating[0] if slot.seating else "default",
        "slotHash": slot.slot_hash,
        "slotAvailabilityToken": slot.token,
    }
    if slot.kind == "Experience" and slot.experience_ids:
        first = str(slot.experience_ids[0])
        details |= {"experienceIds": first, "selectedExperience": first, "st": "Experience", "isMandatory": "true"}
    picker = {"rid": str(slot.rid), "restref": str(slot.rid), "partysize": str(slot.party), "datetime": stamp}
    return f"{SITE}/booking/details?{urlencode(details)}", f"{SITE}/restref/client?{urlencode(picker)}"


def render_report(queries: list[Query], slots: list[Slot], shown: list[str] | None) -> str:
    """Markdown that is safe to send to the restaurant or to OpenTable support."""
    lines = ["# OpenTable availability capture", "", "What the OpenTable server sent to one browser. Tokens and cookies are not in this report.", ""]
    lines += ["## Answers in the capture", ""]
    lines += [f"- {_query_line(query)}" for query in queries]
    for query in queries:
        lines += [f"  - q{query.index} {name}: `{json.dumps(value)}`" for name, value in query.notes.items()]
    for (rid, date, party), members in _groups(slots).items():
        lines += ["", f"## {_group_title(rid, date, party)}", "", "| Time | Seating | Type |", "| --- | --- | --- |"]
        lines += [f"| {to12(slot.time)} | {', '.join(slot.seating)} | {slot.kind} |" for slot in members]
    if not slots:
        lines += ["", "The server sent no open slot for these filters."]
    if shown is not None:
        hidden, extra = diff_slots(slots, shown)
        lines += ["", "## Server answer against the page", "", f"- The page showed {len(shown)} time(s): {', '.join(to12(c) for c in shown) or 'none'}."]
        lines += [f"- The server sent {len(slots)} open slot(s). {len(hidden)} of them did not show on the page."]
        lines += [f"  - Not shown: {to12(slot.time)} ({', '.join(slot.seating)}, {slot.kind})" for slot in hidden]
        lines += [f"  - Shown but not in the capture: {to12(clock)}" for clock in extra]
    return "\n".join(lines) + "\n"


HOWTO = """\
Make a capture (Chrome, approximately one minute):
  1. Open the restaurant's page on opentable.com, or the booking page on the restaurant's website.
  2. Open DevTools (Option+Command+I) and select the Network tab. Keep it open.
  3. Set the party size, the date and a time, then search. Do this for each time or size that you want to compare.
  4. At the top of the Network panel, select "Export HAR (sanitized)". Save the file.
  5. Run:  otcap slots ~/Downloads/www.opentable.com.har

Without a file: right-click a request, select Copy, then "Copy all as HAR (sanitized)". Then run:
  pbpaste | otcap slots -

For one answer only: copy the response of one availability request, then run:
  pbpaste | otcap slots - --date 2026-12-29 --time 19:00 --party 1

The sanitized export has no cookies, but its answers hold slot tokens. Keep a capture out of git and delete it after use.
Slot tokens become stale in a short time. Make a new capture before you use `otcap link`.
"""


# ---------------------------------------------------------------------- CLI


def _read(path: str) -> str:
    return sys.stdin.read() if path == "-" else Path(path).expanduser().read_text(encoding="utf-8", errors="replace")


def _load(args: argparse.Namespace) -> tuple[Capture, list[Query], list[Slot]]:
    capture = load_capture(_read(args.capture))
    defaults = {"date": args.date, "anchor": parse_clock(args.time) if args.time else None, "party": args.party, "rid": args.rid}
    queries = find_queries(capture, defaults)
    if capture.has_secrets:
        print("otcap: this capture holds session cookies or tokens. Keep it private and delete it after use.", file=sys.stderr)
    if not queries and args.command != "requests":
        kind = "HAR file" if capture.is_har else "pasted response"
        raise SystemExit(
            f"otcap: no OpenTable availability answer in this {kind}. `otcap requests` shows what it holds, and `otcap howto` gives the capture steps."
        )
    return capture, queries, select(merged(queries), args)


def _pick(slots: list[Slot], args: argparse.Namespace) -> Slot:
    want = parse_clock(args.at)
    matches = [s for s in slots if s.time == want and (not args.seating or args.seating in s.seating)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise SystemExit(f"otcap: the capture has no open slot at {to12(want)} for these filters. Run `otcap slots` to see what it has.")
    lines = [f"  {s.date} party {s.party} {','.join(s.seating)} {s.kind}" for s in matches]
    raise SystemExit("otcap: more than one slot matches. Add --date, --party or --seating:\n" + "\n".join(lines))


def main(argv: list[str] | None = None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("capture", help="HAR file from DevTools, or - for a response on stdin")
    common.add_argument("--date", help="YYYY-MM-DD: filter, and the search date for a pasted response")
    common.add_argument("--party", type=int, help="party size: filter, and the search size for a pasted response")
    common.add_argument("--rid", type=int, help="OpenTable restaurant id")
    common.add_argument("--time", help="the time you searched for; only a pasted response needs it")
    common.add_argument("--from", dest="start", help="first time to keep, for example 5pm")
    common.add_argument("--to", dest="end", help="last time to keep, for example 9pm")

    parser = argparse.ArgumentParser(prog="otcap", description="Read OpenTable availability from a capture of your own browser. No network.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("howto", help="show how to make a capture")
    p_slots = sub.add_parser("slots", parents=[common], help="list each open slot that the server sent")
    p_slots.add_argument("--json", action="store_true", help="machine-readable output, without tokens")
    p_diff = sub.add_parser("diff", parents=[common], help="compare the server's slots with the times the page showed")
    p_diff.add_argument("--shown", required=True, help='times the page showed, for example "5:30 PM, 5:45 PM"; "" for none')
    p_link = sub.add_parser("link", parents=[common], help="print OpenTable's booking page address for one slot")
    p_link.add_argument("--at", required=True, help="slot time, for example 6:30pm")
    p_link.add_argument("--seating", help="default, bar, highTop or outdoor")
    p_link.add_argument("--open", action="store_true", help="open the booking page in your browser")
    p_report = sub.add_parser("report", parents=[common], help="Markdown summary without tokens, to send to the restaurant")
    p_report.add_argument("--shown", help="times the page showed")
    p_report.add_argument("-o", "--output", help="write to this file")
    sub.add_parser("requests", parents=[common], help="list each OpenTable request in the capture and mark the ones that were read")

    args = parser.parse_args(argv)
    if args.command == "howto":
        print(HOWTO, end="")
        return 0
    try:
        capture, queries, slots = _load(args)
        if args.command == "requests":
            print(render_requests(capture, queries))
        elif args.command == "slots":
            if args.json:
                rows = [{k: v for k, v in dataclasses.asdict(s).items() if k not in ("token", "slot_hash")} for s in slots]
                print(json.dumps(rows, indent=2))
            else:
                print(render_slots(queries, slots))
                unread = sum(count - hits for count, hits in inventory(capture, queries)[0].values())
                if unread:
                    print(f"\n{unread} other OpenTable data request(s) in the capture hold no slot list that this tool knows. `otcap requests` shows them.")
        elif args.command == "diff":
            shown = split_shown(args.shown)
            hidden, extra = diff_slots(slots, shown)
            print(f"The server sent {len(slots)} open slot(s). The page showed {len(shown)}.")
            print(f"Sent by the server, not shown on the page: {len(hidden)}")
            print("\n".join(_table(hidden, _sources(queries))) if hidden else "  (none)")
            if extra:
                print("Shown on the page, not in the capture: " + ", ".join(to12(c) for c in extra))
        elif args.command == "link":
            details, picker = booking_links(_pick(slots, args))
            print("OpenTable's booking page for this slot. You confirm the reservation there:")
            print("  " + details)
            print("If that page rejects the slot, the time picker for the same time:")
            print("  " + picker)
            if args.open:
                subprocess.run(["open", details], check=False)
        elif args.command == "report":
            text = render_report(queries, slots, split_shown(args.shown) if args.shown is not None else None)
            if args.output:
                Path(args.output).expanduser().write_text(text, encoding="utf-8")
                print(f"wrote {args.output}")
            else:
                print(text, end="")
    except ValueError as exc:
        print(f"otcap: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
