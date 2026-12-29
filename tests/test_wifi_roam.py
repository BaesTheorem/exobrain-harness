"""wifi-roam decisions against a simulated Mac: no radio, no network, no Keychain."""
from __future__ import annotations

from typing import Any

import pytest

from conftest import load_script

roam = load_script("wifi-roam/roam.py")

HOME, CAFE, PHONE = "home-net", "cafe-net", "phone-hotspot"
HOT_IP, LAN_IP = "172.20.10.4", "192.168.0.20"


class FakeMac:
    """Networks are dicts: rssi, internet ('ok' / 'down' / 'captive'), mbps, ip, mac."""

    def __init__(self, nets: dict[str, dict[str, Any]], on: str | None) -> None:
        self.nets, self.on, self.t, self.dry = nets, on, 1_000_000.0, False
        self.scans: list[str] = []
        self.joins: list[str] = []
        self.probes: list[int] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds

    def link(self) -> dict[str, str]:
        n = self.nets.get(self.on or "")
        return {"ip": n["ip"], "router": "gw", "gw_mac": n["mac"]} if n else {"ip": "", "router": "", "gw_mac": ""}

    def health(self) -> str:
        return self.nets[self.on]["internet"] if self.on else "down"

    def probe(self, nbytes: int) -> float | None:
        self.probes.append(nbytes)
        return self.nets[self.on]["mbps"] if self.on and self.nets[self.on]["internet"] == "ok" else None

    def preferred(self) -> list[str]:
        return [HOME, CAFE, PHONE, "far-1", "far-2", "far-3", "far-4"]

    def scan(self, ssid: str) -> int | None:
        self.scans.append(ssid)
        n = self.nets.get(ssid)
        return n["rssi"] if n and n.get("visible", True) else None

    def join(self, ssid: str) -> bool:
        self.joins.append(ssid)
        if ssid in self.nets and self.nets[ssid].get("visible", True):
            self.on = ssid
            return True
        return False


def net(mbps: float, internet: str = "ok", ip: str = LAN_IP, rssi: int = -55, **kw: Any) -> dict[str, Any]:
    return {"mbps": mbps, "internet": internet, "ip": ip, "rssi": rssi, "mac": f"aa:bb:cc:00:00:{int(mbps) % 99:02d}", **kw}


@pytest.fixture
def cfg(tmp_path, monkeypatch) -> dict[str, Any]:
    monkeypatch.setattr(roam, "APP_DIR", tmp_path)
    return {**roam.DEFAULTS, "pinned_ssids": [HOME], "metered_ssids": [PHONE]}


def world(on: str, **over: dict[str, Any]) -> FakeMac:
    nets = {HOME: net(200), CAFE: net(8), PHONE: net(60, ip=HOT_IP)}
    nets.update(over)
    return FakeMac(nets, on)


def test_healthy_link_costs_one_health_check(cfg):
    mac, st = world(HOME), {}
    assert roam.cycle(mac, cfg, st) == "ok"
    assert (mac.scans, mac.joins, mac.probes) == ([], [], [])


def test_hotspot_to_known_good_home_with_no_hotspot_probe(cfg):
    mac, st = world(PHONE), {}
    roam.learn(st, HOME, 200, mac.now())
    assert "moved hotspot" in roam.cycle(mac, cfg, st)
    assert mac.on == HOME
    assert mac.probes == []                      # no cellular data was used for the decision
    assert st["gw"][mac.nets[HOME]["mac"]] == HOME


def test_first_visit_trial_measures_and_stays_when_faster(cfg):
    mac, st = world(PHONE), {}
    roam.cycle(mac, cfg, st)
    assert mac.on == HOME
    assert mac.probes == [cfg["metered_probe_bytes"], cfg["probe_bytes"]]
    assert roam.speed(st["nets"][HOME], mac.now(), 3600) == 200


def test_trial_that_the_hotspot_wins_goes_back_and_waits(cfg):
    mac, st = world(PHONE, **{HOME: net(200, visible=False)}), {}
    cfg["scan_budget"] = 7                       # so the rotation reaches the cafe in the first sweep
    roam.cycle(mac, cfg, st)                     # cafe is 8 Mbps, hotspot is 60
    assert mac.on == PHONE
    assert mac.joins == [CAFE, PHONE]
    assert st["nets"][CAFE]["lose_until"] > mac.now()
    mac.t += 1000
    mac.joins.clear()
    roam.cycle(mac, cfg, st)
    assert mac.joins == []                       # no second trial inside the wait


def test_known_slow_network_gets_no_join(cfg):
    mac, st = world(PHONE, **{HOME: net(200, visible=False)}), {}
    roam.learn(st, CAFE, 8, mac.now())
    roam.cycle(mac, cfg, st)
    assert mac.joins == [] and mac.on == PHONE


def test_slow_wifi_wins_against_a_slower_hotspot(cfg):
    mac, st = world(PHONE, **{HOME: net(200, visible=False), PHONE: net(5, ip=HOT_IP)}), {}
    roam.learn(st, CAFE, 8, mac.now())
    roam.cycle(mac, cfg, st)
    assert mac.on == CAFE


@pytest.mark.parametrize(("internet", "wait_key"), [("down", "fail_backoff_seconds"), ("captive", "captive_backoff_seconds")])
def test_network_with_no_internet_is_left_and_backed_off(cfg, internet, wait_key):
    mac, st = world(PHONE, **{HOME: net(200, internet=internet)}), {}
    roam.learn(st, HOME, 200, mac.now())
    start = mac.now()
    roam.cycle(mac, cfg, st)
    assert mac.on != HOME
    assert st["nets"][HOME]["fail_until"] >= start + cfg[wait_key]


def test_dead_link_needs_two_checks_then_moves_to_the_hotspot(cfg):
    mac, st = world(HOME, **{HOME: net(200, internet="down")}), {}
    assert "1 of 2" in roam.cycle(mac, cfg, st)
    assert mac.joins == []
    assert "moved dead link" in roam.cycle(mac, cfg, st)
    assert mac.on == PHONE


def test_dead_link_prefers_working_wifi_to_the_hotspot(cfg):
    mac, st = world(HOME, **{HOME: net(200, internet="down")}), {"bad": 1}
    roam.learn(st, CAFE, 30, mac.now())
    roam.mark_ok(st, CAFE, mac.now(), "")
    roam.cycle(mac, cfg, st)
    assert mac.on == CAFE


def test_self_assigned_address_counts_as_dead(cfg):
    mac, st = world(HOME, **{HOME: net(200, internet="down", ip="169.254.10.2")}), {"bad": 1}
    roam.cycle(mac, cfg, st)
    assert mac.on == PHONE


def test_login_page_on_the_current_link_gets_no_action(cfg):
    mac, st = world(CAFE, **{CAFE: net(8, internet="captive")}), {"bad": 5}
    assert "login page" in roam.cycle(mac, cfg, st)
    assert mac.scans == []


def test_sweeps_back_off_while_nothing_changes(cfg):
    mac, st = world(PHONE, **{HOME: net(200, visible=False), CAFE: net(8, visible=False)}), {}
    roam.cycle(mac, cfg, st)
    first = len(mac.scans)
    assert 0 < first <= cfg["scan_budget"]
    mac.t += 120
    roam.cycle(mac, cfg, st)
    assert len(mac.scans) == first               # 120 s later: not due
    mac.t += 120
    roam.cycle(mac, cfg, st)
    assert len(mac.scans) > first                # 240 s later: due


def test_rotation_reaches_each_known_network(cfg):
    mac, st = world(PHONE, **{HOME: net(200, visible=False), CAFE: net(8, visible=False)}), {}
    for _ in range(6):
        roam.cycle(mac, cfg, st)
        mac.t += 1000
    assert {"far-1", "far-2", "far-3", "far-4", CAFE} <= set(mac.scans)
    assert PHONE not in mac.scans                # the hotspot is not a candidate from the hotspot


def test_weak_signal_is_not_a_candidate(cfg):
    mac, st = world(PHONE, **{HOME: net(200, rssi=-82), CAFE: net(8, visible=False)}), {}
    roam.cycle(mac, cfg, st)
    assert mac.joins == []


def test_pause_stops_all_work(cfg):
    mac = world(PHONE)
    assert roam.cycle(mac, cfg, {"pause_until": mac.now() + 60}) == "paused"
    assert mac.scans == []


def test_no_link_is_left_to_macos(cfg):
    mac = world(HOME)
    mac.on = None
    assert "no link" in roam.cycle(mac, cfg, {})
    assert mac.scans == []
