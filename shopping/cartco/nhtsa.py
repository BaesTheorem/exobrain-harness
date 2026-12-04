"""Owner complaints to NHTSA per model year, normalized by US sales.

This is the raw-data reliability signal that sits beside the surveys (Consumer Reports,
J.D. Power). Complaint counts come from api.nhtsa.gov; calendar-year US sales come from
GoodCarBadCar's public sales-figure pages. Sales are per nameplate, so a hybrid variant
(CAMRY HYBRID) is counted against the whole nameplate's sales and its own raw count is
kept beside the rate. Calendar-year sales stand in for model-year production, which is
close but not exact, so read a single year's rate with care and the pattern across years
with more trust.

INVARIANTS
- Only counts are cached; complaint narratives are never written to disk.
- A model name NHTSA does not know returns count 0, so every rate row also carries the
  raw count and a 0 means "check the name", not "perfect".
"""

from __future__ import annotations

import json
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parent / "data" / "nhtsa"
UA = "exobrain-harness/1.0 (+https://github.com/BaesTheorem/exobrain-harness)"

# key: (make, [NHTSA model names whose complaints count], first year, last year, GoodCarBadCar slug)
NAMEPLATES: dict[str, tuple[str, list[str], int, int, str]] = {
    "prius": ("TOYOTA", ["PRIUS", "PRIUS C", "PRIUS PRIME", "PRIUS V"], 2010, 2023, "toyota-prius"),
    "corolla": ("TOYOTA", ["COROLLA", "COROLLA HYBRID", "COROLLA IM"], 2012, 2024, "toyota-corolla"),
    "camry": ("TOYOTA", ["CAMRY", "CAMRY HYBRID"], 2012, 2024, "toyota-camry"),
    "civic": ("HONDA", ["CIVIC"], 2012, 2024, "honda-civic"),
    "fit": ("HONDA", ["FIT"], 2012, 2020, "honda-fit"),
    "accord": ("HONDA", ["ACCORD", "ACCORD HYBRID"], 2013, 2024, "honda-accord"),
    "insight": ("HONDA", ["INSIGHT"], 2019, 2022, "honda-insight"),
    "clarity": ("HONDA", ["CLARITY"], 2018, 2021, "honda-clarity"),
    "mazda3": ("MAZDA", ["3", "MAZDA3"], 2012, 2024, "mazda-3"),
    "soul": ("KIA", ["SOUL", "SOUL EV"], 2012, 2024, "kia-soul"),
    "forte": ("KIA", ["FORTE"], 2014, 2024, "kia-forte"),
    "niro": ("KIA", ["NIRO", "NIRO EV", "NIRO PLUG-IN HYBRID"], 2017, 2024, "kia-niro"),
    "elantra": ("HYUNDAI", ["ELANTRA", "ELANTRA HYBRID", "ELANTRA GT"], 2012, 2024, "hyundai-elantra"),
    "ioniq": ("HYUNDAI", ["IONIQ", "IONIQ ELECTRIC", "IONIQ PLUG-IN HYBRID", "IONIQ HYBRID"], 2017, 2022, "hyundai-ioniq"),
    "volt": ("CHEVROLET", ["VOLT"], 2011, 2019, "chevrolet-volt"),
    "bolt": ("CHEVROLET", ["BOLT EV", "BOLT EUV", "BOLT"], 2017, 2023, "chevrolet-bolt"),
    "leaf": ("NISSAN", ["LEAF"], 2011, 2024, "nissan-leaf"),
    "fusion": ("FORD", ["FUSION", "FUSION HYBRID", "FUSION ENERGI"], 2013, 2020, "ford-fusion"),
    "es": ("LEXUS", ["ES 350", "ES 300H", "ES350", "ES300H"], 2013, 2024, "lexus-es"),
    "i3": ("BMW", ["I3"], 2014, 2021, "bmw-i3"),
}


def _get_json(url: str, tries: int = 3) -> dict[str, Any]:
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            # The complaints API answers a make/model/year with no records with HTTP 400 and
            # a normal body ({"count": 0, ...}); that is a zero, not a failure.
            if e.code == 400:
                return json.loads(e.read().decode() or "{}")
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))
        except Exception:  # noqa: BLE001 -- retried, then re-raised on the last try
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))
    return {}


def complaint_count(make: str, model: str, year: int) -> int:
    q = urllib.parse.urlencode({"make": make, "model": model, "modelYear": year})
    d = _get_json(f"https://api.nhtsa.gov/complaints/complaintsByVehicle?{q}")
    return int(d.get("count") or 0)


def sales(slug: str) -> dict[int, int]:
    """US calendar-year sales from GoodCarBadCar's yearly table (read with defuddle)."""
    url = f"https://www.goodcarbadcar.net/{slug}-sales-figures/"
    md = subprocess.run(["defuddle", "parse", url, "--md"], capture_output=True, text=True,
                        timeout=90, check=False).stdout
    out: dict[int, int] = {}
    for m in re.finditer(r"^\|\s*(20\d{2})\s*\|\s*([\d,]+)\s*\|", md, re.M):
        y, n = int(m.group(1)), int(m.group(2).replace(",", ""))
        out.setdefault(y, n)  # the yearly table comes first; the monthly table repeats years
    return out


def pull(keys: list[str] | None = None, pause: float = 0.35) -> dict[str, Any]:
    """Fetch counts and sales for each nameplate; cache to data/nhtsa/<key>.json."""
    DATA.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {}
    for key in keys or list(NAMEPLATES):
        make, models, y0, y1, slug = NAMEPLATES[key]
        cache = DATA / f"{key}.json"
        if cache.exists():
            result[key] = json.loads(cache.read_text())
            continue
        counts: dict[str, dict[str, int]] = {}
        for y in range(y0, y1 + 1):
            per: dict[str, int] = {}
            for mdl in models:
                per[mdl] = complaint_count(make, mdl, y)
                time.sleep(pause)
            counts[str(y)] = per
        rec = {"make": make, "models": models, "counts": counts, "sales": sales(slug), "slug": slug}
        tmp = cache.with_suffix(".part")
        tmp.write_text(json.dumps(rec, indent=1))
        tmp.replace(cache)
        result[key] = rec
        print(f"nhtsa {key}: {sum(sum(v.values()) for v in counts.values())} complaints, "
              f"{len(rec['sales'])} sales years", flush=True)
    return result


def rates(rec: dict[str, Any]) -> list[dict[str, Any]]:
    """Complaints per 100,000 US sales for each model year of one nameplate."""
    rows = []
    sales_by_year = {int(k): v for k, v in rec["sales"].items()}
    for y, per in rec["counts"].items():
        yi = int(y)
        total = sum(per.values())
        sold = sales_by_year.get(yi)
        rows.append({"year": yi, "complaints": total, "by_model": per, "sold": sold,
                     "per_100k": round(total / sold * 1e5, 1) if sold else None})
    return rows
