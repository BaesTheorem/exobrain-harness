"""Radio survey of a venue from the access points on record near it.

This is the remote form of the site survey that a wireless engineer does with
a laptop: which hardware is here, how many physical access points, which bands,
and how crowded each channel is. The input is the list from wscout_apple.

What the numbers can and cannot say:

- Position error is tens of meters. In a row of shops, the radios "near the
  venue" include the neighbors. Thus density and channel crowding are solid
  (the neighbors' radios do share the air), and "the venue owns this
  hardware" is a guess that the model gives a small weight.
- One physical access point shows as some addresses (one for each network
  name and band). `radio_key` joins them, so the counts are of boxes on the
  ceiling, not of addresses.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from wscout_oui import INFRA, normalize, vendor

# Radius (meters) inside which a radio counts as "at the venue", by venue kind.
VENUE_RADIUS = {"cafe": 25.0, "bookstore": 25.0, "coworking": 35.0, "library": 50.0, "hotel": 50.0, "other": 30.0}
NEAR_M = 60.0   # radius for the "air is shared with" counts

BLOCKS_5 = ((36, 48, "36-48"), (52, 64, "52-64"), (100, 112, "100-112"), (116, 128, "116-128"),
            (132, 144, "132-144"), (149, 161, "149-161"), (165, 177, "165-177"))


def band(channel: int | None) -> str:
    if channel is None:
        return "?"
    if 1 <= channel <= 14:
        return "2.4"
    if 32 <= channel <= 177:
        return "5"
    return "?"


def block(channel: int | None) -> str:
    """The channel group that a radio shares air with: 1/6/11 at 2.4 GHz, the 80 MHz block at 5 GHz."""
    if channel is None:
        return "?"
    if 1 <= channel <= 14:
        return "2.4:" + str(min((1, 6, 11), key=lambda c: abs(c - channel)))
    for lo, hi, name in BLOCKS_5:
        if lo <= channel <= hi:
            return "5:" + name
    return "?"


def radio_key(bssid: str) -> str:
    """Addresses of one physical access point share this key.

    Vendors make the extra addresses by a change to the first octet, to one bit
    of the third octet, or to the low digit of the last octet. The key drops
    those three parts.
    """
    p = normalize(bssid).split(":")
    if len(p) != 6:
        return bssid
    return f"{p[1]}:{p[3]}:{p[4]}:{p[5][0]}"


def analyze(aps: list[dict], kind: str = "other") -> dict[str, Any]:
    """Features of the radio environment. `aps` is the "aps" list of wscout_apple.survey()."""
    r_venue = VENUE_RADIUS.get(kind, VENUE_RADIUS["other"])
    boxes: dict[str, dict] = {}
    devices = 0
    for a in aps:
        v = vendor(a["bssid"])
        if v.cls not in INFRA:
            devices += 1
            continue
        key = radio_key(a["bssid"])
        box = boxes.setdefault(key, {"dist_m": a["dist_m"], "cls": v.cls, "vendor": v.name, "hint": v.isp_hint,
                                     "inferred": v.inferred, "channels": [], "addresses": 0})
        box["addresses"] += 1
        box["dist_m"] = min(box["dist_m"], a["dist_m"])
        if a.get("channel") is not None:
            box["channels"].append(a["channel"])
        # A registered name is better than an inferred one, and both are better than none.
        if v.name and (not box["vendor"] or (box["inferred"] and not v.inferred)):
            box.update(cls=v.cls, vendor=v.name, hint=v.isp_hint, inferred=v.inferred)

    all_boxes = sorted(boxes.values(), key=lambda b: b["dist_m"])
    at = [b for b in all_boxes if b["dist_m"] <= r_venue]
    near = [b for b in all_boxes if b["dist_m"] <= NEAR_M]

    def bands_of(b: dict) -> set[str]:
        return {band(c) for c in b["channels"]} - {"?"}

    cls_at = Counter(b["cls"] for b in at)
    vend_at = Counter(b["vendor"] or "unknown" for b in at)
    hints = Counter(b["hint"] for b in at if b["hint"])
    block_load: Counter = Counter()
    for b in near:
        for blk in {block(c) for c in b["channels"]} - {"?"}:
            block_load[blk] += 1
    load_24 = [n for k, n in block_load.items() if k.startswith("2.4:")]
    load_5 = [n for k, n in block_load.items() if k.startswith("5:")]
    five_at = [c for b in at for c in b["channels"] if band(c) == "5"]
    top_vendor, top_n = (vend_at.most_common(1) or [("", 0)])[0]
    managed = cls_at["enterprise"] + cls_at["managed"]
    return {
        "radius_m": r_venue,
        "boxes_at": len(at),                      # physical access points inside the venue radius
        "boxes_near": len(near),                  # ... inside NEAR_M: these share the air
        "boxes_surveyed": len(all_boxes),          # ... inside the whole survey circle
        "classes_at": dict(cls_at),
        "vendors_at": dict(vend_at.most_common(6)),
        "top_vendor": top_vendor, "top_vendor_boxes": top_n,
        "managed_share_at": round(managed / len(at), 2) if at else None,
        "nearest": [{"dist_m": b["dist_m"], "cls": b["cls"], "vendor": b["vendor"] or "unknown",
                     "inferred": b["inferred"], "bands": sorted(bands_of(b)), "names": b["addresses"]} for b in at[:5]],
        "has_5ghz_at": bool(five_at) if at else None,
        "dfs_share_at": round(sum(1 for c in five_at if 52 <= c <= 144) / len(five_at), 2) if five_at else None,
        "multi_name_boxes_at": sum(1 for b in at if b["addresses"] >= 3),
        "cochannel_24_near": round(sum(load_24) / len(load_24), 1) if load_24 else 0.0,
        "cochannel_5_near": round(sum(load_5) / len(load_5), 1) if load_5 else 0.0,
        "worst_block_near": max(block_load.items(), key=lambda t: t[1]) if block_load else None,
        "isp_hints_at": dict(hints),
        "cellular_at": cls_at["cellular"],
        "devices_ignored": devices,
    }
