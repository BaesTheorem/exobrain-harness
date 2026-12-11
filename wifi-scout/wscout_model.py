"""From evidence to a forecast: how fast and how steady is the Wi-Fi of a venue.

No remote source measures a venue's Wi-Fi. Each one constrains a part of the
chain that decides it:

    line into the building -> radio hardware -> people who share both

The model draws that chain many times (Monte Carlo). Each draw picks a line
technology, a line rate, a hardware class, a number of active devices, a
possible limit for each client, and a possible bad session. Evidence changes
the odds of each pick:

- FCC block records: which technologies can reach the address at all.
- Ookla tile: the upload/download ratio of real tests in the map tile shows
  the mix of fiber and cable lines there.
- Hardware vendors of the access points at the address (Apple's Wi-Fi
  database): the class of the radio, the number of access points, and for
  provider gateways a hint of the line.
- A library's E-Rate contract: the line rate itself.
- A leaked address: the provider of the line.
- Testimony: reports of good or bad sessions move the bad-session rate, and
  reports of "no Wi-Fi" move the chance that there is Wi-Fi at all.

One factor is outside the chain: the chance that the venue is open under its
name (`p_open`). It comes from the venue list and from the place search of
Apple Maps, and it multiplies the chance of a good session.

INVARIANTS
- Every number in PRIORS is a prior from general knowledge of the trade. None
  of them is fitted to data. `wifi-scout validate` is the check, and it needs
  on-site measurements to say anything. The one exception is the open factor
  of the place search ("maps_open", "maps_agree"): those values are estimates
  from one comparison with a city license list, and the comment there gives
  the counts.
- On-site measurements never enter a forecast. They are held out, so the
  validation compares a forecast with data that the model did not see.
- A forecast is deterministic: the random stream is seeded by the venue id,
  and the draws occur in a fixed order, so two runs agree and a run with one
  source removed differs only because of that source.
"""

from __future__ import annotations

import hashlib
import math
import random
from typing import Any

N_SAMPLES = 3000
LANES = ("erate", "leak", "rf", "wigle", "fcc", "ookla", "testimony", "osm")
CLASSES = ("enterprise", "managed", "mesh", "isp_gateway", "consumer", "cellular", "unknown")
TECHS = ("fiber", "cable", "fwa", "dsl")

PRIORS: dict[str, Any] = {
    # What a good session needs: a video call with screen share, and uploads that do not stall.
    "need": {"down": 25.0, "up": 5.0},
    # Share of small-business lines by technology where fiber and cable can both reach the address.
    "tech_takeup": {"fiber": 0.45, "cable": 0.45, "fwa": 0.07, "dsl": 0.03},
    # A venue with many users buys a business fiber line more often than a cafe does: multiplier on the fiber odds.
    "fiber_by_kind": {"library": 4.0, "coworking": 2.5, "hotel": 2.0},
    # The plan a small business buys, Mbps: median download, spread (sd of the log), and upload.
    "line": {
        "fiber": {"down": 500.0, "sd": 0.75, "up_ratio": (0.6, 1.0)},
        "cable": {"down": 300.0, "sd": 0.60, "up": 20.0, "up_sd": 0.5},
        "fwa": {"down": 120.0, "sd": 0.70, "up": 15.0, "up_sd": 0.6},
        "dsl": {"down": 25.0, "sd": 0.70, "up": 3.0, "up_sd": 0.6},
    },
    # Typical residential rates behind an Ookla tile mean, used to turn the tile's up/down ratio into a fiber share.
    "ookla_mix": {"fiber": (600.0, 500.0), "cable": (350.0, 25.0)},
    "ookla_strength": 30.0,     # tests in a tile that count as much as the FCC prior
    # What one laptop gets from one access point with clean air, Mbps: median and spread.
    "radio_cap": {"enterprise": (300.0, 0.45), "managed": (250.0, 0.50), "mesh": (150.0, 0.55), "isp_gateway": (120.0, 0.60),
                  "consumer": (120.0, 0.60), "cellular": (100.0, 0.60), "unknown": (120.0, 0.65)},
    # Hardware class of a venue when no access point is seen at its address.
    "class_by_kind": {
        "cafe": {"isp_gateway": 0.38, "mesh": 0.20, "managed": 0.17, "consumer": 0.17, "enterprise": 0.08},
        "bookstore": {"isp_gateway": 0.38, "mesh": 0.20, "managed": 0.17, "consumer": 0.17, "enterprise": 0.08},
        "coworking": {"managed": 0.40, "enterprise": 0.35, "mesh": 0.15, "isp_gateway": 0.05, "consumer": 0.05},
        "library": {"enterprise": 0.75, "managed": 0.20, "consumer": 0.05},
        "hotel": {"enterprise": 0.70, "managed": 0.20, "consumer": 0.10},
        "other": {"isp_gateway": 0.35, "enterprise": 0.25, "managed": 0.15, "mesh": 0.10, "consumer": 0.15},
    },
    "evidence_share": 0.85,     # how far seen hardware can replace the prior by kind
    "fleet_bonus": 3.0,         # three or more access points of one managed vendor are a deployment, not neighbors
    # Active devices on the network at a busy hour: median and spread.
    "users": {"cafe": (8.0, 0.6), "bookstore": (5.0, 0.6), "coworking": (25.0, 0.6), "library": (40.0, 0.7),
              "hotel": (15.0, 0.7), "other": (8.0, 0.7)},
    "demand": {"down": 2.0, "up": 0.25, "sd": 0.6},  # mean Mbps that one active device takes, and the spread of the total
    "airtime": 0.04,            # each more device on an access point costs this share of the radio
    "air_floor": 0.30,          # the most that neighbors' radios can cost
    "air_per_box": 200.0,       # access points within 60 m that cost all of `air_floor`
    # A limit for each client: chance that the venue sets one, and its median Mbps.
    "client_cap": {"library": (0.30, 50.0), "hotel": (0.60, 20.0), "cafe": (0.12, 25.0), "bookstore": (0.12, 25.0),
                   "coworking": (0.05, 100.0), "other": (0.25, 15.0)},
    "overhead": 0.92,           # protocol overhead between the link rate and what a speed test shows
    # Chance that a session has trouble (dropouts, a stalled router, an outage), by line and by hardware.
    "trouble_line": {"fiber": 0.015, "cable": 0.035, "fwa": 0.10, "dsl": 0.08},
    "trouble_box": {"enterprise": 0.02, "managed": 0.03, "mesh": 0.05, "isp_gateway": 0.08, "consumer": 0.10,
                    "cellular": 0.10, "unknown": 0.08},
    "trouble_strength": 6.0,    # sessions of experience that the trouble prior is worth
    "neg_report": 1.5,          # a bad report counts more than a good one: people report trouble less often than they have it
    "rec_report": 0.35,         # a plain recommendation as a place to work
    "rec_cap": 4.0,             # the most weight that plain recommendations can have: a name match can be wrong
    "directory": {"high": (2.5, 0.0), "medium": (0.8, 0.6), "low": (0.0, 3.0)},   # (good, bad) sessions for a crowd rating
    # Chance that a venue of this kind has Wi-Fi for visitors at all.
    # "library_other": a university, law or office library, where a visitor can find a closed door or a login.
    "wifi_exists": {"library": 0.99, "library_other": 0.65, "coworking": 0.99, "hotel": 0.92, "cafe": 0.88, "bookstore": 0.60,
                    "other": 0.60},
    # ISP gateway vendors at the address: a multiplier on the odds of a line technology.
    "hint": {"cable": {"cable": 2.0}, "google-fiber": {"fiber": 1.3}, "att": {"fiber": 1.3, "dsl": 2.0}, "fwa": {"fwa": 4.0},
             "regional-fiber": {"fiber": 2.0}, "att-or-fwa": {"fwa": 1.5, "fiber": 1.2}, "cable-or-att": {}},
    "provider_known": 6.0,      # multiplier when a public record names the provider of the line
    # Chance that a venue is open under its name when the venue list has a different name at the same address.
    # "replaced": two sources have the other name. "shared": one source for each name.
    "open": {"replaced": 0.3, "shared": 0.6},
    # The same chance when the place search of Apple Maps has an answer for the venue's name at its position
    # (`wscout_places`). First value: the venue list shows no second name at the address. Second value: it shows one.
    # These eight values and "maps_agree" are estimates from one comparison (Kansas City, 2026-12-11, 396 venues), not
    # priors of the trade. Hotels and libraries were not in the comparison. Of the venues with a city business license
    # at their address, the license had the venue's name for 46% of the "open" answers (41 of 89) and for 1 of the 28
    # other answers. Five venues were closed by a news page or by a license in a different name at the address, and
    # two of them still had the answer "open". Thus "open" is not 1. `wifi-scout validate` shows the answers for the
    # venues that the user recorded as closed.
    "maps_open": {"open": (0.88, 0.9), "renamed": (0.08, 0.04), "moved": (0.15, 0.05), "absent": (0.2, 0.1)},
    # "open", when the two sources of the venue list both have the venue (or the user added it). In the comparison,
    # the license had the name for 60% of these venues (24 of 40) and for 35% of the venues with one list source.
    "maps_agree": 0.95,
    # The user recorded that the venue is closed (`wifi-scout status NAME --closed HOW`). Not 0: a venue can open again.
    "closed_record": 0.02,
    # WiGLE has access points that carry the venue's name (`wscout_wigle`). Their class replaces this share of the
    # guess from position, which cannot say whose hardware it is.
    "wigle_share": 0.9,
    # The venue's network name was on the air in the last year: the venue operates. Not 1: a name can stay on the
    # air for some weeks after a venue closes.
    "wigle_recent": 0.97,
}
PROVIDER_TECH = (("google fiber", "fiber"), ("research and education", "fiber"), ("morenet", "fiber"), ("kanren", "fiber"),
                 ("everfast", "fiber"), ("consolidated", "fiber"), ("unite private", "fiber"), ("zayo", "fiber"),
                 ("lumen", "fiber"), ("level 3", "fiber"), ("cogent", "fiber"), ("at&t", "fiber"), ("charter", "cable"),
                 ("spectrum", "cable"), ("comcast", "cable"), ("cox", "cable"), ("mediacom", "cable"), ("t-mobile", "fwa"),
                 ("verizon", "fwa"), ("university", "fiber"))


def provider_tech(holder: str) -> str | None:
    low = holder.lower()
    return next((tech for word, tech in PROVIDER_TECH if word in low), None)


def _normalize(w: dict[str, float]) -> dict[str, float]:
    total = sum(max(0.0, v) for v in w.values())
    return {k: max(0.0, v) / total for k, v in w.items()} if total > 0 else {k: 1.0 / len(w) for k in w}


def fiber_share_from_ratio(ratio: float) -> float:
    """The share of fiber lines that gives this mean-upload / mean-download ratio in a mix of fiber and cable lines."""
    (df, uf), (dc, uc) = PRIORS["ookla_mix"]["fiber"], PRIORS["ookla_mix"]["cable"]
    den = (uf - uc) - ratio * (df - dc)
    if den <= 0:
        return 1.0
    return min(1.0, max(0.0, (ratio * dc - uc) / den))


def ookla_pick(ookla: dict | None) -> dict | None:
    """The fixed-line speed summary to use: the venue's tile when it has 10 tests, else the 3 x 3 block around it."""
    fixed = (ookla or {}).get("fixed") or {}
    tile, area = fixed.get("tile"), fixed.get("area")
    if tile and (tile.get("tests") or 0) >= 10 and tile.get("up_down_ratio"):
        return {**tile, "scope": "tile"}
    if area and area.get("up_down_ratio"):
        return {**area, "scope": "area"}
    return None


def tech_weights(ev: dict, use: set[str]) -> dict[str, float]:
    """Probability of each line technology for the venue."""
    w = dict(PRIORS["tech_takeup"])
    fcc = ev.get("fcc") if "fcc" in use else None
    if fcc:
        fa, ca = min(1.0, fcc.get("fiber_share") or 0.0), min(1.0, fcc.get("cable_share") or 0.0)
        w["fiber"] = 0.45 * fa + 0.03       # 0.03: a dedicated business line that the consumer records do not show
        w["cable"] = 0.45 * ca + 0.03
        w["dsl"] = 0.03 if (fcc.get("providers") or {}).get("copper") else 0.01
        w["fwa"] = 0.07 + (0.25 if fa + ca < 0.1 else 0.0)
    w = _normalize(w)
    w["fiber"] *= PRIORS["fiber_by_kind"].get(ev["venue"].get("kind", ""), 1.0)
    w = _normalize(w)
    pick = ookla_pick(ev.get("ookla")) if "ookla" in use else None
    if pick:
        f = fiber_share_from_ratio(pick["up_down_ratio"])
        s = pick["tests"] / (pick["tests"] + PRIORS["ookla_strength"])
        wired = w["fiber"] + w["cable"]
        if wired > 0:
            share = (w["fiber"] / wired) * (1 - s) + f * s
            w["fiber"], w["cable"] = wired * share, wired * (1 - share)
    rf = ev.get("rf") if "rf" in use else None
    at = max(1, (rf or {}).get("boxes_at") or 1)
    for hint, count in ((rf or {}).get("isp_hints_at") or {}).items():
        for tech, mult in PRIORS["hint"].get(hint, {}).items():
            w[tech] *= mult ** min(1.0, count / at)     # a gateway among many access points can be a neighbor's
    for hit in (ev.get("leak") or []) if "leak" in use else []:
        tech = provider_tech(hit.get("holder") or "")
        if tech:
            w[tech] *= PRIORS["provider_known"]
            break
    best = ((ev.get("erate") or {}).get("best") or {}) if "erate" in use else {}
    if best:
        w = {t: (1.0 if t == "fiber" else 0.0) for t in TECHS}   # an E-Rate line at this speed is fiber
    return _normalize(w)


def _class_guess(ev: dict, use: set[str]) -> dict[str, float]:
    """Probability of each hardware class from the kind of venue and the access points near its position."""
    kind = ev["venue"].get("kind", "other")
    prior = {c: PRIORS["class_by_kind"].get(kind, PRIORS["class_by_kind"]["other"]).get(c, 0.0) for c in CLASSES}
    rf = ev.get("rf") if "rf" in use else None
    seen = {c: float(n) for c, n in ((rf or {}).get("classes_at") or {}).items() if c in CLASSES}
    if not rf or not seen:
        return _normalize(prior)
    for b in (rf.get("nearest") or [])[:1]:
        seen[b["cls"]] = seen.get(b["cls"], 0.0) + math.exp(-b["dist_m"] / 15.0)   # the nearest one is the best guess
    if rf.get("top_vendor_boxes", 0) >= 3:
        for cls in ("enterprise", "managed"):
            if seen.get(cls, 0) >= 3:
                seen[cls] *= PRIORS["fleet_bonus"]
    total = sum(seen.values())
    s = PRIORS["evidence_share"] * min(1.0, total / 2.0)
    return _normalize({c: (1 - s) * prior[c] + s * seen.get(c, 0.0) / total for c in CLASSES})


def class_weights(ev: dict, use: set[str]) -> dict[str, float]:
    """Probability of each hardware class for the venue's access point. Access points that carry the venue's network
    name (WiGLE) go before the guess from position."""
    base = _class_guess(ev, use)
    named = {c: float(n) for c, n in ((_wigle(ev, use) or {}).get("classes") or {}).items() if c in CLASSES}
    if not named:
        return base
    total, s = sum(named.values()), PRIORS["wigle_share"]
    return _normalize({c: (1 - s) * base[c] + s * named.get(c, 0.0) / total for c in CLASSES})


def _wigle(ev: dict, use: set[str]) -> dict | None:
    w = ev.get("wigle") if "wigle" in use else None
    return w if w and w.get("boxes") else None


def access_points(ev: dict, use: set[str]) -> int:
    """How many access points serve the venue: the count of the largest vendor at the address, at least 1."""
    rf = ev.get("rf") if "rf" in use else None
    named = int((_wigle(ev, use) or {}).get("boxes") or 0)
    if not rf:
        return max(named, {"library": 6, "hotel": 6, "coworking": 3}.get(ev["venue"].get("kind", ""), 1))
    return max(1, named, int(rf.get("top_vendor_boxes") or 1))


def testimony_counts(ev: dict, use: set[str]) -> tuple[float, float, float, float]:
    """(good sessions, bad sessions, weight that Wi-Fi exists, weight that there is none) from testimony."""
    if "testimony" not in use:
        return 0.0, 0.0, 0.0, 0.0
    t = ev.get("testimony") or {}
    w = t.get("weights") or {}
    named = min(w.get("work_rec", 0.0) + w.get("work_pos", 0.0), PRIORS["rec_cap"])
    good = w.get("wifi_pos", 0.0) + PRIORS["rec_report"] * named
    bad = PRIORS["neg_report"] * w.get("wifi_neg", 0.0)
    exists = w.get("wifi_pos", 0.0) + w.get("wifi_neg", 0.0) + w.get("has_wifi", 0.0)
    none = w.get("no_wifi", 0.0)
    lf = t.get("laptopfriendly")
    if lf:
        g, b = PRIORS["directory"].get(lf.get("wifi", ""), (0.0, 0.0))
        good, bad, exists = good + g, bad + b, exists + 2.0
    return good, bad, exists, none


def is_public_library(ev: dict) -> bool:
    """A library that files for E-Rate, or that has "public library" in its name. The others can be closed to visitors."""
    return bool((ev.get("erate") or {}).get("entity")) or "public library" in ev["venue"].get("name", "").lower()


def p_open(ev: dict) -> float:
    """The chance that the venue is open under this name, from the venue list and the place search of Apple Maps.
    1 when the search has no answer and the venue list shows no second name at the address. A record from the user
    that the venue is closed (`wifi-scout status NAME --closed HOW`) goes before the two sources. A network with the
    venue's name that WiGLE saw in the last year is evidence that the venue operates."""
    if (ev.get("venue") or {}).get("closed"):
        return PRIORS["closed_record"]
    venue = ev.get("venue") or {}
    on_air = PRIORS["wigle_recent"] if (ev.get("wigle") or {}).get("recent") else 0.0
    listing = ev.get("listing") or {}
    level, status = listing.get("level"), (ev.get("maps") or {}).get("status")
    pair = PRIORS["maps_open"].get(status)
    # When the search has both names at the address, it cannot say which one is open: the venue list decides.
    if pair and not (status == "open" and level and listing.get("other_status") == "open"):
        if status == "open" and not level and sum(1 for src in ("osm", "overture") if venue.get(src)) != 1:
            return max(on_air, PRIORS["maps_agree"])
        return max(on_air, pair[1] if level else pair[0])
    return max(on_air, PRIORS["open"].get(level, 1.0)) if level else 1.0


def p_wifi_exists(ev: dict, use: set[str]) -> float:
    kind = ev["venue"].get("kind", "other")
    p = PRIORS["wifi_exists"].get(kind, 0.6)
    if kind == "library" and not is_public_library(ev):
        p = PRIORS["wifi_exists"]["library_other"]
    tag = ((ev["venue"].get("tags") or {}).get("internet_access") or "") if "osm" in use else ""
    if tag in ("wlan", "yes", "wifi"):
        p = max(p, 0.97)
    elif tag == "no":
        p = min(p, 0.03)
    _, _, exists, none = testimony_counts(ev, use)
    p = 1.0 - (1.0 - p) * 0.5 ** exists
    p *= 0.3 ** none
    rf = ev.get("rf") if "rf" in use else None
    if rf and rf.get("boxes_at") == 0 and (rf.get("boxes_surveyed") or 0) >= 30:
        p *= 0.85     # the sample shows the area and shows no access point at the address
    if _wigle(ev, use):
        p = max(p, 0.97)     # a network with the venue's name is on record
    return min(0.995, max(0.005, p))


def _pick(weights: dict[str, float], u: float) -> str:
    acc = 0.0
    for k, w in weights.items():
        acc += w
        if u <= acc:
            return k
    return next(reversed(weights))


def quantile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    i = q * (len(sorted_values) - 1)
    lo, hi = int(math.floor(i)), int(math.ceil(i))
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (i - lo)


def simulate(ev: dict, use: set[str], need: dict[str, float], n: int = N_SAMPLES, trouble_scale: dict | None = None) -> dict:
    """The Monte Carlo core. Returns the samples' summary for one set of sources."""
    venue = ev["venue"]
    kind = venue.get("kind", "other")
    seed = int(hashlib.sha1(venue.get("id", venue.get("name", "")).encode()).hexdigest()[:12], 16)
    rng = random.Random(seed)
    techs, classes = tech_weights(ev, use), class_weights(ev, use)
    n_ap = access_points(ev, use)
    rf = ev.get("rf") if "rf" in use else None
    air = 1.0 - min(PRIORS["air_floor"], ((rf or {}).get("boxes_near") or 20) / PRIORS["air_per_box"] * PRIORS["air_floor"])
    best = ((ev.get("erate") or {}).get("best") or {}) if "erate" in use else {}
    good_t, bad_t, _, _ = testimony_counts(ev, use)
    k = PRIORS["trouble_strength"]
    users_med, users_sd = PRIORS["users"].get(kind, PRIORS["users"]["other"])
    cap_p, cap_med = PRIORS["client_cap"].get(kind, PRIORS["client_cap"]["other"])
    scale = trouble_scale or {}
    downs, ups, ok, trouble_sum = [], [], 0, 0.0
    for _ in range(n):
        u_tech, z_line, u_ratio, z_up, u_cls, z_radio, z_users, z_burst, u_cap, z_cap, u_trouble, u_bad = (
            rng.random(), rng.gauss(0, 1), rng.random(), rng.gauss(0, 1), rng.random(), rng.gauss(0, 1), rng.gauss(0, 1),
            rng.gauss(0, 1), rng.random(), rng.gauss(0, 1), rng.random(), rng.random())
        tech, cls = _pick(techs, u_tech), _pick(classes, u_cls)
        if best.get("down_mbps"):
            line_d = float(best["down_mbps"])
            line_u = float(best.get("up_mbps") or line_d)
        else:
            spec = PRIORS["line"][tech]
            line_d = spec["down"] * math.exp(spec["sd"] * z_line)
            if "up_ratio" in spec:
                lo, hi = spec["up_ratio"]
                line_u = line_d * (lo + (hi - lo) * u_ratio)
            else:
                line_u = min(line_d, spec["up"] * math.exp(spec["up_sd"] * z_up))
        users = max(1.0, users_med * math.exp(users_sd * z_users))
        burst = math.exp(PRIORS["demand"]["sd"] * z_burst)
        free_d = max(0.03 * line_d, line_d - users * PRIORS["demand"]["down"] * burst)
        free_u = max(0.03 * line_u, line_u - users * PRIORS["demand"]["up"] * burst)
        cap, cap_sd = PRIORS["radio_cap"][cls]
        radio = cap * math.exp(cap_sd * z_radio) * air / (1.0 + PRIORS["airtime"] * users / n_ap)
        down = min(free_d, radio) * PRIORS["overhead"]
        up = min(free_u, radio * 0.7) * PRIORS["overhead"]
        if u_cap < cap_p:
            limit = cap_med * math.exp(0.5 * z_cap)
            down, up = min(down, limit), min(up, limit)
        q0 = 1.0 - (1.0 - PRIORS["trouble_line"][tech] * scale.get(tech, 1.0)) * (1.0 - PRIORS["trouble_box"][cls])
        q = (q0 * k + bad_t) / (k + good_t + bad_t)
        trouble_sum += q
        if u_trouble < q:
            down, up = down * 0.25 * u_bad, up * 0.25 * u_bad
        elif down >= need["down"] and up >= need["up"]:
            ok += 1
        downs.append(down)
        ups.append(up)
    downs.sort()
    ups.sort()
    p_exists = p_wifi_exists(ev, use)
    still_open = p_open(ev)
    return {
        "down": {q: round(quantile(downs, v), 1) for q, v in (("p10", 0.1), ("p50", 0.5), ("p90", 0.9))},
        "up": {q: round(quantile(ups, v), 1) for q, v in (("p10", 0.1), ("p50", 0.5), ("p90", 0.9))},
        "p_open": still_open,
        "p_wifi": round(p_exists, 3),
        "p_trouble": round(trouble_sum / n, 3),
        "p_good_if_wifi": round(ok / n, 3),
        "p_good": round(still_open * p_exists * ok / n, 3),
        "tech": {t: round(p, 2) for t, p in techs.items()},
        "hardware": {c: round(p, 2) for c, p in classes.items() if p >= 0.005},
        "access_points": n_ap,
    }


def lanes_present(ev: dict) -> set[str]:
    """The sources that have something to say about this venue."""
    out = set()
    if (ev.get("erate") or {}).get("best"):
        out.add("erate")
    if ev.get("leak"):
        out.add("leak")
    if ev.get("rf") and ev["rf"].get("boxes_surveyed"):
        out.add("rf")
    if (ev.get("wigle") or {}).get("boxes"):
        out.add("wigle")
    if ev.get("fcc"):
        out.add("fcc")
    if ookla_pick(ev.get("ookla")):
        out.add("ookla")
    t = ev.get("testimony") or {}
    if t.get("weights") or t.get("laptopfriendly"):
        out.add("testimony")
    if (ev["venue"].get("tags") or {}).get("internet_access"):
        out.add("osm")
    return out


def confidence(ev: dict) -> float:
    """0 to 1: how much of the forecast rests on facts about this venue, and how much on priors by kind."""
    parts = []
    if (ev.get("erate") or {}).get("best"):
        parts.append(0.6)
    good, bad, exists, none = testimony_counts(ev, set(LANES))
    said = good + bad + none
    if said > 0:
        parts.append(min(0.6, 1.0 - 0.75 ** said))
    rf = ev.get("rf") or {}
    if rf.get("nearest"):
        near = rf["nearest"][0]
        clear = near["dist_m"] <= 15 and near["cls"] != "unknown" and (rf.get("boxes_near") or 0) < 15
        parts.append(0.3 if clear else 0.15)     # in a dense block the nearest access point can be a neighbor's
    if (ev.get("wigle") or {}).get("boxes"):
        parts.append(0.4)     # the venue's own access points, by name
    pick = ookla_pick(ev.get("ookla"))
    if pick:
        parts.append(0.15 if pick["scope"] == "tile" and pick["tests"] >= 30 else 0.07)
    if ev.get("fcc"):
        parts.append(0.1)
    if (ev["venue"].get("tags") or {}).get("internet_access"):
        parts.append(0.1)
    if ev.get("leak"):
        parts.append(0.15)
    miss = 1.0
    for p in parts:
        miss *= 1.0 - p
    return round(1.0 - miss, 2)


def confidence_word(c: float) -> str:
    return "high" if c >= 0.7 else "medium" if c >= 0.4 else "low"


def forecast(ev: dict, need: dict[str, float] | None = None, drivers: bool = False, n: int = N_SAMPLES,
             trouble_scale: dict | None = None) -> dict[str, Any]:
    """The forecast for one venue. With `drivers`, also what each source adds (leave one source out)."""
    need = dict(need or PRIORS["need"])
    use = lanes_present(ev)
    out = simulate(ev, use, need, n, trouble_scale)
    out["confidence"] = confidence(ev)
    out["lanes"] = sorted(use)
    mobile = ((ev.get("ookla") or {}).get("mobile") or {})
    cell = mobile.get("tile") or mobile.get("area")
    if cell:
        out["cell"] = {"down": cell.get("down_mbps"), "up": cell.get("up_mbps"), "tests": cell.get("tests")}
    if drivers:
        base = simulate(ev, set(), need, n, trouble_scale)
        out["prior_only"] = {"p_good": base["p_good"], "down_p50": base["down"]["p50"]}
        out["drivers"] = []
        for lane in sorted(use):
            without = simulate(ev, use - {lane}, need, n, trouble_scale)
            out["drivers"].append({"lane": lane, "p_good": round(out["p_good"] - without["p_good"], 3),
                                   "down_p50": round(out["down"]["p50"] - without["down"]["p50"], 1)})
        out["drivers"].sort(key=lambda d: -abs(d["p_good"]))
    return out


def trouble_scale_from_atlas(atlas: dict | None) -> dict[str, float]:
    """A metro correction to the line-trouble prior, from RIPE Atlas probes on real lines of a provider.

    Used only for a provider with 3 or more probes. Loss above 1% doubles the
    prior for that technology, and loss below 0.1% takes one fifth off.
    """
    out: dict[str, float] = {}
    for rec in ((atlas or {}).get("asns") or {}).values():
        tech = provider_tech(rec.get("name") or "")
        loss = rec.get("loss_pct")
        if not tech or loss is None or (rec.get("measured") or 0) < 3:
            continue
        out[tech] = 2.0 if loss > 1.0 else 0.8 if loss < 0.1 else 1.0
    return out


def spearman(xs: list[float], ys: list[float]) -> float | None:
    """Rank correlation. None with less than 3 pairs or with no spread."""
    if len(xs) != len(ys) or len(xs) < 3:
        return None

    def ranks(v: list[float]) -> list[float]:
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for m in range(i, j + 1):
                r[order[m]] = (i + j) / 2.0 + 1.0
            i = j + 1
        return r

    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    sx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    sy = math.sqrt(sum((b - my) ** 2 for b in ry))
    if sx == 0 or sy == 0:
        return None
    return round(sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True)) / (sx * sy), 3)
