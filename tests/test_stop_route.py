"""bin/stop-route: the exact solver, the map links, stop parsing, and the home-point invariant. No network."""
import importlib.machinery
import importlib.util
import itertools
import json
import random
import sys
import urllib.parse
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("stop_route", str(REPO / "bin" / "stop-route"))
_spec = importlib.util.spec_from_loader("stop_route", _loader)
assert _spec is not None
sr = importlib.util.module_from_spec(_spec)
_loader.exec_module(sr)


def _cost(order, start, between, end):
    total = start[order[0]] + end[order[-1]]
    for a, b in itertools.pairwise(order):
        total += between[a][b]
    return total


def test_solve_matches_brute_force_on_asymmetric_costs():
    rng = random.Random(7)
    for n in range(1, 8):
        start = [rng.uniform(1, 9) for _ in range(n)]
        end = [rng.uniform(1, 9) for _ in range(n)]
        between = [[0.0 if i == j else rng.uniform(1, 9) for j in range(n)] for i in range(n)]
        got = sr.solve(start, between, end)
        assert sorted(got) == list(range(n))
        best = min(_cost(list(p), start, between, end) for p in itertools.permutations(range(n)))
        assert abs(_cost(got, start, between, end) - best) < 1e-9


def test_solve_walks_a_line_in_order():
    xs = [1.0, 2.0, 3.0, 4.0]  # stops on a line, home at 0
    between = [[abs(a - b) for b in xs] for a in xs]
    assert sr.solve(xs, between, xs) in ([0, 1, 2, 3], [3, 2, 1, 0])


def test_solve_edge_sizes():
    assert sr.solve([], [], []) == []
    assert sr.solve([5.0], [[0.0]], [5.0]) == [0]


def test_parse_stop():
    assert sr.parse_stop("A=39.1, -94.5") == ("A", "39.1, -94.5", (39.1, -94.5))
    assert sr.parse_stop("B=114 W 11th St, Kansas City, MO 64105") == (
        "B", "114 W 11th St, Kansas City, MO 64105", None)
    assert sr.parse_stop("C=Kansas City, MO")[2] is None
    label, where, coords = sr.parse_stop("1911 Baltimore Ave, Kansas City, MO")
    assert label == where and coords is None


def test_browser_links_keep_three_waypoints_and_chain():
    stops = [f"{i} Main St, Kansas City, MO" for i in range(1, 8)]
    seen = []
    for i, link in enumerate(sr.browser_links(stops, "bicycle")):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(link).query)
        wps = q["waypoints"][0].split("|") if "waypoints" in q else []
        assert len(wps) <= sr.BROWSER_WAYPOINTS
        assert q["travelmode"] == ["bicycling"]
        assert ("origin" in q) == (i > 0)  # the first part starts where the phone is
        seen += wps + q["destination"]
    assert seen == stops


def test_browser_links_start_at_a_given_origin():
    q = urllib.parse.parse_qs(urllib.parse.urlparse(sr.browser_links(["a", "b"], "auto", origin="o")[0]).query)
    assert q["origin"] == ["o"] and q["travelmode"] == ["driving"]


def _line_matrix(url, payload=None, timeout=30):
    """Points on a line: 1 mile and 6 minutes per index step, both ways."""
    assert payload is not None
    n = len(payload["sources"])
    return {"sources_to_targets": [[{"from_index": i, "to_index": j, "distance": float(abs(i - j)),
                                     "time": 360.0 * abs(i - j)} for j in range(n)] for i in range(n)]}


def test_base_mode_routes_from_the_base_and_never_reads_home(monkeypatch, capsys):
    calls = []

    def fake_http(url, payload=None, timeout=30):
        calls.append(payload)
        return _line_matrix(url, payload, timeout)

    def no_home():
        raise AssertionError("--base must not read the home point")

    monkeypatch.setattr(sr, "http_json", fake_http)
    monkeypatch.setattr(sr, "home", no_home)
    monkeypatch.setattr(sys, "argv", ["stop-route", "--json", "--base", "Car=39.10,-94.58",
                                      "A=39.11,-94.58", "B=39.12,-94.58"])
    sr.main()
    out = json.loads(capsys.readouterr().out)
    assert len(calls) == 1 and len(calls[0]["sources"]) == 3  # the base is routed with the stops
    assert out["order"][-1]["label"] == "Car" and not any(s["estimated"] for s in out["order"])
    assert out["total"]["miles"] == 4.0  # Car -> A -> B -> Car on the line
    q = urllib.parse.parse_qs(urllib.parse.urlparse(out["link_app"]).query)
    assert q["origin"] == ["39.10,-94.58"] and q["destination"] == ["39.10,-94.58"]


def test_link_stops_drop_repeated_addresses():
    # a stop at the base's own address, visited last, then the walk back to the base
    assert sr.link_stops(["x", "y", "base", "base"], "base") == ["x", "y", "base"]
    # a first stop at the origin's address adds nothing to the link
    assert sr.link_stops(["base", "x", "base"], "base") == ["x", "base"]
    assert sr.link_stops(["x", "x", "y"], None) == ["x", "y"]
    assert sr.link_stops(["base"], "base") == ["base"]


def test_app_link_starts_at_the_phone():
    q = urllib.parse.parse_qs(urllib.parse.urlparse(sr.gmaps_link(["a", "b"], "pedestrian")).query)
    assert "origin" not in q
    assert q["waypoints"] == ["a"] and q["destination"] == ["b"] and q["travelmode"] == ["walking"]


def test_home_legs_use_the_router_detour_and_speed():
    pts = [(39.0, -94.6), (39.0, -94.5)]
    straight = sr.miles(pts[0], pts[1])
    leg = (straight * 1.5, straight * 1.5 / 10 * 3600)  # 1.5x detour at 10 mph
    legs, detour, mph = sr.home_legs(pts, (39.0, -94.55), [[(0.0, 0.0), leg], [leg, (0.0, 0.0)]])
    assert abs(detour - 1.5) < 1e-9 and abs(mph - 10) < 1e-9
    assert abs(legs[0][0] - sr.miles((39.0, -94.55), pts[0]) * 1.5) < 1e-9


def test_home_point_never_leaves(monkeypatch, capsys):
    sent = []

    def fake_http(url, payload=None, timeout=30):
        assert payload is not None
        sent.append(url + json.dumps(payload))
        n = len(payload["sources"])
        return {"sources_to_targets": [[{"from_index": i, "to_index": j, "distance": 0.0 if i == j else 1.0,
                                          "time": 0.0 if i == j else 360.0} for j in range(n)] for i in range(n)]}

    monkeypatch.setattr(sr, "http_json", fake_http)
    monkeypatch.setattr(sr, "home", lambda: (39.123456, -94.654321))
    monkeypatch.setattr(sys, "argv", ["stop-route", "A=39.10,-94.58", "B=39.09,-94.59", "C=39.08,-94.57"])
    sr.main()
    blob = " ".join(sent) + capsys.readouterr().out
    assert len(sent) == 1  # one matrix call, and no geocoding for coordinate stops
    assert "39.123456" not in blob and "94.654321" not in blob
