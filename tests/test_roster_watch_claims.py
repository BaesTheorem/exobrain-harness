"""The roster-watch banner names each waiver claim's result (2026-12-23).

Before this, four processed claims read "waiver claim processed" four times.
The rows here have the shape ESPN returned that morning: the claim's own row
stays PENDING, and a PROCESS row points at it with the result.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "fantasy"))
NAMES = {1: "Add One", 2: "Add Two", 3: "Add Three", 8: "Drop A", 9: "Drop B"}


@pytest.fixture()
def rw():
    loader = importlib.machinery.SourceFileLoader("roster_watch_claims", str(ROOT / "fantasy" / "bin" / "roster-watch"))
    spec = importlib.util.spec_from_loader("roster_watch_claims", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def rows(tid, add, drop, status):
    items = [{"type": "ADD", "playerId": add, "toTeamId": 12, "fromTeamId": 0},
             {"type": "DROP", "playerId": drop, "toTeamId": 0, "fromTeamId": 12}]
    return [{"id": tid, "executionType": "EXECUTE", "status": "PENDING", "items": items},
            {"id": f"p-{tid}", "relatedTransactionId": tid, "executionType": "PROCESS", "status": status, "items": items}]


class Api:
    def __init__(self, txs, fail=False):
        self.txs, self.fail = txs, fail

    def current_week(self, _data):
        return 16

    def league(self, view, period=None):
        if self.fail:
            raise OSError("offline")
        return {"transactions": self.txs if view == "mTransactions2" and period == 16 else []}

    def names_for(self, ids):
        return {i: NAMES[i] for i in ids}


def run(rw, claims, fail=False, extra=()):
    evs = [{"kind": "waiver_result", "id": c[0], "outcome": None} for c in claims] + list(extra)
    rw.add_claim_results(Api([r for c in claims for r in rows(*c)], fail), evs, 12)
    return evs


def test_won_and_not_needed(rw):
    evs = run(rw, [("a", 1, 8, "EXECUTED"), ("b", 2, 8, "FAILED_PLAYERALREADYDROPPED")])
    assert rw.claim_heads(evs) == ["Won: Add One (dropped Drop A)", "Not needed: Add Two"]
    assert rw.told_by_claims(evs) == {("joined_roster", "Add One"), ("left_roster", "Drop A")}


def test_a_lost_claim_is_never_called_not_needed(rw):
    evs = run(rw, [("a", 1, 8, "EXECUTED"), ("b", 2, 9, "FAILED_INVALIDPLAYERSOURCE"),
                   ("c", 3, 9, "FAILED_PLAYERALREADYDROPPED")])
    assert rw.claim_heads(evs) == ["Won: Add One (dropped Drop A)", "Lost to another team: Add Two",
                                   "Failed: Add Three (the drop was already gone)"]


def test_an_unreadable_log_says_unknown_and_hides_no_move(rw):
    evs = run(rw, [("a", 1, 8, "EXECUTED"), ("b", 2, 8, "EXECUTED")], fail=True)
    assert rw.claim_heads(evs) == ["2 waiver claims processed, result unknown"]
    assert rw.told_by_claims(evs) == set()


def test_no_claims_no_text(rw):
    assert rw.claim_heads([{"kind": "left_roster", "player": "Drop A"}]) == []
