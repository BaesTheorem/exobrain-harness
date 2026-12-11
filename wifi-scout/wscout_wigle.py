"""Network names at a venue, from WiGLE.

The Apple database gives the access points near an address, and it cannot say
which of them belong to the venue. WiGLE has the network name (SSID) of each
access point. A name that contains the venue's name ("mssngr-ibis-coffee" at
Messenger Coffee + Ibis Bakery) ties those access points to the venue with
certainty. From them the model gets the venue's own hardware, the bands in
use, and a recent date on which the network was on the air.

WiGLE gives a new account a small number of queries each day, and it
increases the number with time. Thus this source asks one question for a
venue, keeps the answer for 180 days, and stops at the first refusal.

The account is in the environment or in the harness `.env` file:
`WIGLE_API_NAME` and `WIGLE_API_TOKEN`. A query sends the venue's position to
WiGLE. It does not send the home position.

State: `wigle.json` in the state directory has the answer for each venue: only
the networks that carry the venue's name. The rows that WiGLE sent are in
`cache/wigle/`, so a change to the name rules needs no new query (`rebuild`).
"""

from __future__ import annotations

import base64
import math
import os
import re
import time
from pathlib import Path
from typing import Any

import wscout_venues as V
from wscout_geo import haversine_m
from wscout_net import http
from wscout_oui import INFRA, vendor
from wscout_paths import DAY, HARNESS, cache_dir, iso, now, offline, parse_iso, read_json, state_dir, write_json
from wscout_rf import VENUE_RADIUS, band, radio_key

API = "https://api.wigle.net/api/v2/network/search"
MAX_AGE_DAYS = 180.0
PAD_M = 15.0            # the search box is the venue radius and this margin: a position in WiGLE has an error too
SEEN_SINCE_DAYS = 3 * 365
ROW_KEYS = ("netid", "ssid", "channel", "encryption", "lastupdt", "trilat", "trilong")
SKIP_WORDS = frozenset(("the", "and", "of", "at", "by", "co", "llc", "inc"))


def store_path() -> Path:
    return state_dir() / "wigle.json"


_kept: dict[str, Any] = {"mark": None, "data": {}}


def load() -> dict[str, dict]:
    """{venue id: answer}. Read again only when the file changes."""
    try:
        mark = store_path().stat().st_mtime_ns
    except OSError:
        return {}
    if _kept["mark"] != (str(store_path()), mark):
        _kept.update(mark=(str(store_path()), mark), data=read_json(store_path(), {}) or {})
    return _kept["data"]


def credentials() -> tuple[str, str] | None:
    vals = {k: os.environ.get(k, "") for k in ("WIGLE_API_NAME", "WIGLE_API_TOKEN")}
    if not all(vals.values()):
        try:
            for line in (HARNESS / ".env").read_text().splitlines():
                m = re.match(r"\s*(?:export\s+)?(WIGLE_API_NAME|WIGLE_API_TOKEN)\s*=\s*['\"]?([A-Za-z0-9]+)", line)
                if m and not vals[m.group(1)]:
                    vals[m.group(1)] = m.group(2)
        except OSError:
            pass
    return (vals["WIGLE_API_NAME"], vals["WIGLE_API_TOKEN"]) if all(vals.values()) else None


def skeleton(word: str) -> str:
    """A word with no vowels after its first letter: people shorten a name this way in a network name."""
    return word[:1] + re.sub(r"[aeiou]", "", word[1:])


def name_keys(name: str) -> set[str]:
    """Strings that identify a venue inside a network name, in lower case with no spaces."""
    words = [w for w in re.split(r"[^a-z0-9]+", name.lower().replace("'", "")) if w]
    core = [w for w in words if w in V.core_tokens(name) and w not in V.LOCATION]
    keys = {w for w in core if len(w) >= 4}
    keys |= {s for s in (skeleton(w) for w in core if len(w) >= 6) if len(s) >= 5}
    if len(core) >= 2 and len("".join(core)) >= 5:
        keys.add("".join(core))                                   # "hihat"
    plain = "".join(w for w in words if w != "the")
    if len(plain) >= 8:
        keys.add(plain)                                           # "broadwaycafe": a name of generic words only
    if "library" in words:
        initials = "".join(w[0] for w in words[:words.index("library") + 1] if w not in SKIP_WORDS)
        if len(initials) >= 4:
            keys.add(initials)                                    # "kcpl"
        keys.add("library")               # a network named "library" inside the search box of a library is its own
    return keys


def ssid_matches(name: str, ssid: str | None) -> bool:
    s = re.sub(r"[^a-z0-9]+", "", (ssid or "").lower())
    return bool(s) and any(k in s for k in name_keys(name))


def parse(data: dict, venue: dict) -> dict[str, Any]:
    """The answer for one venue from a WiGLE search result: the access points that carry the venue's name."""
    radius = VENUE_RADIUS.get(venue.get("kind", "other"), VENUE_RADIUS["other"]) + PAD_M
    out: dict[str, Any] = {"at": iso(), "total": data.get("totalResults"), "seen": len(data.get("results") or []), "boxes": 0}
    boxes: dict[str, dict] = {}
    names: dict[str, str] = {}
    for r in data.get("results") or []:
        if not ssid_matches(venue["name"], r.get("ssid")) or not r.get("netid"):
            continue
        try:
            d = haversine_m(venue["lat"], venue["lon"], float(r["trilat"]), float(r["trilong"]))
        except (KeyError, TypeError, ValueError):
            continue
        v = vendor(r["netid"])
        if d > radius * 1.5 or v.cls not in INFRA:
            continue
        seen = str(r.get("lastupdt") or r.get("lasttime") or "")[:10]
        box = boxes.setdefault(radio_key(r["netid"]), {"cls": v.cls, "vendor": v.name or "unknown", "bands": set(), "last": ""})
        ch = r.get("channel")
        box["bands"].add(band(ch if isinstance(ch, int) else None))
        box["last"] = max(box["last"], seen)
        if v.name and box["vendor"] == "unknown":
            box.update(cls=v.cls, vendor=v.name)
        names[r["ssid"]] = max(names.get(r["ssid"], ""), seen)
        if str(r.get("encryption") or "").lower() == "none":
            out["open_network"] = True
    if not boxes:
        return out
    classes: dict[str, int] = {}
    vendors: dict[str, int] = {}
    for b in boxes.values():
        classes[b["cls"]] = classes.get(b["cls"], 0) + 1
        vendors[b["vendor"]] = vendors.get(b["vendor"], 0) + 1
    out.update(boxes=len(boxes), classes=classes, vendors=vendors,
               bands=sorted({x for b in boxes.values() for x in b["bands"]} - {"?"}),
               ssids=sorted(names, key=lambda n: names[n], reverse=True)[:6],
               last_seen=max(b["last"] for b in boxes.values()))
    return out


def fetch(venue: dict) -> tuple[dict | None, str]:
    """(answer, problem). The answer is None when WiGLE gave none, and `problem` says why ("quota" stops a run)."""
    cred = credentials()
    if not cred:
        return None, "no account (WIGLE_API_NAME and WIGLE_API_TOKEN)"
    if offline():
        return None, "offline"
    r_m = VENUE_RADIUS.get(venue.get("kind", "other"), VENUE_RADIUS["other"]) + PAD_M
    dlat = r_m / 111320.0
    dlon = r_m / (111320.0 * math.cos(math.radians(venue["lat"])))
    since = time.strftime("%Y%m%d", time.localtime(now() - SEEN_SINCE_DAYS * DAY))
    token = base64.b64encode(f"{cred[0]}:{cred[1]}".encode()).decode()
    r = http(API, params={"latrange1": f"{venue['lat'] - dlat:.6f}", "latrange2": f"{venue['lat'] + dlat:.6f}",
                          "longrange1": f"{venue['lon'] - dlon:.6f}", "longrange2": f"{venue['lon'] + dlon:.6f}",
                          "lastupdt": since, "resultsPerPage": 100},
             headers={"Accept": "application/json", "Authorization": f"Basic {token}"}, timeout=30)
    data = r.json() if r.body else None
    message = str((data or {}).get("message") or r.error or "")
    if r.status == 429 or "too many" in message.lower() or "limit" in message.lower():
        return None, "quota"
    if not r.ok or not isinstance(data, dict) or not data.get("success"):
        return None, message[:160] or f"HTTP {r.status}"
    rows = [{k: r.get(k) for k in ROW_KEYS} for r in data.get("results") or []]
    raw = {"at": iso(), "totalResults": data.get("totalResults"), "results": rows}
    write_json(raw_path(venue["id"]), raw)
    return parse(raw, venue), ""


def raw_path(venue_id: str) -> Path:
    return cache_dir() / "wigle" / f"{venue_id}.json"


def rebuild(venues: dict[str, dict]) -> int:
    """Make the answers again from the rows on file, after a change to the name rules. No query."""
    store = dict(load())
    n = 0
    for vid, v in venues.items():
        raw = read_json(raw_path(vid))
        if raw:
            store[vid] = {**parse(raw, v), "at": raw.get("at") or iso()}
            n += 1
    if n:
        write_json(store_path(), store)
    return n


def due(venue: dict, store: dict[str, dict], refresh: bool = False) -> bool:
    entry = store.get(venue["id"])
    at = parse_iso(entry["at"]) if entry and entry.get("at") else None
    return refresh or at is None or now() - at > MAX_AGE_DAYS * DAY


def refresh(venues: list[dict], limit: int, again: bool = False, log: Any = None) -> tuple[int, str]:
    """Ask WiGLE for the first `limit` venues that are due, in the order given. Returns (answers, why it stopped)."""
    store = dict(load())
    done, why = 0, ""
    for v in venues:
        if done >= limit:
            break
        if not due(v, store, again):
            continue
        answer, why = fetch(v)
        if answer is None:
            break
        store[v["id"]] = answer
        write_json(store_path(), store)          # after each answer: a stop in the run loses nothing
        done += 1
        if log:
            log(f"  WiGLE {V.label(v)[:56]}: " + (f"{answer['boxes']} access points with the venue's name "
                                                  f"({', '.join(answer['ssids'])})" if answer["boxes"] else "no network with the venue's name"))
    return done, why


def recent(entry: dict | None, days: float = 365.0) -> bool:
    """The venue's network was on the air in the last `days` days."""
    seen = parse_iso((entry or {}).get("last_seen") or "")
    return bool(entry and entry.get("boxes") and seen and now() - seen <= days * DAY)
