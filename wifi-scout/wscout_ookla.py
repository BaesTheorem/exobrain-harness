"""Measured speeds around a venue, from Ookla's open Speedtest tiles.

Ookla publishes each quarter the mean download, upload and latency of all
Speedtest runs in each zoom-16 map tile (approximately 470 m wide at Kansas
City), for fixed lines and for cellular. The files are Parquet on a public S3
bucket. This lane reads only the row groups for one region, with range
requests through DuckDB, and keeps the rows in a local SQLite file.

What this evidence means:

- "fixed" tests ran on a fixed line, mostly over Wi-Fi, in homes and
  businesses in the tile. It is a measured picture of the lines in the few
  blocks around the venue, not of the venue. A tile where upload is close to
  download has fiber in use. A tile where upload is a tenth of download is
  cable.
- "mobile" tests ran on cellular. That is the fallback when venue Wi-Fi
  fails: the speed of a phone hotspot at that place.
- A mean hides the slow tail, and a tile with 3 tests says little. The model
  weights a tile by its number of tests.

License: Ookla open data, CC BY-NC-SA 4.0. Attribution: Speedtest by Ookla
Global Fixed and Mobile Network Performance Maps.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from wscout_geo import quadkey, quadkey_neighbors, quadkey_xy, tiles_covering
from wscout_net import http
from wscout_paths import cached, now, offline, state_dir

BUCKET = "https://ookla-open-data.s3.amazonaws.com"
REGION_Z = 11        # region pulls are made in zoom-11 cells (approximately 15 km)
QUARTERS = {"fixed": 4, "mobile": 2}   # how many of the newest quarters to keep


def db() -> sqlite3.Connection:
    con = sqlite3.connect(state_dir() / "ookla.sqlite")
    con.execute("""CREATE TABLE IF NOT EXISTS tiles (
        quadkey TEXT, kind TEXT, year INT, quarter INT, d_kbps INT, u_kbps INT, lat_ms INT,
        lat_down_ms INT, lat_up_ms INT, tests INT, devices INT,
        PRIMARY KEY (quadkey, kind, year, quarter))""")
    con.execute("""CREATE TABLE IF NOT EXISTS pulls (
        prefix TEXT, kind TEXT, year INT, quarter INT, at REAL, rows INT,
        PRIMARY KEY (prefix, kind, year, quarter))""")
    return con


def available(kind: str) -> list[tuple[int, int, str]]:
    """[(year, quarter, url)] newest first, from the bucket listing. Cached for 7 days."""

    def fetch() -> list | None:
        r = http(BUCKET + "/", params={"list-type": "2", "prefix": f"parquet/performance/type={kind}/"}, timeout=30)
        if not r.ok:
            return None
        out = []
        for k in re.findall(r"<Key>([^<]+\.parquet)</Key>", r.text):
            m = re.search(r"year=(\d+)/quarter=(\d)", k)
            if m:
                out.append([int(m.group(1)), int(m.group(2)), f"{BUCKET}/{k}"])
        return sorted(out, reverse=True) or None

    return [tuple(x) for x in (cached(f"ookla-files-{kind}", 7, fetch).data or [])]


def region_prefixes(lat: float, lon: float, radius_m: float) -> list[str]:
    return sorted({quadkey_xy(x, y, REGION_Z) for x, y in tiles_covering(lat, lon, radius_m, REGION_Z)})


def pull_region(lat: float, lon: float, radius_m: float = 15000.0, log: Any = None) -> dict[str, int]:
    """Make sure the newest quarters are in the local file for the region. Returns rows added by kind.

    One file read takes from 20 to 90 seconds on a slow link, so this is a
    step of its own and `scan` does not call it without `--pull`.
    """
    added = {"fixed": 0, "mobile": 0}
    if offline():
        return added
    try:
        import duckdb  # a dependency of the bin wrapper, loaded only here
    except ImportError:
        if log:
            log("duckdb is not installed: run through bin/wifi-scout, which supplies it")
        return added
    prefixes = region_prefixes(lat, lon, radius_m)
    con = db()
    for kind, keep in QUARTERS.items():
        for year, quarter, url in available(kind)[:keep]:
            todo = [p for p in prefixes if not con.execute(
                "SELECT 1 FROM pulls WHERE prefix=? AND kind=? AND year=? AND quarter=?", (p, kind, year, quarter)).fetchone()]
            if not todo:
                continue
            if log:
                log(f"ookla: {kind} {year} Q{quarter}: reading {len(todo)} region cell(s)")
            where = " OR ".join(f"(quadkey >= '{p}' AND quadkey < '{p}4')" for p in todo)
            try:
                duck = duckdb.connect()
                duck.execute("INSTALL httpfs; LOAD httpfs; SET http_timeout=120000;")
                rows = duck.execute(
                    "SELECT quadkey, avg_d_kbps, avg_u_kbps, avg_lat_ms, avg_lat_down_ms, avg_lat_up_ms, tests, devices "
                    f"FROM read_parquet('{url}') WHERE {where}").fetchall()
            except Exception as e:  # DuckDB raises many kinds here: an HTTP fault, a timeout, a schema change
                if log:
                    log(f"ookla: {kind} {year} Q{quarter}: no answer ({type(e).__name__}: {str(e)[:120]})")
                continue
            con.executemany("INSERT OR REPLACE INTO tiles VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            [(r[0], kind, year, quarter, *r[1:]) for r in rows])
            # The pull record is written last, so a run that stops here reads the cell again.
            con.executemany("INSERT OR REPLACE INTO pulls VALUES (?,?,?,?,?,?)",
                            [(p, kind, year, quarter, now(), len(rows)) for p in todo])
            con.commit()
            added[kind] += len(rows)
    return added


def _weighted(rows: list[tuple]) -> dict[str, Any] | None:
    """Mean over (d, u, lat, lat_down, lat_up, tests, devices) rows, weighted by tests."""
    tests = sum(r[5] or 0 for r in rows)
    if not tests:
        return None

    def mean(i: int) -> float | None:
        pairs = [(r[i], r[5]) for r in rows if r[i] is not None and r[5]]
        return sum(v * w for v, w in pairs) / sum(w for _, w in pairs) if pairs else None

    d, u = mean(0), mean(1)
    return {"down_mbps": round(d / 1000, 1) if d else None, "up_mbps": round(u / 1000, 1) if u else None,
            "latency_ms": round(mean(2) or 0, 1), "loaded_latency_down_ms": mean(3) and round(mean(3) or 0),
            "tests": tests, "devices": sum(r[6] or 0 for r in rows),
            "up_down_ratio": round(u / d, 2) if d and u else None}


def tile_stats(lat: float, lon: float) -> dict[str, Any]:
    """Speeds for the venue's tile and for the 3 x 3 block of tiles around it, from the local file.

    {"covered": False} means the region was never pulled. A kind with no rows
    in a covered region means that no test ran there, which is a result.
    """
    con = db()
    prefix = quadkey(lat, lon, REGION_Z)
    covered = {k for (k,) in con.execute("SELECT DISTINCT kind FROM pulls WHERE prefix=?", (prefix,))}
    out: dict[str, Any] = {"covered": bool(covered), "quadkey": quadkey(lat, lon)}
    if not covered:
        con.close()
        return out
    cols = "d_kbps, u_kbps, lat_ms, lat_down_ms, lat_up_ms, tests, devices"
    own, ring = quadkey(lat, lon), quadkey_neighbors(lat, lon, ring=1)
    for kind in covered:
        periods = con.execute("SELECT DISTINCT year, quarter FROM pulls WHERE prefix=? AND kind=? ORDER BY 1 DESC, 2 DESC",
                              (prefix, kind)).fetchall()
        rows_own = con.execute(f"SELECT {cols} FROM tiles WHERE kind=? AND quadkey=?", (kind, own)).fetchall()
        marks = ",".join("?" * len(ring))
        rows_ring = con.execute(f"SELECT {cols} FROM tiles WHERE kind=? AND quadkey IN ({marks})", (kind, *ring)).fetchall()
        out[kind] = {"tile": _weighted(rows_own), "area": _weighted(rows_ring),
                     "quarters": [f"{y} Q{q}" for y, q in periods]}
    con.close()
    return out
