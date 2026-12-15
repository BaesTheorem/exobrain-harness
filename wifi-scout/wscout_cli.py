"""wifi-scout: forecast the Wi-Fi speed and reliability of a venue with no visit.

    wifi-scout discover              find venues around the configured center (OpenStreetMap + Overture Maps)
    wifi-scout add NAME --address A  put one venue in by hand
    wifi-scout pull                  download the Ookla speed-test tiles for the region (one time for each quarter)
    wifi-scout scan [QUERY]          collect evidence for venues that have none yet (--all to do them again)
    wifi-scout status [QUERY]        is each venue open under its name (the place search of Apple Maps)
    wifi-scout status QUERY --closed HOW   record that a venue is closed, with how you know it (--not-closed removes it)
    wifi-scout wigle [QUERY]         ask WiGLE which access points carry a venue's network name (a small number each day)
    wifi-scout auto                  measure the current network when it is new (a launchd job runs this)
    wifi-scout auto --assign KEY VENUE   say which venue a measured network belongs to
    wifi-scout testimony --refresh   fetch Reddit threads again (slow: the archive paces each search)
    wifi-scout rank                  the venues in order of the chance of a good session
    wifi-scout show QUERY            one venue: forecast, what each source adds, the evidence, the quotes
    wifi-scout measure QUERY         on site: measure the network and keep the result as ground truth
    wifi-scout validate              forecasts against measurements, and blind line guesses against contracts
    wifi-scout export > runs.csv     every logged speed test with its date and results, to share
    wifi-scout probe QUERY           ping the venue's own address from here, when a public record leaks one
    wifi-scout sources               each source: what it gives, how fresh it is, what is blocked
    wifi-scout config                show or change the center, the radius and the definition of a good session

A good session: Wi-Fi exists, download and upload are at or above the needed
speeds (25 and 5 Mbps by default), and the session has no dropout.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import wscout_atlas
import wscout_auto
import wscout_evidence as E
import wscout_measure
import wscout_model as M
import wscout_ookla
import wscout_oui
import wscout_places
import wscout_reviews
import wscout_venues as V
import wscout_whois
import wscout_wigle
from wscout_geo import haversine_m
from wscout_paths import DAY, cache_dir, now, parse_iso, state_dir
from wscout_paths import iso as paths_iso


def _need(cfg: dict) -> dict[str, float]:
    return {"down": float(cfg["need"]["down"]), "up": float(cfg["need"]["up"])}


def _origin(cfg: dict) -> tuple[tuple[float, float], str]:
    h = V.home()
    return (h, "home") if h else ((cfg["center"][0], cfg["center"][1]), cfg["center_name"])


def _select(venues: dict[str, dict], query: str | None, kind: str | None) -> list[dict]:
    pick = V.find(query, venues) if query else list(venues.values())
    return [v for v in pick if not kind or v["kind"] == kind]


def _one(venues: dict[str, dict], query: str) -> dict | None:
    hits = V.find(query, venues)
    if len(hits) == 1:
        return hits[0]
    if not hits:
        print(f"No venue matches '{query}'. Run `wifi-scout add` to put it in.")
    else:
        print(f"{len(hits)} venues match '{query}'. Use an id:")
        for v in hits[:12]:
            print(f"  {v['id']:46} {V.label(v)}")
    return None


CLOSED_MARK = 0.75      # `rank` marks a venue when the chance that it is open under its name is less than this


def _status_pass(pick: list[dict], refresh: bool = False) -> dict[str, dict]:
    """Ask the place search for the venues that are due. Returns the store of answers."""
    store = wscout_places.check(pick, refresh=refresh, log=print)
    if store is None:
        print("Place search: not available now (it needs a network, and macOS with the Swift compiler).")
        store = wscout_places.load()
    return store


def _atlas_scale(cfg: dict) -> dict[str, float]:
    return M.trouble_scale_from_atlas(wscout_atlas.metro(cfg["center"][0], cfg["center"][1], fetch=False))


def cmd_discover(a: argparse.Namespace) -> int:
    if a.center:
        lat, lon = (float(x) for x in a.center.split(","))
        V.set_config(center=[lat, lon], center_name=a.name or "custom center")
    if a.radius_km:
        V.set_config(radius_m=a.radius_km * 1000.0)
    cfg = V.config()
    lat, lon, radius = cfg["center"][0], cfg["center"][1], cfg["radius_m"]
    print(f"Center: {cfg['center_name']} ({lat:.4f}, {lon:.4f}), radius {radius / 1000:g} km")
    venues = V.load()
    found, where = V.discover(lat, lon, radius)
    if found is None:
        print(f"OpenStreetMap: no answer ({where})")
    else:
        venues, n = V.merge(venues, found)
        print(f"OpenStreetMap: {len(found)} places, {n} new")
    if not a.no_overture:
        print("Overture Maps: reading the places files (approximately 80 s) ...", flush=True)
        found, where = V.discover_overture(lat, lon, radius)
        if found is None:
            print(f"Overture Maps: no answer ({where})")
        else:
            venues, n = V.merge(venues, found)
            print(f"Overture Maps release {where}: {len(found)} places, {n} new")
    V.save(venues)
    kinds: dict[str, int] = {}
    for v in venues.values():
        kinds[v["kind"]] = kinds.get(v["kind"], 0) + 1
    print(f"{len(venues)} venues: " + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items(), key=lambda kv: -kv[1])))
    return 0


def cmd_add(a: argparse.Namespace) -> int:
    v = V.add_manual(a.name, a.address, a.kind, a.website or "")
    if not v:
        print(f"The geocoder did not find '{a.address}'.")
        return 1
    if v.get("existing"):
        print(f"Already in the list as {v['id']}: {V.label(v)}. Nothing added.")
        return 0
    print(f"Added {v['id']}: {V.label(v)} ({v['lat']}, {v['lon']}). Next: wifi-scout scan {v['id']}")
    return 0


def cmd_pull(_: argparse.Namespace) -> int:
    cfg = V.config()
    added = wscout_ookla.pull_region(cfg["center"][0], cfg["center"][1], cfg["radius_m"] + 6000.0, log=print)
    print(f"Ookla tiles added: {added}")
    return 0


def cmd_scan(a: argparse.Namespace) -> int:
    cfg = V.config()
    venues = V.load()
    pick = _select(venues, a.query, a.kind)
    if not (a.all or a.refresh or a.query):
        pick = [v for v in pick if not E.path(v["id"]).exists()]
    lat, lon = cfg["center"]
    pick.sort(key=lambda v: haversine_m(lat, lon, v["lat"], v["lon"]))
    if a.limit:
        pick = pick[:a.limit]
    if not pick:
        print("Nothing to scan: every selected venue has evidence. Use --all to collect it again.")
        return 0
    if not wscout_ookla.tile_stats(lat, lon).get("covered"):
        print("Note: no Ookla tiles for this region yet. Run `wifi-scout pull` and the speed-test source joins in.")
    wscout_oui.registry()     # one download, before the workers start
    states = tuple(cfg["states"])
    done = failed = 0
    with ThreadPoolExecutor(max_workers=max(1, a.workers)) as pool:
        jobs = {pool.submit(E.gather, v, states, a.refresh, a.deep): v for v in pick}
        for job in as_completed(jobs):
            v = jobs[job]
            done += 1
            try:
                ev = job.result()
            except Exception as e:     # noqa: BLE001 - one venue must not stop the scan; the error is shown
                failed += 1
                print(f"{100 * done // len(pick):3d}% [{done}/{len(pick)}] {V.label(v)[:60]}: FAILED {type(e).__name__}: {e}")
                continue
            rf = ev.get("rf") or {}
            got = [k for k in ("rf", "fcc", "erate", "leak") if ev.get(k)]
            print(f"{100 * done // len(pick):3d}% [{done}/{len(pick)}] {V.label(v)[:60]}: "
                  f"{rf.get('boxes_at', '?')} access points, sources {'+'.join(got) or 'none'}", flush=True)
    _status_pass(pick, a.refresh)
    wscout_atlas.metro(lat, lon)     # the provider record for the metro, one time each week
    print(f"Scanned {done - failed} venues" + (f", {failed} failed" if failed else "") + ". Next: wifi-scout rank")
    return 1 if failed and failed == done else 0


def _forecasts(cfg: dict, venues: dict[str, dict], n: int, only_scanned: bool = True) -> list[dict]:
    testimony = E.testimony_all(venues, cfg["laptopfriendly_city"], cfg["states"][0])
    scale = _atlas_scale(cfg)
    (olat, olon), _ = _origin(cfg)
    measured = wscout_measure.summary(wscout_measure.load())
    doubts, places = E.open_evidence(venues)
    rows = []
    for v in venues.values():
        ev = E.bundle(v, testimony, doubts, places)
        if only_scanned and not ev["scanned"]:
            continue
        fc = M.forecast(ev, _need(cfg), n=n, trouble_scale=scale)
        rows.append({"venue": v, "ev": ev, "fc": fc, "km": round(haversine_m(olat, olon, v["lat"], v["lon"]) / 1000.0, 1),
                     "measured": measured.get(v["id"])})
    rows.sort(key=lambda r: (-r["fc"]["p_good"], -r["fc"]["down"]["p10"]))
    return rows


def rank_score(fc: dict, runs: list[dict], need: dict[str, float], closed: bool) -> dict[str, Any]:
    """The chance of a good session that `rank` sorts by. A venue with speed runs uses its measured throughput in
    place of the forecast throughput: the share of runs that met the needed speeds. A visit shows that the venue is
    open and has Wi-Fi, unless the user later recorded it as closed. The chance of a dropout stays from the forecast,
    because one speed run cannot show it. The forecast itself does not change, so `validate` still compares the
    model with data that it did not see."""
    if not runs:
        return {"p_good": fc["p_good"], "basis": "forecast"}
    met = sum(1 for r in runs if r["down_mbps"] >= need["down"] and (r.get("up_mbps") or 0.0) >= need["up"])
    still_open = fc["p_open"] if closed else 1.0
    return {"p_good": round(still_open * (1.0 - fc["p_trouble"]) * met / len(runs), 3), "basis": "measured",
            "runs": len(runs), "runs_met": met}


def cmd_rank(a: argparse.Namespace) -> int:
    cfg = V.config()
    venues = V.load()
    rows = _forecasts(cfg, venues, n=M.N_SAMPLES)      # the same sample count as `show`, so the two commands agree
    if not rows:
        print("No scanned venues. Run `wifi-scout discover`, then `wifi-scout scan`.")
        return 1
    need = _need(cfg)
    runs: dict[str, list[dict]] = {}
    for rec in wscout_measure.load():
        if rec.get("down_mbps") is not None and rec.get("venue"):
            runs.setdefault(rec["venue"], []).append(rec)
    for r in rows:
        r["score"] = rank_score(r["fc"], runs.get(r["venue"]["id"], []), need, bool(r["venue"].get("closed")))
    rows.sort(key=lambda r: (-r["score"]["p_good"], -r["fc"]["down"]["p10"]))
    total = len(rows)
    if a.kind:
        rows = [r for r in rows if r["venue"]["kind"] == a.kind]
    if a.within:
        rows = [r for r in rows if r["km"] <= a.within]
    if a.min_confidence:
        rows = [r for r in rows if r["fc"]["confidence"] >= a.min_confidence]
    if a.no_chains:
        chains = wscout_reviews.chain_names(venues)
        rows = [r for r in rows if not wscout_reviews.is_chain(r["venue"], chains)]
    rows = rows[:a.top] if a.top else rows
    _, origin = _origin(cfg)
    if a.json:
        print(json.dumps([{"id": r["venue"]["id"], "name": r["venue"]["name"], "address": r["venue"].get("address", ""),
                           "kind": r["venue"]["kind"], "km": r["km"], "measured": r["measured"], "rank": r["score"],
                           "lines": [f"{k}: {t}" for k, t in E.describe(r["ev"])], **r["fc"]} for r in rows], indent=1))
        return 0
    print(f"{len(rows)} of {total} scanned venues. Good session: {need['down']:g} Mbps down, {need['up']:g} up, no dropout. "
          f"Distance from {origin}.")
    print(f"{'#':>3} {'good':>5} {'basis':9} {'down p10/p50/p90':>18} {'up p50':>7} {'km':>5}  {'kind':9} venue")
    for i, r in enumerate(rows, 1):
        fc, v, sc = r["fc"], r["venue"], r["score"]
        if sc["basis"] == "measured":
            m = r["measured"]
            basis, speeds = f"meas {sc['runs_met']}/{sc['runs']}", f"{'':>5} {m['down']:4.0f} {'':>6}  {m['up'] or 0:7.0f}"
            seen = f"   forecast {fc['p_good']:.0%}"
        else:
            d = fc["down"]
            basis, speeds = M.confidence_word(fc["confidence"]), f"{d['p10']:5.0f}/{d['p50']:4.0f}/{d['p90']:5.0f}  {fc['up']['p50']:7.0f}"
            seen = ""
        mark = " (closed)" if v.get("closed") else " (closed?)" if sc["basis"] == "forecast" and fc["p_open"] < CLOSED_MARK else ""
        print(f"{i:3d} {sc['p_good']:5.0%} {basis:9} {speeds} {r['km']:5.1f}  {v['kind']:9} {V.label(v)[:64]}{mark}{seen}")
    if any(r["measured"] for r in rows):
        print("meas k/n: the venue has n speed runs and k met the needed speeds. Its rank uses those runs in place of the "
              "forecast throughput, and keeps the forecast chance of a dropout.")
    if any(r["score"]["basis"] == "forecast" and r["fc"]["p_open"] < CLOSED_MARK and not r["venue"].get("closed") for r in rows):
        print("(closed?): the place sources do not agree that the venue is open under this name. "
              "`wifi-scout show` gives the evidence.")
    return 0


def cmd_show(a: argparse.Namespace) -> int:
    cfg = V.config()
    venues = V.load()
    v = _one(venues, a.query)
    if not v:
        return 1
    testimony = E.testimony_all(venues, cfg["laptopfriendly_city"], cfg["states"][0])
    ev = E.bundle(v, testimony, *E.open_evidence(venues))
    fc = M.forecast(ev, _need(cfg), drivers=True, trouble_scale=_atlas_scale(cfg))
    if a.json:
        print(json.dumps({"venue": v, "forecast": fc, "evidence": {k: ev.get(k) for k in (
            "rf", "fcc", "ookla", "erate", "leak", "testimony", "survey", "listing", "maps", "at")}}, indent=1))
        return 0
    (olat, olon), origin = _origin(cfg)
    print(f"{V.label(v)}  [{v['kind']}]  {haversine_m(olat, olon, v['lat'], v['lon']) / 1000:.1f} km from {origin}")
    if v.get("website"):
        print(f"  {v['website']}")
    hours = (v.get("tags") or {}).get("opening_hours")
    if hours:
        print(f"  Hours (OpenStreetMap): {hours}")
    if not ev["scanned"]:
        print("  No evidence collected yet: this forecast is the prior for the kind of venue. Run `wifi-scout scan`.")
    need = _need(cfg)
    print(f"\nChance of a good session: {fc['p_good']:.0%}   (confidence {M.confidence_word(fc['confidence'])}, {fc['confidence']:g})")
    if fc["p_open"] < 1:
        why = "you recorded it as closed" if v.get("closed") else "from the venue list, the place search of Apple Maps and WiGLE"
        print(f"  Open under this name: {fc['p_open']:.0%} ({why}).")
    print(f"  Wi-Fi for visitors exists: {fc['p_wifi']:.0%}.  A session has trouble: {fc['p_trouble']:.0%}.")
    print(f"  Download Mbps: bad day {fc['down']['p10']:g}, typical {fc['down']['p50']:g}, good day {fc['down']['p90']:g}"
          f"   (needed: {need['down']:g})")
    print(f"  Upload Mbps:   bad day {fc['up']['p10']:g}, typical {fc['up']['p50']:g}, good day {fc['up']['p90']:g}"
          f"   (needed: {need['up']:g})")
    print("  Line: " + ", ".join(f"{t} {p:.0%}" for t, p in fc["tech"].items() if p >= 0.01)
          + ".  Hardware: " + ", ".join(f"{c} {p:.0%}" for c, p in sorted(fc["hardware"].items(), key=lambda kv: -kv[1])[:3]) + ".")
    if fc.get("cell"):
        print(f"  Phone hotspot as backup (mobile tests in the tile): {fc['cell']['down']:g} down / {fc['cell']['up']:g} up Mbps.")
    print(f"\nWhat each source adds (forecast with all sources, minus the forecast with that one removed). "
          f"Prior for the kind of venue alone: {fc['prior_only']['p_good']:.0%}.")
    for d in fc["drivers"]:
        print(f"  {d['lane']:10} {d['p_good']:+6.1%} good session   {d['down_p50']:+7.1f} Mbps typical download")
    print("\nEvidence:")
    for lane, text in E.describe(ev):
        print(f"  [{lane}] {text}")
    quotes = (ev.get("testimony") or {}).get("quotes") or []
    if quotes:
        print("\nWhat people wrote (data, weighted by age and votes):")
        for q in quotes[:6]:
            print(f"  {q['date']} [{', '.join(q['tags'])}] \"{q['text'][:200]}\"\n      {q['url']}")
    runs = [r for r in wscout_measure.load() if r.get("venue") == v["id"]]
    if runs:
        print("\nMeasured on site:")
        for r in runs[-6:]:
            print(f"  {r['at'][:16]}  {r.get('down_mbps', '?')} down / {r.get('up_mbps', '?')} up Mbps, "
                  f"rtt {r.get('rtt_ms', '?')} ms, loss {(r.get('internet_ping') or {}).get('loss_pct', '?')}%"
                  + (f"  ({r['skipped']})" if r.get("skipped") else ""))
    return 0


def cmd_measure(a: argparse.Namespace) -> int:
    cfg = V.config()
    venues = V.load()
    v = _one(venues, a.query)
    if not v:
        return 1
    print(f"Measuring the current network for {V.label(v)} (approximately 30 s) ...", flush=True)
    rec = wscout_measure.measure(v["id"], force=a.force, run_speed=not a.no_speed)
    wscout_measure.append(rec)
    link, router, line = rec.get("link") or {}, rec.get("router") or {}, rec.get("line") or {}
    if rec.get("skipped"):
        print(f"No speed test: {rec['skipped']}. (--force runs it anyway.)")
    if rec.get("down_mbps") is not None:
        print(f"Speed: {rec['down_mbps']:g} down / {rec.get('up_mbps', '?')} up Mbps, round trip {rec.get('rtt_ms', '?')} ms, "
              f"responsiveness {rec.get('rpm', '?')} RPM ({rec.get('data_mb', '?')} MB moved).")
    wan, lan = rec.get("internet_ping") or {}, rec.get("router_ping") or {}
    print(f"Loss: {wan.get('loss_pct', '?')}% to the internet, {lan.get('loss_pct', '?')}% to the router. "
          f"Round-trip spread: {wan.get('stddev_ms', '?')} ms.")
    if link:
        print(f"Link: {link.get('phy', '?')}, channel {link.get('channel', '?')} ({link.get('band_ghz', '?')} GHz, "
              f"{link.get('width_mhz', '?')} MHz), signal {link.get('rssi_dbm', '?')} dBm, noise {link.get('noise_dbm', '?')} dBm, "
              f"link rate {link.get('rate_mbps', '?')} Mbps.")
    print(f"Router: {router.get('vendor', '?')} ({router.get('cls', '?')}).  Line: {line.get('provider') or '?'}.")
    if rec.get("down_mbps") is not None:
        testimony = E.testimony_all(venues, cfg["laptopfriendly_city"], cfg["states"][0])
        fc = M.forecast(E.bundle(v, testimony, *E.open_evidence(venues)), _need(cfg), trouble_scale=_atlas_scale(cfg))
        lo, hi = fc["down"]["p10"], fc["down"]["p90"]
        where = "inside" if lo <= rec["down_mbps"] <= hi else "outside"
        print(f"Forecast for download was {lo:g} to {hi:g} Mbps (typical {fc['down']['p50']:g}): the measurement is {where} that range.")
    return 0


EXPORT_COLUMNS = ("date_utc", "venue", "address", "result", "down_mbps", "up_mbps", "rtt_ms", "rpm", "data_mb",
                  "internet_loss_pct", "internet_ping_ms", "router_loss_pct", "band_ghz", "channel", "width_mhz", "phy",
                  "rssi_dbm", "link_rate_mbps", "router_vendor", "router_class", "line_provider", "line_asn")


def export_rows(records: list[dict], venues: dict[str, dict], home: bool = False) -> list[dict[str, Any]]:
    """One row for each logged run, oldest first, in the columns of EXPORT_COLUMNS. A run with no speed test keeps
    its reason in `result`, so the export is the whole log. The home baseline stays out unless `home` is set."""
    rows = []
    for r in sorted(records, key=lambda x: x.get("at", "")):
        vid = r.get("venue") or ""
        if vid == wscout_auto.HOME and not home:
            continue
        v = venues.get(vid) or {}
        link, router, line = r.get("link") or {}, r.get("router") or {}, r.get("line") or {}
        wan, lan = r.get("internet_ping") or {}, r.get("router_ping") or {}
        result = "ok" if r.get("down_mbps") is not None else r.get("skipped") or r.get("error") or "no speed test"
        rows.append({"date_utc": r.get("at", ""), "venue": v.get("name") or vid or "(no venue)", "address": v.get("address", ""),
                     "result": result, "down_mbps": r.get("down_mbps"), "up_mbps": r.get("up_mbps"), "rtt_ms": r.get("rtt_ms"),
                     "rpm": r.get("rpm"), "data_mb": r.get("data_mb"), "internet_loss_pct": wan.get("loss_pct"),
                     "internet_ping_ms": wan.get("avg_ms"), "router_loss_pct": lan.get("loss_pct"),
                     "band_ghz": link.get("band_ghz"), "channel": link.get("channel"), "width_mhz": link.get("width_mhz"),
                     "phy": link.get("phy"), "rssi_dbm": link.get("rssi_dbm"), "link_rate_mbps": link.get("rate_mbps"),
                     "router_vendor": router.get("vendor"), "router_class": router.get("cls"),
                     "line_provider": line.get("provider"), "line_asn": line.get("asn")})
    return rows


def cmd_export(a: argparse.Namespace) -> int:
    import csv
    rows = export_rows(wscout_measure.load(), V.load(), home=a.home)
    if a.json:
        print(json.dumps(rows, indent=1))
        return 0
    w = csv.DictWriter(sys.stdout, fieldnames=list[str](EXPORT_COLUMNS), lineterminator="\n")
    w.writeheader()
    w.writerows({k: ("" if val is None else val) for k, val in row.items()} for row in rows)
    return 0


def cmd_validate(_: argparse.Namespace) -> int:
    cfg = V.config()
    venues = V.load()
    rows = _forecasts(cfg, venues, n=2000, only_scanned=False)
    by_id = {r["venue"]["id"]: r for r in rows}
    seen = wscout_measure.summary(wscout_measure.load())
    print("1. Forecast against on-site measurements")
    base = seen.get(wscout_auto.HOME)
    if base:
        print(f"   Home network, for comparison: {base['down']:g} down / {base['up']} up Mbps (median of {base['n']}).")
    pairs = [(by_id[vid], m) for vid, m in seen.items() if vid in by_id]
    if not pairs:
        print("   No measurement yet. Each `wifi-scout measure <venue>` on site adds one. Until then the forecast is not checked.")
    else:
        inside = 0
        for r, m in pairs:
            d = r["fc"]["down"]
            ok = d["p10"] <= m["down"] <= d["p90"]
            inside += ok
            print(f"   {V.label(r['venue'])[:48]:48} forecast {d['p10']:g}/{d['p50']:g}/{d['p90']:g}  measured {m['down']:g} (n={m['n']})"
                  f"  {'inside' if ok else 'OUTSIDE'}")
        print(f"   {inside} of {len(pairs)} measured venues are inside the 10% to 90% range (a calibrated forecast gets 8 of 10).")
        rho = M.spearman([r["fc"]["down"]["p50"] for r, _ in pairs], [m["down"] for _, m in pairs])
        print(f"   Rank correlation of typical download, forecast against measured: {rho if rho is not None else 'needs 3 venues'}")
    print("\n2. Line guess with the contract hidden (libraries with an E-Rate contract on record)")
    known = [r for r in rows if (r["ev"].get("erate") or {}).get("best")]
    if not known:
        print("   No venue with a contract on record in the scanned list.")
    else:
        blind = []
        for r in known:
            use = M.lanes_present(r["ev"]) - {"erate", "leak"}
            p = M.tech_weights(r["ev"], use)["fiber"]
            blind.append(p)
            best = r["ev"]["erate"]["best"]
            print(f"   {V.label(r['venue'])[:48]:48} contract {best['down_mbps']:g} Mbps {str(best.get('product'))[:18]:18}"
                  f"  blind P(fiber) {p:.0%}")
        others = [M.tech_weights(r["ev"], M.lanes_present(r["ev"]) - {"erate", "leak"})["fiber"]
                  for r in rows if r["ev"]["scanned"] and r not in known]
        print(f"   Mean blind P(fiber) for these {len(blind)} fiber lines: {sum(blind) / len(blind):.0%}."
              + (f" For the {len(others)} other venues: {sum(others) / len(others):.0%}." if others else ""))
        print("   The two numbers must differ for this check to show skill. In a city with fiber on every block they do not.")
    print("\n3. Open status: the venue list against the place search of Apple Maps")
    store, doubts = wscout_places.load(), V.doubts(venues)
    table: dict[str, dict[str, int]] = {}
    for v in venues.values():
        st = wscout_places.status_of(v, store.get(v["id"]))
        if st:
            row = table.setdefault((doubts.get(v["id"]) or {}).get("level", "no second name"), {})
            row[st["status"]] = row.get(st["status"], 0) + 1
    if not table:
        print("   No answer from the place search yet. Run `wifi-scout status`.")
    else:
        for level in ("no second name", "shared", "replaced"):
            row = table.get(level)
            if row:
                print(f"   {level:15} {sum(row.values()):4d} venues: "
                      + ", ".join(f"{s} {row.get(s, 0)}" for s in wscout_places.STATUSES))
        print("   The two sources agree when the 'replaced' venues are mostly not 'open' and the venues with no second "
              "name mostly are.")
    closed = [st["status"] for v in venues.values() if v.get("closed") and (st := wscout_places.status_of(v, store.get(v["id"])))]
    if closed:
        print(f"   Venues that you recorded as closed, with an answer from the search: {len(closed)}. The search says: "
              + ", ".join(f"{s} {closed.count(s)}" for s in wscout_places.STATUSES) + ".")
        print("   'open' for one of these is an old answer of the search. The share of such answers is the reason that "
              "the factor for 'open' is less than 100%.")
    return 0


def cmd_status(a: argparse.Namespace) -> int:
    venues = V.load()
    if a.closed is not None or a.not_closed:
        v = _one(venues, a.query) if a.query else None
        if not v:
            if not a.query:
                print("Give the name or the id of one venue.")
            return 1
        V.set_closed(v["id"], None if a.not_closed else a.closed)
        print(f"{V.label(v)}: " + ("the record is removed." if a.not_closed else f"recorded as closed ({a.closed})."))
        return 0
    pick = _select(venues, a.query, a.kind)
    if not pick:
        print("No venue matches.")
        return 1
    store = _status_pass(pick, a.refresh)
    doubts = V.doubts(venues)
    c = wscout_places.counts(pick, store)
    recorded = [v for v in pick if v.get("closed")]
    print(f"{len(pick)} venue{'' if len(pick) == 1 else 's'}. Apple Maps place search: "
          + ", ".join(f"{k} {c[k]}" for k in wscout_places.STATUSES)
          + f", not checked {c['none']}." + (f" Recorded as closed by you: {len(recorded)}." if recorded else ""))
    for v in sorted(recorded, key=lambda v: v["name"].lower()):
        print(f"  {'closed':8} {V.label(v)[:58]:58} {v['closed']['at'][:10]}: {v['closed']['how']}")
    order = {"renamed": 0, "moved": 1, "absent": 2, "open": 3}
    rows = [(v, st) for v in pick if not v.get("closed") and (st := wscout_places.status_of(v, store.get(v["id"])))
            and (a.all or st["status"] != "open")]
    for v, st in sorted(rows, key=lambda r: (order[r[1]["status"]], r[0]["name"].lower())):
        detail = {"open": f"as \"{st.get('name')}\"",
                  "renamed": f"at this address now: {st.get('other')}",
                  "moved": f"this name is at {st.get('address')}, {(st.get('dist_m') or 0) / 1000:.1f} km away",
                  "absent": "no place with this name"}[st["status"]]
        other = (doubts.get(v["id"]) or {}).get("other")
        print(f"  {st['status']:8} {V.label(v)[:58]:58} {detail}" + (f"  (venue list: {other})" if other else ""))
    return 0


WIGLE_NEAR_KM = 6.0
WIGLE_DAILY = 5      # venues for each daily run of the job: WiGLE gives a new account a small number of queries


def _wigle_pass(cfg: dict, venues: dict[str, dict], pick: list[dict] | None, limit: int, again: bool, log: Any) -> tuple[int, str]:
    """Ask WiGLE for the venues that are due: the selected ones, or the best of the ranking first."""
    if pick is None:
        rows = [r for r in _forecasts(cfg, venues, n=600) if r["fc"]["p_open"] >= CLOSED_MARK]
        pick = [r["venue"] for r in sorted(rows, key=lambda r: r["km"] > WIGLE_NEAR_KM)]     # near venues first, each in rank order
    return wscout_wigle.refresh(pick, limit, again, log)


def cmd_wigle(a: argparse.Namespace) -> int:
    cfg, venues = V.config(), V.load()
    if not wscout_wigle.credentials():
        print("No WiGLE account: put WIGLE_API_NAME and WIGLE_API_TOKEN in the environment or in the harness .env file.")
        return 1
    wscout_wigle.rebuild(venues)
    pick = _select(venues, a.query, a.kind) if (a.query or a.kind) else None
    done, why = _wigle_pass(cfg, venues, pick, a.limit, a.refresh, print)
    store = wscout_wigle.load()
    named = sum(1 for e in store.values() if e.get("boxes"))
    print(f"WiGLE: {done} new answers. In the store: {len(store)} venues, {named} with the venue's network name."
          + (" WiGLE gives no more answers today." if why == "quota" else f" Stopped: {why}." if why else ""))
    return 0


def _is_mac(text: str) -> bool:
    parts = text.split(":")
    return len(parts) == 6 and all(len(x) in (1, 2) and all(c in "0123456789abcdefABCDEF" for c in x) for x in parts)


def cmd_auto(a: argparse.Namespace) -> int:
    venues = V.load()
    if a.home or a.home_mac:
        mac = a.home_mac or wscout_measure.gateway().get("mac")
        if not mac or not _is_mac(mac):
            print("No router address: connect to the home network, or give --home-mac AA:BB:CC:DD:EE:FF.")
            return 1
        print(f"Home network recorded ({wscout_auto.set_home(mac)}). The job does not measure it.")
        return 0
    if a.ignore:
        wscout_auto.ignore(a.ignore)
        print(f"Network {a.ignore}: not a venue. The job does not measure it again.")
        return 0
    if a.assign:
        v = _one(venues, a.assign[1])
        if not v:
            return 1
        n = wscout_auto.assign(a.assign[0], v["id"])
        print(f"Network {a.assign[0]} is {V.label(v)}. {n} measurement{'' if n == 1 else 's'} got the venue.")
        return 0
    if a.list:
        st = wscout_auto.load()
        print(f"Home networks: {len(st['home'])}. Other networks: {len(st['nets'])}.")
        base = wscout_measure.summary(wscout_measure.load()).get(wscout_auto.HOME)
        print(f"  Home: {base['down']:g} down / {base['up']} up Mbps (median of {base['n']}, last {base['last'][:10]})" if base
              else "  Home: no measurement yet. The job measures it at the next run on the home network.")
        for key, net in st["nets"].items():
            v = venues.get(net.get("venue") or "")
            what = V.label(v) if v else "not a venue" if net.get("ignore") else "no venue yet"
            print(f"  {key}  {(net.get('speed_at') or net.get('light_at') or '')[:16]:16}  {what}  "
                  f"(router {net.get('router') or '?'}, line {net.get('line') or '?'})")
        return 0
    result = wscout_auto.run(print)
    if not a.quiet or result == "measured":
        print(f"{paths_iso()} auto: {result}")
    if result not in ("offline", "no-network", "hotspot", "tunnel", "login-page"):
        _daily_wigle(venues)
    return 0


def _daily_wigle(venues: dict[str, dict]) -> None:
    """One time each day: WiGLE answers for the next venues of the ranking. The mark is written after the pass."""
    st = wscout_auto.load()
    last = parse_iso(st.get("wigle_at") or "")
    if (last and now() - last < DAY) or not wscout_wigle.credentials():
        return
    done, why = _wigle_pass(V.config(), venues, None, WIGLE_DAILY, False, print)
    if done or why in ("", "quota"):
        st = wscout_auto.load()
        st["wigle_at"] = paths_iso()
        wscout_auto.save(st)
        print(f"{paths_iso()} WiGLE: {done} new answers" + (f" ({why})" if why else ""))


def cmd_probe(a: argparse.Namespace) -> int:
    venues = V.load()
    v = _one(venues, a.query)
    if not v:
        return 1
    ev = E.load(v["id"]) or {}
    hits = ev.get("leak")
    if hits is None:
        domain = wscout_whois.domain_of(v.get("website"))
        hits = wscout_whois.leak(domain) if domain else None
    if not hits:
        print("No public record leaks an address for this venue, so there is nothing to ping.")
        return 1
    hit = hits[0]
    print(f"Address from {hit['via']} on {hit['holder']}. 20 pings to it and to a control target ...", flush=True)
    res = wscout_whois.ping_stats(hit["ip"])
    for name in ("target", "control"):
        r = res.get(name) or {}
        print(f"  {name:8} loss {r.get('loss_pct', '?')}%  avg {r.get('avg_ms', '?')} ms  spread {r.get('stddev_ms', '?')} ms")
    if (res.get("target") or {}).get("received") == 0:
        print("  No reply from the address. Many routers ignore ping, so this is not evidence that the line is down.")
    return 0


def cmd_testimony(a: argparse.Namespace) -> int:
    cfg = V.config()
    if a.refresh:
        wscout_reviews.reddit_refresh(cfg["subreddits"], max_age_days=0.0 if a.force else 30.0, log=print)
    venues = V.load()
    t = E.testimony_all(venues, cfg["laptopfriendly_city"], cfg["states"][0])
    hit = [(vid, x) for vid, x in t.items() if x.get("weights") or x.get("laptopfriendly")]
    docs = len(wscout_reviews.reddit_docs())
    print(f"{docs} Reddit posts and comments on file. {len(hit)} of {len(venues)} venues have testimony.")
    for vid, x in sorted(hit, key=lambda kv: -sum((kv[1].get("weights") or {}).values()))[:a.top]:
        lf = x.get("laptopfriendly")
        print(f"  {V.label(venues[vid])[:52]:52} {x.get('weights') or {}}" + (f"  directory Wi-Fi: {lf['wifi']}" if lf else ""))
    return 0


def _age(path: Any) -> str:
    try:
        return f"{(now() - path.stat().st_mtime) / DAY:.0f} d old"
    except OSError:
        return "not fetched"


def cmd_sources(_: argparse.Namespace) -> int:
    cfg = V.config()
    venues = V.load()
    ev_dir = state_dir() / "evidence"
    scanned = len(list(ev_dir.glob("*.json"))) if ev_dir.is_dir() else 0
    lat, lon = cfg["center"]
    ook = wscout_ookla.tile_stats(lat, lon)
    quarters = ", ".join(f"{k} {(ook.get(k) or {}).get('quarters', ['-'])[0]}" for k in ("fixed", "mobile") if ook.get(k))
    atlas = wscout_atlas.metro(lat, lon, fetch=False)
    folder = state_dir() / "reddit"
    reddit = sorted(folder.glob("*.json")) if folder.is_dir() else []
    newest = max((parse_iso(m["at"]) or 0 for m in wscout_measure.load()), default=0)
    places = wscout_places.counts(venues.values(), wscout_places.load())
    rows = [
        ("Venue list", f"{len(venues)} venues (OpenStreetMap, Overture Maps), {scanned} with evidence"),
        ("Apple Maps place search", "is a venue open under its name: " + ", ".join(f"{k} {places[k]}" for k in wscout_places.STATUSES)
         + f", not checked {places['none']}"),
        ("Apple Wi-Fi database", "access points at an address: vendor class, count, channels. No account."),
        ("IEEE vendor registry", "hardware vendor of each access point, " + _age(cache_dir() / "ieee-oui.json")),
        ("FCC broadband records", "providers and technology for the census block (public Esri copy of the FCC data)"),
        ("Ookla open data", f"speed-test tiles: {quarters}" if ook.get("covered") else "NOT PULLED: run `wifi-scout pull`"),
        ("USAC E-Rate", "the contract speed of a library's line"),
        ("DNS + routing records", "the venue's own address and provider, when its mail or site runs on its line"),
        ("RIPE Atlas", f"{len(atlas.get('asns') or {})} access providers with probes in the metro" if atlas.get("probes")
         else "not fetched yet (a scan fetches it)"),
        ("Reddit (Arctic Shift archive)", f"{len(reddit)} keyword files" + (f", newest {_age(max(reddit, key=lambda f: f.stat().st_mtime))}"
                                                                           if reddit else "")),
        ("laptopfriendly.co", f"city page '{cfg['laptopfriendly_city']}'"),
        ("WiGLE", (f"the venue's own access points by network name: {len(wscout_wigle.load())} venues asked, "
                   f"{sum(1 for e in wscout_wigle.load().values() if e.get('boxes'))} with the venue's name"
                   if wscout_wigle.credentials() else "needs a free account: WIGLE_API_NAME and WIGLE_API_TOKEN")),
        ("On-site measurements", f"{len(wscout_measure.load())} runs" + (f", last {(now() - newest) / DAY:.0f} d ago" if newest else "")),
    ]
    for name, text in rows:
        print(f"  {name:30} {text}")
    print("\nBlocked or not built (see README.md for how to open each one):")
    for name, text in (
        ("M-Lab NDT (BigQuery)", "speed tests for each provider and address block. Needs membership of the M-Lab discuss group."),
        ("FCC National Broadband Map", "provider plans for one address. Its license forbids scripted access, so it is not used."),
        ("Google Maps reviews", "review text and busy hours. No lane yet."),
    ):
        print(f"  {name:30} {text}")
    return 0


def cmd_config(a: argparse.Namespace) -> int:
    changes: dict[str, Any] = {}
    cfg = V.config()
    if a.need_down or a.need_up:
        changes["need"] = {"down": a.need_down or cfg["need"]["down"], "up": a.need_up or cfg["need"]["up"]}
    if a.subreddit:
        changes["subreddits"] = a.subreddit
    if a.states:
        changes["states"] = [s.upper() for s in a.states]
    if a.laptopfriendly_city is not None:
        changes["laptopfriendly_city"] = a.laptopfriendly_city
    cfg = V.set_config(**changes) if changes else cfg
    print(json.dumps(cfg, indent=1))
    print(f"State directory: {state_dir()}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="wifi-scout", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("discover", help="find venues around the center")
    s.add_argument("--center", help="LAT,LON of a public landmark (kept in the configuration)")
    s.add_argument("--name", help="a name for the center")
    s.add_argument("--radius-km", type=float)
    s.add_argument("--no-overture", action="store_true", help="skip the Overture Maps source")
    s.set_defaults(func=cmd_discover)
    s = sub.add_parser("add", help="put one venue in by hand")
    s.add_argument("name")
    s.add_argument("--address", required=True)
    s.add_argument("--kind", default="cafe", choices=V.KINDS)
    s.add_argument("--website")
    s.set_defaults(func=cmd_add)
    s = sub.add_parser("pull", help="download the Ookla tiles for the region")
    s.set_defaults(func=cmd_pull)
    s = sub.add_parser("scan", help="collect evidence")
    s.add_argument("query", nargs="?")
    s.add_argument("--kind", choices=V.KINDS)
    s.add_argument("--limit", type=int)
    s.add_argument("--all", action="store_true", help="also venues that have evidence (uses the caches)")
    s.add_argument("--refresh", action="store_true", help="ignore the caches")
    s.add_argument("--deep", action="store_true", help="run the DNS source for every kind of venue")
    s.add_argument("--workers", type=int, default=3)
    s.set_defaults(func=cmd_scan)
    s = sub.add_parser("status", help="is each venue open under its name")
    s.add_argument("query", nargs="?")
    s.add_argument("--kind", choices=V.KINDS)
    s.add_argument("--refresh", action="store_true", help="ask again for venues that have an answer")
    s.add_argument("--all", action="store_true", help="show the open venues too")
    s.add_argument("--closed", metavar="HOW", help="record that one venue is closed, with how you know it")
    s.add_argument("--not-closed", action="store_true", help="remove that record")
    s.set_defaults(func=cmd_status)
    s = sub.add_parser("rank", help="venues in order of the chance of a good session")
    s.add_argument("--kind", choices=V.KINDS)
    s.add_argument("--top", type=int, default=25)
    s.add_argument("--within", type=float, help="km from home (or from the center when home is not known)")
    s.add_argument("--min-confidence", type=float)
    s.add_argument("--no-chains", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_rank)
    s = sub.add_parser("show", help="one venue in full")
    s.add_argument("query")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_show)
    s = sub.add_parser("measure", help="on site: measure the current network for a venue")
    s.add_argument("query")
    s.add_argument("--force", action="store_true", help="run the speed test on a hotspot, a tunnel, or behind a login page")
    s.add_argument("--no-speed", action="store_true", help="link, loss and router only")
    s.set_defaults(func=cmd_measure)
    s = sub.add_parser("wigle", help="ask WiGLE for the venue's own access points")
    s.add_argument("query", nargs="?")
    s.add_argument("--kind", choices=V.KINDS)
    s.add_argument("--limit", type=int, default=WIGLE_DAILY, help="venues to ask in this run")
    s.add_argument("--refresh", action="store_true", help="ask again for venues that have an answer")
    s.set_defaults(func=cmd_wigle)
    s = sub.add_parser("auto", help="measure the current network when it is new")
    s.add_argument("--home", action="store_true", help="record the current network as the home network")
    s.add_argument("--home-mac", metavar="MAC", help="record a router address as the home network")
    s.add_argument("--assign", nargs=2, metavar=("KEY", "VENUE"), help="the venue of a measured network")
    s.add_argument("--ignore", metavar="KEY", help="a measured network that is not a venue")
    s.add_argument("--list", action="store_true", help="the networks that the job knows")
    s.add_argument("--quiet", action="store_true", help="print only when a measurement ran")
    s.set_defaults(func=cmd_auto)
    s = sub.add_parser("export", help="every logged run (date, venue, speeds, link) as CSV on stdout")
    s.add_argument("--home", action="store_true", help="also the home baseline runs")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_export)
    s = sub.add_parser("validate", help="check the forecasts")
    s.set_defaults(func=cmd_validate)
    s = sub.add_parser("probe", help="ping a venue's leaked address")
    s.add_argument("query")
    s.set_defaults(func=cmd_probe)
    s = sub.add_parser("testimony", help="what people wrote, by venue")
    s.add_argument("--refresh", action="store_true")
    s.add_argument("--force", action="store_true", help="with --refresh: fetch files that are less than 30 days old too")
    s.add_argument("--top", type=int, default=25)
    s.set_defaults(func=cmd_testimony)
    s = sub.add_parser("sources", help="status of each source")
    s.set_defaults(func=cmd_sources)
    s = sub.add_parser("config", help="show or change the configuration")
    s.add_argument("--need-down", type=float)
    s.add_argument("--need-up", type=float)
    s.add_argument("--subreddit", action="append")
    s.add_argument("--states", nargs="+")
    s.add_argument("--laptopfriendly-city")
    s.set_defaults(func=cmd_config)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
