"""Outside check on the local price curves: CarEdge's national value for each model year.

CarEdge publishes a "Historical Value by Model Year" table on each model's depreciation
page (current price for each of the last several model years, good condition, about
13,500 miles a year). The local Marketplace curve never sees these numbers, so the gap
between the two is an honest test: a constant offset (private-party against retail) is
expected; a gap that changes sign from model to model means the local curve is wrong.

INVARIANTS
- Only public model-level prices are read; nothing about the owner is sent.
"""

from __future__ import annotations

import json
import re
import subprocess
from typing import Any

from . import listings, prices

# cartco model key -> CarEdge make/model slug
SLUGS: dict[str, str] = {
    "prius": "toyota/prius", "corolla": "toyota/corolla", "camry": "toyota/camry",
    "civic": "honda/civic", "accord": "honda/accord", "mazda3": "mazda/mazda3",
    "soul": "kia/soul", "elantra": "hyundai/elantra", "forte": "kia/forte",
    "bolt_ev": "chevrolet/bolt-ev", "leaf": "nissan/leaf", "prius_prime": "toyota/prius-prime",
    "corolla_hybrid": "toyota/corolla-hybrid", "camry_hybrid": "toyota/camry-hybrid",
    "niro_hybrid": "kia/niro", "insight": "honda/insight", "accord_hybrid": "honda/accord-hybrid",
}
MILES_PER_YEAR = 13_500  # CarEdge's stated assumption


def caredge(slug: str) -> dict[int, float]:
    url = f"https://caredge.com/{slug}/depreciation"
    md = subprocess.run(["defuddle", "parse", url, "--md"], capture_output=True, text=True,
                        timeout=90, check=False).stdout
    out: dict[int, float] = {}
    for m in re.finditer(r"^\|\s*(20\d{2})\s*\|\s*\$([\d,]+)\s*\|\s*\$([\d,]+)\s*\|", md, re.M):
        out[int(m.group(1))] = float(m.group(3).replace(",", ""))
    return out


def cached() -> dict[str, dict[int, float]]:
    """CarEdge values saved by an earlier run (data/caredge.json), keyed by model key."""
    path = listings.DATA / "caredge.json"
    if not path.exists():
        return {}
    raw = json.loads(path.read_text())
    return {k: {int(y): float(p) for y, p in v.items()} for k, v in raw.items() if isinstance(v, dict)}


def compare(fits: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    cache = cached()
    for key, slug in SLUGS.items():
        fit = fits.get(key)
        if not fit:
            continue
        values = cache.get(key) or caredge(slug)
        for year, national in sorted(values.items()):
            age = prices.NOW - year
            if age < 1.5:
                continue
            miles = max(age - 0.5, 0.5) * MILES_PER_YEAR
            local = prices.predict(fit, year, miles)
            rows.append({"model": key, "year": year, "miles": round(miles), "caredge": national,
                         "kc_fit": round(local), "ratio": round(local / national, 3),
                         "fit": fit["fit"], "n": fit["n"]})
    return rows
