"""The TIF clock: which tax increment plans reach the end of their 23 years, and which ran past it.

A TIF project can take the new property tax of its area for 23 years from the
ordinance that adopts it (RSMo 99.810). After that the land goes back on the full
tax roll. The city publishes no list of those dates. This module makes one from
the titles of the Council ordinances that start and end each project, and it uses
the city's TIF map as the outside check.

INVARIANTS:
- A year here is "not before". The number of an old file gives its year of
  introduction, and the Council can adopt it later.
- The table says what the ordinance titles show. It never says that a plan still
  takes money, because an end can be recorded in words that this module misses.
- The ordinance number on the map is not a start date. For 3 of the 4 plans in the
  end ordinances 261067 to 261070 it gave a wrong year.
"""

from __future__ import annotations

import re
from datetime import date

from . import boards, city
from .store import squeeze

YEARS = 23
MAP = f"{boards.GIS}/DataLayers/MapServer/23"
ORDINAL = ("(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|thirteenth|fourteenth|fifteenth|"
           "sixteenth|seventeenth|eighteenth|nineteenth|twentieth)")
NOISE = re.compile(rf"\b(?:{ORDINAL} (?:amended|amendment)(?: and restated)?|amended and restated|restated|revised|amendment to|amended|the|"
                   r"redevelopment|area|project|district|corridor|plan|tif|town center|st|street|streets|ave|avenue|blvd|boulevard|and|a|of|at)\b", re.I)
NUMBER_WORDS = {"eighth": "8", "ninth": "9", "tenth": "10", "eleventh": "11", "twelfth": "12", "thirteenth": "13", "nineteenth": "19",
                "forty": "40", "philips": "phillips", "bldg": "building", "center": "centre"}
TIF = r"(?:Tax )?(?:Increment|TIF) (?:Allocation )?(?:Financing )?(?:Redevelopment )?Plan"
NAMED = re.compile(rf"\b(?:of|to|in|within|under|the)\s+((?:(?!\b(?:of|to|in|within|under|the)\b)[^;,]){{2,80}}?),?\s+(?:Redevelopment )?{TIF}", re.I)
LABEL = r"(?:[A-Z]{1,2}-?\d{0,2}[a-z]?|\d{1,3}(?:-?[A-Za-z]\d?)?|[IVXL]+)"
PARTS = re.compile(rf"\b(?:Projects?|Phases?|Areas?|Sub-?areas?)(?:\s+Areas?)?(?:\s+(?:No\.?|Nos\.?|Number|titled|Phases?))*\s+({LABEL}(?:(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*&\s*){LABEL})*)\b(?!\s*(?:Tax|TIF)\b)")
WHOLE = re.compile(rf"terminat\w+ (?:of )?(?:the )?(?:(?!terminat|designation|\bProject|\bPhase|;).){{2,110}}?{TIF}|terminat\w+ (?:the|said) Plan\b|"
                   r"designation of the Plan as", re.I)


def plan_key(name: str) -> str:
    """One form for the names of a plan: "Twelfth & Wyandotte TIF" and "12th and Wyandotte"."""
    n = re.sub(r"[-/&.]", " ", name.lower().replace("\u2019", "'"))
    n = re.sub(r"\b(\d+)(?:st|nd|rd|th)\b", r"\1", n)
    n = " ".join(NUMBER_WORDS.get(w, w) for w in n.split())
    return re.sub(r"\W+", " ", NOISE.sub(" ", n)).strip()


def plan_of(title: str) -> str:
    """The name of the first plan in a title, as it is written."""
    m = NAMED.search(re.sub(r"\bUnion Hill Increment", "Union Hill Tax Increment", title))
    if not m:
        m = re.search(rf"(?:Project|Phase)s? \w+ the (.{{3,60}}?) {TIF}", title, re.I)
    return squeeze(m.group(1)) if m else ""


def labels(title: str) -> set[str]:
    """The project letters or numbers in a title: "Project Areas A, B and H-1" gives A, B and H1."""
    out: set[str] = set()
    for m in PARTS.finditer(title):
        out |= {x.replace("-", "").upper() for x in re.findall(LABEL, m.group(1)) if x.lower() not in ("and", "of", "as", "in", "is")}
    return out


def year_of(m: dict) -> int:
    """The first year in which the Council can have adopted a file."""
    yy = int(m["MatterFile"][:2])
    passed = (m.get("MatterPassedDate") or "")[:4]
    if m.get("MatterStatusName") != "Historical" and passed.isdigit():
        return int(passed)
    return 1900 + yy if yy >= 80 else 2000 + yy


def starts(matters: list[dict]) -> dict[str, dict]:
    """Plan key to {name, projects: label to first year}."""
    out: dict[str, dict] = {}
    for m in matters:
        title = squeeze(m.get("MatterTitle"))
        if not re.search(r"adopting tax increment", title, re.I) or m.get("MatterStatusName") in ("Held", "Referred", "Failed", "Withdrawn"):
            continue
        name = plan_of(title)
        key = plan_key(name)
        if not key:
            continue
        plan = out.setdefault(key, {"name": name, "projects": {}})
        for x in labels(title) or {"the plan"}:
            plan["projects"][x] = min(plan["projects"].get(x, 9999), year_of(m))
    return out


def ends(matters: list[dict]) -> list[dict]:
    """{key, whole, labels, file, year, status, expired} for each ordinance that ends a plan or a part of it."""
    out = []
    for m in matters:
        title = squeeze(m.get("MatterTitle"))
        if not re.search(r"\bterminat|\bexpired\b|\bexpiration\b", title, re.I) or re.search(r"adopting tax increment", title, re.I):
            continue
        key = plan_key(plan_of(title))
        if not key or any(e["file"] == m["MatterFile"] for e in out):
            continue
        out.append({"key": key, "whole": bool(WHOLE.search(title)), "labels": labels(title), "file": m["MatterFile"], "year": year_of(m),
                    "status": m.get("MatterStatusName") or "", "expired": "year" in title.lower() and "expired" in title.lower(),
                    "id": m["MatterId"]})
    return out


def clock(matters: list[dict], on_map: dict[str, str]) -> list[dict]:
    """One row for each plan with a project that no ordinance ended."""
    begun, over = starts(matters), ends(matters)
    rows = []
    for key, plan in begun.items():
        mine = [e for e in over if e["key"] == key]
        done = [e for e in mine if e["status"] in ("Historical", "Passed", "Agenda Ready")]
        pending = [e for e in mine if e not in done]
        if any(e["whole"] for e in done):
            continue
        gone = set().union(*(e["labels"] for e in done)) if done else set()
        left = {x: y for x, y in plan["projects"].items() if x not in gone}
        if left:
            rows.append({"key": key, "name": plan["name"], "projects": left, "map": on_map.get(key, ""), "parts": done, "pending": pending})
    return sorted(rows, key=lambda r: (min(r["projects"].values()), r["name"]))


def matters() -> list[dict]:
    rows = city.paged("/matters", {"$filter": "substringof('Increment',MatterTitle) and (substringof('adopting',MatterTitle) or substringof('erminat',MatterTitle) "
                                              "or substringof('expired',MatterTitle) or substringof('Adopting',MatterTitle))", "$orderby": "MatterId"})
    return [m for m in rows if re.fullmatch(r"\d{6}[a-z]?", m.get("MatterFile") or "")]


def map_status() -> dict[str, str]:
    """Plan key to the status on the city's map. A plan with one active shape is active."""
    out: dict[str, str] = {}
    for r in boards.layer(MAP, fields="OBJECTID,NAME,STATUS"):
        key = plan_key(r.get("NAME") or "")
        if out.get(key) != "Active":
            out[key] = squeeze(r.get("STATUS"))
    return out


# ---------------------------------------------------------------- the note

def link(e: dict) -> str:
    return f"[{e['file']}]({city.web_url({'MatterId': e['id']})})"


def table(rows: list[dict], first: int, last: int) -> list[str]:
    out: list[tuple[int, str]] = []
    for r in rows:
        due: dict[int, list[str]] = {}
        for x, y in r["projects"].items():
            if first <= y + YEARS <= last:
                due.setdefault(y + YEARS, []).append(x)
        if not due:
            continue
        span = "; ".join(f"{y}: {len(v)} project{'s' if len(v) > 1 else ''}" for y, v in sorted(due.items()))
        acts = ", ".join(link(e) for e in r["parts"][-3:]) or "none found"
        out.append((min(due), f"| {r['name']} | {span} | {acts} |"))
    return [line for _, line in sorted(out)]


def late(rows: list[dict], today: date) -> list[str]:
    """The names of the active plans with a project whose 23 years ended before this year."""
    return [r["name"] for r in rows if r["map"] == "Active" and not r["pending"] and min(r["projects"].values()) + YEARS < today.year]


HEAD = ["| Plan | 23 years end, not before | Ordinances that ended a part |", "| --- | --- | --- |"]


def note(rows: list[dict], today: date) -> str:
    active = [r for r in rows if r["map"] == "Active" and not r["pending"]]
    past, soon = table(active, 1900, today.year - 1), table(active, today.year, today.year + 3)
    waiting = [f"| {r['name']} | {', '.join(link(e) for e in r['pending'])} |" for r in rows if r["pending"]]
    return "\n".join([
        "A TIF project can take the new property tax of its area for 23 years from the ordinance that adopts it (RSMo 99.810). When its costs are "
        "paid, the money that is left goes to the taxing districts, and the Council must adopt an ordinance that ends the district (RSMo 99.850). "
        "The city publishes no list of the dates. This list comes from the titles of the Council ordinances and from the city's TIF map.",
        "**How sure is it**: a year means \"not before\", because the number of an old file gives the year of its introduction. An end that the "
        "Council recorded in other words is not found here. Thus use a row as a question to the TIF Commission, and not as a fact about it.",
        "**What to ask**: \"Which projects of this plan are past 23 years, when does the ordinance to end them come, and how much surplus goes back to the taxing districts?\"",
        f"### The 23 years ended before {today.year}, and the city's map shows the plan as active", *(HEAD + past if past else ["None."]),
        f"### The 23 years end from {today.year} to {today.year + 3}", *(HEAD + soon if soon else ["None."]),
        "### An ordinance to end the plan is before the Council",
        *(["| Plan | Ordinance |", "| --- | --- |", *waiting] if waiting else ["None."]),
        f"Last check: {today.isoformat()}. The Council titles show {len(rows)} plans with a project that no ordinance ended.",
    ])
