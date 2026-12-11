"""Collect the evidence for one venue from every source, keep it, and say it in plain lines.

`gather` runs the network sources for a venue and writes
`evidence/<id>.json` in the state directory. Testimony is not frozen there:
`testimony_all` matches the current text collection against the venue list
each time it changes, so a later Reddit fetch shows up with no new scan.
The open status of a venue (`wscout_places`) has its own store for the same
reason.

A source that gives no answer leaves None in its place. None is "not known",
and the model then falls back on its prior for that part.
"""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Any

import wscout_apple
import wscout_erate
import wscout_fcc
import wscout_ookla
import wscout_places
import wscout_reviews
import wscout_rf
import wscout_venues
import wscout_wigle
import wscout_whois
from wscout_geo import haversine_m
from wscout_paths import iso, read_json, state_dir, write_json

LEAK_KINDS = ("library", "coworking")     # kinds that often run a server or a mail relay on their own line
SURVEY_M = 100.0


def path(venue_id: str) -> Path:
    return state_dir() / "evidence" / f"{venue_id}.json"


def load(venue_id: str) -> dict | None:
    return read_json(path(venue_id))


def gather(venue: dict, states: tuple[str, ...], refresh: bool = False, deep: bool = False) -> dict[str, Any]:
    """Run every network source for one venue and store the result."""
    lat, lon, kind = venue["lat"], venue["lon"], venue.get("kind", "other")
    ev: dict[str, Any] = {"venue_id": venue["id"], "at": iso()}
    sv = wscout_apple.survey(lat, lon, SURVEY_M, refresh=refresh)
    if sv.get("calls"):
        ev["survey"] = {"at": sv.get("at"), "radios": len(sv["aps"]), "tile_n": sv.get("tile_n"), "around_n": sv.get("around_n")}
        ev["rf"] = wscout_rf.analyze(sv["aps"], kind)
    else:
        ev["survey"], ev["rf"] = None, None
    ev["fcc"] = wscout_fcc.lookup(lat, lon, refresh=refresh)
    ev["ookla"] = wscout_ookla.tile_stats(lat, lon)
    ev["erate"] = wscout_erate.lookup(lat, lon, states, name=venue["name"]) if kind == "library" else None
    domain = wscout_whois.domain_of(venue.get("website"))
    ev["leak"] = wscout_whois.leak(domain, refresh=refresh) if domain and (deep or kind in LEAK_KINDS) else None
    write_json(path(venue["id"]), ev)
    return ev


def testimony_all(venues: dict[str, dict], city: str, region: str) -> dict[str, dict]:
    """Testimony for every venue. Kept in a file until the text collection or the venue list changes."""
    folder = state_dir() / "reddit"
    files = sorted(folder.glob("*.json")) if folder.is_dir() else []
    places = wscout_reviews.laptopfriendly(city, region)
    mark = hashlib.sha1("|".join(
        [f"{f.name}:{f.stat().st_mtime_ns}" for f in files] + sorted(venues) + [str(len(places)), "v10"]).encode()).hexdigest()
    store = state_dir() / "testimony.json"
    kept = read_json(store, {}) or {}
    if kept.get("mark") == mark:
        return kept["venues"]
    docs = wscout_reviews.reddit_docs()
    chains = wscout_reviews.chain_names(venues)
    out = {vid: wscout_reviews.collect(v, docs, places, chains) for vid, v in venues.items()}
    # One directory entry describes one venue: the nearest of those that matched it.
    nearest: dict[str, tuple[float, str]] = {}
    for vid, t in out.items():
        lf = t.get("laptopfriendly")
        if lf and "lat" in lf:
            d = haversine_m(venues[vid]["lat"], venues[vid]["lon"], lf["lat"], lf["lon"])
            if lf["url"] not in nearest or d < nearest[lf["url"]][0]:
                nearest[lf["url"]] = (d, vid)
    for vid, t in out.items():
        lf = t.get("laptopfriendly")
        if lf and "lat" in lf and nearest[lf["url"]][1] != vid:
            t["laptopfriendly"] = None
    write_json(store, {"mark": mark, "at": iso(), "docs": len(docs), "venues": out})
    return out


def open_evidence(venues: dict[str, dict]) -> tuple[dict[str, dict], dict[str, dict]]:
    """(doubts, places) for `bundle`: the doubts of the venue list, and the store of the place search.

    Each doubt also gets the answer of the place search for the other name at the address ("other_status"). When the
    search has both names there, it cannot say which one is open, and the model then uses the venue list.
    """
    places = wscout_places.load()
    doubts = wscout_venues.doubts(venues)
    for d in doubts.values():
        other = venues.get(d.get("other_id", ""))
        st = wscout_places.status_of(other, places.get(other["id"])) if other else None
        d["other_status"] = st["status"] if st else None
    return doubts, places


def bundle(venue: dict, testimony: dict[str, dict] | None = None, doubts: dict[str, dict] | None = None,
           places: dict[str, dict] | None = None) -> dict[str, Any]:
    """The evidence dictionary that the model reads: the stored sources, the venue, current testimony, a doubt from
    the venue list (`wscout_venues.doubts`) when a different name is on record at the same address, and the answer
    of the place search (`wscout_places.load`) for the venue's name."""
    ev = dict(load(venue["id"]) or {})
    ev["venue"] = venue
    ev["scanned"] = "at" in ev
    ev["testimony"] = (testimony or {}).get(venue["id"])
    ev["listing"] = (doubts or {}).get(venue["id"])
    ev["maps"] = wscout_places.status_of(venue, (places or {}).get(venue["id"]))
    named = wscout_wigle.load().get(venue["id"])
    ev["wigle"] = {**named, "recent": wscout_wigle.recent(named)} if named else None
    return ev


def _mbps(v: float | None) -> str:
    if v is None:
        return "?"
    return f"{v / 1000:g} Gbps" if v >= 1000 else f"{v:g} Mbps"


def describe(ev: dict) -> list[tuple[str, str]]:
    """(source, sentence) pairs: what each source says about this venue, with its date where the source has one."""
    out: list[tuple[str, str]] = []
    closed = (ev.get("venue") or {}).get("closed")
    if closed:
        out.append(("you", f"Recorded as closed on {closed['at'][:10]}: {closed['how']}"))
    listing = ev.get("listing")
    if listing:
        why = ("Two sources have that name and one has this name, so this venue is probably closed."
               if listing["level"] == "replaced" else "One source has each name, so one of the two can be closed.")
        out.append(("list", f"The venue list has a different name at this address: {listing['other']}. {why}"))
    named = ev.get("wigle")
    if named and named.get("boxes"):
        makers = ", ".join(f"{v} x{n}" for v, n in sorted(named["vendors"].items(), key=lambda kv: -kv[1]))
        out.append(("wigle", f"WiGLE: {named['boxes']} access points carry the venue's network name "
                             f"({', '.join(named['ssids'])}): {makers}. Bands: {' and '.join(named['bands']) or '?'} GHz. "
                             f"Last on the air {named['last_seen']}."
                             + (" One of the networks has no password." if named.get("open_network") else "")))
    elif named:
        out.append(("wigle", f"WiGLE: no network with the venue's name in {named.get('seen', 0)} networks near the address"
                             + (f" (it has {named['total']} there, and one answer shows 100)." if (named.get("total") or 0) > 100 else ".")))
    maps = ev.get("maps")
    if maps:
        day = f" (checked {maps['at'][:10]})" if maps.get("at") else ""
        away = f"{(maps.get('dist_m') or 0) / 1000:.1f} km away"
        out.append(("maps", {
            "open": f"Apple Maps has this venue at this address as \"{maps.get('name')}\"{day}.",
            "renamed": f"Apple Maps answers this name with a different place at this address: {maps.get('other')}{day}.",
            "moved": f"Apple Maps has this name only at a different address: {maps.get('address')}, {away}{day}.",
            "absent": f"Apple Maps has no place with this name here{day}.",
        }[maps["status"]]))
        if maps["status"] == "open" and (listing or {}).get("other_status") == "open":
            out.append(("maps", "Apple Maps has the other name at this address too, so it cannot say which of the two is open."))
    best = (ev.get("erate") or {}).get("best")
    if best:
        e = ev["erate"]
        out.append(("erate", f"Library contract on record (E-Rate, funding year {best.get('year', '?')}): "
                             f"{_mbps(best.get('down_mbps'))} down, {_mbps(best.get('up_mbps'))} up, "
                             f"{best.get('product') or best.get('function') or 'line'}. Filed for {e.get('entity')}."))
    for hit in ev.get("leak") or []:
        out.append(("leak", f"Public DNS ({hit['via']}) shows an address on the network of {hit['holder']} (AS{hit['asn']})."))
    rf = ev.get("rf")
    if rf:
        if rf["boxes_at"]:
            n = rf["nearest"][0]
            vend = ", ".join(f"{name} x{c}" for name, c in list(rf["vendors_at"].items())[:4])
            out.append(("rf", f"At least {rf['boxes_at']} access points within {rf['radius_m']:g} m ({vend}). "
                              f"Nearest: {n['vendor']} ({n['cls']}) at {n['dist_m']:g} m. "
                              f"{rf['boxes_near']} share the air within 60 m."))
        else:
            out.append(("rf", f"No access point on record within {rf['radius_m']:g} m "
                              f"({rf['boxes_surveyed']} in the 100 m sample). The sample is partial."))
        if rf.get("cellular_at"):
            out.append(("rf", "A cellular router is at the address: the line, or its backup, is mobile data."))
    elif "rf" in ev:
        out.append(("rf", "Apple's Wi-Fi database gave no answer for this point."))
    fcc = ev.get("fcc")
    if fcc:
        fiber = ", ".join(fcc["fiber_providers"][:4]) or "none"
        cable = ", ".join(fcc["cable_providers"][:3]) or "none"
        out.append(("fcc", f"Census block {fcc['block']} (FCC data of {fcc['vintage']}): fiber from {fiber}. Cable from {cable}."))
    ook = ev.get("ookla") or {}
    fixed = ook.get("fixed") or {}
    # An Ookla tile is a web mercator tile of zoom level 16: 610.8 m at the equator, less toward the poles.
    width = 610.8 * math.cos(math.radians(ev["venue"].get("lat") or 0.0))
    for scope, label in (("tile", f"this {width:.0f} m tile"), ("area", "the 9 tiles around")):
        s = fixed.get(scope)
        if s:
            out.append(("ookla", f"Speed tests on fixed lines in {label}: {s['down_mbps']:g} down / {s['up_mbps']:g} up Mbps, "
                                 f"{s['latency_ms']:g} ms, {s['tests']} tests ({', '.join(fixed.get('quarters', [])[:1])} and before)."))
            break
    if ook.get("covered") is False:
        out.append(("ookla", "No Ookla data for this region yet: run `wifi-scout pull`."))
    t = ev.get("testimony") or {}
    w = t.get("weights") or {}
    if w:
        said = ", ".join(f"{k} {v:g}" for k, v in sorted(w.items(), key=lambda kv: -kv[1]))
        level = " (text about the chain, not this branch)" if t.get("chain_level") else ""
        out.append(("testimony", f"Reddit, {t['mentions']} mentions{level}. Weighted tags: {said}."))
    lf = t.get("laptopfriendly")
    if lf:
        out.append(("testimony", f"laptopfriendly.co rates Wi-Fi {lf['wifi']}, sockets {lf['sockets']}, calls {lf['calls']}, "
                                 f"quiet {lf['quiet']} (score {lf['score']})."))
    tags = ev["venue"].get("tags") or {}
    if tags.get("internet_access"):
        fee = f", fee: {tags['internet_access:fee']}" if tags.get("internet_access:fee") else ""
        out.append(("osm", f"OpenStreetMap: internet_access={tags['internet_access']}{fee}."))
    return out
