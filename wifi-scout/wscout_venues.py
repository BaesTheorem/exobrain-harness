"""The venue list: places where a person can sit with a laptop.

Venues come from three sources. `discover` reads OpenStreetMap through the
Overpass API (cafes, libraries, coworking spaces, bookstores, hotels, and food
places that carry an `internet_access` tag). `discover_overture` reads the
Overture Maps places files, an open dataset that knows many businesses that
OpenStreetMap does not have, and marks the closed ones. `add` puts one venue
in by name and address. One place from two sources becomes one venue.

Privacy: the search center is a public landmark from the configuration, never
the home of the user. The distance from home is calculated on this computer
from two keys in the harness `.env` file, and those values go nowhere.

State: `venues.json` ({id: venue}) and `config.json` in the state directory.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import math
import os
import re
import time
import unicodedata
from typing import Any

from wscout_geo import geocode, haversine_m
from wscout_net import http
from wscout_paths import HARNESS, cached, iso, offline, read_json, slug, state_dir, write_json

KINDS = ("cafe", "library", "coworking", "bookstore", "hotel", "other")
DEFAULT_CONFIG: dict[str, Any] = {
    "center": [39.0849, -94.5857],
    "center_name": "Union Station, Kansas City",
    "radius_m": 9000,
    "states": ["MO", "KS"],
    "subreddits": ["kansascity"],
    "laptopfriendly_city": "kansas-city",
    "need": {"down": 25, "up": 5},
}
OVERPASS = ("https://overpass-api.de/api/interpreter",
            "https://overpass.openstreetmap.fr/api/interpreter",
            "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
            "https://overpass.private.coffee/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter")
RETRY_WAITS = (0.0, 10.0, 30.0)   # the public servers answer "at capacity" for short periods
KEEP_TAGS = ("internet_access", "opening_hours", "brand", "operator", "power_supply", "socket")
SAME_PLACE_M = 60.0
SAME_ADDRESS_M = 250.0
LOCATION = frozenset("""downtown midtown uptown plaza westport crossroads waldo brookside north south east west northeast
northwest southeast southwest country club convention center centre crown river market union station airport district
power light main broadway grand street avenue boulevard""".split())
DOUBT_M = 30.0           # two names of one kind this close, at one street number: one of them can be closed
OVERTURE_BUCKET = "overturemaps-us-west-2"
OVERTURE_KINDS = {"coffee_shop": "cafe", "cafe": "cafe", "coffee_roastery": "cafe", "tea_room": "cafe", "library": "library",
                  "coworking_space": "coworking", "bookstore": "bookstore", "academic_bookstore": "bookstore", "hotel": "hotel"}
OVERTURE_MIN_CONFIDENCE = 0.6
NOT_A_VENUE = re.compile(r"\blittle free library\b|\belementary\b|\b(?:middle|high) school\b|\bschool district\b", re.I)
GENERIC = frozenset("""coffee cafe caffe co company roasters roasting roastery coffeehouse house espresso bar the kc
kansas city and bakery tea shop books bookstore booksellers library branch public hotel inn suites by of at llc inc
restaurant kitchen grill pub brewing brewery lounge""".split())


def config() -> dict[str, Any]:
    return {**DEFAULT_CONFIG, **(read_json(state_dir() / "config.json", {}) or {})}


def set_config(**changes: Any) -> dict[str, Any]:
    stored = read_json(state_dir() / "config.json", {}) or {}
    stored.update(changes)
    write_json(state_dir() / "config.json", stored)
    return config()


def home() -> tuple[float, float] | None:
    """The home point, for a distance that is calculated on this computer only."""
    raw = os.environ.get("WIFI_SCOUT_HOME")
    if raw:
        try:
            a, b = raw.split(",")
            return float(a), float(b)
        except ValueError:
            return None
    vals: dict[str, str] = {}
    try:
        for line in (HARNESS / ".env").read_text().splitlines():
            m = re.match(r"\s*(?:export\s+)?(MYKCMO_HOME_LAT|MYKCMO_HOME_LON|HOME_LAT|HOME_LON)\s*=\s*['\"]?([-0-9.]+)", line)
            if m:
                vals[m.group(1)] = m.group(2)
    except OSError:
        return None
    for a, b in (("MYKCMO_HOME_LAT", "MYKCMO_HOME_LON"), ("HOME_LAT", "HOME_LON")):
        if a in vals and b in vals:
            try:
                return float(vals[a]), float(vals[b])
            except ValueError:
                continue
    return None


def load() -> dict[str, dict]:
    """The venue list, without the entries that the place sources file as a library or a cafe by mistake."""
    data = read_json(state_dir() / "venues.json", {}) or {}
    return {k: v for k, v in data.items() if v.get("source") == "manual" or not NOT_A_VENUE.search(v.get("name", ""))}


def save(venues: dict[str, dict]) -> None:
    write_json(state_dir() / "venues.json", venues)


def venue_id(name: str, lat: float, lon: float) -> str:
    h = hashlib.sha1(f"{lat:.4f},{lon:.4f}".encode()).hexdigest()[:4]
    return f"{slug(name)[:40]}-{h}"


def kind_of(tags: dict[str, str]) -> str:
    amenity, shop = tags.get("amenity", ""), tags.get("shop", "")
    if amenity == "library":
        return "library"
    if amenity == "coworking_space" or tags.get("office") == "coworking":
        return "coworking"
    if amenity == "cafe" or shop == "coffee":
        return "cafe"
    if shop == "books":
        return "bookstore"
    if tags.get("tourism") == "hotel":
        return "hotel"
    return "other"


def overpass_query(lat: float, lon: float, radius_m: float) -> str:
    a = f"(around:{radius_m:.0f},{lat:.5f},{lon:.5f})"
    return (
        "[out:json][timeout:120];("
        f'nwr["amenity"~"^(cafe|library|coworking_space)$"]{a};'
        f'nwr["office"="coworking"]{a};'
        f'nwr["shop"~"^(books|coffee)$"]{a};'
        f'nwr["tourism"="hotel"]{a};'
        f'nwr["amenity"~"^(restaurant|fast_food|bar|pub|food_court|community_centre)$"]["internet_access"~"^(wlan|yes)$"]{a};'
        ");out center tags;"
    )


def parse_overpass(data: dict) -> list[dict]:
    """Venue records from an Overpass reply. An element with no name or no position is dropped."""
    out = []
    for el in data.get("elements", []):
        tags = el.get("tags") or {}
        name = (tags.get("name") or "").strip()
        lat = el.get("lat", (el.get("center") or {}).get("lat"))
        lon = el.get("lon", (el.get("center") or {}).get("lon"))
        if not name or lat is None or lon is None or tags.get("access") == "private":
            continue
        addr = " ".join(x for x in (tags.get("addr:housenumber"), tags.get("addr:street")) if x)
        out.append({
            "id": venue_id(name, lat, lon), "name": name, "kind": kind_of(tags),
            "lat": round(float(lat), 6), "lon": round(float(lon), 6),
            "address": addr, "city": tags.get("addr:city", ""),
            "website": tags.get("website") or tags.get("contact:website") or "",
            "brand": tags.get("brand", ""),
            "osm": f"{el.get('type')}/{el.get('id')}",
            "tags": {k: v for k, v in tags.items() if k.split(":")[0] in KEEP_TAGS},
            "source": "osm",
        })
    return out


def _plain(name: str) -> str:
    """Lower case, no accents, no apostrophes: "Café Corazón" and "Cafe Corazon" are one name."""
    flat = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"['`]", "", flat.lower())


def _name_words(name: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", _plain(name)) if t and t not in GENERIC]


def core_tokens(name: str) -> set[str]:
    """The words of a name that are not generic ("coffee", "cafe", "the")."""
    return set(_name_words(name))


def _shared_word(a: dict, b: dict) -> bool:
    """The two names share a word that is not a district: two hotels "Downtown" are two hotels."""
    return bool((core_tokens(a["name"]) & core_tokens(b["name"])) - LOCATION)


def same_name(a: str, b: str) -> bool:
    """Two names are one name: a shared word that is not a district, the same words joined, or the same text."""
    ca, cb = core_tokens(a), core_tokens(b)
    joined = "".join(_name_words(a))                         # "Hi Hat" and "Hihat" are one name
    return bool((ca & cb) - LOCATION) or (bool(joined) and joined == "".join(_name_words(b))) \
        or (not ca and not cb and slug(a) == slug(b))


def name_within(a: str, b: str) -> bool:
    """The shorter name is in the longer name. This is only for two records at one position.

    "Grand Coffee Company" is in "Grand Coffee + Smoothies - Crown Center" (a district word counts here), and
    "Chez Elle" is in "Chezelle Creperie". When a name has only generic words, each word counts: "Hotel Kansas City"
    is in "Hotel Kansas City - The Unbound Collection by Hyatt".
    """
    ca, cb = core_tokens(a), core_tokens(b)
    if ca and cb:
        small, big = (ca, cb) if len(ca) <= len(cb) else (cb, ca)
        short, long_name = sorted(("".join(_name_words(a)), "".join(_name_words(b))), key=len)
        return small <= big or (len(short) >= 5 and long_name.startswith(short))
    wa, wb = (set(re.split(r"[^a-z0-9]+", _plain(n))) - {"", "the", "a", "an"} for n in (a, b))
    small, big = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    return bool(small) and small <= big


def name_elsewhere(a: str, b: str) -> bool:
    """The two names are one name with no help from the position: the same words that are not generic, or two or more
    such words of the shorter name that are all in the longer name. One shared word is not sufficient."""
    ca, cb = core_tokens(a), core_tokens(b)
    small, big = (ca, cb) if len(ca) <= len(cb) else (cb, ca)
    return bool(small) and (small == big or (len(small) >= 2 and small <= big))


def address_key(address: str) -> tuple[str, str] | None:
    """(street number, first word of the street name) of an address. A direction before the street name does not count."""
    m = re.match(r"\s*(\d+)\s+(?:(?:[nsew]|north|south|east|west)\.?\s+)?(\w+)", address.lower())
    return (m.group(1), m.group(2)) if m else None


def _address_key(v: dict) -> tuple[str, str] | None:
    return address_key(v.get("address") or "")


def same_place(a: dict, b: dict) -> bool:
    """Two records are one venue: close together with a shared name word, or the same street address."""
    d = haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])
    if d > SAME_ADDRESS_M:
        return False
    shared = same_name(a["name"], b["name"])
    if d <= SAME_PLACE_M:
        return shared or (a.get("kind") == b.get("kind") == "library")
    ka, kb = _address_key(a), _address_key(b)
    return shared and ka is not None and ka == kb


def merge(existing: dict[str, dict], found: list[dict]) -> tuple[dict[str, dict], int]:
    """Put discovered venues into the list. Returns (venues, how many are new).

    A venue that is already in the list keeps its id and its first record. A
    second record of the same place only fills fields that are empty.
    """
    venues = dict(existing)
    refs = {v[src]: k for k, v in venues.items() for src in ("osm", "overture") if v.get(src)}
    new = 0
    for f in found:
        src = f["source"]
        key = refs.get(f.get(src, ""))
        if key is None:
            key = next((k for k, v in venues.items() if same_place(v, f)), None)
        if key is None:
            f["added"] = iso()
            venues[f["id"]] = f
            new += 1
            key = f["id"]
        else:
            _fill(venues[key], f)
        if f.get(src):
            refs[f[src]] = key
    return dedupe(venues), new


def _fill(old: dict, f: dict) -> None:
    """Put the fields of a second record of a place into the first record, where the first has none."""
    for field in ("address", "city", "website", "brand", "osm", "overture"):
        if not old.get(field) and f.get(field):
            old[field] = f[field]
    old["tags"] = {**f.get("tags", {}), **old.get("tags", {})}


def dedupe(venues: dict[str, dict]) -> dict[str, dict]:
    """One venue for each place. A later record of a place that the list already has goes into the earlier one."""
    out: dict[str, dict] = {}
    for key, v in venues.items():
        first = next((k for k, o in out.items() if same_place(o, v)), None)
        if first is None:
            out[key] = v
        else:
            _fill(out[first], v)
    return out


def doubts(venues: dict[str, dict]) -> dict[str, dict]:
    """Venues that can be closed: the list has a different name of the same kind at the same address.

    {id: {"level", "other", "other_id"}}. "replaced": one source has this name and two sources have the other name,
    so this one is probably the tenant before. "shared": one source for each name, so the list cannot say which is
    open.
    A hotel and a library keep their address for decades and are not examined. A venue that the user added is not
    examined. A venue that the user recorded as closed puts no doubt on the other name at its address.
    """
    out: dict[str, dict] = {}
    items = [v for v in venues.values()
             if v.get("kind") not in ("hotel", "library") and v.get("source") != "manual" and not v.get("closed")]
    for i, a in enumerate(items):
        for b in items[i + 1:]:
            if a["kind"] != b["kind"] or _shared_word(a, b):
                continue
            d = haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])
            ka, kb = _address_key(a), _address_key(b)
            if d > DOUBT_M or not (ka == kb if ka and kb else d <= DOUBT_M / 2):
                continue
            sa, sb = (sum(1 for src in ("osm", "overture") if v.get(src)) for v in (a, b))
            if sa == 1 and sb == 2:
                out[a["id"]] = {"level": "replaced", "other": b["name"], "other_id": b["id"]}
            elif sb == 1 and sa == 2:
                out[b["id"]] = {"level": "replaced", "other": a["name"], "other_id": a["id"]}
            elif sa == 1 and sb == 1:
                out.setdefault(a["id"], {"level": "shared", "other": b["name"], "other_id": b["id"]})
                out.setdefault(b["id"], {"level": "shared", "other": a["name"], "other_id": a["id"]})
    return out


def discover(lat: float, lon: float, radius_m: float) -> tuple[list[dict] | None, str]:
    """(venues, endpoint) from OpenStreetMap. (None, reasons) when no mirror gives valid JSON."""
    query = overpass_query(lat, lon, radius_m)
    why: list[str] = []
    for wait in RETRY_WAITS:
        if offline():
            return None, "offline"
        time.sleep(wait)
        for url in OVERPASS:
            host = url.split("/")[2]
            r = http(url, data={"data": query}, timeout=150)
            if not r.ok:
                why.append(f"{host}: {r.error or r.status}")
                continue
            try:
                data = json.loads(r.body)
            except ValueError:
                why.append(f"{host}: the reply is not JSON")
                continue
            if isinstance(data, dict) and isinstance(data.get("elements"), list):
                return parse_overpass(data), url
            why.append(f"{host}: the reply has no elements")
    return None, ", ".join(dict.fromkeys(why))


def overture_release() -> str | None:
    """The name of the newest Overture Maps release."""

    def fetch() -> str | None:
        r = http(f"https://{OVERTURE_BUCKET}.s3.amazonaws.com/", params={"list-type": "2", "prefix": "release/", "delimiter": "/"},
                 timeout=30)
        names = re.findall(r"<Prefix>release/([^<]+)/</Prefix>", r.text) if r.ok else []
        return sorted(names)[-1] if names else None

    return cached("overture-release", 14, fetch).data


def parse_overture(rows: list[tuple], lat: float, lon: float, radius_m: float) -> list[dict]:
    """Venue records from Overture rows (see the SELECT in discover_overture). Closed and doubtful places are dropped."""
    out = []
    for oid, name, basic, primary, status, brand, conf, site, addr, city, x, y in rows:
        kind = OVERTURE_KINDS.get(primary or "") or OVERTURE_KINDS.get(basic or "")
        if not name or not kind or status == "permanently_closed" or (conf or 0) < OVERTURE_MIN_CONFIDENCE:
            continue
        if haversine_m(lat, lon, y, x) > radius_m:
            continue
        site = (site or "").strip()
        if site and "//" not in site:
            site = "https://" + site
        out.append({"id": venue_id(name, y, x), "name": name.strip(), "kind": kind, "lat": round(float(y), 6),
                    "lon": round(float(x), 6), "address": (addr or "").strip(), "city": city or "", "website": site,
                    "brand": brand or "", "osm": "", "overture": oid, "tags": {}, "source": "overture"})
    return out


def discover_overture(lat: float, lon: float, radius_m: float) -> tuple[list[dict] | None, str]:
    """(venues, release) from the Overture Maps places files. Needs the duckdb module. (None, reason) on failure.

    The files are 12 GB. DuckDB reads only the row groups whose bounding box
    meets the search box, which is approximately 80 s of range requests.
    """
    if offline():
        return None, "offline"
    release = overture_release()
    if not release:
        return None, "no release listing"
    try:
        import duckdb
    except ImportError:
        return None, "the duckdb module is not installed (run through bin/wifi-scout)"
    dlat = radius_m / 111_320.0
    dlon = radius_m / (111_320.0 * math.cos(math.radians(lat)))
    kinds = ", ".join(f"'{k}'" for k in OVERTURE_KINDS)
    con = duckdb.connect()
    try:
        con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
        rows = con.execute(
            f"""SELECT id, names.primary, basic_category, taxonomy.primary, operating_status, brand.names.primary, confidence,
                       websites[1], addresses[1].freeform, addresses[1].locality, bbox.xmin, bbox.ymin
                FROM read_parquet('s3://{OVERTURE_BUCKET}/release/{release}/theme=places/type=place/*')
                WHERE bbox.xmin BETWEEN ? AND ? AND bbox.ymin BETWEEN ? AND ?
                  AND (basic_category IN ({kinds}) OR taxonomy.primary IN ({kinds}))""",
            [lon - dlon, lon + dlon, lat - dlat, lat + dlat]).fetchall()
    except duckdb.Error as e:
        return None, f"{type(e).__name__}: {str(e)[:160]}"
    finally:
        con.close()
    return parse_overture(rows, lat, lon, radius_m), release


def add_manual(name: str, address: str, kind: str = "cafe", website: str = "") -> dict | None:
    """Add one venue by hand. When the list already has the place (same_place), return that record and add nothing."""
    hit = geocode(address)
    if not hit:
        return None
    lat, lon, matched = hit
    v = {"id": venue_id(name, lat, lon), "name": name, "kind": kind if kind in KINDS else "other",
         "lat": round(lat, 6), "lon": round(lon, 6), "address": matched, "city": "", "website": website,
         "brand": "", "osm": "", "tags": {}, "source": "manual", "added": iso()}
    venues = load()
    known = next((o for o in venues.values() if same_place(o, v)), None)
    if known is not None:
        return {**known, "existing": True}
    venues[v["id"]] = v
    save(venues)
    return v


def set_closed(venue_id: str, how: str | None) -> dict | None:
    """Record that a venue is closed, with how you know it (a news page, a visit). `how=None` removes the record.

    The record stays in the venue list, so a later `discover` and a later place search do not change it.
    """
    path = state_dir() / "venues.json"
    venues = read_json(path, {}) or {}
    v = venues.get(venue_id)
    if v is None:
        return None
    if how is None:
        v.pop("closed", None)
    else:
        v["closed"] = {"at": iso(), "how": how}
    write_json(path, venues)
    return v


def find(query: str, venues: dict[str, dict]) -> list[dict]:
    """Venues that match a query: the exact id, then all the words of the query, then near names."""
    if query.strip().lower() in venues:
        return [venues[query.strip().lower()]]
    # Accents fold away on both sides, so "Cafe Corazon" finds "Café Corazón".
    q = _plain(query.strip())
    words = [w for w in re.split(r"[^a-z0-9]+", q) if w]
    hits = []
    for v in venues.values():
        hay = re.sub(r"[^a-z0-9]+", " ", _plain(f"{v['name']} {v.get('address', '')} {v['id']} {v['kind']}"))
        if words and all(w in hay for w in words):
            hits.append(v)
    if hits:
        return sorted(hits, key=lambda v: (len(v["name"]), v["id"]))
    # Branches of a chain share a name, so the near-name match keeps every venue with that name.
    names: dict[str, list[dict]] = {}
    for v in venues.values():
        names.setdefault(_plain(v["name"]), []).append(v)
    return [v for n in difflib.get_close_matches(q, list(names), n=5, cutoff=0.6) for v in names[n]]


def label(v: dict) -> str:
    """A name that separates the branches of a chain."""
    return f"{v['name']} ({v['address']})" if v.get("address") else v["name"]
