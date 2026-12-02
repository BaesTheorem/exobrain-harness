#!/usr/bin/env python3
"""Every job posting within N miles of home, any title, with a measured distance.

The other lanes in this folder look for one kind of work across a whole metro.
This script answers a different question: which postings have a work site
inside a circle around the home point, whatever the title. A job board's own
"within N miles" filter cannot answer it, because the board measures from a ZIP
or city centroid, and because a wide search returns a sample (see below).

Stages. Each one caches under state/nearby/ (gitignored: the distances reveal
the home point), so a later stage can run again without a new download.

    geo         ZIP polygons -> class of each ZIP against the circle (in / partial / out)
    indeed      one sweep per ZIP at radius 0, then a city sweep for postings with no ZIP,
                then the employer names of the street rows in the rest of each city (far)
    craigslist  each job category around the home ZIP, with the map pin of each post
    ats         the open dataset of employer applicant systems, rows that name a swept city
    boards      the Workday boards in state/nearby/boards.json (an employer that the other
                sources do not carry)
    report      nearby_report.py: distance, work model, exclusions, groups -> CSV + Markdown

Facts measured 2026-12-02 that shape the script:

  * Indeed's app GraphQL API (apis.indeed.com/graphql, the data path JobSpy uses)
    returns `latitude`, `longitude`, `postalCode`, `streetAddress` and an
    `occupations` taxonomy for each posting. JobSpy asks for city and state only.
  * A wide search is a SAMPLE. An untitled 4-mile search returned 818 rows.
    One ZIP inside that circle, at radius 0, returned 657, and ten keyword
    searches over the same circle added 2,540 keys the untitled search never
    showed. A ZIP cell at radius 0 is near complete: the full-time and part-time
    sub-searches of the 657-row cell added 1 key. So the sweep is one cell per
    ZIP. Each cell is swept one time whole and one time in windows of posting
    age, and the two results are merged (the windows added 111 rows to a
    930-row cell). Eight keyword searches of the largest cell returned 573 rows,
    and 2 were not in the sweep.
  * Craigslist returns 360 posts for a search and has no second page, so the
    stage sends one request for each job category.
  * Indeed does not hold each employer. See nearby_report.py for the measured gaps.
  * Introspection is off. The filter fields come from the API's own error text:
    attributes, companySectors, location.city, normalizedTitle, occupations and
    others. `date` takes `start` and `end` as hours ("72h"), oldest bound first.
  * `jobData(jobKeys: [...])` returns full records by key. `jobSearch` with a
    `jobKey` filter returns nothing.
  * The app key and headers are JobSpy's (MIT). They are read from JobSpy's
    source at run time and cached in state/, never stored in this repo.
  * A posting with no street address carries its ZIP centroid, and one with no
    ZIP carries the city centroid. Thus latitude and longitude are a real
    position only when `streetAddress` is present. The other rows are classed
    by ZIP polygon, and a row that no rule can place is reported as unresolved.

Privacy: the home point is read from the harness `.env` (HOME_LAT / HOME_LON,
or the MYKCMO_HOME_* pair) and is used for arithmetic on this machine only. The
requests carry ZIP codes, city names, employer names and job addresses, never
the home address or its coordinates.

Usage:
    python3 nearby.py all --miles 3      # each stage, into state/nearby/<today>/
    python3 nearby.py report             # the report again, from the files on disk
    python3 nearby.py indeed --run 2026-12-02    # one stage, for a named run folder
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import gzip
import json
import math
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV_PATH = HERE.parent / ".env"
STATE = HERE / "state" / "nearby"
GEO = STATE / "geo"
ZCTA_URL = ("https://raw.githubusercontent.com/OpenDataDE/State-zip-code-GeoJSON/"
            "master/{slug}_zip_codes_geo.min.json")
JOBSPY_CONSTANTS = ("https://raw.githubusercontent.com/speedyapply/JobSpy/main/"
                    "jobspy/indeed/constant.py")
API = "https://apis.indeed.com/graphql"
ATS_DATA = "https://riley-dorrington.github.io/job-board-data/data/chunks/"
EARTH_MI = 3958.7613
SPLIT_AT = 500          # a cell this large is swept again by posting age
PAUSE = 0.35            # seconds between API calls
AGE_EDGES: list[int | None] = [0, 24, 72, 168, 336, 720, 1440, 2880, 8760, 26280, None]

FULL = """key title normalizedTitle sourceEmployerName dateOnIndeed datePublished expired isRepost refNum url
  description { text }
  location { city admin1Code postalCode streetAddress fullAddress latitude longitude }
  compensation {
    baseSalary { unitOfWork range { ... on Range { min max } ... on AtLeast { min } ... on AtMost { max } ... on Exactly { value } } }
    estimated { baseSalary { unitOfWork range { ... on Range { min max } ... on AtLeast { min } ... on AtMost { max } ... on Exactly { value } } } }
  }
  attributes { key label }
  occupations { key label }
  source { name }
  employer { key name relativeCompanyPageUrl
    dossier { employerDetails { addresses industry employeesLocalizedLabel } links { corporateWebsite } } }
  recruit { viewJobUrl }"""
LIGHT = "key dateOnIndeed location { city admin1Code postalCode streetAddress latitude longitude }"
SITE = "key sourceEmployerName employer { name } location { city admin1Code postalCode streetAddress latitude longitude }"


# ---------------------------------------------------------------- config

def env(key: str) -> str | None:
    """A value from the harness .env. Quotes are removed."""
    if not ENV_PATH.exists():
        return None
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip().removeprefix("export ").strip() == key:
            return v.strip().strip('"').strip("'")
    return None


def home() -> tuple[float, float]:
    lat = env("HOME_LAT") or env("MYKCMO_HOME_LAT")
    lon = env("HOME_LON") or env("MYKCMO_HOME_LON")
    if not lat or not lon:
        sys.exit("No home point. Put HOME_LAT and HOME_LON in the harness .env.")
    return float(lat), float(lon)


def progress(current: int, total: int, detail: str) -> None:
    """Draw a bar in the MIST Console when its tool is on PATH. Silent elsewhere."""
    tool = shutil.which("mist-progress")
    if not tool:
        return
    verb = "done" if current >= total else "set"
    subprocess.run([tool, verb, "--id", "nearby", "--label", "Nearby jobs", "--current", str(current),
                    "--total", str(total), "--detail", detail], check=False, capture_output=True)


# ---------------------------------------------------------------- geometry

def miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in statute miles."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_MI * math.asin(math.sqrt(a))


def _xy(lat: float, lon: float, lat0: float, lon0: float) -> tuple[float, float]:
    """Miles east and north of the home point. Flat-earth error is under 0.1% at this scale."""
    return (math.radians(lon - lon0) * math.cos(math.radians(lat0)) * EARTH_MI,
            math.radians(lat - lat0) * EARTH_MI)


def _segment_distance(ax: float, ay: float, bx: float, by: float) -> float:
    """Distance from the origin to the segment a-b."""
    dx, dy = bx - ax, by - ay
    span = dx * dx + dy * dy
    t = 0.0 if span == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / span))
    return math.hypot(ax + t * dx, ay + t * dy)


def _origin_inside(ring: list[tuple[float, float]]) -> bool:
    inside = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1], strict=True):
        if (ay > 0) != (by > 0) and ax + (0 - ay) * (bx - ax) / (by - ay) > 0:
            inside = not inside
    return inside


def polygon_reach(geometry: dict, lat0: float, lon0: float) -> tuple[float, float]:
    """(nearest, farthest) distance in miles from the home point to a GeoJSON polygon."""
    polys = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    nearest, farthest = math.inf, 0.0
    for poly in polys:
        rings = [[_xy(lat, lon, lat0, lon0) for lon, lat, *_ in ring] for ring in poly]
        outer, holes = rings[0], rings[1:]
        farthest = max(farthest, max(math.hypot(x, y) for x, y in outer))
        edge = min(_segment_distance(ax, ay, bx, by)
                   for ring in rings
                   for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1], strict=True))
        if _origin_inside(outer) and not any(_origin_inside(h) for h in holes):
            edge = 0.0
        nearest = min(nearest, edge)
    return nearest, farthest


def fetch(url: str, timeout: int = 180, agent: str = "exobrain-harness/1.0") -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": agent})
    return urllib.request.urlopen(req, timeout=timeout).read()


def stage_geo(radius: float, slugs: list[str]) -> dict:
    """Class every ZIP polygon of the given states against the circle."""
    GEO.mkdir(parents=True, exist_ok=True)
    lat0, lon0 = home()
    zips: dict[str, dict] = {}
    for slug in slugs:
        path = GEO / f"{slug}.json"
        if not path.exists():
            print(f"download {slug} ZIP polygons")
            path.write_bytes(fetch(ZCTA_URL.format(slug=slug)))
        for feat in json.loads(path.read_text())["features"]:
            props = feat["properties"]
            clat, clon = float(props["INTPTLAT10"]), float(props["INTPTLON10"])
            if miles(lat0, lon0, clat, clon) > radius + 40:
                continue  # far away: skip the polygon arithmetic
            near, far = polygon_reach(feat["geometry"], lat0, lon0)
            cls = "in" if far <= radius else "partial" if near <= radius else "out"
            zips[props["ZCTA5CE10"]] = {"class": cls, "near": round(near, 3), "far": round(far, 3),
                                        "centroid": [clat, clon]}
    out = {"radius": radius, "made": dt.date.today().isoformat(), "zips": zips}
    (GEO / "zip-classes.json").write_text(json.dumps(out, indent=1, sort_keys=True))
    cells = {z: v for z, v in zips.items() if v["class"] != "out"}
    print(f"radius {radius} mi: {sum(v['class'] == 'in' for v in cells.values())} ZIPs inside, "
          f"{sum(v['class'] == 'partial' for v in cells.values())} partly inside")
    for z, v in sorted(cells.items(), key=lambda kv: kv[1]["near"]):
        print(f"  {z}  {v['class']:<7}  nearest {v['near']:.2f} mi  farthest {v['far']:.2f} mi")
    return out


def zip_classes() -> dict:
    path = GEO / "zip-classes.json"
    if not path.exists():
        sys.exit("Run the geo stage first: python3 nearby.py geo --miles 3")
    return json.loads(path.read_text())


# ---------------------------------------------------------------- Indeed

def indeed_headers() -> dict[str, str]:
    """JobSpy's app headers, read from its source and cached. Not stored in this repo."""
    cache = STATE / "indeed-headers.json"
    if cache.exists() and time.time() - cache.stat().st_mtime < 7 * 86400:
        return json.loads(cache.read_text())
    tree = ast.parse(fetch(JOBSPY_CONSTANTS, 30).decode())
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "headers":
            headers = ast.literal_eval(node.value)
            headers |= {"indeed-co": "US", "indeed-locale": "en-US"}
            STATE.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(headers))
            return headers
    sys.exit("JobSpy's Indeed constants no longer define `headers`. Read its source again.")


class Indeed:
    def __init__(self) -> None:
        self.headers = indeed_headers()
        self.calls = 0

    def gql(self, query: str) -> dict:
        body = json.dumps({"query": query}).encode()
        data: dict = {}
        for attempt in range(4):
            self.calls += 1
            time.sleep(PAUSE)
            try:
                req = urllib.request.Request(API, data=body, headers=self.headers)
                data = json.loads(urllib.request.urlopen(req, timeout=45).read())
            except urllib.error.HTTPError as e:
                if e.code == 400:
                    raise RuntimeError(f"query rejected: {e.read().decode()[:300]}") from e
                data = {"errors": [{"message": f"HTTP {e.code}"}]}
            except OSError as e:
                data = {"errors": [{"message": str(e)[:120]}]}
            if data.get("data"):
                return data["data"]
            if attempt == 3:
                raise RuntimeError(f"Indeed API: {json.dumps(data.get('errors'))[:300]}")
            time.sleep(3 * (attempt + 1))
        return {}

    def pages(self, where: str, fields: str, older: int | None = None, newer: int | None = None,
              what: str = "") -> list[dict]:
        """Every row of one query at radius 0. `older` and `newer` are hours before now."""
        filters = ""
        keyword = f"what: {json.dumps(what)}" if what else ""
        if older is not None or newer:
            bounds = ['field: "dateOnIndeed"']
            if older is not None:
                bounds.append(f'start: "{older}h"')
            if newer:
                bounds.append(f'end: "{newer}h"')
            filters = "filters: [{ date: { " + ", ".join(bounds) + " } }]"
        rows: dict[str, dict] = {}
        cursor = None
        while True:
            cur = f'cursor: "{cursor}"' if cursor else ""
            data = self.gql(f"""query {{ jobSearch( {keyword}
                location: {{where: {json.dumps(where)}, radius: 0, radiusUnit: MILES}}
                limit: 100 {cur} sort: DATE {filters}
              ) {{ pageInfo {{ nextCursor }} results {{ job {{ {fields} }} }} }} }}""")["jobSearch"]
            new = [r["job"] for r in data["results"] if r.get("job") and r["job"]["key"] not in rows]
            rows.update((j["key"], j) for j in new)
            cursor = data["pageInfo"]["nextCursor"]
            if not new or not cursor:
                return list(rows.values())

    def window(self, where: str, fields: str, newer: int, older: int | None,
               got: dict[str, dict], notes: list[str]) -> None:
        rows = self.pages(where, fields, older=older, newer=newer)
        got.update((j["key"], j) for j in rows)
        if len(rows) < SPLIT_AT:
            return
        if older is None or older - newer < 2:
            notes.append(f"TRUNCATED {where} age {newer}h-{older}h: {len(rows)} rows and no finer window")
            return
        mid = (newer + older) // 2
        self.window(where, fields, newer, mid, got, notes)
        self.window(where, fields, mid, older, got, notes)

    def sweep(self, where: str, fields: str) -> tuple[dict[str, dict], list[str]]:
        """A complete cell: one pass, then age windows, merged.

        The first full run (2026-12-02) showed that one pass loses rows even under the cap:
        659 against 670 with windows for one ZIP, 941 against 1,041 for another.
        """
        notes: list[str] = []
        got = {j["key"]: j for j in self.pages(where, fields)}
        first = len(got)
        for newer, older in zip(AGE_EDGES, AGE_EDGES[1:], strict=False):
            self.window(where, fields, newer or 0, older, got, notes)
        if len(got) != first:
            notes.append(f"{where}: one pass {first} rows, with age windows {len(got)}")
        return got, notes

    def control(self, where: str, got: dict[str, dict]) -> str:
        """Positive control for a swept cell: keyword searches must not find keys the sweep lacks."""
        extra: set[str] = set()
        seen = 0
        for what in ("manager", "nurse", "assistant", "technician", "driver", "sales", "specialist", "analyst"):
            rows = self.pages(where, "key", what=what)
            seen += len(rows)
            extra |= {j["key"] for j in rows} - set(got)
        return f"control {where}: 8 keyword searches returned {seen} rows, {len(extra)} not in the sweep"

    def by_key(self, keys: list[str], fields: str = FULL) -> list[dict]:
        out: list[dict] = []
        for i in range(0, len(keys), 50):
            data = self.gql(f"query {{ jobData(jobKeys: {json.dumps(keys[i:i + 50])}) "
                            f"{{ results {{ job {{ {fields} }} }} }} }}")
            out += [r["job"] for r in data["jobData"]["results"] if r.get("job")]
        return out


def _cell(api: Indeed, run: Path, where: str, fields: str, notes: list[str]) -> dict[str, dict]:
    """One swept cell, from the run folder when it is already there."""
    path = run / "cells" / (re.sub(r"[^A-Za-z0-9]+", "-", where).strip("-") + ".json")
    if path.exists():
        return json.loads(path.read_text())
    got, cell_notes = api.sweep(where, fields)
    notes += cell_notes
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(got, ensure_ascii=False))
    tmp.replace(path)
    return got


def stage_indeed(run: Path) -> None:
    """Sweep each ZIP cell in full, then each city for the postings that carry no ZIP."""
    geo = zip_classes()
    cells = sorted(z for z, v in geo["zips"].items() if v["class"] != "out")
    api = Indeed()
    jobs: dict[str, dict] = {}
    cell_counts: dict[str, int] = {}
    notes: list[str] = []
    started = dt.datetime.now().isoformat(timespec="seconds")
    steps = len(cells) + 2
    for i, z in enumerate(cells):
        progress(i, steps, f"ZIP {z}")
        got = _cell(api, run, z, FULL, notes)
        jobs.update(got)
        cell_counts[z] = len(got)
        print(f"  ZIP {z} ({geo['zips'][z]['class']}): {len(got)} postings", flush=True)
    biggest = max(cells, key=lambda z: cell_counts[z])
    notes.append(api.control(biggest, _cell(api, run, biggest, FULL, notes)))

    # Postings with no ZIP sit at the city centroid, outside every ZIP cell. A city counts
    # when it holds 5 or more of the ZIP-cell rows: one mislabeled row must not add a suburb.
    seen_cities: dict[tuple[str, str], int] = {}
    for j in jobs.values():
        loc = j["location"]
        if loc.get("city") and loc.get("admin1Code"):
            seen_cities[(loc["city"], loc["admin1Code"])] = seen_cities.get((loc["city"], loc["admin1Code"]), 0) + 1
    cities = sorted(c for c, n in seen_cities.items() if n >= 5)
    print(f"  city sweep over {len(cities)} places: {', '.join(c + ' ' + s for c, s in cities)}", flush=True)
    progress(len(cells), steps, "city sweep")
    loose: dict[str, dict] = {}
    for city, st in cities:
        got = _cell(api, run, f"{city}, {st}", LIGHT, notes)
        keep = {k: j for k, j in got.items()
                if k not in jobs and (j["location"].get("postalCode") or "") not in geo["zips"]}
        cell_counts[f"{city}, {st}"] = len(got)
        print(f"  {city}, {st}: {len(got)} postings, {len(keep)} with no ZIP polygon", flush=True)
        loose.update(keep)
    progress(len(cells) + 1, steps, f"details for {len(loose)} postings")
    for j in api.by_key(sorted(loose)):
        jobs[j["key"]] = j
    progress(steps, steps, f"{len(jobs)} postings")

    tmp = run / "indeed.jsonl.tmp"
    with tmp.open("w", encoding="utf-8") as f:
        for j in jobs.values():
            f.write(json.dumps(j, ensure_ascii=False) + "\n")
    tmp.replace(run / "indeed.jsonl")
    log = {"started": started, "finished": dt.datetime.now().isoformat(timespec="seconds"),
           "cells": cell_counts, "cities": [f"{c}, {s}" for c, s in cities], "notes": notes,
           "api_calls": api.calls, "postings": len(jobs)}
    (run / "indeed-log.json").write_text(json.dumps(log, indent=1))
    print(f"{len(jobs)} postings, {api.calls} API calls")
    stage_far(run, api)
    for n in notes:
        print("  ~", n)


# ---------------------------------------------------------------- Craigslist

CL_REF = "https://reference.craigslist.org/{name}"
CL_SEARCH = ("https://sapi.craigslist.org/web/v8/postings/search/full?batch={area}-0-360-0-0&cc=US&lang=en"
             "&searchPath={cat}&postal={zip}&search_distance={reach}")
BROWSER = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
           "Chrome/126.0 Safari/537.36")


def stage_craigslist(run: Path, radius: float) -> None:
    """Job posts with a map pin near the home ZIP. Craigslist holds small employers that Indeed lacks.

    The search API returns 360 rows at most and has no second page (measured 2026-12-02), so the
    stage asks once per job category. The request carries the home ZIP, never the home point.
    """
    lat0, lon0 = home()
    zips = zip_classes()["zips"]
    z = min(zips, key=lambda k: zips[k]["near"])
    reach = math.ceil(radius + zips[z]["far"])      # a circle on the ZIP that holds the home circle
    areas = json.loads(fetch(CL_REF.format(name="Areas"), 40, BROWSER))
    area = min((a for a in areas if a.get("Latitude") is not None),
               key=lambda a: miles(lat0, lon0, a["Latitude"], a["Longitude"]))["AreaID"]
    cats = [c for c in json.loads(fetch(CL_REF.format(name="Categories"), 40, BROWSER)) if c.get("Type") == "J"]
    rows: dict[int, dict] = {}
    notes: list[str] = []
    for i, c in enumerate(cats):
        progress(i, len(cats), f"Craigslist {c['Abbreviation']}")
        time.sleep(1.0)
        try:
            data = json.loads(fetch(CL_SEARCH.format(area=area, cat=c["Abbreviation"], zip=z, reach=reach),
                                    40, BROWSER))["data"]
        except (OSError, KeyError, ValueError) as e:
            notes.append(f"{c['Abbreviation']}: not read ({str(e)[:60]})")
            continue
        items = [it for it in data.get("items", []) if isinstance(it, list) and len(it) > 5]
        if data.get("totalResultCount", 0) > len(items):
            notes.append(f"{c['Abbreviation']}: {len(items)} of {data['totalResultCount']} rows returned")
        decode = data.get("decode")
        if not isinstance(decode, dict):                # a category with no rows
            continue
        places = decode.get("locationDescriptions", [])
        for it in items:
            tagged = {x[0]: x[1] for x in it if isinstance(x, list) and len(x) > 1}
            try:
                spot, lat, lon = str(it[4]).split("~")
                place = places[int(spot.split(":")[1])] if ":" in spot else ""
                pid = decode["minPostingId"] + it[0]
                rows[pid] = {"id": pid, "posted": decode["minPostedDate"] + it[1], "category": c["Abbreviation"],
                             "lat": float(lat), "lon": float(lon), "place": place if isinstance(place, str) else "",
                             "title": str(it[-1]), "company": tagged.get(8, ""), "pay": tagged.get(7, ""),
                             "url": f"https://www.craigslist.org/view/d/{tagged.get(6, 'job')}/{tagged[13]}"}
            except (KeyError, ValueError, IndexError):
                continue
    progress(len(cats), len(cats), f"{len(rows)} posts")
    run.mkdir(parents=True, exist_ok=True)
    tmp = run / "craigslist.jsonl.tmp"
    with tmp.open("w", encoding="utf-8") as f:
        for r in rows.values():
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(run / "craigslist.jsonl")
    print(f"Craigslist: {len(rows)} job posts within {reach} mi of ZIP {z}, {len(cats)} categories")
    for n in notes:
        print("  ~", n)


# ---------------------------------------------------------------- employer boards

def stage_far(run: Path, api: Indeed | None = None) -> None:
    """Employer names for the street rows of the city cells that the harvest does not hold.

    The harvest covers the ZIPs that touch the circle, so it shows only the near sites of an
    employer. A city cell holds each posting of the city with its point, but with no employer
    name. This stage reads the name for each such row that has a street. The report uses the
    rows as known sites only: a chain with stores outside the circle must not look like an
    employer with one site.
    """
    have: set[str] = set()
    for path in run.glob("indeed*.jsonl"):
        with path.open(encoding="utf-8") as f:
            have |= {json.loads(line)["key"] for line in f}
    want: set[str] = set()
    for path in (run / "cells").glob("*.json"):
        if re.fullmatch(r"\d{5}", path.stem):
            continue
        for key, j in json.loads(path.read_text()).items():
            if key not in have and re.match(r"\s*\d", (j.get("location") or {}).get("streetAddress") or ""):
                want.add(key)
    api = api or Indeed()
    keys, got = sorted(want), []
    for i in range(0, len(keys), 500):
        progress(i, len(keys), "employer names of far street rows")
        got += api.by_key(keys[i:i + 500], SITE)
    progress(len(keys), len(keys), f"{len(got)} far street rows")
    tmp = run / "far.jsonl.tmp"
    with tmp.open("w", encoding="utf-8") as f:
        for j in got:
            f.write(json.dumps(j, ensure_ascii=False) + "\n")
    tmp.replace(run / "far.jsonl")
    print(f"far street rows: {len(got):,} of {len(keys):,} read")


def swept_cities(run: Path) -> list[tuple[str, str]]:
    """(city, state) pairs that the Indeed stage swept, the longest name first."""
    log = run / "indeed-log.json"
    if not log.exists():
        sys.exit("Run the indeed stage first: its city list is the filter for this stage.")
    data = json.loads(log.read_text())
    sizes = data.get("cells", {})
    pairs = [tuple(c.rsplit(", ", 1)) for c in data["cities"]]
    # Of two cities with one name, the one with more postings comes first: it is the default state.
    return sorted(pairs, key=lambda cs: (-len(cs[0]), -sizes.get(", ".join(cs), 0)))       # type: ignore[return-value]


OTHER_NAME = re.compile(r"(?:north|south|east|west|new|port|fort|lake|mount|san|santa|el|la)\s+$", re.I)
STREET_BEFORE = re.compile(r"\d\s+(?:[nsew]\.?\s+)?$", re.I)
STATE_WORDS = {"missouri": "MO", "kansas": "KS"}
REGION_CODES = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY "
                   "NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY AB BC MB NB NS ON QC SK".split())


def ats_place(loc: str, place: re.Pattern, states: dict[str, list[str]]) -> tuple[str, str] | None:
    """(city, state) when a free-text board location names a swept city, else None.

    The dataset is national, and a short city name is also a street, a district and a city
    in other states ("2212 S Mission", "Mission Viejo, CA", "TX-Mission", "Fairway Drive").
    Thus a one-word name counts only with its own state next to it. A longer name counts
    unless the text names another state.
    """
    for m in place.finditer(loc):
        city, before, after = m.group(1), loc[:m.start()], loc[m.end():]
        mine = states[city.lower()]
        if OTHER_NAME.search(before) or STREET_BEFORE.search(before):
            continue
        lead = re.search(r"\b([A-Z]{2})\s*-\s*$", before)                  # "MO-Kansas City"
        code = re.match(r"\s*,?\s*([A-Z]{2})\b", after)                    # "Kansas City, MO"
        word = re.match(r"\s*,?\s*([A-Za-z]+)", after)                     # "Kansas City, Missouri"
        named = [x.group(1) for x in (code, lead) if x and x.group(1) in REGION_CODES]
        named += [STATE_WORDS[word.group(1).lower()]] if word and word.group(1).lower() in STATE_WORDS else []
        hit = next((x for x in named if x in mine), "")
        if hit:
            return city.title(), hit
        if named or " " not in city:
            continue                    # the same name in another state, or a short name with no state
        return city.title(), mine[0]
    return None


def stage_ats(run: Path) -> None:
    """Postings from employer applicant systems that Indeed does not carry.

    One public dataset (github.com/riley-dorrington/job-board-data) holds the open postings of
    Workday, Greenhouse, Lever, Ashby, BambooHR and Paylocity boards: 1.26 million rows on
    2026-12-02. The stage keeps the rows whose location names a swept city. Measured that day:
    of 1,831 such rows, 435 matched an Indeed row by employer and title, and employers with an
    office inside the circle had no Indeed row at all. The company field is the board's web
    slug for four of the six systems ("kumc", "commercebank"), so the report links a slug to
    the employer name that Indeed uses.
    """
    cities = swept_cities(run)
    names = "|".join(re.escape(c) for c in dict.fromkeys(c for c, _ in cities))
    place = re.compile(rf"(?<![A-Za-z])({names})(?![A-Za-z])", re.I)
    states = {c.lower(): [s for c2, s in cities if c2 == c] for c, _ in cities}
    manifest = json.loads(fetch(ATS_DATA + "jobs_manifest.json", 90))
    rows: dict[str, dict] = {}
    seen = 0
    for i, name in enumerate(manifest["chunks"]):
        progress(i, len(manifest["chunks"]), f"board dataset, {len(rows)} rows kept")
        try:
            chunk = json.loads(gzip.decompress(fetch(ATS_DATA + name, 120)))
        except (OSError, ValueError) as e:
            print(f"  ~ chunk {name} not read ({str(e)[:60]})")
            continue
        for j in chunk:
            seen += 1
            loc = j.get("location") or ""
            hit = ats_place(loc, place, states)
            if hit:
                rows[j["url"]] = {"id": j["url"], "title": j.get("title") or "", "company": j.get("company") or "",
                                  "ats": j.get("ats") or "", "location": loc, "city": hit[0], "state": hit[1],
                                  "remote": bool(j.get("remote")), "recruiter": bool(j.get("is_recruiter")),
                                  "level": j.get("skill_level") or "", "posted": (j.get("first_seen") or "")[:10],
                                  "url": j["url"]}
    progress(len(manifest["chunks"]), len(manifest["chunks"]), f"{len(rows)} rows")
    run.mkdir(parents=True, exist_ok=True)
    tmp = run / "ats.jsonl.tmp"
    with tmp.open("w", encoding="utf-8") as f:
        for r in rows.values():
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(run / "ats.jsonl")
    print(f"board dataset of {manifest.get('last_updated', '?')[:10]}: {seen:,} rows read, {len(rows):,} name a swept city")


def stage_boards(run: Path) -> None:
    """Postings from the Workday boards in state/nearby/boards.json.

    For a large employer near home that neither Indeed nor the dataset carries. Found
    2026-12-02: a hospital inside the circle had 310 openings on its own board and no row
    on Indeed. A board gives a location name and no address. Thus each board entry maps
    its location names to street addresses (`places`), and, for a location name that is a
    department with several buildings, maps a word in the title to a place (`title_places`).
    The shape is in nearby-boards.example.json.
    """
    table = STATE / "boards.json"
    if not table.exists():
        print("no state/nearby/boards.json: the boards stage has nothing to read")
        return
    import workday      # sibling lane module: the unauthenticated Workday list API

    def flat(text: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", text.lower())
    rows: dict[str, dict] = {}
    for entry in json.loads(table.read_text()):
        board = workday.parse_board_url(entry["url"])
        try:
            jobs, meta = workday.poll(board)
        except (OSError, ValueError) as e:
            print(f"  ~ {entry['employer']}: board not read ({str(e)[:60]})")
            continue
        places = {flat(k): v for k, v in entry.get("places", {}).items()}
        for req, j in jobs.items():
            # "2 Locations" hides the primary location, and the posting path names it.
            first = j["path"].split("/")[2].replace("-", " ") if j["path"].count("/") >= 3 else ""
            where = j["loc"] if not re.fullmatch(r"\d+ Locations", j["loc"] or "") else first
            place = places.get(flat(where))
            for rule in entry.get("title_places", []) if not place else []:
                if flat(rule.get("location", where)) == flat(where) and re.search(rule["title"], j["title"], re.I):
                    place = rule["place"]
                    break
            rows[f"{board['tenant']}:{req}"] = {
                "id": f"{board['tenant']}:{req}", "title": j["title"], "company": entry["employer"],
                "location": where, "all_locations": j["loc"], "url": j["url"],
                "city": entry.get("city", ""), "state": entry.get("state", ""), "place": place}
        print(f"  {entry['employer']} ({board['site']}): {len(jobs)} postings, {meta['stopped']}")
    tmp = run / "boards.jsonl.tmp"
    with tmp.open("w", encoding="utf-8") as f:
        for r in rows.values():
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(run / "boards.jsonl")
    print(f"employer boards: {len(rows)} postings, {sum(1 for r in rows.values() if r['place'])} at a mapped location")


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("stage", choices=["geo", "indeed", "far", "craigslist", "ats", "boards", "report", "all"])
    ap.add_argument("--miles", type=float, default=None,
                    help="radius of the circle (default: the radius of the last geo stage, else 3)")
    ap.add_argument("--states", default="mo_missouri,ks_kansas",
                    help="ZIP polygon files to read, as <abbr>_<name> slugs")
    ap.add_argument("--run", default=dt.date.today().isoformat(), help="run folder name under state/nearby/")
    a = ap.parse_args()
    run = STATE / a.run
    if a.stage in ("geo", "all"):
        stage_geo(a.miles or 3.0, a.states.split(","))
    radius = a.miles or zip_classes()["radius"]
    if a.stage in ("indeed", "all"):
        stage_indeed(run)
    if a.stage == "far":                # a part of the indeed stage, for a run folder that has none
        stage_far(run)
    if a.stage in ("craigslist", "all"):
        stage_craigslist(run, radius)
    if a.stage in ("ats", "all"):
        stage_ats(run)
    if a.stage in ("boards", "all"):
        stage_boards(run)
    if a.stage in ("report", "all"):
        from nearby_report import stage_report
        stage_report(run, radius)


if __name__ == "__main__":
    # Run as the module `nearby`, so that nearby_report imports this same module and not a copy.
    import nearby
    nearby.main()
