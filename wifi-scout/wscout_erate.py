"""The contracted line of a public library, from USAC E-Rate filings.

A US library that takes the federal E-Rate discount must file, each year, every
data line that it buys: the function (fiber), the contracted download and upload
speed, and which branches receive the service. USAC publishes those filings as
open data. Thus the line speed of a library branch is a public contract fact,
with no visit and no account.

The path is: venue point -> nearest E-Rate library entity (the entity table has
coordinates) -> the filing lines that name that entity as a recipient -> the
fastest data line of the newest funding year.

What this evidence means: the number is the contracted rate of the link that
serves the branch (frequently a link to the library system's core, which then
has a larger line to the internet). It is the ceiling for the whole branch,
shared by all patrons and staff. It is not a speed for one laptop.

Contact columns in the filings (names, e-mail, phone) are never selected.
"""

from __future__ import annotations

import re

from typing import Any

from wscout_geo import haversine_m
from wscout_net import get_json
from wscout_paths import cached

BASE = "https://opendata.usac.org/resource"
ENTITIES, RECIPIENTS, LINES = "7i5i-83qf", "tuem-agyq", "hbj5-2bpj"
MATCH_M = 250.0
UNIT = {"gbps": 1000.0, "mbps": 1.0, "kbps": 0.001}


def entities(states: tuple[str, ...]) -> list[dict]:
    """Library entities with coordinates for the given states. Cached for 60 days."""
    quoted = ",".join(f"'{s}'" for s in states)

    def fetch() -> list | None:
        d = get_json(f"{BASE}/{ENTITIES}.json", timeout=60, params={
            "$select": "entity_number,entity_name,entity_type,parent_entity_name,parent_entity_number,"
                       "physical_address,physical_city,physical_state,latitude,longitude",
            "$where": f"physical_state in ({quoted}) AND entity_type in ('Library','Library System')",
            "$limit": "5000"})
        return d if isinstance(d, list) and d else None

    return cached("erate-entities-" + "-".join(states), 60, fetch).data or []


def entities_near(lat: float, lon: float, states: tuple[str, ...]) -> list[tuple[dict, float]]:
    """Library entities within MATCH_M of the point, nearest first.

    One building can hold three records (the system, an old record, the branch).
    Only one of them is named in the filings, so the caller tries each.
    """
    out = []
    for e in entities(states):
        try:
            d = haversine_m(lat, lon, float(e["latitude"]), float(e["longitude"]))
        except (KeyError, TypeError, ValueError):
            continue
        if d <= MATCH_M:
            out.append((e, d))
    return sorted(out, key=lambda t: t[1])


def _mbps(value: Any, unit: Any) -> float | None:
    try:
        return float(value) * UNIT[str(unit).strip().lower()]
    except (TypeError, ValueError, KeyError):
        return None


def lines_for(entity_number: str) -> list[dict] | None:
    """Data lines that name the entity as a recipient, newest funding year first."""

    def fetch() -> list | None:
        rec = get_json(f"{BASE}/{RECIPIENTS}.json", timeout=60, params={
            "$select": "funding_year,form_471_line_item_number,ben_name",
            "$where": f"ben='{entity_number}' AND form_version='Current'",
            "$order": "funding_year DESC", "$limit": "400"})
        if not isinstance(rec, list):
            return None
        if not rec:
            return []
        newest = rec[0]["funding_year"]
        ids = sorted({r["form_471_line_item_number"] for r in rec if r["funding_year"] == newest})
        quoted = ",".join(f"'{i}'" for i in ids[:150])
        lines = get_json(f"{BASE}/{LINES}.json", timeout=60, params={
            "$select": "funding_year,organization_name,form_471_line_item_number,form_471_function_name,"
                       "form_471_product_name,form_471_purpose_name,download_speed,form_471_download_speed_unit_name,"
                       "upload_speed,form_471_upload_speed_unit_name",
            "$where": f"form_471_line_item_number in ({quoted}) AND form_version='Current'", "$limit": "400"})
        if not isinstance(lines, list):
            return None
        out, seen = [], set()
        for ln in lines:
            down = _mbps(ln.get("download_speed"), ln.get("form_471_download_speed_unit_name"))
            if down is None or ln["form_471_line_item_number"] in seen:
                continue
            seen.add(ln["form_471_line_item_number"])
            out.append({"year": int(ln["funding_year"]), "line": ln["form_471_line_item_number"],
                        "applicant": ln.get("organization_name"), "function": ln.get("form_471_function_name"),
                        "product": ln.get("form_471_product_name"), "purpose": ln.get("form_471_purpose_name"),
                        "down_mbps": down,
                        "up_mbps": _mbps(ln.get("upload_speed"), ln.get("form_471_upload_speed_unit_name"))})
        return sorted(out, key=lambda x: -x["down_mbps"])

    return cached(f"erate-lines-{entity_number}", 60, fetch).data


NAME_GENERIC = frozenset("library libraries public branch kansas city county regional community memorial center the".split())
SURE_M = 60.0          # this near, the entity is the venue whatever the names say
PUBLIC_M = 150.0       # a venue that calls itself a public library, near a filing library


def _name_tokens(text: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", text.lower()) if len(t) >= 4 and t not in NAME_GENERIC}


def same_library(venue_name: str, entity: dict, dist_m: float) -> bool:
    """True when a filing library near a venue is that venue, and not the public library one street away.

    A special library (a law firm's, a federal office's) can stand 200 m from a
    public branch. Without this test it took the branch's contract.
    """
    if not venue_name or dist_m <= SURE_M:
        return True
    theirs = _name_tokens(f"{entity.get('entity_name') or ''}")
    if _name_tokens(venue_name) & theirs:
        return True
    return "public library" in venue_name.lower() and dist_m <= PUBLIC_M


def lookup(lat: float, lon: float, states: tuple[str, ...] = ("MO", "KS"), name: str = "") -> dict[str, Any] | None:
    """The E-Rate picture of the library at a point. None = no filing library here, or no answer.

    With `name`, an entity counts only when `same_library` accepts it.
    """
    near = [(ent, dist) for ent, dist in entities_near(lat, lon, states) if same_library(name, ent, dist)]
    if not near:
        return None
    chosen, lines = near[0], None
    for ent, dist in near[:6]:
        got = lines_for(str(ent["entity_number"]))
        if got:
            chosen, lines = (ent, dist), got
            break
    ent, dist = chosen
    out: dict[str, Any] = {"entity": ent.get("entity_name"), "entity_number": ent.get("entity_number"),
                           "system": ent.get("parent_entity_name"), "match_m": round(dist), "lines": lines or []}
    if lines:
        # More than one line can serve a branch (a new contract beside an old one). The fastest is the ceiling.
        out["best"] = lines[0]
    return out
