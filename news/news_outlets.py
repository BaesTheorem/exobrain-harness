"""The outlet registry: one table for names, domains, feeds and political lean.

outlets.json is the single source for a lean label. The briefing skill, the
headline bank and the gate all read it, so one outlet cannot carry two labels
(the audit of 2026-12-11 found NPR labelled "center-left" 87 times and
"center" 20 times, because each run made up its own label).

Lean labels are the AllSides Media Bias Ratings scale, copied with the date of
the page each one came from. An outlet with no AllSides rating is "Not rated".
"""

from __future__ import annotations

import re
from functools import lru_cache
from urllib.parse import urlparse

from news_paths import OUTLETS_FILE, read_json

SCALE = ("Left", "Lean Left", "Center", "Lean Right", "Right")
NOT_RATED = "Not rated"
SIDE = {"Left": "L", "Lean Left": "L", "Center": "C", "Lean Right": "R", "Right": "R"}


@lru_cache(maxsize=1)
def registry() -> dict:
    data = read_json(OUTLETS_FILE, {"meta": {}, "outlets": []})
    for o in data["outlets"]:
        o.setdefault("aliases", [])
        o.setdefault("domains", [])
        o.setdefault("lean", NOT_RATED)
        o.setdefault("feeds", [])
        o.setdefault("lanes", [])
    return data


def outlets() -> list[dict]:
    return registry()["outlets"]


def _norm(name: str) -> str:
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", name or "")      # markdown link -> its text
    s = re.sub(r"\([^)]*\)", " ", s)                              # "(live)", "(opinion)"
    s = re.sub(r"[*_`]", "", s).lower()
    s = re.sub(r"^the\s+", "", s.strip())
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


@lru_cache(maxsize=1)
def _name_index() -> dict[str, dict]:
    idx: dict[str, dict] = {}
    for o in outlets():
        for n in [o["name"], *o["aliases"]]:
            idx[_norm(n)] = o
    return idx


def by_name(name: str) -> dict | None:
    """Find an outlet from the text of an Outlet cell ("The Guardian (opinion)", "AP")."""
    key = _norm(name)
    if not key:
        return None
    idx = _name_index()
    if key in idx:
        return idx[key]
    # "al jazeera live", "bbc news": the longest registered name that starts the cell.
    best = None
    for n, o in idx.items():
        if key.startswith(n + " ") or key.endswith(" " + n):
            if best is None or len(n) > len(best[0]):
                best = (n, o)
    return best[1] if best else None


def host(url: str) -> str:
    h = urlparse(url).netloc.lower()
    for prefix in ("www.", "m.", "amp.", "edition.", "text.", "feeds."):
        if h.startswith(prefix):
            h = h[len(prefix):]
    return h


def by_url(url: str) -> dict | None:
    h = host(url)
    if not h:
        return None
    best = None
    for o in outlets():
        for d in o["domains"]:
            if h == d or h.endswith("." + d):
                if best is None or len(d) > len(best[0]):
                    best = (d, o)
    return best[1] if best else None


def lean_of(outlet: dict | None) -> str:
    if not outlet:
        return NOT_RATED
    lean = outlet.get("lean") or NOT_RATED
    return lean if lean in SCALE else NOT_RATED


def side(lean: str) -> str:
    """L, C, R, or ? for a lean label."""
    return SIDE.get(lean, "?")


def canonical_lean(cell: str) -> str | None:
    """Map a free-text Lean cell to the scale, or None when it is not a scale value.

    Used only to read old notes. New notes must carry the registry value.
    """
    s = re.sub(r"[*_()]", "", (cell or "").lower()).strip()
    s = s.replace("centre", "center").replace("-", " ")
    table = {
        "left": "Left", "lean left": "Lean Left", "center left": "Lean Left", "left center": "Lean Left",
        "center": "Center", "lean right": "Lean Right", "center right": "Lean Right", "right center": "Lean Right",
        "right": "Right", "not rated": NOT_RATED,
    }
    return table.get(s)
