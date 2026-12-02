"""fantasy/bin/playoff-scan: players are priced on the playoff weeks alone.

On 2026-12-01 a star QB's season rate hid two bad playoff matchups. A different
free agent projected above him in each of weeks 16 and 17, and no scan showed
it, because each one priced a rest-of-season rate.
"""

import importlib.machinery
import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("playoff_scan", str(REPO / "fantasy" / "bin" / "playoff-scan"))
spec = importlib.util.spec_from_loader("playoff_scan", _loader)   # no .py suffix, so name the loader
assert spec is not None and spec.loader is not None
playoff_scan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(playoff_scan)

W = {16: 0.44, 17: 0.60}


def P(name, pos, w16, w17, w13=0.0, **kw):
    return {"name": name, "pos": pos, "proj": {13: w13, 16: w16, 17: w17}, **kw}


def roster():
    return [P("Star QB", "QB", 16.0, 15.1),
            P("RB1", "RB", 20.9, 24.7), P("RB2", "RB", 17.0, 15.5), P("RB3", "RB", 16.1, 12.8),
            P("WR1", "WR", 22.6, 22.9), P("WR2", "WR", 14.0, 13.8), P("WR3", "WR", 10.0, 9.2),
            P("TE1", "TE", 14.6, 16.4), P("Our D/ST", "D/ST", 5.4, 4.2), P("Our K", "K", 10.4, 10.9)]


def test_lineup_fills_each_slot_and_flex_takes_the_best_leftover():
    total, starters = playoff_scan.lineup(roster(), 16)
    assert total == pytest.approx(137.0)
    assert dict((p["name"], slot) for slot, p in starters)["RB3"] == "FLEX"
    assert len(starters) == 9


def test_second_qb_never_fills_the_flex():
    total, starters = playoff_scan.lineup([*roster(), P("Wire QB", "QB", 30.0, 30.0)], 16)
    assert [p["name"] for slot, p in starters if p["pos"] == "QB"] == ["Wire QB"]
    assert total == pytest.approx(137.0 - 16.0 + 30.0)


def test_free_agent_qb_beats_the_star_on_the_playoff_weeks():
    """The 2026-12-01 case, with a positive control: the wire WR adds nothing and is not shown."""
    pool = [P("Wire QB A", "QB", 18.3, 14.0), P("Wire QB B", "QB", 12.0, 18.4), P("Wire WR", "WR", 9.0, 9.0)]
    rows = playoff_scan.price_adds(roster(), pool, W)
    assert [r["name"] for r in rows] == ["Wire QB B", "Wire QB A"]
    b, a = rows
    assert list(a["weeks"]) == [16] and list(b["weeks"]) == [17]      # a week with no gain is left out
    assert a["weeks"][16]["over"] == "Star QB" and a["weeks"][16]["gain"] == pytest.approx(2.3)
    assert a["title"] == pytest.approx(0.44 * 2.3)
    assert b["title"] == pytest.approx(0.60 * 3.3)


def test_star_becomes_a_spare_when_two_streamers_cover_the_weeks():
    held = [*roster(), P("Wire QB A", "QB", 18.3, 14.0), P("Wire QB B", "QB", 12.0, 18.4)]
    assert {p["name"] for p in playoff_scan.spares(held, W)} == {"Star QB", "WR3"}


def test_replacement_is_the_second_best_healthy_free_agent():
    pool = [P("A", "QB", 19.0, 19.0), P("B", "QB", 18.0, 18.0, status="OUT"),
            P("C", "QB", 17.0, 16.0), P("D", "QB", 15.0, 15.0)]
    level = {(r["pos"], wk): v for r in playoff_scan.replacements(pool, [16, 17]) for wk, v in r["proj"].items()}
    assert level[("QB", 16)] == 17.0 and level[("QB", 17)] == 16.0
    assert level[("TE", 16)] == 0.0                                    # an empty position has no stand-in


def _trade_sides():
    mine = [P("Q1", "QB", 20, 20, 20), P("A", "RB", 18, 18, 18), P("B", "RB", 17, 17, 17),
            P("Chip", "RB", 9, 9, 16),                                 # good now, weak in the playoff weeks
            P("C", "WR", 15, 15, 15), P("D", "WR", 14, 14, 14), P("E", "WR", 10, 10, 10),
            P("T", "TE", 10, 10, 10), P("Our D/ST", "D/ST", 6, 6, 6), P("Our K", "K", 9, 9, 9)]
    theirs = [P("Q2", "QB", 19, 19, 19), P("F", "RB", 15, 15, 15), P("G", "RB", 6, 6, 6),
              P("Target", "WR", 19, 19, 12),                           # weak now, strong in the playoff weeks
              P("H", "WR", 13, 13, 13), P("I", "WR", 11, 11, 11), P("J", "WR", 9, 9, 9),
              P("U", "TE", 9, 9, 9), P("Their D/ST", "D/ST", 5, 5, 5), P("Their K", "K", 8, 8, 8)]
    return mine, {7: {"name": "Partner", "players": theirs}}


W_ALL = {13: 0.013, 16: 0.44, 17: 0.60}


def test_trade_is_offered_when_both_sides_gain_on_their_own_weeks():
    mine, teams = _trade_sides()
    rows = playoff_scan.price_trades(mine, teams, [], W_ALL, [13], [16, 17], 2.0, 1.0)
    best = next(r for r in rows if r["get"] == "Target")
    assert "Chip" in best["give"]
    assert best["title"] == pytest.approx(0.013 * -4 + 0.44 * 9 + 0.60 * 9)
    assert best["ours"] == {16: pytest.approx(9.0), 17: pytest.approx(9.0)}
    assert best["their_playoff"] == pytest.approx(-14.0)               # the partner's cost is in the row
    assert all(sum(r["their_now"].values()) >= 2.0 and r["title"] >= 1.0 for r in rows)


def test_trade_is_not_offered_when_the_partner_does_not_gain_enough():
    mine, teams = _trade_sides()
    assert playoff_scan.price_trades(mine, teams, [], W_ALL, [13], [16, 17], 50.0, 1.0) == []


def test_empty_slot_is_priced_against_the_wire():
    """A partner with no QB is not offered our spare QB at his full projection:
    any manager can add a free agent, so the gain is the gap to that level."""
    mine = [P("Q1", "QB", 20, 20, 20), P("Q2", "QB", 5, 5, 18), P("A", "RB", 18, 18, 18), P("B", "RB", 17, 17, 17),
            P("C", "WR", 15, 15, 15), P("D", "WR", 14, 14, 14), P("E", "WR", 10, 10, 10),
            P("T", "TE", 10, 10, 10), P("Our D/ST", "D/ST", 6, 6, 6), P("Our K", "K", 9, 9, 9)]
    theirs = [P("F", "RB", 15, 15, 15), P("G", "RB", 12, 12, 12),
              P("Target", "WR", 19, 19, 12), P("H", "WR", 13, 13, 13), P("I", "WR", 11, 11, 11),
              P("U", "TE", 9, 9, 9), P("Their D/ST", "D/ST", 5, 5, 5), P("Their K", "K", 8, 8, 8)]
    teams = {7: {"name": "No QB", "players": theirs}}
    wire = [P("FA1", "QB", 19, 19, 19), P("FA2", "QB", 17, 17, 17), P("FA3", "QB", 15, 15, 15)]
    repl = playoff_scan.replacements(wire, [13, 16, 17])

    naive = playoff_scan.price_trades(mine, teams, [], W_ALL, [13], [16, 17], 2.0, 1.0)
    assert any("Q2" in r["give"] and r["get"] == "Target" for r in naive)         # +18 at QB against a zero
    priced = playoff_scan.price_trades(mine, teams, repl, W_ALL, [13], [16, 17], 2.0, 1.0)
    assert not any(r["give"] == ["Q2"] for r in priced)                           # +1 at QB against the wire


def test_load_weights_reads_title_points_and_drops_a_week_we_do_not_play(tmp_path):
    cache = tmp_path / "leverage.json"
    cache.write_text(json.dumps({"weeks_played": 12, "base": {"bye": 0.98},
                                 "weeks": {"13": {"title_per_point": 0.0001275}, "14": {"title_per_point": 0.0001125}},
                                 "playoff_per_point": {"15": 4.0e-05, "16": 0.0044225, "17": 0.00602}}))
    po, reg, played, bye = playoff_scan.load_weights(cache)
    assert list(po) == [16, 17] and po[16] == pytest.approx(0.44225) and po[17] == pytest.approx(0.602)
    assert reg[13] == pytest.approx(0.01275) and played == 12 and bye == 0.98


def test_missing_or_empty_leverage_cache_stops_the_scan(tmp_path):
    with pytest.raises(SystemExit):
        playoff_scan.load_weights(tmp_path / "absent.json")
    empty = tmp_path / "leverage.json"
    empty.write_text(json.dumps({"weeks_played": 12, "playoff_per_point": {}}))
    with pytest.raises(SystemExit):
        playoff_scan.load_weights(empty)


def test_a_playoff_week_that_is_over_is_left_out():
    assert playoff_scan.open_weeks(W, 13) == W
    assert playoff_scan.open_weeks(W, 17) == {17: 0.60}
    assert playoff_scan.open_weeks(W, 18) == {}


def test_league_shape_reads_the_slot_counts_and_reports_a_slot_it_cannot_fill():
    names = {0: "QB", 2: "RB", 4: "WR", 6: "TE", 16: "D/ST", 17: "K", 20: "BE", 21: "IR", 23: "FLEX"}
    counts = {"0": 1, "2": 2, "4": 2, "6": 1, "16": 1, "17": 1, "20": 7, "21": 1, "23": 1, "1": 0}
    shape, unknown = playoff_scan.league_shape(counts, names, (20, 21))
    assert shape == {"QB": 1, "RB": 2, "WR": 2, "TE": 1, "FLEX": 1, "D/ST": 1, "K": 1} and unknown == []
    _, unknown = playoff_scan.league_shape({**counts, "7": 1}, names, (20, 21))
    assert unknown == ["slot 7 x1"]
