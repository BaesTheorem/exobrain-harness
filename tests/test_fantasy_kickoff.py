"""The kickoff view: fantasy/espncli/value.py (kickoff_view and its parts),
espncli/dynamics.py (the capture rates), espncli/oddslog.py (the odds log),
ffmodel/hazard.py (lookup), the final-report time in espncli/cli.py, and
what a fault in the kickoff view is permitted to cost (cli.kickoff_or_error).

Until 2026-12-14 a week's win probability was stated from the two lineups as
set on Tuesday, and it fell toward the rival before kickoff. The kickoff
view prices the lineups that will play. Its failure mode is silent in both
directions: rates that are too low leave the old bias, and rates that are
too high put the opposite one in its place. So each rule runs on a planted
roster whose answer is arithmetic, in both directions, and the view must
give win_prob() back when nobody can act and nobody is in doubt. No network.
"""

import argparse
import copy
import importlib.machinery
import importlib.util
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "fantasy"))

from espncli import cli, dynamics, oddslog, value  # noqa: E402
from espncli.client import TZ, EspnError  # noqa: E402
from ffmodel import hazard  # noqa: E402

COUNTS = {0: 1, 2: 2, 4: 2, 6: 1, 23: 1, 16: 1, 17: 1, 20: 7, 21: 1}
ELIG = {"QB": [0], "RB": [2, 23], "WR": [4, 23], "TE": [6, 23], "K": [17], "D/ST": [16]}
SLOT_NAME = {0: "QB", 2: "RB", 4: "WR", 6: "TE", 16: "D/ST", 17: "K", 20: "BE", 21: "IR", 23: "FLEX"}


def row(pid, pos, slot_id, proj, **kw):
    r = {"id": pid, "name": f"P{pid}", "pos": pos, "slotId": slot_id, "slot": SLOT_NAME[slot_id], "proj": proj,
         "actual": None, "status": "", "opp": "KC", "team": f"T{pid}", "kickoff": None, "locked": False,
         "eligible": ELIG[pos] + [20, 21]}
    r.update(kw)
    return r


def lineup(base=100):
    """Nine starters worth 108: QB 20, RB 14 and 12, WR 15 and 13, TE 9, FLEX
    (a WR) 10, D/ST 7, K 8. Ids are base + 1 to base + 9 in that order."""
    return [row(base + 1, "QB", 0, 20.0), row(base + 2, "RB", 2, 14.0), row(base + 3, "RB", 2, 12.0),
            row(base + 4, "WR", 4, 15.0), row(base + 5, "WR", 4, 13.0), row(base + 6, "TE", 6, 9.0),
            row(base + 7, "WR", 23, 10.0), row(base + 8, "D/ST", 16, 7.0), row(base + 9, "K", 17, 8.0)]


def slots(rows):
    return {r["id"]: r["slotId"] for r in rows if r.get("id") is not None}


def bye(r):
    r["opp"], r["proj"] = "BYE", 0.0
    return r


# ---- the lineup a manager sets ----------------------------------------------

def test_best_lineup_starts_the_better_bench_player_and_fills_flex_last():
    rows = lineup() + [row(201, "RB", 20, 16.0), row(202, "WR", 20, 11.0)]
    before = json.dumps(rows, sort_keys=True)
    s = slots(value.best_lineup(rows, COUNTS))
    assert s[201] == 2 and s[102] == 2            # the two best backs take the RB slots
    assert s[103] == 23                           # the third back (12) beats both spare receivers (11, 10) for FLEX
    assert s[107] == 20 and s[202] == 20
    assert json.dumps(rows, sort_keys=True) == before, "the caller's rows are copies, never changed"


def test_best_lineup_leaves_a_player_who_has_kicked_off_where_he_is():
    rows = lineup() + [row(201, "RB", 20, 16.0), row(202, "RB", 20, 30.0, locked=True), row(203, "RB", 21, 25.0)]
    rows[1]["actual"] = 3.0                       # RB 102 has played
    s = slots(value.best_lineup(rows, COUNTS))
    assert s[102] == 2                            # the locked starter keeps the slot with 3 points banked
    assert s[202] == 20                           # a bench player whose game has started cannot come in
    assert s[203] == 21                           # and an IR row stays on IR
    assert s[201] == 2 and s[103] == 23 and s[107] == 20


def test_best_lineup_keeps_the_holder_on_equal_points():
    rows = [row(201, "TE", 20, 9.0)] + lineup()   # the bench man comes first in the list
    s = slots(value.best_lineup(rows, COUNTS))
    assert s[106] == 6 and s[201] == 20


def test_best_lineup_makes_a_phantom_for_a_slot_nobody_can_fill():
    for spoil in ({"opp": "BYE"}, {"status": "OUT"}, {"proj": 0.0}):
        rows = lineup()
        rows[5].update(spoil)                     # the only tight end cannot score
        out = value.best_lineup(rows, COUNTS)
        ph = [r for r in out if r.get("phantom")]
        assert [(r["slotId"], r["status"]) for r in ph] == [(6, "EMPTY")], spoil
        assert slots(out)[106] == 20


def test_a_rival_is_ranked_on_espns_number_and_we_on_the_blended_mean():
    rows = lineup() + [row(201, "RB", 20, 13.0, mean=9.0)]      # ESPN shows 13, the market blend says 9
    assert slots(value.best_lineup(rows, COUNTS, value.espn_rank))[201] == 2
    assert slots(value.best_lineup(rows, COUNTS, value.mean_rank))[201] == 20
    # ESPN zeroes a questionable player's week: the rival still sees a starter, so our mean stands in
    assert value.espn_rank(row(1, "RB", 2, 0.0, mean=11.0)) == 11.0
    assert value.espn_rank(row(1, "RB", 2, 12.0, mean=11.0)) == 12.0
    assert value.mean_rank(row(1, "RB", 2, 12.0, mean=11.0)) == 11.0 and value.mean_rank(row(1, "RB", 2, 12.0)) == 12.0


# ---- who takes the field ----------------------------------------------------

def test_p_active_reads_what_is_known_now():
    assert value.p_active(row(1, "WR", 4, 10.0)) == 1.0
    assert value.p_active(row(1, "WR", 4, 10.0, hazard=0.045)) == pytest.approx(0.955)
    # a player on the report takes the report's number, not the no-tag hazard
    assert value.p_active(row(1, "WR", 4, 10.0, status="Q", p_play=0.62, hazard=0.045)) == 0.62
    assert value.p_active(row(1, "WR", 4, 0.0, opp="BYE")) == 0.0
    for st in ("OUT", "IR", "SUSP", "EMPTY"):
        assert value.p_active(row(1, "WR", 4, 10.0, status=st, p_play=0.9)) == 0.0
    assert value.p_active(row(1, "WR", 4, 10.0, status="D")) == 0.0
    assert value.p_active(row(1, "WR", 4, 10.0, status="D", p_play=0.1)) == 0.1
    # once the game has started there is nothing left to draw
    assert value.p_active(row(1, "WR", 4, 10.0, status="Q", p_play=0.5, locked=True)) == 1.0
    assert value.p_active(row(1, "WR", 4, 10.0, status="OUT", actual=0.0)) == 1.0
    # a tag that rules a player out holds after the kickoff too, until ESPN posts his points
    for st in ("OUT", "IR", "SUSP"):
        assert value.p_active(row(1, "WR", 4, 10.0, status=st, locked=True)) == 0.0
    assert value.p_active(row(1, "WR", 4, 10.0, p_play=1.4)) == 1.0
    assert value.p_active(row(1, "WR", 4, 10.0, hazard=1.7)) == 0.0


def test_strata_cover_the_unit_line_evenly_and_repeat_for_a_seed():
    u = value._strata("2026-16-12|opp|branch", 2000)
    assert sorted(int(x * 2000) for x in u) == list(range(2000))       # one number in each of 2,000 cells
    assert sum(x < 0.5 for x in u) == 1000 and sum(x < 0.868 for x in u) == 1736
    assert value._strata("2026-16-12|opp|branch", 2000) == u
    other = value._strata("2026-16-12|me|branch", 2000)
    assert other != u and sorted(int(x * 2000) for x in other) == list(range(2000))
    assert u != sorted(u), "the order is shuffled, or two players' draws would move together"


# ---- the three lineups the view mixes ---------------------------------------

def test_branch_points_are_as_set_holes_filled_and_best():
    hole = lineup() + [row(201, "WR", 20, 11.0)]
    bye(hole[3])                                                        # WR 15 is on a bye
    assert value.branch_points(hole, COUNTS) == pytest.approx((93.0, 104.0, 104.0))
    upgrade = lineup() + [row(201, "RB", 20, 16.0)]                     # no hole, a better back on the bench
    assert value.branch_points(upgrade, COUNTS) == pytest.approx((108.0, 108.0, 114.0))
    both = lineup() + [row(201, "RB", 20, 16.0), row(202, "WR", 20, 11.0)]
    bye(both[3])
    # the bench back (16) covers the receiver's hole through FLEX: 109. The best lineup starts that back at RB,
    # the bench receiver (11) at WR and the third back (12) at FLEX: 110.
    assert value.branch_points(both, COUNTS) == pytest.approx((93.0, 109.0, 110.0))
    # a ruled-out starter whose game has started counts nothing, and nobody can take a locked slot
    late = lineup() + [row(201, "WR", 20, 9.0)]
    late[3].update(status="OUT", locked=True)
    assert value.branch_points(late, COUNTS) == pytest.approx((93.0, 93.0, 93.0))


def test_a_hole_is_covered_through_flex_only_when_the_flex_player_can_move():
    rows = lineup() + [row(201, "RB", 20, 11.0)]
    bye(rows[3])                                                        # a WR slot is the hole, the bench has a back
    assert value.branch_points(rows, COUNTS)[1] == pytest.approx(104.0)  # FLEX receiver to WR, the back to FLEX
    rows[6] = row(107, "TE", 23, 10.0)                                  # FLEX now holds a tight end: no route
    as_set, filled, best = value.branch_points(rows, COUNTS)
    assert (as_set, filled) == pytest.approx((93.0, 93.0))
    assert best == pytest.approx(95.0)                                  # TE 10 to the TE slot, the back to FLEX


def test_fill_takes_the_direct_cover_on_equal_points_and_the_route_for_more():
    rows = lineup() + [row(201, "RB", 20, 11.0), row(202, "WR", 20, 11.0)]
    value._fill(rows, bye(rows[3]), False, frozenset(), {}, value.mean_rank)
    assert slots(rows) == {**slots(lineup()), 104: 20, 201: 20, 202: 4}
    rows = lineup() + [row(201, "RB", 20, 12.0), row(202, "WR", 20, 11.0)]
    value._fill(rows, bye(rows[3]), False, frozenset(), {}, value.mean_rank)
    assert slots(rows) == {**slots(lineup()), 104: 20, 107: 4, 201: 23, 202: 20}


def test_the_wire_covers_a_hole_that_the_bench_cannot():
    rows = lineup()
    bye(rows[3])
    assert value.branch_points(rows, COUNTS) == pytest.approx((93.0, 93.0, 93.0))
    assert value.branch_points(rows, COUNTS, {4: 8.5}) == pytest.approx((93.0, 101.5, 101.5))
    assert value.branch_points(rows, COUNTS, {2: 8.5}) == pytest.approx((93.0, 93.0, 93.0))    # a back is no cover for WR
    # a bench cover comes before the wire: the amounts that the rates were measured on
    rows.append(row(201, "WR", 20, 3.0))
    assert value.branch_points(rows, COUNTS, {4: 8.5})[1] == pytest.approx(96.0)
    # a slot with no player at all is a hole too
    none = [r for r in lineup() if r["pos"] != "TE"]
    assert value.branch_points(none, COUNTS, {6: 5.0}) == pytest.approx((99.0, 104.0, 104.0))


# ---- the kickoff view -------------------------------------------------------

KEYS = ("p", "mu_me", "sd_me", "mu_opp", "sd_opp", "margin", "sd_diff")


def test_kickoff_view_is_win_prob_when_nobody_can_act_and_nobody_is_in_doubt():
    me, opp = lineup(100), lineup(300)
    opp[0]["proj"] = 16.0
    want = value.win_prob(me, opp)
    for rates in ((0.0, 0.0), (0.5, 0.2), (1.0, 1.0)):
        got = value.kickoff_view(me, opp, COUNTS, me_rates=rates, opp_rates=rates)
        assert {k: got[k] for k in KEYS} == {k: want[k] for k in KEYS}, rates
        assert got["view"] == "kickoff" and got["worlds"] == [1, 1]


def test_kickoff_view_keeps_the_same_game_correlations():
    corr = value.load_corr()
    if not corr:
        pytest.skip("no correlation table")
    me, opp = lineup(100), lineup(300)
    me[0]["team"] = me[3]["team"] = "BUF"                               # our quarterback throws to our WR1
    opp[7].update(team="MIA", opp="BUF")                                # and their defense faces that quarterback
    want, plain = value.win_prob(me, opp, corr=corr), value.win_prob(me, opp)
    assert want["sd_diff"] != plain["sd_diff"], "the planted pair must move the spread, or this test shows nothing"
    got = value.kickoff_view(me, opp, COUNTS, corr=corr)
    assert {k: got[k] for k in KEYS} == {k: want[k] for k in KEYS}


def test_a_rivals_hole_counts_at_the_rate_rivals_fill_holes():
    me, opp = lineup(100), lineup(300) + [row(401, "WR", 20, 11.0)]
    bye(opp[3])

    def view(rates):
        return value.kickoff_view(me, opp, COUNTS, opp_rates=rates)

    none, half, full = view((0.0, 0.0)), view((0.5, 0.0)), view((1.0, 0.0))
    assert (none["mu_opp"], half["mu_opp"], full["mu_opp"]) == (93.0, 98.5, 104.0)
    assert none["mu_me"] == half["mu_me"] == full["mu_me"] == 108.0
    assert none["p"] > half["p"] > full["p"]
    assert half["p"] == pytest.approx((none["p"] + full["p"]) / 2, abs=0.0011)
    # the two ends are the as-set model's two ends
    assert none["p"] == value.win_prob(me, opp, opp_fix_rate=0.0)["p"]
    assert full["p"] == value.win_prob(me, opp, opp_fix_rate=1.0)["p"]
    # no better player sits behind a starter who plays, so the upgrade rate changes nothing
    assert view((1.0, 1.0))["p"] == full["p"]


def test_a_rivals_bench_upgrade_counts_at_the_rate_rivals_set_the_best_lineup():
    me, opp = lineup(100), lineup(300) + [row(401, "RB", 20, 16.0)]

    def view(rates):
        return value.kickoff_view(me, opp, COUNTS, opp_rates=rates)

    assert view((1.0, 0.0))["mu_opp"] == 108.0          # the rival has no hole: filling holes changes nothing
    assert view((1.0, 0.25))["mu_opp"] == 109.5
    assert view((1.0, 1.0))["mu_opp"] == 114.0
    assert view((1.0, 0.0))["p"] > view((1.0, 0.25))["p"] > view((1.0, 1.0))["p"]
    # a manager who does not act at all cannot upgrade: k_up is held at k_hole
    assert view((0.0, 1.0)) == view((0.0, 0.0))


def test_we_fill_our_holes_and_set_our_best_lineup_in_every_world():
    me, opp = lineup(100) + [row(201, "RB", 20, 16.0), row(202, "WR", 20, 11.0)], lineup(300)
    bye(me[3])
    assert value.kickoff_view(me, opp, COUNTS)["mu_me"] == 110.0
    assert value.kickoff_view(me, opp, COUNTS, me_rates=(1.0, 0.0))["mu_me"] == 109.0
    assert value.kickoff_view(me, opp, COUNTS, me_rates=(0.0, 0.0))["mu_me"] == 93.0


def test_a_lineup_is_chosen_on_the_managers_numbers_and_priced_on_ours():
    side, other = lineup(100) + [row(201, "RB", 20, 13.0, mean=9.0)], lineup(300)     # ESPN shows 13, our blend says 9
    ours = value.kickoff_view(side, other, COUNTS, me_key=value.mean_rank)
    theirs = value.kickoff_view(side, other, COUNTS, me_key=value.espn_rank)
    assert ours["mu_me"] == 108.0           # we leave that player on the bench
    assert theirs["mu_me"] == 107.0         # a manager who reads ESPN starts the "13" over the 12, FLEX takes the 12 over a 10
    assert theirs["p"] < ours["p"]


def test_a_starter_in_doubt_is_drawn_and_his_cover_must_kick_off_no_earlier():
    me = lineup(100)

    def mu(bench, rates=(1.0, 0.0)):
        opp = lineup(300) + bench
        opp[3].update(status="Q", p_play=0.5, kickoff=100)
        return value.kickoff_view(me, opp, COUNTS, opp_rates=rates)["mu_opp"]

    assert mu([]) == 100.5                                               # the starter plays in half the worlds: 108 less 7.5
    assert mu([row(401, "WR", 20, 6.0, kickoff=200)]) == 103.5           # and a later bench man covers the other half
    assert mu([row(401, "WR", 20, 6.0, kickoff=200)], (0.0, 0.0)) == 100.5
    assert mu([row(401, "WR", 20, 6.0)]) == 103.5                        # no kickoff on record: the bench player can cover
    assert mu([row(401, "WR", 20, 6.0, kickoff=50)]) == 100.5            # that game began before the news came
    assert mu([row(401, "WR", 20, 12.0, kickoff=50), row(402, "WR", 20, 6.0, kickoff=200)]) == 103.5
    # a hole that is known now (a bye) is not timed: the early bench man covers it
    opp = lineup(300) + [row(401, "WR", 20, 12.0, kickoff=50)]
    bye(opp[3])
    assert value.kickoff_view(me, opp, COUNTS, opp_rates=(1.0, 0.0))["mu_opp"] == 105.0


def test_doubt_widens_the_spread():
    me, sure, doubt = lineup(100), lineup(300), lineup(300)
    doubt[3].update(status="Q", p_play=0.5)
    a = value.kickoff_view(me, sure, COUNTS)
    b = value.kickoff_view(me, doubt, COUNTS)
    assert b["sd_opp"] > a["sd_opp"] and b["sd_diff"] > a["sd_diff"]
    assert b["worlds"] == [1, 2]


def test_the_no_tag_hazard_lowers_a_lineup_that_nobody_covers_and_the_wire_gives_part_back():
    me, opp = lineup(100), lineup(300)
    for r in opp:
        r["hazard"] = 0.0 if r["pos"] == "D/ST" else 0.1
    v = value.kickoff_view(me, opp, COUNTS, opp_rates=(0.0, 0.0), seed="s")
    assert v["mu_opp"] == pytest.approx(108.0 - 0.1 * 101.0, abs=0.051)
    assert value.kickoff_view(me, opp, COUNTS, opp_rates=(1.0, 1.0), seed="s")["mu_opp"] == v["mu_opp"]   # nothing to cover with
    wire = {0: 15.0, 2: 9.0, 4: 9.0, 6: 6.0, 23: 9.0, 17: 7.0, 16: 6.0}
    w = value.kickoff_view(me, opp, COUNTS, opp_rates=(1.0, 1.0), wire_opp=wire, seed="s")
    assert w["mu_opp"] == pytest.approx(108.0 - 0.1 * 28.0, abs=0.051)
    assert v["p"] > w["p"] > value.win_prob(me, lineup(300))["p"] - 0.02


def test_kickoff_view_repeats_for_a_seed_and_a_new_seed_moves_it_little():
    me, opp = lineup(100), lineup(300)
    for r in me + opp:
        r["hazard"] = 0.0 if r["pos"] == "D/ST" else 0.1
    a = value.kickoff_view(me, opp, COUNTS, me_rates=(0.0, 0.0), opp_rates=(0.0, 0.0), seed="2026-16-12")
    assert a == value.kickoff_view(me, opp, COUNTS, me_rates=(0.0, 0.0), opp_rates=(0.0, 0.0), seed="2026-16-12")
    b = value.kickoff_view(me, opp, COUNTS, me_rates=(0.0, 0.0), opp_rates=(0.0, 0.0), seed="2026-16-7")
    assert abs(a["p"] - b["p"]) <= 0.01
    # two equal teams with equal doubts are a coin
    assert a["p"] == pytest.approx(0.5, abs=0.01) and a["mu_me"] == pytest.approx(a["mu_opp"], abs=0.11)


def test_at_the_lock_the_view_is_the_lineups_as_set():
    me, opp = lineup(100) + [row(201, "RB", 20, 30.0)], lineup(300) + [row(401, "RB", 20, 30.0)]
    for r in me[:9] + opp[:9]:
        r.update(actual=r["proj"] - 1.0, locked=True)
    opp[0]["actual"] = 30.0
    got = value.kickoff_view(me, opp, COUNTS, opp_rates=(1.0, 1.0))
    want = value.win_prob(me, opp)
    assert {k: got[k] for k in KEYS} == {k: want[k] for k in KEYS}
    assert (got["mu_me"], got["mu_opp"], got["p"]) == (99.0, 110.0, 0.0)
    # one slot still open: the bench man goes into it and into no other
    me[6].update(actual=None, locked=False)
    assert value.kickoff_view(me, opp, COUNTS, me_rates=(0.0, 0.0))["mu_me"] == 100.0
    assert value.kickoff_view(me, opp, COUNTS)["mu_me"] == 120.0


def test_a_ruled_out_starter_is_a_zero_after_his_kickoff_too():
    # Between the scheduled kickoff and ESPN's first points a row is locked with no points.
    me, opp = lineup(100), lineup(300)
    for r in me + opp:
        r["locked"] = True
    opp[3]["status"] = "OUT"                          # the receiver worth 15: inactive, and never replaced
    got = value.kickoff_view(me, opp, COUNTS, opp_rates=(1.0, 1.0))
    want = value.win_prob(me, opp)
    assert got["mu_opp"] == want["mu_opp"] == 93.0
    assert {k: got[k] for k in KEYS} == {k: want[k] for k in KEYS}
    # nobody takes the slot: it is locked, whatever the bench holds and whatever the rates are
    opp.append(row(401, "WR", 20, 14.0))
    assert value.kickoff_view(me, opp, COUNTS, opp_rates=(1.0, 1.0))["mu_opp"] == 93.0
    # with points on the board the points count, tag or no tag
    opp[3]["actual"] = 4.0
    assert value.kickoff_view(me, opp, COUNTS, opp_rates=(1.0, 1.0))["mu_opp"] == 97.0
    # and a questionable starter whose game has started plays
    opp[4].update(status="Q", p_play=0.5)
    assert value.kickoff_view(me, opp, COUNTS, opp_rates=(1.0, 1.0))["mu_opp"] == 97.0


# ---- the capture rates (espncli.dynamics) -----------------------------------

def test_non_increasing_pools_adjacent_violators_by_weight():
    assert dynamics._non_increasing([0.9, 0.6, 0.2], [1, 1, 1]) == [0.9, 0.6, 0.2]
    assert dynamics._non_increasing([0.5, 0.7, 0.2], [1, 1, 1]) == pytest.approx([0.6, 0.6, 0.2])
    assert dynamics._non_increasing([0.5, 0.9], [3, 1]) == pytest.approx([0.6, 0.6])
    assert dynamics._non_increasing([0.2, 0.4, 0.9], [1, 1, 1]) == pytest.approx([0.5, 0.5, 0.5])
    assert dynamics._non_increasing([], []) == []


def planted(k_hole, k_up, hour=18, n=12):
    """Team-weeks whose gain from `hour` to kickoff is exactly k_hole x holes + k_up x upgrades."""
    out = []
    for i in range(n):
        holes, ups = float(3 * (i % 4)), float(1 + (i * 7) % 5)
        out.append({"week": 2 + i, "team": 1, "ok": True, "v_f": 100.0 + k_hole * holes + k_up * ups,
                    "at": {str(hour): {"v": 100.0, "H": holes, "U": ups, "same": False}}})
    return out


def test_table_gets_the_planted_rates_back_and_holds_them_in_range():
    tab = dynamics.table([dynamics.sums(planted(0.8, 0.3), (18,))], (18,))
    assert (tab["k_hole"], tab["k_up"], tab["team_weeks"]) == ([0.8], [0.3], 12)
    assert dynamics.table([dynamics.sums(planted(0.0, 0.0), (18,))], (18,))["k_hole"] == [0.0]
    # a rate is a share: above 1 is held at 1, and the upgrade rate is never above the hole rate
    assert dynamics.table([dynamics.sums(planted(1.5, 0.3), (18,))], (18,))["k_hole"] == [1.0]
    low = dynamics.table([dynamics.sums(planted(0.2, 0.6), (18,))], (18,))
    assert (low["k_hole"], low["k_up"]) == ([0.2], [0.2])
    # a later hour is never above an earlier one
    rows = planted(0.5, 0.1, 18) + planted(0.7, 0.1, 42)
    two = dynamics.table([dynamics.sums(rows, (18, 42))], (18, 42))
    assert two["k_hole"] == [0.6, 0.6] and two["k_up"] == [0.1, 0.1]
    # an hour with no rows gives zero, not an error
    assert dynamics.table([dynamics.sums(planted(0.8, 0.3), (18, 42))], (18, 42))["k_hole"] == [0.8, 0.0]


def test_table_pools_seasons_by_their_sums_and_has_one_rate_when_one_amount_is_absent():
    a, b = planted(0.8, 0.3, n=8), planted(0.4, 0.1, n=16)
    pooled = dynamics.table([dynamics.sums(a, (18,)), dynamics.sums(b, (18,))], (18,))
    assert pooled == dynamics.table([dynamics.sums(a + b, (18,))], (18,))
    assert 0.4 < pooled["k_hole"][0] < 0.8 and pooled["team_weeks"] == 24
    only_holes = [{"v_f": 104.0, "at": {"18": {"v": 100.0, "H": 10.0, "U": 0.0}}} for _ in range(3)]
    tab = dynamics.table([dynamics.sums(only_holes, (18,))], (18,))
    assert (tab["k_hole"], tab["k_up"]) == ([0.4], [0.4])


def test_rates_run_on_a_line_between_hours_and_are_zero_after_the_last():
    tab = {"hours": [3, 18, 42], "k_hole": [0.9, 0.8, 0.0], "k_up": [0.7, 0.5, 0.0]}
    assert dynamics.rates(tab, 0.5) == (0.9, 0.7)            # before the first measured hour: that hour
    assert dynamics.rates(tab, 3) == (0.9, 0.7)
    assert dynamics.rates(tab, 18) == pytest.approx((0.8, 0.5))
    assert dynamics.rates(tab, 30) == pytest.approx((0.4, 0.25))
    assert dynamics.rates(tab, 42) == (0.0, 0.0) and dynamics.rates(tab, 160) == (0.0, 0.0)
    assert dynamics.rates(None, 30) is None and dynamics.rates({}, 30) is None


WEEK_MS = 7 * 24 * dynamics.HOUR_MS


def drow(pid, pos, slot_id, proj, kickoff_h=140) -> dict[str, Any]:
    return {"id": pid, "pos": pos, "slotId": slot_id, "eligible": ELIG[pos] + [20, 21], "proj": proj,
            "kickoff_ms": WEEK_MS + kickoff_h * dynamics.HOUR_MS}


def dteam(*extra, drop=()) -> list[dict[str, Any]]:
    rows = [drow(r["id"], r["pos"], r["slotId"], r["proj"]) for r in lineup() if r["id"] not in drop]
    return rows + list(extra)


def event(hour, kind, pid, detail=None, team=5, other=None):
    return {"at": WEEK_MS + hour * dynamics.HOUR_MS, "week": 2, "team_id": team, "other_team_id": other, "kind": kind,
            "player_id": pid, "detail": detail, "auto": False}


def history(prev, cur, events, meta=None, gone=None):
    return {"season": 2026, "weeks": {"1": {"5": prev}, "2": {"5": cur}}, "events": events, "week_starts": [0, WEEK_MS],
            "counts": {str(k): v for k, v in COUNTS.items()}, "meta": meta or {}, "gone": gone or {}, "kick": {}, "me": 99,
            "playing": {"1": [5, 6], "2": [5, 6]}}


def at(hist, hour):
    state = dynamics.week_state(hist, 2, "5")
    assert state is not None
    return dynamics.lineup_at(hist, state, None if hour is None else WEEK_MS + hour * dynamics.HOUR_MS)


def test_lineup_at_replays_the_moves_up_to_a_moment():
    bench = drow(201, "RB", 20, 11.0)
    hist = history(dteam(bench), dteam(bench), [event(50, "lineup", 102, "RB>BE"), event(50, "lineup", 201, "BE>RB")])
    assert (at(hist, 49)[102], at(hist, 49)[201]) == (2, 20)        # the lineup carried from the week before
    assert (at(hist, 50)[102], at(hist, 50)[201]) == (20, 2)
    assert at(hist, None) == at(hist, 50)
    assert dynamics.week_state(hist, 1, "5") is None                 # week 1 has no carried lineup to replay from
    assert dynamics.week_state(hist, 2, "6") is None


def test_an_added_player_takes_the_slot_that_the_dropped_player_held():
    new = drow(301, "RB", 2, 9.0)
    cur = dteam(new, drop=(102,))
    hist = history(dteam(), cur, [event(30, "drop", 102), event(30, "add", 301)])
    assert 102 in at(hist, 29) and 301 not in at(hist, 29)
    after = at(hist, 30)
    assert 102 not in after and after[301] == 2                      # ESPN wrote no lineup row for this
    # the same add at another moment than the drop: the slot is empty by then, and the new player still takes it
    hist = history(dteam(), cur, [event(30, "drop", 102), event(40, "add", 301)])
    assert 301 not in at(hist, 35) and at(hist, 40)[301] == 2
    # a receiver cannot take the back's slot: with every slot a receiver can fill held, the receiver goes to the bench
    wr = drow(302, "WR", 20, 9.0)
    hist = history(dteam(), dteam(wr, drop=(102,)), [event(30, "drop", 102), event(30, "add", 302)])
    assert at(hist, 30)[302] == 20
    # the freed slot comes before an empty one: with a WR slot empty all week, the man who
    # arrives for the dropped FLEX receiver goes to FLEX, where the manager put that player
    prev = dteam(drop=(104,))
    flex = drow(303, "WR", 23, 9.0)
    hist = history(prev, [r for r in prev if r["id"] != 107] + [flex], [event(30, "drop", 107), event(30, "add", 303)])
    assert at(hist, 30)[303] == 23
    hist = history(prev, [r for r in prev if r["id"] != 107] + [flex], [event(30, "drop", 107), event(31, "add", 303)])
    assert at(hist, 31)[303] == 4          # an hour apart, nothing ties the two: the position slot comes first


def test_an_added_player_takes_an_empty_position_slot_before_flex_and_the_bench_when_none_is_open():
    prev = dteam(drop=(102, 107))                                    # an RB slot and FLEX are empty
    new = drow(301, "RB", 2, 9.0)
    hist = history(prev, [*prev, new], [event(30, "add", 301)])
    assert at(hist, 30)[301] == 2
    full = dteam()
    spare = drow(302, "RB", 20, 9.0)
    hist = history(full, [*full, spare], [event(30, "add", 302)])
    assert at(hist, 30)[302] == 20


def test_a_trade_moves_a_player_out_and_the_one_who_comes_takes_his_slot():
    came = drow(301, "RB", 2, 13.0)
    hist = history(dteam(), dteam(came, drop=(102,)),
                   [event(60, "trade", 102, team=5, other=6), event(60, "trade", 301, team=6, other=5)])
    assert at(hist, 59)[102] == 2 and 301 not in at(hist, 59)
    after = at(hist, 60)
    assert 102 not in after and after[301] == 2


def test_a_player_who_left_the_roster_is_read_from_the_departed_pull():
    # 201 covered on Tuesday and was dropped on Friday: the projection for that week is in `gone`
    bench = drow(201, "RB", 20, 0.0)
    prev = dteam(bench)
    hist = history(prev, dteam(), [event(100, "drop", 201)], meta={"201": {"pos": "RB", "pro": 7, "eligible": [2, 23, 20, 21]}},
                   gone={"2:201": 11.0})
    hist["kick"] = {"2:7": WEEK_MS + 140 * dynamics.HOUR_MS}
    state = dynamics.week_state(hist, 2, "5")
    assert state is not None
    r = dynamics.row_at(hist, state, 201)
    assert r is not None and (r["proj"], r["pos"], r["kickoff_ms"]) == (11.0, "RB", WEEK_MS + 140 * dynamics.HOUR_MS)
    assert dynamics.row_at(hist, state, 999) is None
    rows = dynamics.model_rows(hist, state, at(hist, 99), WEEK_MS + 99 * dynamics.HOUR_MS)
    assert next(x for x in rows if x["id"] == 201)["proj"] == 11.0


def planted_week(events, cur_bench_proj=11.0):
    """A history of one team-week: RB 102 has a bye in week 2 and an 11-point back sits on the bench."""
    bench = drow(201, "RB", 20, cur_bench_proj)
    prev = dteam(bench)
    cur: list[dict[str, Any]] = [dict(r) for r in dteam(bench)]
    next(r for r in cur if r["id"] == 102)["proj"] = 0.0
    for e in events:                                                  # the final roster holds the final slots
        if e["kind"] == "lineup":
            next(r for r in cur if r["id"] == e["player_id"])["slotId"] = dynamics.SLOT_ID[e["detail"].split(">")[-1]]
    return history(prev, cur, events)


def measured(events, cur_bench_proj=11.0):
    return dynamics.measure(planted_week(events, cur_bench_proj), hours=(3, 66))


FIX = [event(50, "lineup", 102, "RB>BE"), event(50, "lineup", 201, "BE>RB")]


def test_playing_is_the_teams_with_an_opponent_and_in_the_playoffs_the_winners_bracket():
    data = {"settings": {"scheduleSettings": {"matchupPeriods": {"13": [13], "15": [15], "16": [16, 17]}}},
            "schedule": [
                {"matchupPeriodId": 13, "home": {"teamId": 1}, "away": {"teamId": 2}},
                {"matchupPeriodId": 13, "home": {"teamId": 3}},                                         # the idle team
                {"matchupPeriodId": 15, "home": {"teamId": 4}, "away": {"teamId": 5}, "playoffTierType": "WINNERS_BRACKET"},
                {"matchupPeriodId": 15, "home": {"teamId": 1}, "playoffTierType": "WINNERS_BRACKET"},   # a first-round bye
                {"matchupPeriodId": 15, "home": {"teamId": 6}, "away": {"teamId": 7}, "playoffTierType": "LOSERS_CONSOLATION_LADDER"},
                {"matchupPeriodId": 16, "home": {"teamId": 1}, "away": {"teamId": 4}, "playoffTierType": "WINNERS_BRACKET"},
                {"matchupPeriodId": 14, "home": {"teamId": 8}, "away": {"teamId": 9}, "playoffTierType": "NONE"}]}
    assert dynamics.playing(data) == {"13": [1, 2], "15": [4, 5], "16": [1, 4], "17": [1, 4], "14": [8, 9]}
    assert dynamics.playing({}) == {}


def test_a_team_week_without_a_game_is_measured_and_kept_out_of_the_rates():
    """13 teams: one is idle each week, and that manager sets no lineup. In
    weeks 2-13 of 2026 those 11 team-weeks pulled the Thursday rate from
    0.75 to 0.54."""
    hist = planted_week([])                                           # nobody fills the hole
    hist["playing"]["2"] = [6, 7]                                     # team 5 has no game in week 2
    (row_,) = dynamics.measure(hist, hours=(3, 66))
    assert row_["plays"] is False and row_["at"]["3"]["H"] == 11.0
    assert dynamics.rivals(hist) == []
    hist["playing"]["2"] = [5, 6]
    assert [r["plays"] for r in dynamics.rivals(hist)] == [True]
    assert dynamics.rivals(hist, through=1) == []
    hist["me"] = 5                                                    # our own team-weeks are never in the rates
    assert dynamics.rivals(hist) == []
    del hist["playing"]
    with pytest.raises(KeyError):                                     # a history from before the rule is not read as "all play"
        dynamics.measure(hist, hours=(3, 66))


def test_measure_reads_a_hole_that_the_manager_filled_and_one_left_open():
    fixed = measured(FIX)
    assert len(fixed) == 1 and fixed[0]["ok"] and fixed[0]["plays"] and fixed[0]["v_f"] == pytest.approx(105.0)    # 108 less 14 plus 11
    assert fixed[0]["at"]["3"] == {"v": 94.0, "H": 11.0, "U": 0.0, "same": False}
    assert fixed[0]["at"]["66"] == {"v": 105.0, "H": 0.0, "U": 0.0, "same": True}
    tab = dynamics.table([dynamics.sums(fixed, (3, 66))], (3, 66))
    assert tab["k_hole"] == [1.0, 0.0]                                # all of Tuesday's hole was filled by kickoff
    left = measured([])
    assert left[0]["v_f"] == pytest.approx(94.0) and left[0]["at"]["3"] == {"v": 94.0, "H": 11.0, "U": 0.0, "same": True}
    assert dynamics.table([dynamics.sums(left, (3, 66))], (3, 66))["k_hole"] == [0.0, 0.0]
    half = dynamics.table([dynamics.sums(fixed + left, (3, 66))], (3, 66))
    assert half["k_hole"] == [0.5, 0.0] and half["team_weeks"] == 2


def test_covers_is_what_in_week_adds_have_given_a_slot():
    adds = [drow(400 + i, "K", 17, 6.0 + i) for i in range(5)]       # five kickers added and started: 6, 7, 8, 9, 10
    hist = history(dteam(), dteam(), [])
    hist["weeks"]["2"] = {str(10 + i): [a] for i, a in enumerate(adds)}
    hist["weeks"]["2"]["20"] = [drow(500, "WR", 4, 20.0), drow(501, "WR", 20, 30.0)]
    hist["events"] = [event(30, "add", 400 + i, team=10 + i) for i in range(5)] + [event(30, "add", 500, team=20),
                                                                                   event(30, "add", 501, team=20)]
    wire = dynamics.covers(hist)
    assert wire[17] == pytest.approx(8.0)                             # the slot's own mean, with five adds
    assert wire[4] == pytest.approx(60.0 / 6)                         # one add: the mean of all six starters added
    assert wire[2] == wire[4] and set(wire) == set(dynamics.START_ORDER)


class NoEspn:
    """An api that fails the test when anything reads ESPN through it."""
    season = 2026

    def __getattr__(self, name):
        raise AssertionError(f"this path must not call ESPN ({name})")


class DownEspn:
    season = 2026

    def league(self, *a, **kw):
        raise SystemExit("espn: 503")


@pytest.fixture
def capture_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(dynamics, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(dynamics, "PRIOR", tmp_path / "capture_prior.json")
    monkeypatch.delenv("FANTASY_CLOUD", raising=False)
    monkeypatch.delenv("SCOREBUG_SOURCE", raising=False)
    (tmp_path / "cache").mkdir()
    return tmp_path


def test_a_cloud_run_takes_the_tracked_sums_and_never_reads_the_history(capture_dirs, monkeypatch):
    sums = dynamics.sums(planted(0.8, 0.3), dynamics.HOURS)
    (capture_dirs / "cache" / "capture-2026-t15.json").write_text(
        json.dumps({"v": dynamics.TABLE_VERSION, "hours": [3], "k_hole": [0.1], "k_up": [0.1]}))
    for name, val in (("FANTASY_CLOUD", "1"), ("SCOREBUG_SOURCE", "cloud")):
        monkeypatch.setenv(name, val)
        assert dynamics.load(NoEspn(), 16) is None                    # no tracked prior: no table, the as-set number stands
        dynamics.PRIOR.write_text(json.dumps({"season": 2026, "sums": sums}))
        assert dynamics.load(NoEspn(), 16) == dynamics.table([sums])
        dynamics.PRIOR.unlink()
        monkeypatch.delenv(name)
    monkeypatch.setenv("SCOREBUG_SOURCE", "mac")
    assert dynamics.load(NoEspn(), 16)["k_hole"] == [0.1]             # the Mac reads its cached table


def test_load_falls_back_when_espn_is_down(capture_dirs, capsys):
    assert dynamics.load(DownEspn(), 16) is None
    sums = dynamics.sums(planted(0.8, 0.3), dynamics.HOURS)
    dynamics.PRIOR.write_text(json.dumps({"season": 2025, "sums": sums}))
    assert dynamics.load(DownEspn(), 16) == dynamics.table([sums])    # the tracked prior alone
    old_rule = {"hours": [3], "k_hole": [0.7], "k_up": [0.2]}                # a table from before the game-only rule
    (capture_dirs / "cache" / "capture-2026-t15.json").write_text(json.dumps(old_rule))
    (capture_dirs / "cache" / "capture-2026-t14.json").write_text(json.dumps(old_rule))
    assert dynamics.load(DownEspn(), 16) == dynamics.table([sums])    # neither is read: it is measured again, or the prior stands
    (capture_dirs / "cache" / "capture-2026-t13.json").write_text(
        json.dumps({"v": dynamics.TABLE_VERSION, "hours": [3], "k_hole": [0.3], "k_up": [0.2]}))
    assert dynamics.load(DownEspn(), 16)["k_hole"] == [0.3]           # the season's last table before the prior
    assert "history unavailable" in capsys.readouterr().err


def test_load_builds_from_closed_weeks_and_pools_only_an_earlier_seasons_prior(capture_dirs, monkeypatch):
    rows = measured(FIX)
    hist = {"me": 99, "counts": {}, "weeks": {}, "events": []}
    every = {str(x): rows[0]["at"]["3"] for x in dynamics.HOURS}
    left = {str(x): {**rows[0]["at"]["3"], "v": 105.0} for x in dynamics.HOURS}                  # the hole stays open: no gain
    monkeypatch.setattr(dynamics, "history", lambda api, upto=None, path=None: hist)
    monkeypatch.setattr(dynamics, "measure", lambda h, hours=dynamics.HOURS: [
        {**rows[0], "at": every},
        {**rows[0], "team": 99, "at": left},                         # our own team: left out
        {**rows[0], "team": 8, "plays": False, "at": left},          # a rival with no game that week: left out
        {**rows[0], "week": 3, "at": left}])                         # the week in play: left out
    monkeypatch.setattr(dynamics, "covers", lambda h: {2: 9.0})

    class Api:
        season = 2026

        def league(self, *a, **kw):
            return {}

        def current_week(self, data):
            return 3

    old = dynamics.sums(planted(0.2, 0.1, hour=3, n=40), dynamics.HOURS)
    dynamics.PRIOR.write_text(json.dumps({"season": 2026, "sums": old}))
    tab = dynamics.load(Api(), 3)
    assert tab["team_weeks"] == 1 and tab["through"] == 2 and tab["replayed"] == "1 of 1" and tab["wire"] == {"2": 9.0}
    assert tab["v"] == dynamics.TABLE_VERSION
    assert tab["k_hole"][0] == 1.0                                    # this season's sums are not counted twice
    assert json.loads((capture_dirs / "cache" / "capture-2026-t02.json").read_text()) == tab
    assert dynamics.load(NoEspn(), 3) == tab                          # the second call reads the cache
    (capture_dirs / "cache" / "capture-2026-t02.json").unlink()
    dynamics.PRIOR.write_text(json.dumps({"season": 2025, "sums": old}))
    pooled = dynamics.load(Api(), 3)
    assert pooled["team_weeks"] == 41 and 0.2 < pooled["k_hole"][0] < 1.0


def test_history_adds_the_schedule_to_a_cache_from_before_the_rule(tmp_path, monkeypatch):
    from espncli import league_log

    path = tmp_path / "dynamics-2026.json"
    old = planted_week(FIX)
    del old["playing"]
    path.write_text(json.dumps(old))
    monkeypatch.setattr(league_log, "load", lambda api: {"week_starts": [0, WEEK_MS], "events": []})

    class Api:
        season = 2026
        creds = {"team_id": 99}
        calls: list = []

        def league(self, *views, **kw):
            self.calls.append(views)
            return {"schedule": [{"matchupPeriodId": 1, "home": {"teamId": 5}, "away": {"teamId": 6}},
                                 {"matchupPeriodId": 2, "home": {"teamId": 6}, "away": {"teamId": 7}},
                                 {"matchupPeriodId": 2, "home": {"teamId": 5}}]}

    api = Api()
    hist = dynamics.history(api, 2, path)
    assert hist["playing"] == {"1": [5, 6], "2": [6, 7]} and api.calls == [("mMatchup", "mSettings")]
    assert json.loads(path.read_text())["playing"] == hist["playing"]
    assert dynamics.history(api, 2, path)["playing"] == hist["playing"] and len(api.calls) == 1      # now it is cached
    assert [r["plays"] for r in dynamics.measure(hist, hours=(3,))] == [False]


def idle_league():
    """Two closed weeks. In week 2 team 5 has no game, and its week 1 starter
    (id 1) is on a bye and stays in the lineup. Team 6 has the same hole with
    a game, and benches the player."""
    def team(week, slot_of_bye_man):
        return [{"id": 3, "pos": "QB", "slot": "QB", "name": "Q", "slotId": 0, "opp": "KC", "proj": 15.0, "actual": 15.0,
                 "eligible": [0, 20]},
                {"id": 1, "pos": "RB", "slot": "RB", "name": "A", "slotId": 2 if week == 1 else slot_of_bye_man,
                 "opp": "KC" if week == 1 else "BYE", "proj": 10.0, "actual": 10.0 if week == 1 else 0.0, "eligible": [2, 23, 20]},
                {"id": 2, "pos": "RB", "slot": "BE", "name": "B", "slotId": 20 if week == 1 or slot_of_bye_man == 2 else 2,
                 "opp": "KC", "proj": 8.0, "actual": 8.0, "eligible": [2, 23, 20]}]

    sched = [{"matchupPeriodId": 1, "home": {"teamId": 5}, "away": {"teamId": 6}},
             {"matchupPeriodId": 2, "home": {"teamId": 6}, "away": {"teamId": 7}},
             {"matchupPeriodId": 2, "home": {"teamId": 5}}]
    weeks = {1: {5: team(1, 2), 6: team(1, 2), 7: team(1, 2)}, 2: {5: team(2, 2), 6: team(2, 20), 7: team(2, 2)}}
    return lambda api, w: ({"schedule": sched}, weeks[w])


def test_bye_hole_counts_leave_out_a_week_without_a_game(monkeypatch):
    monkeypatch.setattr(cli, "week_rows", idle_league())
    counts, done = cli.bye_hole_counts(NoEspn(), 2)
    assert done == 2
    assert counts.get(5, (0, 0)) == (0, 0)          # idle in week 2: that hole says nothing about the manager
    assert counts[6] == (1, 1)                      # fixed 1 of 1
    assert counts[7] == (0, 1)                      # had a game and left the hole in
    assert value.fix_rate(*counts.get(5, (0, 0))) == 0.5


def test_league_scan_does_not_read_a_week_without_a_game(monkeypatch):
    import importlib.machinery
    import importlib.util

    path = Path(__file__).resolve().parent.parent / "fantasy" / "bin" / "league-scan"
    spec = importlib.util.spec_from_loader("league_scan_idle", importlib.machinery.SourceFileLoader("league_scan_idle", str(path)))
    assert spec is not None and spec.loader is not None
    ls = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ls)
    monkeypatch.setattr(ls, "week_rows", idle_league())

    class Api:
        def league(self, *views, period=None):
            if views == ("mTransactions2",):
                return {"transactions": []}
            return {"settings": {"rosterSettings": {"lineupSlotCounts": {"0": 1, "2": 1, "20": 2}}}, "members": [],
                    "teams": [{"id": t, "name": f"T{t}", "transactionCounter": {"acquisitions": 4}} for t in (5, 6, 7)]}

        def current_week(self, data):
            return 3

        def my_team_id(self, data):
            return 99

    by = {t["team_id"]: t for t in ls.scan(Api(), None)["teams"]}
    assert (by[5]["weeks"], by[5]["zeros"], by[5]["bye_holes"], by[5]["idle"]) == (1, 0, 0, 1)
    assert (by[6]["weeks"], by[6]["zeros"], by[6]["bye_holes"], by[6]["bye_fixed"]) == (2, 0, 1, 1)
    # team 7 sat out week 1 and had a game in week 2: the lineup it carried from the idle week has the hole
    assert (by[7]["weeks"], by[7]["zeros"], by[7]["bye_holes"], by[7]["bye_fixed"], by[7]["idle"]) == (1, 1, 1, 0, 1)
    assert by[5]["tier"] == "attentive" and by[7]["tier"] == "absent"        # the same lineup, judged only where it counted


# ---- the odds log (espncli.oddslog) -----------------------------------------

T0 = datetime(2026, 12, 22, 18, 0, tzinfo=TZ)        # a Tuesday


def check(p=0.60, p_set=0.70, me=None, them=None, week=16, opp=7):
    return {"week": week, "win": {"p": p, "mu_me": 120.0, "mu_opp": 115.0, "sd_diff": 33.0, "view": "kickoff"},
            "win_set": {"p": p_set},
            "horizon": {"hour": 18.0, "k_hole": 0.868, "k_up": 0.576, "team_weeks": 144},
            "win_if_opp_unfixed": 0.74, "win_if_opp_fixed": 0.55,
            "odds": {"season": 2026, "opp": opp, "me": me or [[1, 0, 20.0, 19.5, 0.958, "", 1, 0]],
                     "them": them or [[2, 0, 18.0, 18.2, 0.958, "", 0, 0]]}}


def hours(h):
    return T0 + timedelta(hours=h)


def test_the_first_line_of_a_matchup_holds_the_odds_and_both_lineups(tmp_path):
    log = tmp_path / "odds-2026.jsonl"
    assert oddslog.record(check(), T0, log) is True
    (line,) = oddslog.lines(log)
    assert line == {"at": "2026-12-22T18:00-06:00", "week": 16, "opp": 7, "p": 0.6, "p_set": 0.7, "mu": [120.0, 115.0],
                    "sd": 33.0, "hour": 18.0, "k": [0.868, 0.576], "ends": [0.74, 0.55], "locked": 0, "starters": 2,
                    "me": [[1, 0, 20.0, 19.5, 0.958, "", 1, 0]], "them": [[2, 0, 18.0, 18.2, 0.958, "", 0, 0]]}


def test_the_same_state_is_one_line_and_a_small_move_waits_an_hour(tmp_path):
    log = tmp_path / "odds-2026.jsonl"
    assert oddslog.record(check(), T0, log)
    assert oddslog.record(check(), hours(0.25), log) is False                # idempotent
    assert oddslog.record(check(p=0.61), hours(0.5), log) is False           # below STEP, inside MIN_GAP
    assert oddslog.record(check(p=0.61), hours(1.0), log) is True
    assert oddslog.record(check(p=0.61, p_set=0.72), hours(1.5), log) is False
    assert oddslog.record(check(p=0.61, p_set=0.72), hours(2.0), log) is True    # the as-set number alone is a move too
    rows = oddslog.lines(log)
    assert [r["p"] for r in rows] == [0.6, 0.61, 0.61] and "me" not in rows[1] and "me" not in rows[2]


def test_a_move_of_two_points_or_a_new_tag_is_written_at_once(tmp_path):
    log = tmp_path / "odds-2026.jsonl"
    assert oddslog.record(check(), T0, log)
    assert oddslog.record(check(p=0.62), hours(0.25), log) is True
    assert oddslog.record(check(p=0.635), hours(0.3), log) is False          # 0.015 from the last line
    tagged = [[2, 0, 18.0, 18.2, 0.5, "Q", 0, 0]]
    assert oddslog.record(check(p=0.635, them=tagged), hours(0.35), log) is True
    rows = oddslog.lines(log)
    assert "me" not in rows[1] and rows[2]["them"] == tagged
    # a mean that moves by a tenth is not a new lineup
    drift = [[2, 0, 18.1, 18.3, 0.5, "Q", 0, 0]]
    assert oddslog.record(check(p=0.635, them=drift), hours(0.4), log) is False
    # a swap is: another player in the slot
    swap = [[9, 0, 18.1, 18.3, 1.0, "", 0, 0]]
    assert oddslog.record(check(p=0.635, them=swap), hours(0.45), log) is True


def test_a_quiet_week_still_gets_a_line_every_six_hours_until_the_last_lock(tmp_path):
    log = tmp_path / "odds-2026.jsonl"
    assert oddslog.record(check(), T0, log)
    assert oddslog.record(check(), hours(5.75), log) is False
    assert oddslog.record(check(), hours(6.0), log) is True
    assert "me" in oddslog.lines(log)[-1]                                    # and the lineups again, for a reader who starts here
    locked = [[1, 0, 20.0, 19.5, 1.0, "", 1, 1]], [[2, 0, 18.0, 18.2, 1.0, "", 0, 1]]
    assert oddslog.record(check(me=locked[0], them=locked[1]), hours(7.0), log) is True     # the lock is a change
    assert oddslog.lines(log)[-1]["locked"] == 2
    assert oddslog.record(check(me=locked[0], them=locked[1]), hours(40.0), log) is False   # nothing left to forecast


def test_each_week_and_each_rival_is_its_own_series_and_an_idle_week_writes_nothing(tmp_path):
    log = tmp_path / "odds-2026.jsonl"
    assert oddslog.record(check(), T0, log)
    assert oddslog.record(check(week=17), hours(0.1), log) is True
    assert oddslog.record(check(opp=3), hours(0.2), log) is True
    assert all("me" in r for r in oddslog.lines(log))
    for idle in ({}, {"week": 16}, {"week": 16, "win": {"p": None}, "odds": check()["odds"]},
                 {"week": 16, "win": {"p": 0.5}, "odds": None}, {"week": None, "win": {"p": 0.5}, "odds": check()["odds"]}):
        assert oddslog.record(idle, hours(1), log) is False
    assert len(oddslog.lines(log)) == 3


def test_lines_skips_what_a_cut_write_left(tmp_path):
    log = tmp_path / "odds-2026.jsonl"
    assert oddslog.lines(log) == []                                          # no file is no lines
    log.write_text('{"at": "a", "p": 0.5}\n{"at": "b", "p": 0.\n\n[1, 2]\n3\n{"at": "c", "p": 0.4}\n')
    assert [r["at"] for r in oddslog.lines(log)] == ["a", "c"]


def test_starters_keeps_who_where_and_how_sure():
    rows = [row(1, "QB", 0, 19.53, mean=20.04, hazard=0.0416, market={"line": 1}),
            row(2, "RB", 2, 12.0, status="Q", p_play=0.62, locked=True),
            row(3, "WR", 20, 9.0), row(4, "RB", 21, 5.0), value.empty_row(6)]
    assert oddslog.starters(rows) == [[1, 0, 20.0, 19.5, 0.958, "", 1, 0], [2, 2, 12.0, 12.0, 1.0, "Q", 0, 1]]


def test_the_status_line_is_written_once_a_day_after_the_reports(tmp_path, monkeypatch):
    log = tmp_path / "status-2026.jsonl"

    class Api:
        season = 2026
        calls = 0

        def league(self, *views, period=None):
            self.calls += 1
            return {"teams": [{"id": 1}, {"id": 2}]}

        def roster_entries(self, data, tid):
            return [tid]

    monkeypatch.setattr(cli, "roster_rows", lambda api, entries, week: [
        {"id": 10 * entries[0] + 1, "slotId": 2, "status": "Q", "proj": 12.3}, {"id": None, "slotId": 20}])
    api = Api()
    early = T0.replace(hour=17, minute=59)
    assert oddslog.snapshot_due(2026, early, log) is False and oddslog.snapshot(api, 16, early, log) is False
    assert api.calls == 0 and not log.exists()
    assert oddslog.snapshot_due(2026, T0, log) is True and oddslog.snapshot(api, 16, T0, log) is True
    (line,) = oddslog.lines(log)
    assert line == {"day": "2026-12-22", "at": "2026-12-22T18:00-06:00", "week": 16,
                    "players": {"11": [1, 2, "Q", 12.3], "21": [2, 2, "Q", 12.3]}}
    assert oddslog.snapshot_due(2026, hours(3), log) is False and oddslog.snapshot(api, 16, hours(3), log) is False
    assert api.calls == 1                                                    # not due: no league read
    assert oddslog.snapshot_due(2026, hours(24), log) is True                # the next day
    monkeypatch.setattr(cli, "roster_rows", lambda api, entries, week: [])
    assert oddslog.snapshot(api, 16, hours(24), log) is False                # an empty read writes nothing, so the next run does it
    assert len(oddslog.lines(log)) == 1


def test_time_points_stop_at_the_first_lock():
    def line(at_, p, locked=0, week=16, opp=7):
        return {"at": at_, "week": week, "opp": opp, "p": p, "locked": locked}

    rows = [line("2026-12-22T18:00-06:00", 0.61), line("2026-12-23T09:00-06:00", 0.60), line("2026-12-23T21:00-06:00", 0.58),
            line("2026-12-22T18:00-06:00", 0.10, week=15), line("2026-12-23T22:00-06:00", 0.20, opp=3),
            line("2026-12-24T19:30-06:00", 0.55), line("2026-12-24T20:00-06:00", 0.71, locked=2)]
    tp = oddslog.time_points(rows, 16, 7)
    assert (tp["first"]["p"], tp["last"]["p"]) == (0.61, 0.55)
    assert {d: r["p"] for d, r in tp["days"].items()} == {"Tue": 0.61, "Wed": 0.58, "Thu": 0.55}
    assert oddslog.time_points(rows, 16)["days"]["Wed"]["p"] == 0.20         # no rival named: every line of the week
    assert oddslog.time_points(rows, 14, 7) == {"first": None, "last": None, "days": {}}


def as_set(c):
    """The check that `espn check` gives when the kickoff view did not run:
    the headline is the as-set number, and there is no `horizon`."""
    return {**c, "win": {"p": c["win_set"]["p"], "mu_me": 124.0, "mu_opp": 109.0, "sd_diff": 33.0}, "horizon": None,
            "horizon_error": "KeyError: 'slotId'"}


def test_a_line_that_is_the_lineups_as_set_says_so_and_is_written_at_once(tmp_path):
    log = tmp_path / "odds-2026.jsonl"
    assert oddslog.record(check(p=0.60, p_set=0.60), T0, log)
    # 15 minutes later the same number comes from the lineups as set: inside MIN_GAP, and a line all the same
    assert oddslog.record(as_set(check(p=0.60, p_set=0.60)), hours(0.25), log) is True
    assert oddslog.record(as_set(check(p=0.60, p_set=0.60)), hours(0.5), log) is False     # idempotent in that state too
    assert oddslog.record(check(p=0.60, p_set=0.60), hours(0.75), log) is True            # and the way back is a line
    rows = oddslog.lines(log)
    assert [r.get("view") for r in rows] == [None, "as set", None]
    assert rows[1]["hour"] is None and rows[1]["k"] == [None, None]


def test_time_points_leave_out_a_line_that_is_the_lineups_as_set():
    def line(at_, p, **kw):
        return {"at": at_, "week": 16, "opp": 7, "p": p, "locked": 0, **kw}

    rows = [line("2026-12-22T18:00-06:00", 0.58), line("2026-12-23T09:00-06:00", 0.71, view="as set"),
            line("2026-12-24T19:00-06:00", 0.72, view="as set")]
    tp = oddslog.time_points(rows, 16, 7)
    assert tp["first"]["p"] == 0.58 and tp["last"]["p"] == 0.58 and set(tp["days"]) == {"Tue"}
    assert oddslog.time_points(rows[1:], 16, 7) == {"first": None, "last": None, "days": {}}


def test_run_writes_on_the_mac_only_and_never_stops_the_watch(tmp_path, monkeypatch):
    monkeypatch.setattr(oddslog, "LOG", tmp_path)
    monkeypatch.setattr(oddslog, "snapshot_due", lambda *a, **kw: False)
    monkeypatch.setenv("FANTASY_CLOUD", "1")
    assert oddslog.run(check()) == "" and list(tmp_path.iterdir()) == []     # the cloud copy does not write
    monkeypatch.delenv("FANTASY_CLOUD")
    assert oddslog.run(check()) == "odds logged"
    assert oddslog.run(check()) == ""
    assert [p.name for p in tmp_path.iterdir()] == ["odds-2026.jsonl"]

    def boom(*a, **kw):
        raise SystemExit("espn: 503")

    monkeypatch.setattr(oddslog, "record", boom)
    assert oddslog.run(check()) == "odds log failed: espn: 503"

    def stop(*a, **kw):
        raise KeyboardInterrupt

    monkeypatch.setattr(oddslog, "record", stop)
    with pytest.raises(KeyboardInterrupt):
        oddslog.run(check())


def test_run_takes_the_days_status_line_when_it_is_due(tmp_path, monkeypatch):
    from espncli import client

    monkeypatch.delenv("FANTASY_CLOUD", raising=False)
    monkeypatch.setattr(oddslog, "LOG", tmp_path)
    monkeypatch.setattr(oddslog, "snapshot_due", lambda *a, **kw: True)
    seen = []
    monkeypatch.setattr(client, "Espn", lambda: "api")
    monkeypatch.setattr(oddslog, "snapshot", lambda api, week: seen.append((api, week)) or True)
    assert oddslog.run(check()) == "odds logged; status logged"
    assert seen == [("api", 16)]


def test_run_takes_the_status_line_in_a_week_with_no_matchup(tmp_path, monkeypatch):
    from espncli import client

    monkeypatch.delenv("FANTASY_CLOUD", raising=False)
    monkeypatch.setattr(oddslog, "LOG", tmp_path)
    monkeypatch.setattr(oddslog, "snapshot_due", lambda *a, **kw: True)
    seen = []
    monkeypatch.setattr(client, "Espn", lambda: "api")
    monkeypatch.setattr(oddslog, "snapshot", lambda api, week: seen.append((api, week)) or True)
    bye = {"week": 15, "season": 2026, "win": None, "odds": None}        # our playoff bye: no rival, so no odds block
    assert oddslog.run(bye) == "status logged" and seen == [("api", 15)]
    assert list(tmp_path.iterdir()) == []                                # and no odds line
    assert oddslog.run({"week": 15, "win": None, "odds": None}) == ""    # no season on the check: no file to name
    assert seen == [("api", 15)]


# ---- the no-tag hazard (ffmodel.hazard, espncli.cli) ------------------------

PLANTED = {"pos": {"WR": {"report": {"n": 5000, "p_out": 0.0377}, "surprise": {"n": 5000, "p_out": 0.0068}},
                   "K": {"report": {"n": 120, "p_out": 0.5}, "surprise": {"n": 900, "p_out": 0.0025}},
                   "ALL": {"report": {"n": 20000, "p_out": 0.035}, "surprise": {"n": 9000, "p_out": 0.008}}}}


def test_hazard_lookup_adds_the_report_part_only_before_the_final_report():
    assert hazard.lookup(PLANTED, "WR", False) == 0.0445
    assert hazard.lookup(PLANTED, "WR", True) == 0.0068
    assert hazard.lookup(PLANTED, "K", False) == 0.0375          # the kicker's report cell is too small: ALL for that part
    assert hazard.lookup(PLANTED, "K", True) == 0.0025
    assert hazard.lookup(PLANTED, "LS", False) == 0.043          # a position with no cell: ALL
    assert hazard.lookup(PLANTED, "D/ST", False) == 0.0 and hazard.lookup({}, "WR", False) == 0.0


def test_the_tracked_hazard_table_reads_lower_after_the_final_report():
    table = hazard.load()
    assert table, "ffmodel/hazard_table.json is tracked"
    for pos in ("QB", "RB", "WR", "TE", "K"):
        after, before = hazard.lookup(table, pos, True), hazard.lookup(table, pos, False)
        assert 0.0 < after < before < 0.15, pos


def test_the_final_report_time_is_two_days_before_a_weekend_game_and_one_before_a_short_week_game():
    def report(y, m, d, hour=12):
        return cli.final_report_at(datetime(y, m, d, hour, 0, tzinfo=TZ))

    assert report(2026, 12, 27) == datetime(2026, 12, 25, 17, 0, tzinfo=TZ)            # Sunday: Friday
    assert report(2026, 12, 28, 19) == datetime(2026, 12, 26, 17, 0, tzinfo=TZ)        # Monday night: Saturday
    assert report(2026, 12, 26, 15) == datetime(2026, 12, 24, 17, 0, tzinfo=TZ)        # Saturday: Thursday
    assert report(2026, 12, 24, 19) == datetime(2026, 12, 23, 17, 0, tzinfo=TZ)        # Thursday night: Wednesday
    assert report(2026, 12, 25, 12) == datetime(2026, 12, 24, 17, 0, tzinfo=TZ)        # Friday (Christmas): Thursday
    assert report(2026, 12, 23, 12) == datetime(2026, 12, 22, 17, 0, tzinfo=TZ)        # Wednesday: Tuesday


def test_attach_hazard_sets_the_level_for_the_time_and_skips_who_needs_none(monkeypatch):
    sunday = datetime(2026, 12, 27, 12, 0, tzinfo=TZ)

    def rows():
        return [row(1, "WR", 4, 12.0, kickoff=sunday), row(2, "WR", 4, 12.0, kickoff=sunday, status="Q", p_play=0.6),
                row(3, "WR", 20, 0.0, opp="BYE"), row(4, "WR", 23, 9.0, kickoff=sunday, locked=True),
                row(5, "D/ST", 16, 7.0, kickoff=sunday), row(6, "WR", 20, 8.0, status="OUT"), value.empty_row(6),
                row(7, "K", 17, 8.0)]

    assert cli.attach_hazard(rows()) == 0                                    # the suite runs with ESPN_NO_MARKET=1
    monkeypatch.delenv("ESPN_NO_MARKET")
    monkeypatch.setattr(hazard, "load", lambda: PLANTED)
    for when, wr in ((datetime(2026, 12, 25, 16, 59, tzinfo=TZ), 0.0445), (datetime(2026, 12, 25, 17, 0, tzinfo=TZ), 0.0068)):
        monkeypatch.setattr(cli, "now", lambda when=when: when)
        rs = rows()
        assert cli.attach_hazard(rs) == 3
        assert {r["id"]: r.get("hazard") for r in rs if r.get("id")} == {1: wr, 2: None, 3: None, 4: None, 5: 0.0, 6: None,
                                                                         7: 0.0375}    # no kickoff known: before the report
    monkeypatch.setattr(hazard, "load", lambda: {})
    assert cli.attach_hazard(rows()) == 0


def test_no_horizon_under_the_suites_switch():
    assert cli.horizon(NoEspn(), 16) is None


# ---- a fault in the kickoff view (cli.kickoff_or_error) ---------------------
# bin/lineup-watch fills a hole at the inactives from the same `espn check`
# that carries the win probability. A fault in the kickoff view is permitted
# to cost the headline, which stays the lineups as set. It is not permitted
# to cost the check.

HZ = {"rates": (0.9, 0.5), "hour": 18.0, "wire": {}, "team_weeks": 133}


class Entries(list):
    """A roster's entries in these tests: no entry, and the team they are for."""

    def __init__(self, tid: int):
        super().__init__()
        self.tid = tid


API: Any = SimpleNamespace(season=2026, roster_entries=lambda data, tid: Entries(tid), my_team_id=lambda data: 12,
                           pro_teams=dict, league=lambda *views, period=None: DATA,
                           resolve_team=lambda data, team: DATA["teams"][0])
DATA = {"schedule": [{"matchupPeriodId": 16, "id": 3, "home": {"teamId": 12}, "away": {"teamId": 7}}],
        "teams": [{"id": 12, "name": "Us"}, {"id": 7, "name": "Them"}],
        "settings": {"rosterSettings": {"lineupSlotCounts": {str(k): v for k, v in COUNTS.items()}}}}


def rival():
    """A rival with a bye at RB and a bench RB who can fill it."""
    rows = lineup(200)
    bye(rows[1])
    return [*rows, row(210, "RB", 20, 11.0)]


def boom(*a, **kw):
    raise KeyError("slotId")


def keys(mine=12):
    return cli.kickoff_or_error(API, 16, COUNTS, 12, mine, lineup(), 7, rival(), {}, {})


def test_the_kickoff_keys_are_the_headline_the_rates_and_the_two_ends(monkeypatch):
    monkeypatch.setattr(cli, "horizon", lambda api, week: HZ)
    out = keys()
    assert set(out) == {"win", "horizon", "win_if_opp_fixed", "win_if_opp_unfixed"}
    assert out["win"]["view"] == "kickoff"
    assert out["horizon"] == {"hour": 18.0, "k_hole": 0.9, "k_up": 0.5, "team_weeks": 133}
    assert out["win_if_opp_fixed"] < out["win"]["p"] < out["win_if_opp_unfixed"]
    # seen from the rival's side the other team is us, and what we fix is not a question
    assert set(keys(mine=7)) == {"win", "horizon"}


def test_our_side_is_priced_at_rate_one_and_a_rival_at_the_leagues_rates(monkeypatch):
    seen = []

    def view(me, opp, counts, rates_me, rates_opp, **kw):
        seen.append((rates_me, rates_opp, kw["me_key"], kw["opp_key"], kw["seed"]))
        return {"p": 0.5, "view": "kickoff"}

    monkeypatch.setattr(cli, "horizon", lambda api, week: HZ)
    monkeypatch.setattr(cli, "kickoff_view", view)
    keys()                                                                  # team 12 is ours, against team 7
    assert seen[0] == ((1.0, 1.0), (0.9, 0.5), cli.mean_rank, cli.espn_rank, "2026-16-12")
    assert [(a, b) for a, b, *_ in seen[1:]] == [((1.0, 1.0), (1.0, 1.0)), ((1.0, 1.0), (0.0, 0.0))]   # the ends move the rival alone
    seen.clear()
    keys(mine=7)                                                            # the same matchup from the rival's side
    assert seen == [((0.9, 0.5), (1.0, 1.0), cli.espn_rank, cli.mean_rank, "2026-16-12")]
    seen.clear()
    keys(mine=3)                                                            # two rivals
    assert seen[0][:4] == ((0.9, 0.5), (0.9, 0.5), cli.espn_rank, cli.espn_rank)


def test_a_fault_in_the_kickoff_view_leaves_its_name_and_nothing_else(monkeypatch, capsys):
    monkeypatch.setattr(cli, "horizon", lambda api, week: HZ)
    monkeypatch.setattr(cli, "kickoff_view", boom)
    assert keys() == {"horizon_error": "KeyError: 'slotId'"}
    assert "kickoff view failed, the lineups as set stand: KeyError: 'slotId'" in capsys.readouterr().err


def test_a_fault_in_the_rates_is_caught_and_an_espn_failure_passes_through(monkeypatch):
    def fault(api, week):
        raise ZeroDivisionError("division by zero")

    def down(api, week):
        raise EspnError("espn: 503")

    monkeypatch.setattr(cli, "horizon", fault)
    assert keys() == {"horizon_error": "ZeroDivisionError: division by zero"}
    monkeypatch.setattr(cli, "horizon", down)
    with pytest.raises(SystemExit):
        keys()


def test_no_capture_table_is_no_keys_and_no_error(monkeypatch):
    monkeypatch.setattr(cli, "horizon", lambda api, week: None)
    assert keys() == {}


def league(monkeypatch, ours, fault=None):
    """A week 16 league of two planted rosters, team 12 (`ours`) at home
    against rival(), with every ESPN read of cli.matchup_view and
    cli.cmd_check stubbed (API, DATA)."""
    sides = {12: ours, 7: rival()}
    monkeypatch.setattr(cli, "side_entries", lambda api, data, side: (Entries(side["teamId"]), "lineup"))
    monkeypatch.setattr(cli, "roster_rows", lambda api, entries, week: copy.deepcopy(sides[entries.tid]))
    monkeypatch.setattr(cli, "bye_hole_counts_cached", lambda api, week: {})
    monkeypatch.setattr(cli, "pending_claims", lambda api, week: None)
    monkeypatch.setattr(cli, "wire_cached", lambda api, week: {})
    monkeypatch.setattr(cli, "horizon", lambda api, week: HZ)
    monkeypatch.setattr(cli, "kickoff_view", fault or value.kickoff_view)


def matchup(monkeypatch, fault=None):
    league(monkeypatch, lineup(), fault)
    m = cli.matchup_view(API, 16, DATA, 12)
    assert m is not None
    return m


def test_the_matchups_headline_is_the_kickoff_view_beside_the_lineups_as_set(monkeypatch):
    m = matchup(monkeypatch)
    assert m["win"]["view"] == "kickoff" and "horizon_error" not in m
    assert m["win_set"].get("view") is None and m["win_set"]["p"] != m["win"]["p"]
    assert m["horizon"]["k_hole"] == 0.9
    assert m["win_if_opp_fixed"] < m["win"]["p"] < m["win_if_opp_unfixed"]


def test_a_fault_in_the_kickoff_view_costs_the_headline_and_not_the_check(monkeypatch):
    good = matchup(monkeypatch)
    m = matchup(monkeypatch, boom)
    assert m["horizon_error"] == "KeyError: 'slotId'" and "horizon" not in m
    assert m["win"] is m["win_set"] and m["win"]["p"] == good["win_set"]["p"]
    # the ends are the as-set ones, and what the fixes read is whole
    assert m["win_if_opp_fixed"] < m["win"]["p"] < m["win_if_opp_unfixed"]
    assert [p["kind"] for p in m["opp_problems"]] == ["BYE"]
    assert m["swaps"] == good["swaps"] and m["rule"] and m["opp_fix"] == good["opp_fix"]


def checked(monkeypatch, capsys, fault=None, as_json=True):
    """`espn check` for a lineup of ours with an OUT starter at RB and a
    bench RB who can take the slot: the JSON, or the text."""
    ours = [*lineup(), row(110, "RB", 20, 11.0)]
    ours[1]["status"] = "OUT"
    for r in ours:
        r["kick"] = "Sun 12:00 PM"
    league(monkeypatch, ours, fault)
    cli.cmd_check(API, argparse.Namespace(week=16, team=None, json=as_json))
    out = capsys.readouterr().out
    return json.loads(out) if as_json else out


def test_the_check_lists_the_hole_and_its_fill_with_or_without_the_kickoff_view(monkeypatch, capsys):
    good = checked(monkeypatch, capsys)
    assert good["horizon_error"] is None and good["win"]["view"] == "kickoff" and good["horizon"]["k_hole"] == 0.9
    bad = checked(monkeypatch, capsys, boom)
    assert bad["horizon_error"] == "KeyError: 'slotId'" and bad["horizon"] is None
    assert bad["win"] == bad["win_set"] == good["win_set"]
    # what bin/lineup-watch --fix reads is the same in both
    assert [(p["kind"], p["slot"], p["player"]) for p in bad["problems"]] == [("OUT", "RB", "P102")]
    assert bad["problems"][0]["fix"].startswith("swap in P110 (")
    assert bad["problems"] == good["problems"] and bad["swaps"] == good["swaps"]
    assert bad["odds"]["me"] == good["odds"]["me"]
    # and the text says which number the reader has
    text = checked(monkeypatch, capsys, boom, as_json=False)
    assert "the lineups as set: the kickoff view failed (KeyError: 'slotId')" in text and "swap in P110 (" in text
    assert "kickoff view failed" not in checked(monkeypatch, capsys, as_json=False)


def watch():
    path = Path(__file__).resolve().parent.parent / "fantasy" / "bin" / "lineup-watch"
    loader = importlib.machinery.SourceFileLoader("lineup_watch_k", str(path))
    spec = importlib.util.spec_from_loader("lineup_watch_k", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_the_watch_pings_once_for_a_week_and_a_kind_of_fault(monkeypatch):
    mod = watch()
    sent, saved = [], []
    monkeypatch.setattr(mod, "notify", lambda msg, final, dry, ident: sent.append((msg, final, dry, ident)))
    monkeypatch.setattr(mod, "save_state", lambda st: saved.append(dict(st)))
    st: dict = {}
    assert mod.horizon_ping({"week": 16, "horizon_error": None}, st, False) is False and not sent     # no fault, no ping
    d = {"week": 16, "horizon_error": "KeyError: 'slotId'"}
    assert mod.horizon_ping(d, st, False) is True
    assert "KeyError: 'slotId'" in sent[0][0] and sent[0][1:] == (False, False, "lineup-16-kickoff-view")
    assert saved == [{"16:horizon_error": "KeyError"}]
    # the same kind of fault with other words is the same fault, 15 minutes later
    assert mod.horizon_ping({"week": 16, "horizon_error": "KeyError: 'opp'"}, st, False) is False
    assert mod.horizon_ping({"week": 16, "horizon_error": "TypeError: no"}, st, False) is True       # a new kind
    assert mod.horizon_ping({"week": 17, "horizon_error": "TypeError: no"}, st, False) is True       # a new week
    assert len(sent) == 3
    # a dry run says what it would send and keeps no state
    dry: dict = {}
    assert mod.horizon_ping(d, dry, True) is True and dry == {} and sent[-1][2] is True and len(saved) == 3


def test_lineup_problems_zero_projection_is_a_hole():
    """A starter with no tag whom ESPN projects at exactly 0.0 (his club
    benched him) is a hole; None (no projection) and a played game are not.
    Ticket 20261217-173342-d845e7: a replaced K read as "no holes"."""
    rows = [row(1, "K", 17, 0.0, status="", opp="CLE", actual=None),
            row(2, "QB", 0, None, status="", opp="CLE", actual=None),
            row(3, "WR", 4, 0.0, status="", opp="CLE", actual=0.0),
            row(4, "RB", 2, 0.0, status="Q", opp="NO", actual=None),
            row(5, "TE", 6, 0.0, status="OUT", opp="NO", actual=None)]
    kinds = {p["player"]: p["kind"] for p in cli.lineup_problems(rows)}
    assert kinds == {"P1": "ZERO", "P4": "ZERO", "P5": "OUT"}
    later = {p["player"]: p["kind"] for p in cli.lineup_problems(rows, zero=False)}
    assert later == {"P5": "OUT"}
