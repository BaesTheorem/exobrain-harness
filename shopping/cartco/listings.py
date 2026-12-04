"""Pull used-car listings near home from Facebook Marketplace and normalize them.

Each row keeps only what the price model needs: listing id and URL, title, year,
model key, miles, price, city, listed date and the query. Seller names and ids are
dropped on purpose; the saved file still sits in the gitignored data/ folder because
listings are other people's posts.

INVARIANTS
- classify() returns None for anything that is not a candidate car (SUVs, parts, other
  models), so a fuzzy Facebook match never leaks into a price fit.
- A row without a parsable model year is dropped; a row without miles is kept with
  miles=None (the fit skips it, the counts still see it).
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parent / "data"

# Search phrases sent to Marketplace. Facebook's search is fuzzy, so classify() decides
# what each row actually is; the query only widens the net.
QUERIES: list[str] = [
    "toyota prius", "prius prime", "prius c", "corolla hybrid", "toyota corolla",
    "camry hybrid", "toyota camry", "honda civic", "honda fit", "honda accord",
    "accord hybrid", "honda insight", "honda clarity", "mazda3", "mazda 3", "kia soul",
    "soul ev", "hyundai elantra", "elantra hybrid", "kia forte", "hyundai ioniq",
    "ioniq 6", "kia niro", "niro ev", "fusion hybrid", "fusion energi", "chevy volt",
    "chevrolet volt", "chevy bolt", "chevrolet bolt", "nissan leaf", "kona electric",
    "e-golf", "bmw i3", "lexus es", "lexus ct200h",
]

# US model years each key can be. A listing outside its range is a mislabel ("2012 Ioniq 6")
# or a different car under the same name (the 2010-14 Insight, the 2027 Bolt).
PRODUCTION: dict[str, tuple[int, int]] = {
    "prius": (2001, 2027), "prius_prime": (2017, 2027), "prius_c": (2012, 2019),
    "corolla": (1990, 2027), "corolla_hybrid": (2020, 2027), "camry": (1990, 2027),
    "camry_hybrid": (2007, 2027), "civic": (1990, 2027), "fit": (2007, 2020),
    "accord": (1990, 2027), "accord_hybrid": (2005, 2027), "insight": (2019, 2022),
    "clarity_phev": (2018, 2021), "mazda3": (2004, 2027), "soul": (2010, 2025),
    "soul_ev": (2015, 2019), "elantra": (1992, 2027), "elantra_hybrid": (2021, 2027),
    "forte": (2010, 2024), "ioniq6": (2023, 2027), "ioniq_ev": (2017, 2021),
    "ioniq_phev": (2018, 2022), "ioniq_hybrid": (2017, 2022), "niro_ev": (2019, 2027),
    "niro_hybrid": (2017, 2027), "fusion_energi": (2013, 2020), "fusion_hybrid": (2010, 2020),
    "volt": (2011, 2019), "bolt_ev": (2017, 2023), "bolt_euv": (2022, 2023),
    "leaf": (2011, 2025), "kona_ev": (2019, 2027), "egolf": (2015, 2020), "i3": (2014, 2021),
    "ct200h": (2011, 2017), "es300h": (2013, 2027), "es350": (2007, 2025),
}


def plausible(row: dict[str, Any]) -> bool:
    """True when the row's model year falls inside the model's US production years."""
    span = PRODUCTION.get(row.get("model") or "")
    return bool(span) and span[0] <= row["year"] <= span[1]


def dedup(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse cross-posts: same model, year and odometer (to 1k) with prices within 5%."""
    kept: list[dict[str, Any]] = []
    seen: dict[tuple[Any, ...], list[float]] = {}
    for r in rows:
        if not r.get("miles") or not r.get("price"):
            kept.append(r)
            continue
        key = (r["model"], r["year"], round(r["miles"] / 1000))
        prices = seen.setdefault(key, [])
        if any(abs(r["price"] - p) <= 0.05 * p for p in prices):
            continue
        prices.append(r["price"])
        kept.append(r)
    return kept


YEAR_RE = re.compile(r"^\s*((?:19|20)\d{2})\b")
KMILES_RE = re.compile(r"([\d.,]+)\s*k\s*miles", re.I)
MILES_RE = re.compile(r"([\d,]{3,})\s*miles", re.I)


def classify(title: str) -> str | None:
    """Map a listing title to a candidate model key, or None if it is not a candidate."""
    t = " " + re.sub(r"[^a-z0-9.\- ]+", " ", title.lower()) + " "
    has = t.__contains__
    if " prius" in t:
        if "prime" in t:
            return "prius_prime"
        if re.search(r"prius\s*c\b", t):
            return "prius_c"
        if re.search(r"prius\s*v\b", t) or "plug" in t:
            return None
        return "prius"
    if has("corolla"):
        if has("cross"):
            return None
        return "corolla_hybrid" if has("hybrid") else "corolla"
    if has("camry"):
        return "camry_hybrid" if has("hybrid") else "camry"
    if has("civic"):
        if has("hybrid") or has("type r") or has(" si "):
            return None
        return "civic"
    if has("honda fit") or re.search(r"\bhonda\b.*\bfit\b", t):
        return "fit"
    if has("accord"):
        if has("crosstour"):
            return None
        return "accord_hybrid" if has("hybrid") else "accord"
    if has("insight"):
        return "insight"
    if has("clarity"):
        return None if (has("electric") or has("fuel cell")) else "clarity_phev"
    if re.search(r"mazda\s?3\b", t) or has("mazda3"):
        return "mazda3"
    if has(" soul"):
        return "soul_ev" if (re.search(r"\bev\b", t) or has("electric")) else "soul"
    if has("elantra"):
        if has(" n ") or has("coupe") or has("gt "):
            return None
        return "elantra_hybrid" if has("hybrid") else "elantra"
    if has("forte"):
        return "forte"
    if has("ioniq"):
        if re.search(r"ioniq\s*5\b", t):
            return None
        if re.search(r"ioniq\s*6\b", t):
            return "ioniq6"
        if has("electric") or re.search(r"\bev\b", t):
            return "ioniq_ev"
        if has("plug"):
            return "ioniq_phev"
        return "ioniq_hybrid"
    if has("niro"):
        if has("electric") or re.search(r"\bev\b", t):
            return "niro_ev"
        if has("plug") or has("phev"):
            return None
        return "niro_hybrid"
    if has("fusion"):
        if has("energi"):
            return "fusion_energi"
        return "fusion_hybrid" if has("hybrid") else None
    if has(" volt "):
        return "volt"
    if has(" bolt"):
        return "bolt_euv" if has("euv") else "bolt_ev"
    if has(" leaf"):
        return "leaf"
    if has("kona"):
        return "kona_ev" if (has("electric") or re.search(r"\bev\b", t)) else None
    if has("e-golf") or has("egolf") or (has("golf") and has("electric")):
        return "egolf"
    if re.search(r"\bbmw\b.*\bi3\b", t):
        return "i3"
    if has("lexus"):
        if re.search(r"\bct\s?200h\b", t):
            return "ct200h"
        if re.search(r"\bes\s?300h\b", t):
            return "es300h"
        if re.search(r"\bes\s?350\b", t) or re.search(r"\bes\b", t):
            return "es350"
    return None


def parse_miles(row: dict[str, Any]) -> int | None:
    """Odometer from Marketplace subtitles ('168K miles') or the title."""
    texts = [*(row.get("subtitles") or []), row.get("title") or ""]
    for s in texts:
        m = KMILES_RE.search(s)
        if m:
            return int(float(m.group(1).replace(",", "")) * 1000)
        m = MILES_RE.search(s)
        if m:
            return int(m.group(1).replace(",", ""))
    return None


def normalize(row: dict[str, Any], query: str, pulled: str) -> dict[str, Any] | None:
    """One Marketplace row to one price-model row, or None when it is not a candidate."""
    title = row.get("title") or ""
    ym = YEAR_RE.match(title)
    key = classify(title)
    price = row.get("price")
    if not ym or not key or not price:
        return None
    low = title.lower()
    flags = [f for f in ("rebuilt", "salvage", "parts", "as is") if f in low]
    return {
        "id": row.get("id"), "url": row.get("url"), "title": title,
        "year": int(ym.group(1)), "model": key, "miles": parse_miles(row),
        "price": float(price), "city": row.get("city"), "state": row.get("state"),
        "listed": row.get("listed"), "query": query, "pulled": pulled, "flags": flags,
    }


def pull(queries: list[str] | None = None, radius_km: int = 100, n: int = 120,
         pause: float = 6.0, out: Path | None = None) -> Path:
    """Run every query against Marketplace and write one JSONL file of candidate rows."""
    from shoptools import fbm  # imported here so the price model loads without network deps

    DATA.mkdir(parents=True, exist_ok=True)
    pulled = dt.date.today().isoformat()
    out = out or DATA / f"listings-{pulled}.jsonl"
    tmp = out.with_suffix(".part")
    seen: set[str] = set()
    kept = 0
    with tmp.open("w") as fh:
        for i, q in enumerate(queries or QUERIES):
            try:
                rows, warns = fbm.search(q, n=n, radius_km=radius_km, min_price=1500, sort="date")
            except Exception as e:  # noqa: BLE001 -- one failed query must not end the sweep
                print(f"[{i + 1}] {q!r}: FAILED {e}", flush=True)
                time.sleep(pause)
                continue
            got = 0
            for r in rows:
                norm = normalize(r, q, pulled)
                if not norm or norm["id"] in seen:
                    continue
                seen.add(norm["id"])
                fh.write(json.dumps(norm) + "\n")
                got += 1
            kept += got
            note = f" warnings={warns}" if warns else ""
            print(f"[{i + 1}/{len(queries or QUERIES)}] {q!r}: {len(rows)} rows, {got} new candidates{note}", flush=True)
            time.sleep(pause)
    tmp.replace(out)
    print(f"wrote {kept} rows to {out}", flush=True)
    return out


def load(path: Path | None = None) -> list[dict[str, Any]]:
    """Rows from every listings file of the newest pull date (or from the given file).

    A tagged pull (listings-<date>-<tag>.jsonl) adds to its date's base file; rows that
    appear in both are kept once (same listing id).
    """
    if path is not None:
        files = [path]
    else:
        files = sorted(DATA.glob("listings-*.jsonl"))
        if not files:
            raise SystemExit("cartco: no listings file; run `car-tco pull` first")
        newest = max(f.name[len("listings-"):len("listings-") + 10] for f in files)
        files = [f for f in files if f.name.startswith(f"listings-{newest}")]
    rows: list[dict[str, Any]] = []
    ids: set[str] = set()
    for f in files:
        for line in f.read_text().splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("id") and r["id"] in ids:
                continue
            ids.add(r.get("id") or "")
            rows.append(r)
    return rows
