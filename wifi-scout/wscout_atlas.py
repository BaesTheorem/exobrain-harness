"""How steady each internet provider is in a metro area, from RIPE Atlas probes.

RIPE Atlas is a public measurement network: volunteers host small probes on
their own lines, and every probe pings fixed targets every 4 minutes. The
results are public. For the probes within 40 km of a city this lane reads:

- the share of time each probe was connected since its first day (an outage of
  the line or of the host's power both count, so the figure is a floor), and
- packet loss and round-trip spread to one fixed target over the last 12 hours.

What this evidence means: it is a measured statement about a provider's lines
in this metro, for example "11 Google Fiber probes in Kansas City, median
connected time 99.3%, loss 0.02%". It says nothing about one venue. The model
uses it to check its reliability prior for a technology against local data. A
provider with no probe here gets no figure, and the report says so.
"""

from __future__ import annotations

from statistics import median
from typing import Any

from wscout_net import get_json
from wscout_paths import cached, now

API = "https://atlas.ripe.net/api/v2"
PING_K_ROOT = 1001   # built-in measurement: ping to k.root-servers.net from every probe
ACCESS_TAGS = {"home", "fibre", "ftth", "fttb", "fttp", "cable", "dsl", "adsl", "vdsl", "vdsl2", "office", "lte", "5g", "docsis"}
ACCESS_WORDS = ("fiber", "at&t", "att-internet", "comcast", "charter", "spectrum", "verizon", "t-mobile", "centurylink",
                "lumen", "consolidated", "everfast", "city of", "telephone", "cable", "broadband", "communications", "midco")
HOSTING_WORDS = ("amazon", "ionos", "wholesale internet", "serverforge", "datacenter", "data center", "hosting", "cloud",
                 "advin", "tritan", "misaka", "quantum networks", "vultr", "digitalocean", "linode", "hetzner", "ovh")


def holder(asn: int) -> str:
    def fetch() -> str | None:
        d = get_json("https://stat.ripe.net/data/as-overview/data.json", params={"resource": f"AS{asn}"}, timeout=25)
        try:
            return d["data"]["holder"] or "?"
        except (TypeError, KeyError):
            return None

    return cached(f"as-holder-{asn}", 365, fetch).data or "?"


def is_access(name: str, tags: set[str]) -> bool:
    low = name.lower()
    if any(w in low for w in HOSTING_WORDS):
        return False
    return bool(tags & ACCESS_TAGS) or any(w in low for w in ACCESS_WORDS)


def metro(lat: float, lon: float, radius_km: float = 40.0, refresh: bool = False, fetch: bool = True) -> dict[str, Any]:
    """{"asns": {asn: {...}}, "probes": n, "at": epoch}. Empty "asns" with "probes" 0 = no answer.

    With `fetch` False the function reads only what an earlier run kept (a ranking must not wait 60 s for it).
    """

    def pull() -> dict | None:
        d = get_json(f"{API}/probes/", timeout=40, params={
            "radius": f"{lat:.4f},{lon:.4f}:{radius_km:g}", "status": "1", "page_size": "200",
            "fields": "id,asn_v4,first_connected,total_uptime,tags"})
        if not isinstance(d, dict) or "results" not in d:
            return None
        by_asn: dict[int, list[dict]] = {}
        for p in d["results"]:
            if p.get("asn_v4"):
                by_asn.setdefault(p["asn_v4"], []).append(p)
        out: dict[str, dict] = {}
        t1 = int(now())
        t0 = t1 - 12 * 3600
        for asn, probes in by_asn.items():
            name = holder(asn)
            tags = {t.get("slug", "") for p in probes for t in (p.get("tags") or [])}
            if not is_access(name, tags):
                continue
            ups = []
            for p in probes:
                age = t1 - (p.get("first_connected") or t1)
                if age > 180 * 86400 and p.get("total_uptime"):
                    ups.append(min(1.0, p["total_uptime"] / age))
            ids = ",".join(str(p["id"]) for p in probes[:8])
            res = get_json(f"{API}/measurements/{PING_K_ROOT}/results/", timeout=60,
                           params={"probe_ids": ids, "start": str(t0), "stop": str(t1), "format": "json"})
            # Loss for each probe. A probe that gets no reply at all has a filter in front of it, which says nothing of the line.
            per: dict[int, list[int]] = {}
            spreads, rtts = [], []
            for r in res if isinstance(res, list) else []:
                tally = per.setdefault(r.get("prb_id", 0), [0, 0])
                tally[0] += r.get("sent") or 0
                tally[1] += r.get("rcvd") or 0
                if r.get("min", -1) > 0 and r.get("max", -1) > 0:
                    spreads.append(r["max"] - r["min"])
                    rtts.append(r["min"])
            losses = [100.0 * (1 - got / sent) for sent, got in per.values() if sent and got]
            out[str(asn)] = {
                "name": name, "probes": len(probes), "measured": len(losses),
                "connected_share": round(median(ups), 4) if ups else None,
                "loss_pct": round(median(losses), 3) if losses else None,
                "worst_loss_pct": round(max(losses), 2) if losses else None,
                "rtt_ms": round(median(rtts), 1) if rtts else None,
                "spread_ms": round(median(spreads), 2) if spreads else None,
                "samples": sum(sent for sent, _ in per.values()),
            }
        return {"asns": out, "probes": len(d["results"])}

    key = f"atlas-metro2-{lat:.2f}-{lon:.2f}-{radius_km:g}"
    c = cached(key, 7, pull, refresh=refresh) if fetch else cached(key, 3650, lambda: None)
    out: dict[str, Any] = dict(c.data or {"asns": {}, "probes": 0})
    out["at"] = c.at
    return out
