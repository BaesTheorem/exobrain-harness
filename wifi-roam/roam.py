"""wifi-roam: move this Mac from a phone hotspot or a dead Wi-Fi network to the best known network in range.

macOS reads its list of known networks only when it joins. After it joins a
phone hotspot, or a network that has lost its internet line, it stays there.
One run of this file examines the link and moves the Mac when a better known
network is in range. launchd starts a run at each network change and each
2 minutes. See README.md for the design and the measured costs.

INVARIANTS
- A run on a healthy, unmetered link does one small HTTP request and stops.
  It does not scan and it does not measure speed.
- A scan is always a directed scan for one known name. macOS hides network
  names from a process with no Location grant, but a directed scan returns
  results only for the name that it asked for.
- A password comes from the Keychain at the moment of a join and goes only to
  the arguments of `networksetup` (the CoreWLAN join call fails on macOS 26).
  This file never writes a password to disk or to a log.
- A move is checked. If the new network has no internet, shows a login page,
  or measures slower than the hotspot, the Mac goes back and the network gets
  a wait time before the next try.
- state.json is written with a rename, and only after the work of the run.
"""
from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

APP_DIR = Path(os.environ.get("WIFI_ROAM_DIR", Path.home() / "Library/Application Support/exobrain/wifi-roam"))
USER_AGENT = "exobrain-harness/1.0 (+https://github.com/BaesTheorem/exobrain-harness)"
HOTSPOT_NETS = ("172.20.10.", "192.168.43.", "192.168.42.")   # iPhone, Android Wi-Fi, Android USB

DEFAULTS: dict[str, Any] = {
    "interface": "en0",
    "pinned_ssids": [],              # trusted networks (home): scanned first in each sweep
    "metered_ssids": [],             # phone hotspots
    "min_join_rssi": -75,            # dBm: a weaker network is not a candidate
    "good_enough_mbps": 25,          # a known Wi-Fi at this speed wins against the hotspot with no comparison
    "metered_factor": 0.8,           # Wi-Fi wins when it has this fraction of the hotspot speed (it has no data cost)
    "scan_budget": 3,                # directed scans in one sweep (each takes approximately 6 s)
    "sweep_steps_seconds": [0, 180, 360, 720, 900],   # wait between sweeps while the link does not change
    "dead_checks": 2,                # failed health checks in sequence before a dead link is left
    "verify_seconds": 20,            # time for a new link (and the VPN) to carry traffic
    "probe_url": "https://speed.cloudflare.com/__down?bytes={bytes}",
    "probe_bytes": 20_000_000,       # unmetered link: large, so the rate is past TCP slow start
    "metered_probe_bytes": 2_000_000,
    "probe_seconds": 8,
    "metered_probe_interval_seconds": 1800,
    "learned_ttl_seconds": 7 * 86400,   # an older measurement does not decide: the network gets a new trial
    "fail_backoff_seconds": 900,     # first wait after a failed join or a dead network; doubles each time
    "fail_backoff_max_seconds": 6 * 3600,
    "captive_backoff_seconds": 6 * 3600,
    "lose_backoff_seconds": 86400,   # wait after a trial that the hotspot won
}


# ---- files --------------------------------------------------------------------

def load_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def load_config() -> dict[str, Any]:
    return {**DEFAULTS, **{k: v for k, v in load_json(APP_DIR / "config.json").items() if not k.startswith("_")}}


def save_state(st: dict[str, Any]) -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    tmp = APP_DIR / "state.json.tmp"
    tmp.write_text(json.dumps(st, indent=1, sort_keys=True))
    os.replace(tmp, APP_DIR / "state.json")


def log(msg: str) -> None:
    print(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {msg}", flush=True)


def decision(entry: dict[str, Any]) -> None:
    """One line for each move, return or failure: the data that `report` reads."""
    APP_DIR.mkdir(parents=True, exist_ok=True)
    with (APP_DIR / "decisions.jsonl").open("a") as f:
        f.write(json.dumps(entry) + "\n")


# ---- the Mac (all side effects; tests replace this class) -------------------------

def _out(cmd: list[str], timeout: int = 10) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


class Mac:
    def __init__(self, cfg: dict[str, Any], dry: bool = False) -> None:
        self.cfg = cfg
        self.dry = dry
        self._iface: Any = None

    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def link(self) -> dict[str, str]:
        dev = self.cfg["interface"]
        ip = _out(["/usr/sbin/ipconfig", "getifaddr", dev]).strip()
        if not ip:
            return {"ip": "", "router": "", "gw_mac": ""}
        router = _out(["/usr/sbin/ipconfig", "getoption", dev, "router"]).strip()
        mac = ""
        if router:
            m = re.search(r" at ([0-9a-fA-F:]{11,17})", _out(["/usr/sbin/arp", "-n", router]))
            if m:
                mac = ":".join(p.zfill(2) for p in m.group(1).lower().split(":"))
        return {"ip": ip, "router": router, "gw_mac": mac}

    def health(self) -> str:
        """'ok', 'captive' (a login page answers) or 'down'."""
        req = urllib.request.Request("http://captive.apple.com/hotspot-detect.html", headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return "ok" if b"Success" in r.read(2048) else "captive"
        except Exception:  # noqa: BLE001 - each network fault has the same result here
            return "down"

    def probe(self, nbytes: int) -> float | None:
        """Download rate of the current link in Mbps, timed from the first byte."""
        box = self.cfg["probe_seconds"]
        req = urllib.request.Request(self.cfg["probe_url"].format(bytes=nbytes), headers={"User-Agent": USER_AGENT})
        try:
            got, first, start = 0, 0.0, time.time()
            with urllib.request.urlopen(req, timeout=box) as r:
                while time.time() - start < box:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    first = first or time.time()
                    got += len(chunk)
            span = time.time() - first
            return round(got * 8 / span / 1e6, 1) if got and span > 0 else None
        except Exception:  # noqa: BLE001 - a failed measurement is "no value"
            return None

    def preferred(self) -> list[str]:
        out = _out(["/usr/sbin/networksetup", "-listpreferredwirelessnetworks", self.cfg["interface"]])
        return [ln.strip() for ln in out.splitlines() if ln.startswith("\t")]

    def _wifi(self) -> Any:
        if self._iface is None:
            import CoreWLAN  # pyright: ignore[reportMissingImports] - supplied by the uv header of bin/wifi-roam
            self._iface = CoreWLAN.CWWiFiClient.sharedWiFiClient().interfaceWithName_(self.cfg["interface"])
        return self._iface

    def scan(self, ssid: str) -> int | None:
        """Strongest signal (dBm) of a known network, or None when it is not in range."""
        nets: Any = None
        for _ in range(8):                   # the radio answers "busy" for some seconds after a scan
            nets, err = self._wifi().scanForNetworksWithName_error_(ssid, None)
            if err is None:
                break
            time.sleep(2)
        else:
            return None
        return max((int(n.rssiValue()) for n in nets or []), default=None)

    def join(self, ssid: str) -> bool:
        """Join a known network. A failed join leaves the current link in place (measured 2026-12-29)."""
        if self.dry:
            log(f"dry run: no join of {ssid!r}")
            return False
        pw = _out(["/usr/bin/security", "find-generic-password", "-D", "AirPort network password", "-a", ssid, "-w"]).strip()
        cmd = ["/usr/sbin/networksetup", "-setairportnetwork", self.cfg["interface"], ssid, *([pw] if pw else [])]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=45, check=False)
        except (OSError, subprocess.SubprocessError):
            return False
        said = (r.stdout + r.stderr).strip()
        if r.returncode != 0 or said:        # success prints nothing; a failure prints its reason with exit 0
            log(f"join of {ssid!r} failed: {said.replace(pw, '<password>') if pw else said}")
            return False
        for _ in range(15):                  # wait for DHCP
            ip = self.link()["ip"]
            if ip and not ip.startswith("169.254."):
                return True
            time.sleep(1)
        return False


# ---- learned data ------------------------------------------------------------------

def rec(st: dict[str, Any], ssid: str) -> dict[str, Any]:
    return st.setdefault("nets", {}).setdefault(ssid, {})


def speed(r: dict[str, Any], now: float, ttl: float) -> float | None:
    """Median of the last 3 measurements, if the newest is not older than ttl."""
    samples = r.get("samples") or []
    if not samples or now - samples[-1][0] > ttl:
        return None
    return float(statistics.median(s[1] for s in samples[-3:]))


def learn(st: dict[str, Any], ssid: str, mbps: float, now: float) -> None:
    r = rec(st, ssid)
    r["samples"] = [*(r.get("samples") or []), [int(now), mbps]][-5:]


def blocked(r: dict[str, Any], now: float) -> bool:
    return max(r.get("fail_until", 0), r.get("lose_until", 0)) > now


def mark_fail(st: dict[str, Any], ssid: str, now: float, cfg: dict[str, Any], captive: bool = False) -> None:
    r = rec(st, ssid)
    r["fails"] = r.get("fails", 0) + 1
    wait = cfg["captive_backoff_seconds"] if captive else min(
        cfg["fail_backoff_seconds"] * 2 ** (r["fails"] - 1), cfg["fail_backoff_max_seconds"])
    r["fail_until"] = int(now + wait)


def mark_ok(st: dict[str, Any], ssid: str, now: float, gw_mac: str) -> None:
    r = rec(st, ssid)
    r["fails"] = 0
    r.pop("fail_until", None)
    r["ok_ts"] = int(now)
    if gw_mac:
        st.setdefault("gw", {})[gw_mac] = ssid      # after a join, the gateway names the network


# ---- sweep ---------------------------------------------------------------------------

def sweep_due(st: dict[str, Any], key: str, now: float) -> bool:
    sw = st.get("sweep") or {}
    return sw.get("key") != key or now >= sw.get("next", 0)


def sweep_done(st: dict[str, Any], key: str, now: float, cfg: dict[str, Any]) -> None:
    sw = st.get("sweep") or {}
    n = sw.get("n", 0) + 1 if sw.get("key") == key else 1
    steps = cfg["sweep_steps_seconds"]
    st["sweep"] = {"key": key, "n": n, "next": int(now + steps[min(n, len(steps) - 1)])}


def candidates(cfg: dict[str, Any], st: dict[str, Any], prefs: list[str], now: float,
               exclude: set[str], with_metered: bool) -> list[str]:
    """Names to scan in this sweep: hotspots (only from a dead link), pinned, learned
    (newest success first), then one or more of the other known networks in rotation."""
    nets = st.get("nets", {})
    known = set(prefs)
    def last_use(s: str) -> int:
        return max(nets[s].get("ok_ts", 0), (nets[s].get("samples") or [[0]])[-1][0])

    learned = sorted((s for s in nets if last_use(s)), key=lambda s: -last_use(s))
    ranked = [*(cfg["metered_ssids"] if with_metered else []), *cfg["pinned_ssids"], *learned]
    skip = exclude | (set() if with_metered else set(cfg["metered_ssids"]))

    def usable(s: str) -> bool:
        return s in known and s not in skip and not blocked(nets.get(s, {}), now)

    out: list[str] = []
    for s in ranked:
        if usable(s) and s not in out:
            out.append(s)
    out = out[:cfg["scan_budget"]]
    rest = [s for s in prefs if usable(s) and s not in ranked]
    while len(out) < cfg["scan_budget"] and rest:
        st["rot"] = st.get("rot", 0) + 1
        out.append(rest.pop(st["rot"] % len(rest)))
    return out


def in_range(env: Any, cfg: dict[str, Any], st: dict[str, Any], names: list[str]) -> list[str]:
    hits = []
    for s in names:
        rssi = env.scan(s)
        if rssi is not None and rssi >= cfg["min_join_rssi"]:
            rec(st, s)["seen"] = int(env.now())
            hits.append(s)
    return hits


def settle(env: Any, cfg: dict[str, Any]) -> str:
    """Health of a link that was joined a moment ago. A VPN needs some seconds."""
    end = env.now() + cfg["verify_seconds"]
    while True:
        h = env.health()
        if h == "ok" or env.now() >= end:
            return h
        env.sleep(3)


def go_back(env: Any, origin: str | None, why: str) -> None:
    if origin and env.join(origin):
        log(f"went back to {origin!r}: {why}")
    else:
        log(f"no way back to {origin!r} ({why}); macOS selects the network")


def hotspot_speed(env: Any, cfg: dict[str, Any], st: dict[str, Any], key: str) -> float:
    now = env.now()
    known = speed(rec(st, key), now, cfg["metered_probe_interval_seconds"])
    if known is not None:
        return known
    m = env.probe(cfg["metered_probe_bytes"])
    if m is None:
        return 0.0                           # a hotspot that cannot download loses to a healthy Wi-Fi
    learn(st, key, m, now)
    return m


# ---- one run -------------------------------------------------------------------------

def from_hotspot(env: Any, cfg: dict[str, Any], st: dict[str, Any], origin: str | None, prefs: list[str]) -> str:
    now = env.now()
    key = origin or "_hotspot"
    hits = in_range(env, cfg, st, candidates(cfg, st, prefs, now, {key}, with_metered=False))
    nets = st.get("nets", {})
    ttl = cfg["learned_ttl_seconds"]
    hits.sort(key=lambda s: (s not in cfg["pinned_ssids"], -(speed(nets[s], now, ttl) or 0)))
    for s in hits:
        known = speed(nets[s], now, ttl)
        hot: float | None = None
        if known is not None and known < cfg["good_enough_mbps"]:
            hot = hotspot_speed(env, cfg, st, key)
            if known < hot * cfg["metered_factor"]:
                log(f"stay on hotspot: {s!r} is ~{known:.0f} Mbps, hotspot ~{hot:.0f}")
                continue
        if known is None:
            hot = hotspot_speed(env, cfg, st, key)    # measured before the move, for the trial below
        if not env.join(s):
            if not env.dry:
                mark_fail(st, s, now, cfg)
                go_back(env, origin, f"join of {s!r} failed")
            continue
        h = settle(env, cfg)
        if h != "ok":
            mark_fail(st, s, env.now(), cfg, captive=h == "captive")
            decision({"ts": int(now), "action": "fail", "from": key, "to": s, "why": h})
            go_back(env, origin, f"{s!r} is {h}")
            continue
        got = env.probe(cfg["probe_bytes"]) if known is None else known
        if known is None and got is not None:
            learn(st, s, got, env.now())
        if known is None and hot and (got or 0) < min(hot * cfg["metered_factor"], cfg["good_enough_mbps"]):
            rec(st, s)["lose_until"] = int(env.now() + cfg["lose_backoff_seconds"])
            decision({"ts": int(now), "action": "return", "from": key, "to": s, "to_mbps": got, "from_mbps": hot})
            go_back(env, origin, f"{s!r} measured {got} Mbps, hotspot {hot}")
            continue
        mark_ok(st, s, env.now(), env.link()["gw_mac"])
        decision({"ts": int(now), "action": "move", "from": key, "to": s, "to_mbps": got, "from_mbps": hot})
        return f"moved hotspot -> {s!r} (~{got} Mbps)"
    sweep_done(st, "hotspot", now, cfg)
    return f"on hotspot: no better known network in range ({len(hits)} seen)"


def from_dead(env: Any, cfg: dict[str, Any], st: dict[str, Any], cur: str | None, prefs: list[str]) -> str:
    now = env.now()
    if cur:
        mark_fail(st, cur, now, cfg)         # so the next run on the hotspot does not come back at once
    hits = in_range(env, cfg, st, candidates(cfg, st, prefs, now, {cur} if cur else set(), with_metered=True))
    nets = st.get("nets", {})
    ttl = cfg["learned_ttl_seconds"]
    hits.sort(key=lambda s: (s in cfg["metered_ssids"], -(speed(nets[s], now, ttl) or 0)))
    for s in hits:
        if not env.join(s):
            if not env.dry:
                mark_fail(st, s, now, cfg)
            continue
        h = settle(env, cfg)
        if h == "ok":
            mark_ok(st, s, env.now(), env.link()["gw_mac"])
            decision({"ts": int(now), "action": "move", "from": cur or "dead link", "to": s, "why": "no internet"})
            return f"moved dead link -> {s!r}"
        mark_fail(st, s, env.now(), cfg, captive=h == "captive")
    sweep_done(st, "dead", now, cfg)
    return f"dead link: no working known network in range ({len(hits)} seen)"


def cycle(env: Any, cfg: dict[str, Any], st: dict[str, Any]) -> str:
    now = env.now()
    if st.get("pause_until", 0) > now:
        return "paused"
    lk = env.link()
    if not lk["ip"]:
        st["bad"] = 0
        return "no link: macOS auto-join has control"
    cur = st.get("gw", {}).get(lk["gw_mac"])
    if lk["ip"].startswith(HOTSPOT_NETS) or cur in cfg["metered_ssids"]:
        st["bad"] = 0
        if not sweep_due(st, "hotspot", now):
            return "on hotspot: the next sweep is not due"
        origin = cur or next(iter(cfg["metered_ssids"]), None)
        return from_hotspot(env, cfg, st, origin, env.preferred())
    h = "down" if lk["ip"].startswith("169.254.") else env.health()
    if h == "ok":
        st["bad"] = 0
        st.pop("sweep", None)
        return "ok"
    if h == "captive":
        return "login page on the current network: no action"
    st["bad"] = st.get("bad", 0) + 1
    if st["bad"] < cfg["dead_checks"]:
        return f"health check failed ({st['bad']} of {cfg['dead_checks']})"
    if not sweep_due(st, "dead", now):
        return "dead link: the next sweep is not due"
    return from_dead(env, cfg, st, cur, env.preferred())


# ---- command line ----------------------------------------------------------------------

def cmd_run(dry: bool) -> int:
    cfg = load_config()
    st = load_json(APP_DIR / "state.json")
    before = json.dumps(st, sort_keys=True)
    result = cycle(Mac(cfg, dry=dry), cfg, st)
    if result != st.get("last") or dry:      # the log gets a line only when the result changes
        log(result)
    st["last"] = result
    if not dry and json.dumps(st, sort_keys=True) != before:
        save_state(st)
    return 0


def cmd_status() -> int:
    cfg, st, now = load_config(), load_json(APP_DIR / "state.json"), time.time()
    mac = Mac(cfg)
    lk = mac.link()
    name = st.get("gw", {}).get(lk["gw_mac"]) or ("phone hotspot" if lk["ip"].startswith(HOTSPOT_NETS) else "not learned")
    print(f"link: {lk['ip'] or 'none'}  network: {name}  health: {mac.health() if lk['ip'] else 'n/a'}")
    print(f"last result: {st.get('last', 'no run')}")
    if st.get("pause_until", 0) > now:
        print(f"paused for {(st['pause_until'] - now) / 60:.0f} more minutes")
    for s, r in sorted(st.get("nets", {}).items()):
        v = speed(r, now, cfg["learned_ttl_seconds"])
        wait = max(r.get("fail_until", 0), r.get("lose_until", 0)) - now
        print(f"  {s:<32} {f'{v:.0f} Mbps' if v is not None else 'no fresh speed':>15}"
              f"{f'  waits {wait / 60:.0f} min' if wait > 0 else ''}")
    return 0


def cmd_scan(names: list[str]) -> int:
    cfg = load_config()
    mac = Mac(cfg)
    names = mac.preferred() if names == ["--all"] else names or [*cfg["pinned_ssids"], *cfg["metered_ssids"]]
    for s in names:
        rssi = mac.scan(s)
        print(f"  {'in range ' + str(rssi) + ' dBm' if rssi is not None else 'not in range':<18} {s}")
    return 0


def cmd_pause(minutes: float) -> int:
    st = load_json(APP_DIR / "state.json")
    st["pause_until"] = int(time.time() + minutes * 60)
    save_state(st)
    print(f"paused for {minutes:.0f} minutes" if minutes > 0 else "resumed")
    return 0


def cmd_report() -> int:
    path = APP_DIR / "decisions.jsonl"
    rows = [json.loads(ln) for ln in path.read_text().splitlines() if ln.strip()] if path.exists() else []
    moves = [r for r in rows if r["action"] == "move"]
    faster = [r for r in moves if r.get("to_mbps") and r.get("from_mbps") and r["to_mbps"] >= r["from_mbps"]]
    measured = [r for r in moves if r.get("to_mbps") and r.get("from_mbps")]
    print(f"{len(rows)} decisions: {len(moves)} moves, {sum(r['action'] == 'return' for r in rows)} returns, "
          f"{sum(r['action'] == 'fail' for r in rows)} failures")
    print(f"moves with both speeds measured: {len(measured)}; the new network was faster in {len(faster)}")
    for r in rows[-10:]:
        print(f"  {time.strftime('%m-%d %H:%M', time.localtime(r['ts']))} {r['action']:<6} {r.get('from')} -> {r.get('to')}"
              f"  {r.get('from_mbps', '')} -> {r.get('to_mbps', '')} {r.get('why', '')}")
    return 0


USAGE = """usage: wifi-roam <command>
  run [--dry-run]     one run (launchd calls this); --dry-run scans and decides but does not join
  status              the link, the last result and the learned networks
  scan [NAME...|--all]  which known networks are in range (default: pinned and hotspot names)
  probe               measure the download rate of the current link (20 MB maximum)
  pause MINUTES       no moves for this time (for a deliberate stay on the hotspot)
  resume              stop a pause
  report              the record of moves, with the speeds before and after"""


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args.pop(0) if args else ""
    if cmd == "run":
        return cmd_run(dry="--dry-run" in args)
    if cmd == "status":
        return cmd_status()
    if cmd == "scan":
        return cmd_scan(args)
    if cmd == "probe":
        cfg = load_config()
        print(f"{Mac(cfg).probe(cfg['probe_bytes'])} Mbps")
        return 0
    if cmd == "pause" and args:
        return cmd_pause(float(args[0]))
    if cmd == "resume":
        return cmd_pause(0)
    if cmd == "report":
        return cmd_report()
    print(USAGE)
    return 0 if cmd in ("", "-h", "--help", "help") else 2
