"""fantasy/bin/stream-scan: the D/ST rule must look at our own bench first.

On 2026-10-06 it offered a waiver D/ST over the starter while a better D/ST
sat on our bench, because it read only the D/ST slot.
"""

import importlib.machinery
import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("stream_scan", str(REPO / "fantasy" / "bin" / "stream-scan"))
spec = importlib.util.spec_from_loader("stream_scan", _loader)   # no .py suffix, so name the loader
assert spec is not None and spec.loader is not None
stream_scan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stream_scan)

SLATE = [{"home": {"abbrev": "LAR"}, "away": {"abbrev": "BUF"}, "implied_home": 28.5, "implied_away": 26.0},
         {"home": {"abbrev": "DAL"}, "away": {"abbrev": "TB"}, "implied_home": 28.0, "implied_away": 19.5}]
POOL = [{"name": "Jets D/ST", "opp": "CLE", "implied_opp": 18.5, "proj": 7.7, "avail": "WVR"}]
STARTER = {"name": "Rams D/ST", "team": "LAR", "opp": "BUF", "proj": 4.6}
BENCH = {"name": "Cowboys D/ST", "team": "DAL", "opp": "TB", "proj": 7.5}


def test_free_agent_stream_fires_with_no_bench_dst():
    v = stream_scan.scan({"D/ST": STARTER}, SLATE, POOL, [])["dst"]
    assert v["stream"] and v["best_fa"][0]["name"] == "Jets D/ST"


def test_better_bench_dst_is_a_lineup_move_not_a_claim():
    v = stream_scan.scan({"D/ST": STARTER}, SLATE, POOL, [], [BENCH])["dst"]
    assert not v["stream"] and v["start_bench"]["name"] == "Cowboys D/ST"


def test_worse_bench_dst_changes_nothing():
    v = stream_scan.scan({"D/ST": BENCH}, SLATE, POOL, [], [STARTER])["dst"]
    assert "start_bench" not in v


LOCKED_STARTER = {"name": "Cowboys D/ST", "team": "DAL", "opp": "TB", "proj": 7.4,
                  "kick": "Thu 7:15p (locked)", "actual": -2.0}
BENCH_RAMS = {"name": "Rams D/ST", "team": "LAR", "opp": "BUF", "proj": 4.4, "kick": "Mon 7:15p"}
SLATE_AFTER_KICKOFF = [{"home": {"abbrev": "LAR"}, "away": {"abbrev": "BUF"}, "implied_home": 28.5,
                        "implied_away": 25.8}]   # DAL vs TB is gone: the game started


def test_locked_starter_is_never_swapped():
    """2026-10-08: the gate fired ten minutes after the Cowboys locked."""
    v = stream_scan.scan({"D/ST": LOCKED_STARTER}, SLATE_AFTER_KICKOFF, [], [], [BENCH_RAMS])["dst"]
    assert "start_bench" not in v


def test_missing_line_is_not_a_bye():
    """A starter whose line left the API is not a starter with no matchup."""
    unlocked = {"name": "Cowboys D/ST", "team": "DAL", "opp": "TB", "proj": 7.4, "kick": "Thu 7:15p"}
    v = stream_scan.scan({"D/ST": unlocked}, SLATE_AFTER_KICKOFF, [], [], [BENCH_RAMS])["dst"]
    assert "start_bench" not in v


def test_bye_starter_still_yields_to_the_bench():
    bye = {"name": "Cowboys D/ST", "team": "DAL", "opp": "BYE", "proj": 0.0, "kick": ""}
    v = stream_scan.scan({"D/ST": bye}, SLATE_AFTER_KICKOFF, [], [], [BENCH_RAMS])["dst"]
    assert v["start_bench"]["name"] == "Rams D/ST"


# 2026-10-13: Grupe over Cam Little fired while a Shrader claim was pending.
K_SLATE = [{"home": {"abbrev": "JAX"}, "away": {"abbrev": "HOU"}, "implied_home": 22.8, "implied_away": 20.0},
           {"home": {"abbrev": "IND"}, "away": {"abbrev": "TEN"}, "implied_home": 25.8, "implied_away": 18.8},
           {"home": {"abbrev": "LAR"}, "away": {"abbrev": "ARI"}, "implied_home": 32.0, "implied_away": 19.5}]
LITTLE = {"id": 1, "name": "Cam Little", "team": "JAX", "opp": "HOU", "proj": 9.5}
SHRADER = {"id": 2, "name": "Spencer Shrader", "team": "IND", "opp": "TEN", "proj": 11.0,
           "implied_own": 25.8, "avail": "WVR", "weather": "dome"}
GRUPE = {"id": 3, "name": "Blake Grupe", "team": "LAR", "opp": "ARI", "proj": 9.9,
         "implied_own": 32.0, "avail": "WVR", "weather": "86°F Mostly sunny"}


def test_pending_k_becomes_the_bar_and_is_never_offered():
    grupe = {**GRUPE, "proj": 12.0}           # above Shrader's 11.0, so only the bar is under test
    v = stream_scan.scan({"K": LITTLE}, K_SLATE, [], [SHRADER, grupe], adds={2})["k"]
    assert v["ours"] == "Spencer Shrader" and v["pending"] and v["own_implied"] == 25.8
    assert [c["name"] for c in v["best_fa"]] == ["Blake Grupe"]
    assert v["drop"] == "Cam Little"          # the claim cannot drop a player who has not landed


def test_pending_k_inside_the_gap_holds():
    close = {**GRUPE, "implied_own": 28.0, "proj": 12.0}
    v = stream_scan.scan({"K": LITTLE}, K_SLATE, [], [SHRADER, close], adds={2})["k"]
    assert not v["stream"]


def test_pending_drop_is_not_the_bar():
    assert stream_scan.scan({"K": LITTLE}, K_SLATE, [], [SHRADER, GRUPE], drops={1})["k"] is None


def test_pending_dst_suppresses_the_claim_but_is_no_lineup_move():
    pending = {"id": -16, "name": "Jets D/ST", "team": "DAL", "opp": "TB", "implied_opp": 19.5, "proj": 7.5, "avail": "WVR"}
    v = stream_scan.scan({"D/ST": STARTER}, SLATE, [pending], [], adds={-16})["dst"]
    assert v["start_bench"]["pending"] and not v["stream"]


# 2026-10-15: the D/ST rule is a gap in the line, not two fixed levels.
GAP_SLATE = [{"home": {"abbrev": "LAR"}, "away": {"abbrev": "BUF"}, "implied_home": 25.0, "implied_away": 22.0}]


def test_dst_gap_fires_below_the_old_24_level():
    """Ours faces 22: the old rule (>= 24) stayed silent; a 4.5-point gap streams."""
    pool = [{"name": "Far", "opp": "X", "implied_opp": 20.0, "proj": 9.0, "avail": "FA"},
            {"name": "Best line", "opp": "Y", "implied_opp": 17.5, "proj": 6.0, "avail": "FA"}]
    v = stream_scan.scan({"D/ST": STARTER}, GAP_SLATE, pool, [])["dst"]
    assert v["stream"]
    assert [c["name"] for c in v["best_fa"]] == ["Best line"]   # ranked by the line, not the projection


def test_dst_gap_under_four_holds():
    pool = [{"name": "Close", "opp": "X", "implied_opp": 18.5, "proj": 9.0, "avail": "FA"}]
    v = stream_scan.scan({"D/ST": STARTER}, GAP_SLATE, pool, [])["dst"]
    assert not v["stream"] and v["best_fa"] == []


def test_k_gap_is_six():
    five = {**GRUPE, "implied_own": LITTLE_IMPLIED + 5.0}
    six = {**GRUPE, "implied_own": LITTLE_IMPLIED + 6.0}
    assert not stream_scan.scan({"K": LITTLE}, K_SLATE, [], [five])["k"]["stream"]
    assert stream_scan.scan({"K": LITTLE}, K_SLATE, [], [six])["k"]["stream"]


LITTLE_IMPLIED = 22.8   # JAX at home in K_SLATE


# 2026-12-22: Matt Gay (10.8) over Jason Sanders (12.7) fired on the line alone.
def test_k_line_gap_needs_a_higher_projection():
    for proj in (LITTLE["proj"] - 1.9, LITTLE["proj"], None):
        v = stream_scan.scan({"K": LITTLE}, K_SLATE, [], [{**GRUPE, "proj": proj}])["k"]
        assert not v["stream"] and v["best_fa"] == []
        assert "out-projects" in v["why"]
    assert stream_scan.scan({"K": LITTLE}, K_SLATE, [], [{**GRUPE, "proj": LITTLE["proj"] + 0.1}])["k"]["stream"]


def test_k_projection_check_skips_to_the_next_candidate():
    """The best line with a low projection must not hide a second kicker who clears both."""
    low = {**GRUPE, "proj": 5.0}
    good = {**GRUPE, "id": 4, "name": "Good Kicker", "implied_own": LITTLE_IMPLIED + 6.0, "proj": 10.0}
    v = stream_scan.scan({"K": LITTLE}, K_SLATE, [], [low, good])["k"]
    assert v["stream"] and [c["name"] for c in v["best_fa"]] == ["Good Kicker"]
