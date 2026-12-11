"""Geometry and public geocoders for wifi-scout.

Tile math is the standard Web Mercator scheme. Two services use it with
different keys: Ookla names a zoom-16 tile by its quadkey string, and Apple's
Wi-Fi positioning service names a zoom-13 tile by an integer that interleaves
the bits of the row and the column under a leading 1 bit.
"""

from __future__ import annotations

import math

from wscout_net import get_json
from wscout_paths import cached

EARTH_M = 6371008.8


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_M * math.asin(min(1.0, math.sqrt(a)))


def tile_xy(lat: float, lon: float, z: int) -> tuple[int, int]:
    n = 2 ** z
    lat = max(-85.0511, min(85.0511, lat))
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n)
    return max(0, min(n - 1, x)), max(0, min(n - 1, y))


def tile_bounds(x: int, y: int, z: int) -> tuple[float, float, float, float]:
    """(south, west, north, east) of a tile."""
    n = 2 ** z

    def lat_of(row: int) -> float:
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * row / n))))

    return lat_of(y + 1), x / n * 360.0 - 180.0, lat_of(y), (x + 1) / n * 360.0 - 180.0


def quadkey_xy(x: int, y: int, z: int) -> str:
    out = []
    for i in range(z, 0, -1):
        digit, mask = 0, 1 << (i - 1)
        if x & mask:
            digit += 1
        if y & mask:
            digit += 2
        out.append(str(digit))
    return "".join(out)


def quadkey(lat: float, lon: float, z: int = 16) -> str:
    return quadkey_xy(*tile_xy(lat, lon, z), z)


def quadkey_neighbors(lat: float, lon: float, z: int = 16, ring: int = 1) -> list[str]:
    """Quadkeys of the tile at the point and the `ring` rings of tiles around it."""
    x, y = tile_xy(lat, lon, z)
    n = 2 ** z
    return [quadkey_xy(x + dx, y + dy, z) for dy in range(-ring, ring + 1) for dx in range(-ring, ring + 1)
            if 0 <= x + dx < n and 0 <= y + dy < n]


def apple_tile_key(x: int, y: int, z: int = 13) -> int:
    key = 1 << (2 * z)
    for i in range(z):
        if (x >> i) & 1:
            key += 1 << (2 * i)
        if (y >> i) & 1:
            key += 1 << (2 * i + 1)
    return key


def bbox_around(lat: float, lon: float, radius_m: float) -> tuple[float, float, float, float]:
    """(south, west, north, east) of the square that contains a circle."""
    dlat = math.degrees(radius_m / EARTH_M)
    dlon = dlat / max(0.01, math.cos(math.radians(lat)))
    return lat - dlat, lon - dlon, lat + dlat, lon + dlon


def tiles_covering(lat: float, lon: float, radius_m: float, z: int) -> list[tuple[int, int]]:
    s, w, n, e = bbox_around(lat, lon, radius_m)
    x0, y0 = tile_xy(n, w, z)
    x1, y1 = tile_xy(s, e, z)
    return [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


# ------------------------------------------------------------------ public geocoders

CENSUS = "https://geocoding.geo.census.gov/geocoder"


def census_block(lat: float, lon: float) -> str | None:
    """The 15-digit 2020 census block that contains a point (US Census geocoder, no key)."""
    key = f"censusblock-{lat:.5f}-{lon:.5f}"

    def fetch() -> str | None:
        d = get_json(f"{CENSUS}/geographies/coordinates", timeout=30, params={
            "x": f"{lon:.6f}", "y": f"{lat:.6f}", "benchmark": "Public_AR_Current", "vintage": "Current_Current",
            "layers": "2020 Census Blocks", "format": "json"})
        try:
            return d["result"]["geographies"]["2020 Census Blocks"][0]["GEOID"]
        except (TypeError, KeyError, IndexError):
            return None

    return cached(key, 3650, fetch).data


def geocode(query: str) -> tuple[float, float, str] | None:
    """(lat, lon, label) for a street address (Census) or a place name (Nominatim)."""
    key = "geocode-" + query.lower()

    def fetch() -> list | None:
        d = get_json(f"{CENSUS}/locations/onelineaddress", timeout=30,
                     params={"address": query, "benchmark": "Public_AR_Current", "format": "json"})
        try:
            m = d["result"]["addressMatches"][0]
            return [float(m["coordinates"]["y"]), float(m["coordinates"]["x"]), m["matchedAddress"]]
        except (TypeError, KeyError, IndexError, ValueError):
            pass
        d = get_json("https://nominatim.openstreetmap.org/search", timeout=30,
                     params={"q": query, "format": "jsonv2", "limit": 1, "countrycodes": "us"})
        try:
            return [float(d[0]["lat"]), float(d[0]["lon"]), d[0]["display_name"]]
        except (TypeError, KeyError, IndexError, ValueError):
            return None

    got = cached(key, 365, fetch).data
    return (got[0], got[1], got[2]) if got else None
