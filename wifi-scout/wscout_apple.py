"""Access points near a point, from Apple's Wi-Fi positioning service.

Every iPhone asks this service where it is. The service answers with the
positions of the access points that Apple has on record, and it needs no
account. Two calls are used:

- the tile call returns every access point in a zoom-13 map tile (address and
  position only), and
- the `wloc` call returns, for a list of addresses, the position, the accuracy
  of the position, and the radio channel.

So for a venue the tool gets the addresses of the radios around it, how many
there are, who made them, and which channels they use, with no visit.

Limits that the caller must respect:

- A position is an estimate from phone reports. The error is tens of meters,
  so "this radio is in this shop" is a probability, never a fact.
- The service gives no network names. Which radio belongs to the venue comes
  from distance and from groups of related addresses.
- The answer has no date. A radio that left last month can still be there.

The wire format is protocol buffers. The decoder below reads the few fields
that this tool needs. Field numbers come from the public protocol notes in
github.com/acheong08/apple-corelocation-experiments (this file shares no code
with that project).
"""

from __future__ import annotations

import struct
from typing import Any, Iterator

from wscout_geo import apple_tile_key, haversine_m, tiles_covering
from wscout_net import http
from wscout_oui import normalize
from wscout_paths import cached

TILE_URL = "https://gspe85-ssl.ls.apple.com/wifi_request_tile"
WLOC_URL = "https://gs-loc.apple.com/clls/wloc"
TILE_Z = 13
# The service identifies clients by these strings. They name Apple's own software, not a user.
TILE_HEADERS = {"Accept": "*/*", "Accept-Language": "en-US,en;q=0.9", "X-os-version": "17.5.21F79"}
TILE_UA = "geod/1 CFNetwork/1496.0.7 Darwin/23.5.0"
WLOC_UA = "locationd/2890.16.16 CFNetwork/1496.0.7 Darwin/23.5.0"


# ------------------------------------------------------------------ protocol buffers (wire level)

def _varint(n: int) -> bytes:
    n &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _zigzag(n: int) -> int:
    return (n << 1) ^ (n >> 63)


def _tag(field: int, wire: int) -> bytes:
    return _varint((field << 3) | wire)


def _ld(field: int, payload: bytes) -> bytes:
    return _tag(field, 2) + _varint(len(payload)) + payload


def _signed(v: int) -> int:
    return v - (1 << 64) if v >= (1 << 63) else v


def parse_message(buf: bytes) -> Iterator[tuple[int, int, Any]]:
    """Yield (field, wire type, value) for one message. Stops at the first malformed byte."""
    i, n = 0, len(buf)
    try:
        while i < n:
            key = shift = 0
            while True:
                b = buf[i]
                i += 1
                key |= (b & 0x7F) << shift
                shift += 7
                if not b & 0x80:
                    break
            field, wire = key >> 3, key & 7
            if wire == 0:
                v = shift = 0
                while True:
                    b = buf[i]
                    i += 1
                    v |= (b & 0x7F) << shift
                    shift += 7
                    if not b & 0x80:
                        break
                yield field, wire, v
            elif wire == 1:
                yield field, wire, buf[i:i + 8]
                i += 8
            elif wire == 2:
                ln = shift = 0
                while True:
                    b = buf[i]
                    i += 1
                    ln |= (b & 0x7F) << shift
                    shift += 7
                    if not b & 0x80:
                        break
                if i + ln > n:
                    return
                yield field, wire, buf[i:i + ln]
                i += ln
            elif wire == 5:
                yield field, wire, buf[i:i + 4]
                i += 4
            else:
                return
    except IndexError:
        return


# ------------------------------------------------------------------ the tile call

def decode_tile(body: bytes) -> list[list]:
    """[[bssid, lat, lon], ...] from a tile answer."""
    out: list[list] = []
    for f, w, region in parse_message(body):
        if f != 3 or w != 2:
            continue
        for f2, w2, device in parse_message(region):
            if f2 != 2 or w2 != 2:
                continue
            mac = lat = lon = None
            for f3, w3, v in parse_message(device):
                if f3 == 5 and w3 == 0:
                    mac = v
                elif f3 == 6 and w3 == 2:
                    for f4, w4, c in parse_message(v):
                        if w4 == 5 and len(c) == 4:
                            if f4 == 1:
                                lat = struct.unpack("<i", c)[0] * 1e-7
                            elif f4 == 2:
                                lon = struct.unpack("<i", c)[0] * 1e-7
            if mac and lat is not None and lon is not None:
                bssid = ":".join(f"{(mac >> s) & 0xFF:02x}" for s in range(40, -8, -8))
                out.append([bssid, round(lat, 7), round(lon, 7)])
    return out


def tile(x: int, y: int, refresh: bool = False) -> list[list]:
    """Every access point on record in one zoom-13 tile. Cached for 45 days."""
    key = apple_tile_key(x, y, TILE_Z)

    def fetch() -> list | None:
        r = http(TILE_URL, headers={**TILE_HEADERS, "X-tilekey": str(key)}, ua=TILE_UA, timeout=45)
        # An empty decode is "no answer" and is never stored: a tile with no
        # radio at all is rare, and a stored empty list would hide a decode fault.
        return (decode_tile(r.body) or None) if r.ok else None

    return cached(f"apple-tile-{key}", 45, fetch, refresh=refresh).data or []


# ------------------------------------------------------------------ the wloc call

def encode_wloc(bssids: list[str], max_results: int) -> bytes:
    payload = b"".join(_ld(2, _ld(1, b.encode())) for b in bssids)
    payload += _tag(3, 0) + _varint(_zigzag(0)) + _tag(4, 0) + _varint(_zigzag(max_results))
    payload += _ld(33, _ld(1, b"iPhone OS17.5/21F79") + _ld(2, b"iPhone12,1"))

    def pascal(s: str) -> bytes:
        return struct.pack(">H", len(s)) + s.encode()

    return (struct.pack(">H", 1) + pascal("en-001_001") + pascal("com.apple.locationd") + pascal("18.6.2.22G100")
            + struct.pack(">I", 1) + struct.pack(">I", len(payload)) + payload)


def decode_wloc(body: bytes) -> dict[str, dict]:
    """{bssid: {lat, lon, hacc_m, alt_m, channel}} from a wloc answer. Unknown addresses are left out."""
    out: dict[str, dict] = {}
    for f, w, dev in parse_message(body[10:]):
        if f != 2 or w != 2:
            continue
        bssid, rec = "", {}
        for f2, w2, v in parse_message(dev):
            if f2 == 1 and w2 == 2:
                bssid = normalize(v.decode("ascii", errors="replace"))
            elif f2 == 2 and w2 == 2:
                loc = {f3: _signed(v3) for f3, w3, v3 in parse_message(v) if w3 == 0}
                rec["lat"] = loc.get(1, 0) * 1e-8
                rec["lon"] = loc.get(2, 0) * 1e-8
                rec["hacc_m"] = loc.get(3)
                rec["alt_m"] = loc.get(5)
            elif f2 == 21 and w2 == 0:
                rec["channel"] = v
        # The service marks an address it does not know with latitude -180.
        if bssid and rec.get("lat") is not None and rec["lat"] > -90 and (rec["lat"] or rec["lon"]):
            out[bssid] = rec
    return out


def wloc(bssids: list[str], around: bool = False) -> dict[str, dict]:
    """Details for the given addresses. With `around`, also the approximately 400 radios near the first one."""
    if not bssids:
        return {}
    r = http(WLOC_URL, data=encode_wloc(bssids, 0 if around else -1), ua=WLOC_UA, timeout=45, headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept-Charset": "utf-8", "Accept-Language": "en-us"})
    return decode_wloc(r.body) if r.ok else {}


# ------------------------------------------------------------------ survey

MAX_AROUND = 5    # "around" calls for one survey
WLOC_BATCH = 90   # addresses in one detail call


def survey(lat: float, lon: float, radius_m: float = 100.0, refresh: bool = False) -> dict:
    """Access points on record within `radius_m` of a point, nearest first.

    The service holds two samples, and a test at the downtown library showed
    that they do not overlap: the tile call (152 radios within 100 m, mostly
    the managed fleets of large buildings) and the "around" call (a pool of
    approximately 400 radios for an area, mostly small routers and gateways).
    Twelve seeds in one block returned the same pool, plus the seed. So the
    survey joins the tile radios with the pools of a small number of seeds.
    The result is a sample. Every count from it is "at least".

    Result: {"aps": [{bssid, lat, lon, dist_m, src, channel?, hacc_m?, alt_m?}], "tile_n": n, "around_n": n,
    "calls": n, "at": epoch, "stale": bool}. "calls" 0 means the service gave no answer, not "no radios here".
    """
    key = f"apple-survey3-{lat:.5f}-{lon:.5f}-{int(radius_m)}"

    def fetch() -> dict | None:
        wide = []
        for x, y in tiles_covering(lat, lon, 600.0, TILE_Z):
            wide.extend(tile(x, y, refresh=refresh))
        if not wide:
            return None
        seen: dict[str, dict] = {}
        calls = 0
        # 1. Tile radios inside the circle, with channel and accuracy from the detail call.
        tile_near = [a for a in wide if haversine_m(lat, lon, a[1], a[2]) <= radius_m]
        ids = [a[0] for a in tile_near]
        details: dict[str, dict] = {}
        for i in range(0, len(ids), WLOC_BATCH):
            details.update(wloc(ids[i:i + WLOC_BATCH]))
            calls += 1
        for bssid, alat, alon in tile_near:
            rec = dict(details.get(bssid) or {})
            rec.update(lat=alat, lon=alon, src="tile")
            seen[bssid] = rec
        # 2. The area pools. Seeds: the tile radio nearest to the venue, then pool radios nearest to it.
        used: set[str] = set()
        seed = min(wide, key=lambda a: haversine_m(lat, lon, a[1], a[2]))[0]
        for _ in range(MAX_AROUND):
            got = wloc([seed], around=True)
            calls += 1
            used.add(seed)
            new_near = 0
            for bssid, rec in got.items():
                if bssid not in seen:
                    rec["src"] = "pool"
                    seen[bssid] = rec
                    if haversine_m(lat, lon, rec["lat"], rec["lon"]) <= radius_m:
                        new_near += 1
            if not got or new_near < 10:
                break
            pool = [(haversine_m(lat, lon, v["lat"], v["lon"]), b) for b, v in seen.items()
                    if b not in used and v.get("src") == "pool"]
            if not pool:
                break
            seed = min(pool)[1]
        near = []
        for bssid, v in seen.items():
            d = haversine_m(lat, lon, v["lat"], v["lon"])
            if d <= radius_m:
                near.append({"bssid": bssid, "lat": round(v["lat"], 7), "lon": round(v["lon"], 7), "dist_m": round(d, 1),
                             "src": v.get("src", "pool"),
                             **{k: v[k] for k in ("channel", "hacc_m", "alt_m") if v.get(k) is not None}})
        near.sort(key=lambda a: a["dist_m"])
        return {"aps": near, "calls": calls, "tile_n": sum(1 for a in near if a["src"] == "tile"),
                "around_n": sum(1 for a in near if a["src"] == "pool")}

    c = cached(key, 45, fetch, refresh=refresh)
    out: dict[str, Any] = dict(c.data or {"aps": [], "calls": 0, "tile_n": 0, "around_n": 0})
    out["at"], out["stale"] = c.at, c.stale
    return out
