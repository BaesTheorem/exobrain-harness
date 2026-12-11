"""Ground truth: measure the Wi-Fi that this computer is on, and keep the result for one venue.

A forecast from remote evidence is a guess until a measurement checks it.
`measure` records, in approximately 30 s:

- download and upload speed, round-trip time, and responsiveness, from the
  `networkQuality` tool that macOS has (Apple's test servers),
- packet loss and round-trip spread to the router and to a public target,
- the Wi-Fi link: standard, channel, signal, noise, link rate,
- the vendor of the router (from its hardware address) and the provider of
  the line (from the public address), which also check the remote guesses,
- if a login page is in the way.

The speed test moves a large quantity of data (hundreds of megabytes on a
fast line). Thus the tool does not run it on a phone hotspot or through a VPN
tunnel unless it gets `--force`.

State: `measurements.jsonl` in the state directory, one JSON object for each
run. This file holds where the user was and when. It stays on this computer.
"""

from __future__ import annotations

import json
import re
import subprocess
from statistics import median
from typing import Any

from wscout_net import http
from wscout_oui import vendor
from wscout_paths import iso, offline, state_dir
from wscout_whois import network_of, ping_once

HOTSPOT_NETS = ("172.20.10.", "192.168.43.", "192.168.42.")   # iPhone, Android Wi-Fi, Android USB
SPEED_SECONDS = 15
CELL_CARRIERS = ("verizon", "cellco", "t-mobile", "at&t mobility", "att mobility", "sprint", "us cellular", "dish wireless")


def _run(cmd: list[str], timeout: int = 30) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def gateway() -> dict[str, Any]:
    """The default route: router address, interface, and the vendor of the router."""
    out: dict[str, Any] = {}
    text = _run(["/sbin/route", "-n", "get", "default"], 10)
    m = re.search(r"gateway:\s*(\S+)", text)
    i = re.search(r"interface:\s*(\S+)", text)
    if m:
        out["ip"] = m.group(1)
    if i:
        out["interface"] = i.group(1)
    if out.get("ip"):
        arp = _run(["/usr/sbin/arp", "-n", out["ip"]], 10)
        mac = re.search(r"at ([0-9a-f:]{11,17})", arp)
        if mac:
            v = vendor(mac.group(1))
            out.update(vendor=v.name or "unknown", cls=v.cls, mac_prefix=":".join(mac.group(1).split(":")[:3]),
                       mac=mac.group(1))
    out["hotspot"] = any(str(out.get("ip", "")).startswith(p) for p in HOTSPOT_NETS)
    out["tunnel"] = str(out.get("interface", "")).startswith(("utun", "ipsec", "ppp", "wg"))
    return out


def parse_link(profile: dict) -> dict[str, Any]:
    """Wi-Fi link facts from `system_profiler SPAirPortDataType -json`. The network name is not kept (macOS hides it)."""
    for group in profile.get("SPAirPortDataType", []):
        for iface in group.get("spairport_airport_interfaces", []):
            cur = iface.get("spairport_current_network_information")
            if not cur or "spairport_network_channel" not in cur:
                continue
            out: dict[str, Any] = {"phy": cur.get("spairport_network_phymode"), "rate_mbps": cur.get("spairport_network_rate"),
                                   "mcs": cur.get("spairport_network_mcs")}
            ch = re.match(r"(\d+)(?:\s*\((\d(?:\.\d)?)GHz(?:,\s*(\d+)MHz)?\))?", str(cur.get("spairport_network_channel", "")))
            if ch:
                out["channel"] = int(ch.group(1))
                out["band_ghz"] = float(ch.group(2)) if ch.group(2) else None
                out["width_mhz"] = int(ch.group(3)) if ch.group(3) else None
            sn = re.match(r"(-?\d+) dBm / (-?\d+) dBm", str(cur.get("spairport_signal_noise", "")))
            if sn:
                out["rssi_dbm"], out["noise_dbm"] = int(sn.group(1)), int(sn.group(2))
            return out
    return {}


def link() -> dict[str, Any]:
    raw = _run(["/usr/sbin/system_profiler", "SPAirPortDataType", "-json"], 40)
    try:
        return parse_link(json.loads(raw))
    except ValueError:
        return {}


def parse_speed(report: dict) -> dict[str, Any]:
    """Speeds from the JSON of `networkQuality -c`. Throughput arrives in bits per second."""
    out: dict[str, Any] = {}
    if report.get("dl_throughput"):
        out["down_mbps"] = round(report["dl_throughput"] / 1e6, 1)
    if report.get("ul_throughput"):
        out["up_mbps"] = round(report["ul_throughput"] / 1e6, 1)
    if report.get("base_rtt"):
        out["rtt_ms"] = round(report["base_rtt"], 1)
    rpm = [float(report[k]) for k in ("responsiveness", "dl_responsiveness", "ul_responsiveness") if report.get(k)]
    if rpm:
        out["rpm"] = round(min(rpm))     # round trips per minute under load: the lower direction is what a call feels
    moved = (report.get("dl_bytes_transferred") or 0) + (report.get("ul_bytes_transferred") or 0)
    if moved:
        out["data_mb"] = round(moved / 1e6)
    return out


def speed(seconds: int = SPEED_SECONDS) -> dict[str, Any]:
    raw = _run(["/usr/bin/networkQuality", "-c", "-s", "-M", str(seconds)], seconds * 2 + 40)
    try:
        return parse_speed(json.loads(raw))
    except ValueError:
        return {"error": "networkQuality gave no result"}


def public_line() -> dict[str, Any]:
    """The public address of this network and the provider that announces it."""
    r = http("https://1.1.1.1/cdn-cgi/trace", timeout=10)
    m = re.search(r"^ip=(\S+)$", r.text, re.M) if r.ok else None
    if not m:
        return {}
    net = network_of(m.group(1)) or {}
    return {"asn": net.get("asn"), "provider": net.get("holder") or ""}     # the address itself is not kept


def captive() -> bool | None:
    """True when a login page answers in place of Apple's test page. None = no answer."""
    r = http("http://captive.apple.com/hotspot-detect.html", timeout=8)
    if not r.status:
        return None
    return "Success" not in r.text


def cellular_line(line: dict) -> bool:
    """The public address belongs to a mobile carrier: a phone hotspot, or a router with a cellular modem."""
    name = str(line.get("provider") or "").lower()
    return any(c in name for c in CELL_CARRIERS)


def measure(venue_id: str, force: bool = False, run_speed: bool = True, spare_cellular: bool = False) -> dict[str, Any]:
    """One measurement of the current network. `skipped` in the result says why no speed test ran.
    `spare_cellular`: no speed test when the line is a mobile carrier (the data can be someone's phone plan)."""
    rec: dict[str, Any] = {"at": iso(), "venue": venue_id}
    if offline():
        rec["skipped"] = "offline"
        return rec
    gw = gateway()
    rec["router"] = {k: gw[k] for k in ("vendor", "cls", "mac_prefix") if k in gw}
    rec["link"] = link()
    rec["captive"] = captive()
    rec["line"] = public_line()
    if gw.get("ip"):
        g = ping_once(gw["ip"], 20)
        rec["router_ping"] = {k: g.get(k) for k in ("loss_pct", "avg_ms", "stddev_ms")}
    w = ping_once("1.1.1.1", 20)
    rec["internet_ping"] = {k: w.get(k) for k in ("loss_pct", "avg_ms", "stddev_ms")}
    if gw.get("hotspot") and not force:
        rec["skipped"] = "this network is a phone hotspot, not a venue"
    elif gw.get("tunnel") and not force:
        rec["skipped"] = "a VPN tunnel is up, so a speed test measures the tunnel"
    elif rec["captive"] and not force:
        rec["skipped"] = "a login page is in the way: sign in, then measure again"
    elif spare_cellular and cellular_line(rec["line"]) and not force:
        rec["skipped"] = "the line is a mobile carrier, so the data can be a phone plan"
    elif run_speed:
        rec.update(speed())
    return rec


def path() -> Any:
    return state_dir() / "measurements.jsonl"


def append(rec: dict) -> None:
    with path().open("a") as f:     # append-only log: one complete line for each run
        f.write(json.dumps(rec, sort_keys=True) + "\n")


def load() -> list[dict]:
    try:
        lines = path().read_text().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def summary(records: list[dict]) -> dict[str, dict]:
    """For each venue: the number of speed runs, median speeds, the worst download, and the date of the last run."""
    by: dict[str, list[dict]] = {}
    for r in records:
        if r.get("down_mbps") is not None:
            by.setdefault(r.get("venue", ""), []).append(r)
    out = {}
    for vid, rs in by.items():
        downs = [r["down_mbps"] for r in rs]
        ups = [r["up_mbps"] for r in rs if r.get("up_mbps") is not None]
        out[vid] = {"n": len(rs), "down": round(median(downs), 1), "up": round(median(ups), 1) if ups else None,
                    "worst_down": min(downs), "last": max(r["at"] for r in rs)}
    return out
