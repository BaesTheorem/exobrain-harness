"""Is the venue open under its name? Ask the place search of Apple Maps.

A place list keeps a venue after it closes (see `wscout_venues.doubts`). Apple
Maps is a third place source, and its search answers a name at a position:

    open      it has this name at the venue's address
    renamed   it does not, and it answers with a different place at the address
    moved     it has this name only at a different position in the region
    absent    it has no place with this name in the region

"moved" also occurs when the venue list has the venue at an incorrect
position. The evidence for that venue is then from the incorrect position, so
a low factor is correct for the two causes.

A venue gets a maximum of three questions (`check`). The first two ask for
places near the venue only, with the full name and then with the words of the
name that are not generic: the search has "Blip Roasters" and finds nothing
for "Blip Coffee Roasters". A search of the full region shows only some of the
branches of a chain, so the third question, for the region, comes last and
only says where else the name is.

The search runs in a small Swift program (`wscout_poi.swift`, MapKit), because
MapKit has no Python interface. `helper` compiles it one time into the cache
folder. With no Swift compiler (not macOS, or no Xcode tools) the source is
off, and the model uses the venue list alone.

`places.json` in the state directory keeps the places that the search gave for
each venue, not the status. `status_of` applies the rules at read time, so a
change to the rules needs no new request. A request sends the venue's name
and position to Apple. It does not send the home position.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Callable, Iterable

import wscout_venues as V
from wscout_geo import haversine_m
from wscout_paths import DAY, ROOT, cache_dir, iso, now, offline, parse_iso, read_json, state_dir, write_json

SOURCE = ROOT / "wscout_poi.swift"
STATUSES = ("open", "renamed", "moved", "absent")
MAX_AGE_DAYS = 30.0
SPAN_M = 3000.0       # the search region around the venue, as a preference
INSIDE_M = 1000.0     # the square around the venue for a search that gives only the places in it
NEAR_M = 150.0        # a place with the venue's name this near is the venue: two sources put one door tens of meters apart
ADDRESS_M = 2000.0    # the same, for a place with the venue's name and the venue's street address
SPOT_M = 35.0         # a place with a different name this near is in the venue's room
REGION_M = 50000.0    # a place with the venue's name farther than this is a different venue in a different city
KEEP = 12             # places kept for each venue
BATCH = 40            # venues for each run of the program: the store is written after each run


def store_path() -> Path:
    return state_dir() / "places.json"


def load() -> dict[str, dict]:
    return read_json(store_path(), {}) or {}


def helper() -> Path | None:
    """The compiled search program. None when this computer cannot build it."""
    if not SOURCE.exists():
        return None
    out = cache_dir() / f"poi-{hashlib.sha1(SOURCE.read_bytes()).hexdigest()[:10]}"
    if out.exists():
        return out
    try:
        # Without the Xcode tools, `swiftc` is a stub that opens an install dialog. `xcode-select -p` asks with no dialog.
        if subprocess.run(["xcode-select", "-p"], capture_output=True, timeout=20, check=False).returncode != 0:
            return None
        build = out.with_suffix(".build")
        done = subprocess.run(["swiftc", "-O", "-o", str(build), str(SOURCE)], capture_output=True, timeout=300, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0 or not build.exists():
        return None
    for old in cache_dir().glob("poi-*"):
        if old not in (out, build):
            old.unlink(missing_ok=True)
    build.replace(out)
    return out


def run_helper(queries: list[dict]) -> dict[str, list[dict]] | None:
    """{query id: places} for the queries that got an answer. None when the program is not available."""
    binary = None if offline() else helper()
    if binary is None:
        return None
    try:
        # The program stops by itself after a limit that grows with the number of queries.
        done = subprocess.run([str(binary)], input="".join(json.dumps(q) + "\n" for q in queries), capture_output=True,
                              text=True, timeout=180 + 30 * len(queries), check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out: dict[str, list[dict]] = {}
    for line in done.stdout.splitlines():
        try:
            answer = json.loads(line)
        except ValueError:
            continue
        if answer.get("error") == 0 and isinstance(answer.get("items"), list):
            out[str(answer.get("id"))] = answer["items"]
    return out


def short_name(name: str) -> str:
    """The venue's own name with no location and no second business: "Thou Mayest - Nelson Atkins" gives "Thou Mayest"."""
    return re.split(r"\s*(?:[:(,+&/|]|\s-\s|\sat\s|\sby\s)\s*", name.strip())[0].strip() or name.strip()


def core_name(name: str) -> str:
    """The words of the venue's own name that are not generic: "Blip Coffee Roasters" gives "Blip"."""
    return " ".join(w for w in short_name(name).split() if V.core_tokens(w))


def _address(item: dict) -> str:
    return f"{item.get('number', '')} {item.get('street', '')}".strip()


def classify(venue: dict, items: list[dict]) -> dict[str, Any]:
    """The status of one venue from the places that the search gave for its name (see the module text)."""
    key = V.address_key(venue.get("address") or "")
    here = other = away = None
    for it in items:
        d = haversine_m(venue["lat"], venue["lon"], it["lat"], it["lon"])
        name = it.get("name", "")
        same_address = key is not None and key == V.address_key(_address(it))
        hit = {"name": name, "address": _address(it), "dist_m": round(d)}
        if (d <= NEAR_M or (same_address and d <= ADDRESS_M)) and (V.same_name(venue["name"], name)
                                                                  or V.name_within(venue["name"], name)):
            here = hit if here is None or d < here["dist_m"] else here
        elif d <= SPOT_M or (same_address and d <= NEAR_M):
            other = hit if other is None or d < other["dist_m"] else other
        elif d <= REGION_M and V.name_elsewhere(venue["name"], name):
            away = hit if away is None or d < away["dist_m"] else away
    if here:
        return {"status": "open", **here}
    if other:
        return {"status": "renamed", "other": other["name"], "address": other["address"], "dist_m": other["dist_m"]}
    if away:
        return {"status": "moved", "name": away["name"], "address": away["address"], "dist_m": away["dist_m"]}
    return {"status": "absent"}


def status_of(venue: dict, entry: dict | None) -> dict[str, Any] | None:
    """The status of a venue from its entry in the store. None when the search has no answer for it."""
    if not entry or not isinstance(entry.get("items"), list):
        return None
    return {**classify(venue, entry["items"]), "at": entry.get("at", "")}


def _keep(venue: dict, items: list[dict]) -> list[dict]:
    """The places that the rules can use: the nearest ones, and the nearest ones with the venue's name."""
    def dist(it: dict) -> float:
        return haversine_m(venue["lat"], venue["lon"], it["lat"], it["lon"])
    ok = {(it.get("name"), it.get("number"), it.get("street")): it for it in items
          if isinstance(it.get("lat"), (int, float)) and isinstance(it.get("lon"), (int, float))}
    near = sorted(ok.values(), key=dist)
    named = [it for it in near if V.name_elsewhere(venue["name"], it.get("name", ""))][:3]
    keep = near[:KEEP] + [it for it in named if it not in near[:KEEP]]
    return [{"name": it.get("name", ""), "number": it.get("number", ""), "street": it.get("street", ""),
             "city": it.get("city", ""), "lat": round(it["lat"], 6), "lon": round(it["lon"], 6), "cat": it.get("cat", "")}
            for it in keep]


def _due(entry: dict | None) -> bool:
    at = parse_iso((entry or {}).get("at", ""))
    return at is None or (now() - at) > MAX_AGE_DAYS * DAY


def check(venues: Iterable[dict], refresh: bool = False, log: Callable[[str], None] | None = None) -> dict[str, dict] | None:
    """Ask the search for each venue that has no answer in the store, or an old one. Returns the store.

    None when a venue is due and the search is not available (no network permitted, or no Swift compiler).
    A venue with no answer keeps the entry that it had.
    """
    store = load()
    due = [v for v in venues if refresh or _due(store.get(v["id"]))]
    if not due:
        return store
    if offline() or helper() is None:
        return None
    for start in range(0, len(due), BATCH):
        part = {v["id"]: v for v in due[start:start + BATCH]}
        found = _ask(part)
        if found is None:
            return None
        for vid, items in found.items():
            store[vid] = {"at": iso(), "items": _keep(part[vid], items)}
        write_json(store_path(), store)
        if log:
            log(f"  place search: {min(start + BATCH, len(due))} of {len(due)} venues")
    return store


def _ask(part: dict[str, dict]) -> dict[str, list[dict]] | None:
    """The places for each venue of one batch, from a maximum of three questions. None when the program gives no answer."""
    first = run_helper([_query(v, v["name"], True) for v in part.values()])
    if first is None:
        return None
    found = {vid: list(items) for vid, items in first.items()}

    def status(vid: str) -> str:
        return classify(part[vid], found[vid])["status"]

    def more(names: dict[str, str], inside: bool) -> None:
        answers = run_helper([_query(part[vid], q, inside) for vid, q in names.items()]) if names else {}
        for vid, items in (answers or {}).items():
            found[vid] += items

    # The search can have the venue with different generic words: ask with the other words only.
    names = {vid: core_name(part[vid]["name"]) for vid in found if status(vid) != "open"}
    more({vid: q for vid, q in names.items() if q and q.lower() != part[vid]["name"].strip().lower()}, True)
    # Not near: is the name at a different position in the region?
    more({vid: core_name(part[vid]["name"]) or part[vid]["name"] for vid in found if status(vid) == "absent"}, False)
    return found


def _query(venue: dict, name: str, inside: bool) -> dict[str, Any]:
    return {"id": venue["id"], "q": name, "lat": float(venue["lat"]), "lon": float(venue["lon"]),
            "span": INSIDE_M if inside else SPAN_M, "inside": inside}


def counts(venues: Iterable[dict], store: dict[str, dict]) -> dict[str, int]:
    """How many venues have each status. "none" is a venue with no answer."""
    out: dict[str, int] = {k: 0 for k in (*STATUSES, "none")}
    for v in venues:
        st = status_of(v, store.get(v["id"]))
        out[st["status"] if st else "none"] += 1
    return out
