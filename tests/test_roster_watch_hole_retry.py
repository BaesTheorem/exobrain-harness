"""roster-watch claims again for a bye hole when its filed claim fails (2026-12-08).

Week 14: AJ Barner was claimed for Trey McBride's bye at waiver priority 13,
and the once-per-week key would have blocked any new claim if a higher-priority
team took him. No network: `espn check`, `espn fa` and swap-scan are stubbed.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "fantasy"))


@pytest.fixture()
def rw(monkeypatch):
    loader = importlib.machinery.SourceFileLoader("roster_watch_retry", str(ROOT / "fantasy" / "bin" / "roster-watch"))
    spec = importlib.util.spec_from_loader("roster_watch_retry", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    check = {"week": 14, "problems": [{"kind": "BYE", "slot": "TE", "player": "Trey McBride",
                                       "fix": "no usable bench option"}]}
    fa = [{"name": "Colby Parkinson", "pos": "TE", "avail": "FA", "proj": 7.5, "opp": "SF", "status": ""}]

    def fake_json(*args, timeout=240):
        return check if "check" in args else fa
    monkeypatch.setattr(mod, "_json_cmd", fake_json)
    monkeypatch.setattr(mod, "swap_scan", lambda fresh=False: {"swaps": [{"drop": "Samaje Perine", "drop_rate": 8.2}]})
    return mod


BENCH = {"Samaje Perine": "RB"}


def test_pending_add_positions_reads_only_our_adds():
    pend = [{"items": [{"type": "ADD", "playerId": 1, "toTeamId": 12}, {"type": "DROP", "playerId": 2, "fromTeamId": 12}]},
            {"items": [{"type": "ADD", "playerId": 3, "toTeamId": 7}]}]
    loader = importlib.machinery.SourceFileLoader("rw_pos", str(ROOT / "fantasy" / "bin" / "roster-watch"))
    spec = importlib.util.spec_from_loader("rw_pos", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    assert mod.pending_add_positions(pend, 12, {1: "D/ST", 2: "QB", 3: "TE"}) == {"DST"}


def test_a_failed_filed_claim_claims_again(rw):
    st = {"bye_hole": {"14|TE": "AJ Barner|Mason Rudolph|filed"}}
    evs = rw.bye_hole_events(st, BENCH, pending_pos=set())
    assert [e["add"] for e in evs] == ["Colby Parkinson"]
    assert st["bye_hole"]["14|TE"].endswith("|retry")


def test_a_claim_still_pending_blocks_a_new_one(rw):
    # Positive control for the test above: the same state with the claim in flight.
    st = {"bye_hole": {"14|TE": "AJ Barner|Mason Rudolph|filed"}}
    assert rw.bye_hole_events(st, BENCH, pending_pos={"TE"}) == []


def test_a_held_claim_never_retries(rw):
    st = {"bye_hole": {"14|TE": "AJ Barner|Mason Rudolph"}}
    assert rw.bye_hole_events(st, BENCH, pending_pos=set()) == []


def test_retries_stop_at_the_limit(rw):
    st = {"bye_hole": {"14|TE": "X|Y" + "|retry" * rw.HOLE_RETRIES + "|filed"}}
    assert rw.bye_hole_events(st, BENCH, pending_pos=set()) == []


def test_an_unread_queue_keeps_the_old_rule(rw):
    st = {"bye_hole": {"14|TE": "AJ Barner|Mason Rudolph|filed"}}
    assert rw.bye_hole_events(st, BENCH, pending_pos=None) == []
