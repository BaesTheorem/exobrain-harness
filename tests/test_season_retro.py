"""fantasy/research/season_retro.py: the parts that pair and count our adds.

The first version paired an add with a drop by time. A waiver run makes all
its claims at one timestamp, so each add of a run took the run's first drop,
and "the add outscored the drop in 24 of 48" in the 2026 retrospective was
counted on wrong pairs (found 2026-12-29, the same day). The same rows gave
each add the weeks and started points of the player over all his stays. The
fixture is one run with two claims whose transaction rows cross the feed
order, and one player who came to the roster two times. No network.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from conftest import load_script

retro = load_script("fantasy/research/season_retro.py")
TZ = ZoneInfo("America/Chicago")
ME, THEM = 12, 5
QB, WR, BENCH = 0, 4, 20


def ms(month: int, day: int, hour: int, minute: int = 0) -> int:
    return int(datetime(2026, month, day, hour, minute, tzinfo=TZ).timestamp() * 1000)


RUN = ms(9, 23, 2, 20)                # a Wednesday waiver run in week 3


def ev(kind: str, pid: int, at: int, week: int, how: str | None = "waiver") -> dict:
    return {"id": f"{kind}-{pid}-{at}", "at": at, "week": week, "team_id": ME, "kind": kind, "how": how,
            "player_id": pid, "other_team_id": None, "detail": None, "src": "feed", "auto": False}


def row(pid: int, slot: int, actual: float, pos: str = "WR") -> dict:
    return {"slotId": slot, "id": pid, "name": f"P{pid}", "pos": pos, "proj": actual, "actual": actual, "opp": "X"}


def card(pid: int, pos: str, weeks: dict[int, float]) -> dict:
    return {"name": f"P{pid}", "pos": pos, "season": sum(weeks.values()), "weeks": {str(w): v for w, v in weeks.items()}}


def league() -> dict:
    """Our team through three weeks.

    Week 1: 103 is added and starts (7.0). Week 2: 103 is dropped for 104.
    Week 3, one waiver run: 101 for 202 and 102 for 201 (the feed shows the
    adds first, then 201, then 202), and 103 comes back for 104 and sits.
    """
    cards = {101: card(101, "WR", {3: 10.0}), 102: card(102, "QB", {3: 2.0}),
             201: card(201, "WR", {3: 5.0}), 202: card(202, "WR", {3: 30.0}),
             103: card(103, "WR", {1: 7.0, 2: 9.0, 3: 4.0}), 104: card(104, "WR", {2: 1.0, 3: 4.0}),
             105: card(105, "WR", {3: 0.0}), 106: card(106, "WR", {3: 3.0})}
    weeks = {
        "1": {str(ME): [row(103, WR, 7.0), row(201, BENCH, 0.0), row(202, BENCH, 0.0)]},
        "2": {str(ME): [row(104, WR, 1.0), row(201, BENCH, 0.0), row(202, BENCH, 0.0)]},
        "3": {str(ME): [row(101, WR, 10.0), row(102, QB, 2.0, "QB"), row(103, BENCH, 4.0), row(105, BENCH, 0.0),
                        row(106, BENCH, 3.0)]},
    }
    events = [
        ev("add", 103, ms(9, 9, 2, 8), 1),
        ev("drop", 103, ms(9, 16, 2, 10), 2), ev("add", 104, ms(9, 16, 2, 10), 2),
        ev("add", 101, RUN, 3), ev("add", 102, RUN, 3), ev("drop", 201, RUN, 3), ev("drop", 202, RUN, 3),
        ev("add", 103, RUN, 3), ev("drop", 104, RUN, 3),
        ev("add", 105, ms(9, 24, 12), 3, "fa"),        # ESPN's row names no drop: an open roster place
        ev("add", 106, ms(9, 25, 12), 3, "fa"),        # no transaction row at all
    ]
    swaps = [
        {"team": ME, "at": ms(9, 9, 2, 8), "add": 103, "drop": None},
        {"team": ME, "at": ms(9, 16, 2, 10), "add": 104, "drop": 103},
        # The run's rows, in an order that is not the feed's order.
        {"team": ME, "at": RUN - 1000, "add": 103, "drop": 104},
        {"team": ME, "at": RUN - 1000, "add": 102, "drop": 201},
        {"team": ME, "at": RUN - 1000, "add": 101, "drop": 202},
        {"team": ME, "at": ms(9, 24, 12), "add": 105, "drop": None},
        {"team": THEM, "at": ms(9, 25, 12), "add": 106, "drop": 201},      # another team's row never pairs with ours
        {"team": ME, "at": ms(9, 25, 14), "add": 106, "drop": 202},        # ours, but two hours away: another stay
    ]
    schedule = [{"week": w, "tier": "NONE", "winner": "HOME", "home": ME, "away": THEM, "home_pts": 1.0, "away_pts": 0.0}
                for w in (1, 2, 3)]
    for w in weeks.values():
        w[str(THEM)] = []
    return {"season": 2026, "me": ME, "teams": {str(ME): "Us", str(THEM): "Them"}, "counts": {"0": 1, "4": 1},
            "reg_weeks": 3, "last": 3, "weeks": weeks, "schedule": schedule, "picks": [], "events": events,
            "swaps": swaps, "cards": {str(k): v for k, v in cards.items()}, "proj": {}}


def mine() -> dict:
    return retro.mine(league(), {ME: "Us", THEM: "Them"}, {ME: set(), THEM: set()})


def by_add(res: dict) -> dict[tuple[int, int], dict]:
    return {(a["id"], a["week"]): a for a in res["adds"]}


def test_each_add_of_one_waiver_run_gets_its_own_drop():
    adds = by_add(mine())
    assert adds[(101, 3)]["drop"] == "P202"          # the feed's first drop of the run is 201
    assert adds[(102, 3)]["drop"] == "P201"
    assert adds[(103, 3)]["drop"] == "P104"
    # Points from the add on, for each side of its own pair.
    assert (adds[(101, 3)]["add_after"], adds[(101, 3)]["drop_after"]) == (10.0, 30.0)
    assert (adds[(102, 3)]["add_after"], adds[(102, 3)]["drop_after"]) == (2.0, 5.0)


def test_an_add_with_no_drop_and_an_add_with_no_row_are_told_apart():
    res = mine()
    adds = by_add(res)
    assert adds[(105, 3)]["drop"] is None and adds[(105, 3)]["drop_after"] is None
    assert adds[(106, 3)]["drop"] is None            # not the other team's row, and not our row of two hours later
    assert res["adds_unpaired"] == 1                 # 106 only: the control that every add has a row


def test_weeks_and_started_points_belong_to_one_stay():
    adds = by_add(mine())
    first, second = adds[(103, 1)], adds[(103, 3)]
    assert (first["weeks"], first["started"]) == (1, 7.0)        # week 1, started
    assert (second["weeks"], second["started"]) == (1, 0.0)      # week 3, on the bench
    assert adds[(104, 2)]["weeks"] == 1                          # dropped in week 3: not on that week's roster


def test_summary_counts_pairs_by_position_group_and_keeps_ties_apart():
    sm = mine()["add_summary"]
    assert (sm["n"], sm["waiver"], sm["fa"], sm["players"]) == (7, 5, 2, 6)
    assert sm["by_pos"] == {"WR": 6, "QB": 1}
    # 101 lost to 202 (10 v 30), 102 lost to 201 (2 v 5), 104 lost to 103 (5 v 13), 103 tied 104 (4 v 4).
    assert sm["outscored"] == {"all": [0, 1, 4], "RB/WR/TE": [0, 1, 3], "QB": [0, 0, 1]}
    assert sm["short"] == 7


def test_an_add_before_the_sunday_kickoffs_counts_for_its_own_week():
    assert retro.from_week({"at": ms(9, 23, 2, 20), "week": 3}) == 3     # Wednesday
    assert retro.from_week({"at": ms(9, 20, 3, 11), "week": 2}) == 2     # Sunday, before the games
    assert retro.from_week({"at": ms(9, 20, 13, 0), "week": 2}) == 3     # Sunday afternoon
    assert retro.from_week({"at": ms(9, 21, 9, 0), "week": 2}) == 3      # Monday


def test_swaps_reads_executed_rows_only():
    def tx(tid: str, typ: str, status: str, items: list[dict], **kw) -> dict:
        return {"id": tid, "type": typ, "status": status, "teamId": ME, "items": items, **kw}

    add, drop = {"type": "ADD", "playerId": 1}, {"type": "DROP", "playerId": 2}
    rows = retro.swaps([
        tx("a", "WAIVER", "EXECUTED", [add, drop], processDate=50, proposedDate=10),
        tx("a", "WAIVER", "EXECUTED", [add, drop], processDate=50, proposedDate=10),      # the same row in a second period
        tx("b", "FREEAGENT", "EXECUTED", [{"type": "ADD", "playerId": 3}], proposedDate=70),
        tx("c", "FREEAGENT", "EXECUTED", [drop], proposedDate=80),                        # a drop with no add
        tx("d", "WAIVER", "FAILED_INVALIDPLAYERSOURCE", [add, drop], processDate=90),
        tx("e", "ROSTER", "EXECUTED", [{"type": "LINEUP", "playerId": 1}], proposedDate=95),
    ])
    assert rows == [{"team": ME, "at": 50, "add": 1, "drop": 2}, {"team": ME, "at": 70, "add": 3, "drop": None}]
