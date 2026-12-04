"""Two outside checks on the model's inputs, from sources the model does not read.

1. Reliability: NHTSA owner complaints per 100,000 US sales for each candidate's model
   years, divided by the Corolla's rate for the same model years (so a car that has had
   more years to collect complaints is not penalized for its age). A candidate whose
   reliability_mult disagrees in direction with this ratio is worth a second look.
2. Prices: the local Marketplace curve against CarEdge's national value for the same
   model year at CarEdge's 13,500 mi/yr. A steady ratio across models (private party
   against retail) means the curves agree; a ratio that swings means one curve is off.

INVARIANTS
- Only cached NHTSA counts (data/nhtsa/) and public CarEdge pages are read.
"""

from __future__ import annotations

import json
import statistics as st
from typing import Any

from . import benchmark, listings, model, nhtsa, prices

NAMEPLATE: dict[str, str] = {
    "corolla_e170": "corolla", "corolla_e210": "corolla", "corolla_hybrid": "corolla",
    "civic_10": "civic", "fit_gk": "fit", "mazda3_bm": "mazda3", "mazda3_bp": "mazda3",
    "soul_ps": "soul", "soul_sk3": "soul", "soul_ev": "soul", "elantra_ad": "elantra",
    "elantra_cn7": "elantra", "elantra_hybrid": "elantra", "forte_bd": "forte",
    "camry_xv70": "camry", "camry_hybrid": "camry", "accord_10": "accord",
    "accord_hybrid": "accord", "es350": "es", "prius_gen3": "prius", "prius_gen4": "prius",
    "prius_c": "prius", "prius_prime": "prius", "insight_3": "insight", "niro_hybrid": "niro",
    "fusion_hybrid": "fusion", "volt_gen2": "volt", "bolt_ev": "bolt", "bolt_euv": "bolt",
    "leaf_40": "leaf", "ioniq_hybrid": "ioniq", "ioniq_ev": "ioniq", "ioniq_phev": "ioniq",
}


def _rate_by_year(key: str) -> dict[int, float]:
    path = nhtsa.DATA / f"{key}.json"
    if not path.exists():
        return {}
    return {r["year"]: r["per_100k"] for r in nhtsa.rates(json.loads(path.read_text()))
            if r["per_100k"] is not None}


def reliability() -> list[dict[str, Any]]:
    ref = _rate_by_year("corolla")
    rows = []
    for c in model.load_candidates():
        plate = NAMEPLATE.get(c["key"])
        rates = _rate_by_year(plate) if plate else {}
        years = [y for y in range(c["years"][0], c["years"][1] + 1) if y in rates and ref.get(y)]
        if not years:
            rows.append({"key": c["key"], "mult": c.get("reliability_mult", 1.0), "ratio": None, "years": 0})
            continue
        ratio = st.mean(rates[y] / ref[y] for y in years)
        rows.append({"key": c["key"], "mult": c.get("reliability_mult", 1.0), "ratio": round(ratio, 2),
                     "per_100k": round(st.mean(rates[y] for y in years)), "years": len(years)})
    return rows


def price_check(fits: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for r in benchmark.compare(fits):
        out.setdefault(r["model"], {"ratios": [], "n": r["n"], "fit": r["fit"]})["ratios"].append(r["ratio"])
    for v in out.values():
        v["median"] = round(st.median(v["ratios"]), 2)
    return out


def cli_validate() -> int:
    print("Reliability: NHTSA complaints per 100k sold, relative to the Corolla of the same model years")
    print(f"{'candidate':16} {'model mult':>10} {'NHTSA ratio':>11} {'per 100k':>8} {'years':>5}")
    for r in sorted(reliability(), key=lambda r: (r["ratio"] is None, r["ratio"] or 0)):
        ratio = f"{r['ratio']:.2f}" if r["ratio"] is not None else "-"
        print(f"{r['key']:16} {r['mult']:>10.2f} {ratio:>11} {r.get('per_100k', '-'):>8} {r['years']:>5}")
    fits = prices.load_fits()
    pc = price_check(fits)
    print("\nPrices: Kansas City Marketplace fit / CarEdge national value (same model year, 13,500 mi/yr)")
    for m, v in sorted(pc.items(), key=lambda kv: kv[1]["median"]):
        print(f"{m:16} median {v['median']:.2f}  ({len(v['ratios'])} model years; KC fit {v['fit']}, n={v['n']})")
    if pc:
        allr = [x for v in pc.values() for x in v["ratios"]]
        print(f"all: median {st.median(allr):.2f}, spread of model medians "
              f"{min(v['median'] for v in pc.values()):.2f}-{max(v['median'] for v in pc.values()):.2f}")
    print(f"\n(listings in the fit: {len(prices.usable(listings.load()))})")
    return 0
