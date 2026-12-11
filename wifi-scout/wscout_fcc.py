"""Which internet providers can serve a venue, from the FCC Broadband Data Collection.

The FCC publishes, twice a year, which provider offers which technology at each
serviceable location. This lane reads the census-block summary of that data
that Esri publishes as a public feature service (no account). The path is:
point -> 2020 census block (US Census geocoder) -> provider rows for the block.

Why not the FCC map's own address lookup: its answer carries a notice that
prohibits scripted access to the location fabric, and the site blocks scripts.
The block summary is the same filing data, one city block coarser.

What this evidence means: a provider on the list CAN serve the block. It does
not say which provider the venue bought. A block with fiber makes a fiber line
possible. A block with cable only makes an upload above approximately 50 Mbps
improbable.
"""

from __future__ import annotations

import re
from typing import Any

from wscout_geo import census_block
from wscout_net import get_json
from wscout_paths import cached

SERVICE = ("https://services8.arcgis.com/peDZJliSvYims39Q/arcgis/rest/services/"
           "FCC_Broadband_Data_Collection_December_2024_View/FeatureServer")
BLOCK_RECORDS = 7   # table "BDC Records for Blocks"

# FCC technology codes.
TECH = {10: "copper", 40: "cable", 50: "fiber", 60: "satellite-gso", 61: "satellite-leo",
        70: "fixed-wireless", 71: "fixed-wireless", 72: "fixed-wireless"}
WIRED = ("fiber", "cable", "copper")


def service_vintage() -> str:
    """The filing date in the title of the service (for example "December 2025")."""

    def fetch() -> str | None:
        d = get_json(SERVICE, params={"f": "json"}, timeout=30)
        if not isinstance(d, dict):
            return None
        item = get_json(f"https://www.arcgis.com/sharing/rest/content/items/{d.get('serviceItemId')}",
                        params={"f": "json"}, timeout=30) or {}
        m = re.search(r"(June|December) 20\d\d", f"{item.get('title', '')} {item.get('snippet', '')}")
        return m.group(0) if m else "unknown"

    return cached("fcc-esri-vintage", 30, fetch).data or "unknown"


def block_records(geoid: str, refresh: bool = False) -> list[dict] | None:
    """Provider rows for one census block, or None when the service gave no answer."""

    def fetch() -> list | None:
        d = get_json(f"{SERVICE}/{BLOCK_RECORDS}/query", timeout=40, params={
            "where": f"GEOID='{geoid}'", "f": "json",
            "outFields": "ProviderName,Technology,TotalBSLs,ServedBSLs,UnderservedBSLs,UnservedBSLs"})
        if not isinstance(d, dict) or "features" not in d:
            return None
        return [f["attributes"] for f in d["features"]]

    return cached(f"fcc-block-{geoid}", 120, fetch, refresh=refresh).data


def summarize(rows: list[dict]) -> dict[str, Any]:
    """Turn provider rows into the facts that the model uses."""
    block_total = max((r.get("TotalBSLs") or 0 for r in rows), default=0)
    by_tech: dict[str, list[dict]] = {}
    for r in rows:
        tech = TECH.get(int(r.get("Technology") or 0), "other")
        served = r.get("ServedBSLs") or 0   # locations that this provider serves at 100/20 Mbps or more
        if tech.startswith("satellite"):
            continue
        by_tech.setdefault(tech, []).append({
            "provider": r.get("ProviderName") or "?", "locations": r.get("TotalBSLs") or 0, "served_100_20": served,
            "share": round((r.get("TotalBSLs") or 0) / block_total, 2) if block_total else None})

    def share(tech: str) -> float:
        return max((p["share"] or 0.0 for p in by_tech.get(tech, [])), default=0.0)

    return {
        "locations_in_block": block_total,
        "providers": {t: sorted(ps, key=lambda p: -p["locations"]) for t, ps in by_tech.items()},
        "fiber_share": share("fiber"),      # the largest share of the block's locations that one fiber provider reaches
        "cable_share": share("cable"),
        "fiber_providers": sorted({p["provider"] for p in by_tech.get("fiber", [])}),
        "cable_providers": sorted({p["provider"] for p in by_tech.get("cable", [])}),
        "wired_any": any(by_tech.get(t) for t in WIRED),
    }


def lookup(lat: float, lon: float, refresh: bool = False) -> dict[str, Any] | None:
    """Availability facts for the block that contains the point. None = no answer this run."""
    geoid = census_block(lat, lon)
    if not geoid:
        return None
    rows = block_records(geoid, refresh=refresh)
    if rows is None:
        return None
    out = summarize(rows)
    out["block"] = geoid
    out["vintage"] = service_vintage()
    return out
