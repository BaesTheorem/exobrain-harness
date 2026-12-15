"""A tag of the last game is not a status of the coming game: ffmodel/carry.py
(the table and its lookups), the which-game checks in ffmodel/injury.py and
espncli/cli.py, and espncli.cli.attach_injury, which puts them together.

Until 2026-12-14 the lineup model read three inputs without asking which game
they were for: ESPN's tag, the NFL's report page, and the news window. On a
Monday each one still described the game that had just ended. Every rule
here runs in both directions on planted rows: the stale input is put aside,
and an input that is for the coming game still counts. The tables are
planted too, so each expected number is arithmetic. No network.
"""

import copy
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "fantasy"))

from espncli import cli, oddslog, value  # noqa: E402
from espncli.client import TZ, EspnError, week_stats  # noqa: E402
from ffmodel import carry, injury  # noqa: E402

SEASON = 2026
DET, GB, TEN, DAL, WSH, HOU = 8, 9, 10, 6, 28, 34
ABBR = {DET: "DET", GB: "GB", TEN: "TEN", DAL: "DAL", WSH: "WSH", HOU: "HOU"}
KICK = datetime(2026, 12, 20, 12, 0, tzinfo=TZ)            # Sunday, week 15
LAST_KICK = datetime(2026, 12, 13, 12, 0, tzinfo=TZ)       # Sunday, week 14
MONDAY = datetime(2026, 12, 14, 22, 0, tzinfo=TZ)          # after week 14, before any practice of week 15
REPORT = datetime(2026, 12, 18, 17, 0, tzinfo=TZ)          # the final report for the Sunday game


def ms(d: datetime) -> int:
    return int(d.timestamp() * 1000)


class Api:
    """The parts of espncli.client.Espn that the which-game code reads."""

    season = SEASON

    def __init__(self, games=None, rosters=None, fail=False):
        self.games = games or {}
        self.rosters = rosters or {}
        self.fail = fail
        self.calls: list[int | None] = []

    def game(self, tid, week):
        return self.games.get((tid, week))

    def pro(self, tid):
        return {"abbrev": ABBR.get(tid, "FA"), "bye": 0}

    def pro_teams(self):
        out: dict = {}
        for (tid, week), g in self.games.items():
            out.setdefault(tid, {"games": {}})["games"].setdefault(str(week), []).append(g)
        return out

    def league(self, *views, period=None):
        self.calls.append(period)
        if self.fail:
            raise EspnError("espn: 503")
        return self.rosters[period]


def game(kick: datetime, away: int, home: int, official: bool = False) -> dict:
    return {"date": ms(kick), "awayProTeamId": away, "homeProTeamId": home, "statsOfficial": official}


def entry(week: int, stats: dict | None, source: int = 0) -> dict:
    return {"seasonId": SEASON, "scoringPeriodId": week, "statSourceId": source, "statSplitTypeId": 1,
            "stats": stats, "appliedTotal": 0.0}


def roster(players: list[dict]) -> dict:
    return {"teams": [{"id": 1, "roster": {"entries": [{"playerPoolEntry": {"player": p}} for p in players]}}]}


# --- the table -----------------------------------------------------------------

def cell(p: float, n: int = 100) -> dict:
    return {"n": n, "p_play": p, "ci": [0.0, 1.0]}


CARRY = {
    "before": {"ratio": 0.9, "cells": {
        "RB|Q|LP": cell(0.6), "RB|O|DNP": cell(0.3), "ALL|O|DNP": cell(0.33, 900), "WR|Q|LP": cell(0.61, 39),
        "ALL|Q|LP": cell(0.58, 300), "TE|D|*": cell(0.62, 34), "ALL|D|*": cell(0.52, 180), "ALL|none|*": cell(0.34, 170),
        "K|O|*": cell(0.27, 41)}},
    "played": {"ratio": 0.95, "cells": {
        "WR|Q|LP": cell(0.85), "ALL|Q|LP": cell(0.86, 900), "ALL|Q|*": cell(0.87, 1300), "ALL|D|*": cell(0.67, 3),
        "ALL|none|FP": cell(0.92, 2000)}},
    "final": {"cells": {
        "ALL|O|*": cell(0.002, 500), "ALL|Q|*": cell(0.5, 500), "RB|Q|*": cell(0.63, 120), "RB|Q|LP": cell(0.62, 80),
        "RB|Q|DNP": cell(0.2, 12), "ALL|Q|DNP": cell(0.24, 34), "ALL|none|FP": cell(0.9, 480)}},
}
GENERAL = {"clean_ratio": 1.0, "cells": {
    "ALL|O|*": {**cell(0.01, 2000)}, "ALL|D|*": {**cell(0.05, 400)}, "ALL|Q|*": {**cell(0.7, 3000), "ratio": 0.9},
    "ALL|Q|LP": {**cell(0.75, 1500), "ratio": 0.92}, "ALL|Q|DNP": {**cell(0.4, 300), "ratio": 0.8},
    "ALL|none|DNP": {**cell(0.8, 900), "ratio": 0.97}}}


def test_before_takes_the_position_cell_then_pools():
    assert carry.lookup_before(CARRY, "RB", "Questionable", "LP") == {"cell": "RB|Q|LP", **cell(0.6), "ratio": 0.9}
    # 39 rows are under the floor: every position's cell answers.
    assert carry.lookup_before(CARRY, "WR", "Questionable", "LP")["cell"] == "ALL|Q|LP"
    # No cell for the practice: the position's cell is under the floor too, so the status alone answers.
    assert carry.lookup_before(CARRY, "TE", "Doubtful", "FP")["cell"] == "ALL|D|*"
    assert carry.lookup_before(CARRY, "K", "Out", None)["cell"] == "K|O|*"
    assert carry.lookup_before(CARRY, "QB", "Questionable", "FP") is None      # nothing with 40 rows


def test_before_reads_each_form_of_a_status():
    for word in ("Out", "OUT", "O", "out "):
        assert carry.lookup_before(CARRY, "RB", word, "DNP")["cell"] == "RB|O|DNP", word
    # A line with no game status is a cell of its own, and a word that is no game status is not.
    assert carry.lookup_before(CARRY, "RB", None, "LP")["cell"] == "ALL|none|*"
    assert carry.lookup_before(CARRY, "RB", "", None)["cell"] == "ALL|none|*"
    assert carry.lookup_before(CARRY, "RB", "IR", "DNP") is None
    assert carry.lookup_before({}, "RB", "Out", "DNP") is None


def test_played_needs_a_game_status_on_the_last_report():
    assert carry.lookup_played(CARRY, "WR", "Questionable", "LP") == {"cell": "WR|Q|LP", **cell(0.85), "ratio": 0.95}
    assert carry.lookup_played(CARRY, "RB", "Q", "FP")["cell"] == "ALL|Q|*"
    # With no status on that report, the tag came after the game, though a cell with that key exists.
    assert carry.lookup_played(CARRY, "WR", None, "FP") is None
    assert carry.lookup_played(CARRY, "WR", "Out", "DNP") is None
    assert carry.lookup_played(CARRY, "WR", "Doubtful", "LP") is None           # 3 rows
    assert carry.lookup_played({}, "WR", "Questionable", "LP") is None


def test_final_keeps_a_practice_code_apart_from_the_pooled_cell():
    assert carry.lookup_final(CARRY, "RB", "Q", "LP")["cell"] == "RB|Q|LP"
    assert carry.lookup_final(CARRY, "RB", "Q", None)["cell"] == "RB|Q|*"
    # DNP is thin for the position and for every position. The pooled cell (0.63) is far from a DNP
    # cell (0.2), so the caller gets nothing and reads the general table's DNP cell.
    assert carry.lookup_final(CARRY, "RB", "Q", "DNP") is None
    assert carry.lookup_final(CARRY, "WR", "", "FP")["cell"] == "ALL|none|FP"
    assert carry.lookup_final(CARRY, "WR", "", None) is None
    assert "ratio" not in carry.lookup_final(CARRY, "RB", "Q", "LP")            # the general cell's ratio stays


def test_the_tracked_table_holds_what_the_text_says():
    """The numbers in ffmodel/carry.py's docstring and in the README. A new
    build that moves one must move the text with it."""
    t = carry.load()
    b, p, f = (t[k]["cells"] for k in ("before", "played", "final"))
    assert (b["ALL|Q|*"]["p_play"], b["ALL|D|*"]["p_play"], b["ALL|O|*"]["p_play"]) == (0.59, 0.517, 0.352)
    assert (p["ALL|Q|*"]["p_play"], p["ALL|Q|*"]["n"]) == (0.87, 1320)
    assert (f["ALL|Q|LP"]["p_play"], f["ALL|Q|LP"]["n"]) == (0.604, 361)
    assert (t["before"]["ratio"], t["before"]["ratio_n"], t["before"]["ratio_ci"]) == (0.916, 449, [0.854, 0.979])
    assert (t["played"]["ratio"], t["played"]["ratio_n"]) == (0.997, 634)
    assert t["rows"] == {k: v["cells"]["ALL|*|*"]["n"] for k, v in t.items() if k in ("before", "played", "final")} | {
        "missed": t["rows"]["missed"]}
    era = {r["cell"]: r for r in t["eras"]["cells"]}
    assert (era["O"]["p_a"], era["O"]["p_b"], era["O"]["z"]) == (0.267, 0.352, 3.79)
    streak = {r["cell"]: r for r in t["streak"]["cells"]}
    assert (streak["Q"]["one"]["p_play"], streak["Q"]["more"]["p_play"]) == (0.589, 0.591)
    hold = {(r["part"], r["cell"]): r for r in carry.check()}
    assert [k for k, r in hold.items() if r["differs"]] == [("final", "Q|LP")]
    assert hold[("played", "Q")]["z"] == 0.59
    # Every cell that a lookup can return has the floor behind it.
    live = carry.lookup_before(t, "RB", "Questionable", "LP")
    assert live["cell"] == "RB|Q|LP" and live["n"] >= carry.MIN_N and live["ratio"] == 0.916


# --- which game a line is for ----------------------------------------------------

def test_same_game_maps_the_club_codes():
    assert injury.same_game("TEN@DET", "TEN@DET")
    assert injury.same_game("HOU@WAS", "HOU@WSH")           # the NFL's code against ESPN's
    assert injury.same_game("la@sf", "LAR@SF")
    assert not injury.same_game("DET@TEN", "TEN@DET")       # the other week's game at the other club
    assert not injury.same_game("TEN@DET", "GB@DET")
    assert not injury.same_game(None, "TEN@DET") and not injury.same_game("TEN@DET", None)
    assert not injury.same_game("", "")


def test_week_stats_tells_an_empty_entry_from_none():
    p = {"stats": [entry(14, {}), entry(13, {"24": 61.0}), entry(15, {"24": 70.0}, source=1)]}
    assert week_stats(p, SEASON, 14) == {}
    assert week_stats(p, SEASON, 13) == {"24": 61.0}
    assert week_stats(p, SEASON, 15) is None                # a projection is not an actual entry
    assert week_stats(p, SEASON, 12) is None
    assert week_stats({}, SEASON, 14) is None
    assert week_stats({"stats": [entry(14, None)]}, SEASON, 14) == {}


def test_game_code_is_the_away_club_first():
    api = Api({(DET, 15): game(KICK, TEN, DET), (TEN, 15): game(KICK, TEN, DET)})
    assert cli.game_code(api, DET, 15) == "TEN@DET" == cli.game_code(api, TEN, 15)
    assert cli.game_code(api, DET, 14) is None              # a bye


def test_last_game_reads_the_entry_only_when_the_game_is_over(monkeypatch):
    api = Api({(DET, 14): game(LAST_KICK, DET, GB), (DET, 15): game(KICK, TEN, DET)})
    sat, played = {"proTeamId": DET, "stats": [entry(14, {})]}, {"proTeamId": DET, "stats": [entry(14, {"24": 61.0})]}
    monkeypatch.setattr(cli, "now", lambda: LAST_KICK + cli.GAME_OVER)
    assert cli.last_game(api, sat, 15) == {"week": 14, "game": "DET@GB", "over": True, "missed": True}
    assert cli.last_game(api, played, 15)["missed"] is False
    assert cli.last_game(api, {"proTeamId": DET, "stats": []}, 15) == {"week": 14, "game": "DET@GB", "over": True,
                                                                       "missed": None}
    # One minute sooner the game can be in progress, and an active player with no touch has an empty entry.
    monkeypatch.setattr(cli, "now", lambda: LAST_KICK + cli.GAME_OVER - timedelta(minutes=1))
    assert cli.last_game(api, sat, 15) == {"week": 14, "game": "DET@GB", "over": False, "missed": None}
    # ESPN's own flag says so sooner.
    api.games[(DET, 14)]["statsOfficial"] = True
    assert cli.last_game(api, sat, 15)["missed"] is True


def test_last_game_goes_back_over_a_bye():
    api = Api({(DAL, 13): game(LAST_KICK - timedelta(days=7), DAL, WSH, official=True), (DAL, 15): game(KICK, DAL, HOU)})
    p = {"proTeamId": DAL, "stats": [entry(14, {})]}        # a roster call holds weeks 15 and 14 only
    assert cli.last_game(api, p, 15) == {"week": 13, "game": "DAL@WSH", "over": True, "missed": None}
    assert cli.last_game(api, p, 13) is None                # no game before it
    assert cli.last_game(Api(), {"proTeamId": DAL}, 15) is None


@pytest.fixture
def clean_memo():
    cli._PLAYED.clear()
    yield
    cli._PLAYED.clear()


def test_missed_last_asks_for_the_week_that_the_row_lacks(clean_memo):
    api = Api(rosters={13: roster([{"id": 7, "stats": [entry(13, {})]}, {"id": 8, "stats": [entry(13, {"24": 9.0})]},
                                   {"id": 9, "stats": []}])})
    known = {"id": 7, "last": {"week": 14, "over": True, "missed": False}}
    assert cli.missed_last(api, known) is False and api.calls == []         # the row knows: no call
    assert cli.missed_last(api, {"id": 7, "last": {"week": 13, "over": True, "missed": None}}) is True
    assert cli.missed_last(api, {"id": 8, "last": {"week": 13, "over": True, "missed": None}}) is False
    assert cli.missed_last(api, {"id": 9, "last": {"week": 13, "over": True, "missed": None}}) is None
    assert cli.missed_last(api, {"id": 5, "last": {"week": 13, "over": True, "missed": None}}) is None
    assert api.calls == [13]                                                # one call for the week, kept
    assert cli.missed_last(api, {"id": 7, "last": {"week": 13, "over": False, "missed": None}}) is None
    assert cli.missed_last(api, {"id": 7, "last": None}) is None
    assert cli.missed_last(api, {"id": None, "last": {"week": 13, "over": True, "missed": None}}) is None


def test_missed_last_does_not_keep_a_failed_call(clean_memo):
    api = Api(rosters={13: roster([{"id": 7, "stats": [entry(13, {})]}])}, fail=True)
    r = {"id": 7, "last": {"week": 13, "over": True, "missed": None}}
    assert cli.missed_last(api, r) is None
    api.fail = False
    assert cli.missed_last(api, r) is True
    assert api.calls == [13, 13]


def test_week_open_is_the_tuesday_of_the_forecast_week(monkeypatch):
    api = Api({(DET, 14): game(LAST_KICK, DET, GB), (TEN, 14): game(LAST_KICK + timedelta(days=1), TEN, HOU),
               (DET, 15): game(KICK, TEN, DET), (GB, 15): game(KICK - timedelta(days=3), GB, DAL)})
    # A hole in the schedule ends week_starts(), so the stub gets weeks 1 to 13 too.
    for w in range(1, 14):
        api.games[(DET, w)] = game(LAST_KICK - timedelta(days=7 * (14 - w)), DET, GB)
    assert cli.week_open_ms(api, 15) == ms(datetime(2026, 12, 15, tzinfo=TZ))   # a Thursday game: the Tuesday before
    assert cli.week_open_ms(api, 14) == ms(datetime(2026, 12, 8, tzinfo=TZ))
    # A week that the schedule does not hold: the last Tuesday before the wall clock, as before.
    got = datetime.fromtimestamp(cli.week_open_ms(api, 16) / 1000, tz=TZ)
    assert got.weekday() == 1 and (got.hour, got.minute) == (0, 0) and 0 <= (datetime.now(TZ) - got).days < 7


# --- is the tag the last game's ------------------------------------------------------

def tagged(status: str, proj: float | None = 12.0, **kw) -> dict:
    return {"status": status, "proj": proj, "kickoff": KICK, "locked": False, "actual": None, **kw}


def test_final_report_time_of_the_planted_game():
    assert cli.final_report_at(KICK) == REPORT


@pytest.mark.parametrize("status", ["OUT", "D"])
def test_an_out_tag_after_a_missed_game_is_the_last_games(status):
    assert cli.carried_tag(tagged(status), MONDAY, True) == "missed"
    # Each fact alone turns it back into a tag of the coming game.
    assert cli.carried_tag(tagged(status), MONDAY, False) is None                   # played: tagged after the game
    assert cli.carried_tag(tagged(status), MONDAY, None) is None                    # not known
    assert cli.carried_tag(tagged(status, proj=0.0), MONDAY, True) is None          # ESPN's desk rules the player out
    assert cli.carried_tag(tagged(status, proj=None), MONDAY, True) is None
    assert cli.carried_tag(tagged(status), REPORT, True) is None                    # the final report is out
    assert cli.carried_tag(tagged(status), REPORT - timedelta(minutes=1), True) == "missed"
    assert cli.carried_tag(tagged(status, locked=True), MONDAY, True) is None
    assert cli.carried_tag(tagged(status, actual=0.0), MONDAY, True) is None
    assert cli.carried_tag(tagged(status, kickoff=None), MONDAY, True) is None


def test_a_questionable_tag_after_a_played_game_can_be_the_last_games():
    assert cli.carried_tag(tagged("Q"), MONDAY, False) == "played"
    assert cli.carried_tag(tagged("Q"), MONDAY, True) is None                       # missed: the final cells read it
    assert cli.carried_tag(tagged("Q"), MONDAY, None) is None
    assert cli.carried_tag(tagged("Q", proj=0.0), MONDAY, False) is None
    assert cli.carried_tag(tagged("Q"), REPORT, False) is None
    assert cli.carried_tag(tagged("Q", locked=True), MONDAY, False) is None


@pytest.mark.parametrize("status", ["", "IR", "SUSP", "EMPTY"])
def test_no_other_status_is_carried(status):
    assert cli.carried_tag(tagged(status), MONDAY, True) is None
    assert cli.carried_tag(tagged(status), MONDAY, False) is None


# --- attach_injury ---------------------------------------------------------------------

LAST = {"week": 14, "game": "DET@GB", "over": True}


def prow(pid: int, pos: str, status: str, proj: float | None = 20.0, missed: bool | None = True, **kw) -> dict:
    r = {"id": pid, "name": f"Player {pid}", "pos": pos, "slotId": 20, "slot": "BE", "status": status, "proj": proj,
         "actual": None, "locked": False, "kickoff": KICK, "kick": "Sun 12:00", "opp": "TEN", "team": "DET",
         "game": "TEN@DET", "last": {**LAST, "missed": missed}, "season_proj": 200.0, "season_actual": 150.0, "bye": 7,
         "eligible": [2, 23, 20, 21]}
    r.update(kw)
    return r


def page_line(r: dict, practice: str | None, status: str | None, game_: str) -> dict:
    return {injury.name_key(r["name"], r["pos"]): {"name": r["name"], "pos": r["pos"], "practice": practice,
                                                   "status": status, "game": game_}}


@pytest.fixture
def src(monkeypatch, clean_memo):
    """Every outside source of attach_injury, planted and empty: the report
    page (`page`), nflverse's lines of this week (`current`), the news
    (`news`) and nflverse's lines of a past week's report (`last`, by week).
    `asked` records the past weeks that were read. The clock is MONDAY."""
    box = SimpleNamespace(page={}, current={}, news={}, last={}, asked=[], now=MONDAY)

    def last_lines(season, week):
        box.asked.append(week)
        return box.last.get(week, {})

    monkeypatch.delenv("ESPN_NO_MARKET", raising=False)
    monkeypatch.setattr(injury, "load", lambda: GENERAL)
    monkeypatch.setattr(carry, "load", lambda: CARRY)
    monkeypatch.setattr(injury, "current_cached", lambda season, week: box.current)
    monkeypatch.setattr(injury, "official_cached", lambda season, week: {"at": time.time(), "rows": box.page, "changed": {}})
    monkeypatch.setattr(injury, "report_lines_cached", last_lines)
    monkeypatch.setattr(cli, "news_practice_overlay", lambda api, week, rows: box.news)
    monkeypatch.setattr(cli, "now", lambda: box.now)
    return box


def test_an_out_tag_of_the_last_game_becomes_a_measured_chance(src):
    r = prow(1, "RB", "OUT")
    src.last[14] = {"1": {"status": "Questionable", "practice": "LP"}}
    assert cli.attach_injury(Api(), 15, [r]) == 1
    assert (r["status"], r["tag"], r["p_play"]) == ("Q", "OUT", 0.6)
    assert r["carry"] == {"kind": "missed", "week": 14, "status": "Questionable", "practice": "LP", "cell": "RB|Q|LP",
                          "n": 100}
    assert (r["practice"], r["practice_source"]) == (None, None)
    # The block's ratio scales ESPN's number: 20 x 0.9, with no market half.
    assert (r["injury_ratio"], r["mean"]) == (0.9, 18.0)
    assert src.asked == [14]
    # What the row is worth to the lineup model: a chance, where the tag gave none.
    assert value.usable(r) and value.p_active(r) == 0.6
    assert not value.usable(prow(2, "RB", "OUT")) and value.p_active(prow(2, "RB", "OUT")) == 0.0


def test_the_market_half_keeps_its_weight(src):
    r = prow(1, "RB", "OUT", market=16.0)
    src.last[14] = {"1": {"status": "Out", "practice": "DNP"}}
    cli.attach_injury(Api(), 15, [r])
    assert r["p_play"] == 0.3 and r["mean"] == round(cli.MARKET_WEIGHT * 16.0 + (1 - cli.MARKET_WEIGHT) * 18.0, 1)


def test_the_page_line_of_the_last_game_is_the_last_line_and_no_practice(src):
    r = prow(1, "RB", "OUT")
    src.page = page_line(r, "DNP", "Out", "DET@GB")         # the page still holds week 14
    assert cli.attach_injury(Api(), 15, [r]) == 1
    assert (r["status"], r["tag"], r["p_play"]) == ("Q", "OUT", 0.3)
    assert r["carry"]["cell"] == "RB|O|DNP" and (r["carry"]["status"], r["carry"]["practice"]) == ("Out", "DNP")
    assert r["practice"] is None                            # a week 14 line is not a week 15 practice
    assert src.asked == []                                  # the page had it: nflverse is not read


def test_a_page_line_of_some_other_game_is_no_line(src):
    r = prow(1, "RB", "OUT")
    src.page = page_line(r, "FP", None, "SF@SEA")
    src.last[14] = {"1": {"status": "Out", "practice": "DNP"}}
    cli.attach_injury(Api(), 15, [r])
    assert r["carry"]["cell"] == "RB|O|DNP" and r["practice"] is None and src.asked == [14]


def test_a_healthy_player_does_not_get_last_weeks_practice_line(src):
    """The week 15 address held the 329 lines of week 14 on 2026-12-14, and
    a full week of them was read as week 15 practice."""
    r = prow(1, "WR", "", missed=False)
    src.page = page_line(r, "DNP", None, "DET@GB")
    assert cli.attach_injury(Api(), 15, [r]) == 0
    assert "p_play" not in r and "practice" not in r
    # The same line for the coming game counts, with the NFL's club code against ESPN's.
    r2 = prow(2, "WR", "", missed=False, game="HOU@WSH")
    src.page = page_line(r2, "DNP", None, "HOU@WAS")
    assert cli.attach_injury(Api(), 15, [r2]) == 1
    assert (r2["practice"], r2["practice_source"], r2["p_play"]) == ("DNP", "nfl.com", 0.8)


@pytest.mark.parametrize(("change", "p"), [
    ({"proj": 0.0}, 0.002),                                 # ESPN's desk rules the player out: the tag stands
    ({"last": {**LAST, "missed": False}}, 0.01),            # played the last game: tagged after it
    ({"locked": True}, 0.002),
])
def test_an_out_tag_stands_when_a_fact_is_missing(src, change, p):
    r = prow(1, "RB", "OUT", **change)
    src.last[14] = {"1": {"status": "Questionable", "practice": "LP"}}
    assert cli.attach_injury(Api(), 15, [r]) == 1
    assert r["status"] == "OUT" and "tag" not in r and "carry" not in r and r["p_play"] == p
    assert value.p_active(r) == 0.0 and not value.usable(r)


def test_an_out_tag_stands_once_the_final_report_is_out(src):
    r = prow(1, "RB", "OUT")
    src.last[14] = {"1": {"status": "Questionable", "practice": "LP"}}
    src.now = REPORT
    cli.attach_injury(Api(), 15, [r])
    assert r["status"] == "OUT" and "carry" not in r and r["p_play"] == 0.002
    src.now = REPORT - timedelta(minutes=1)
    cli.attach_injury(Api(), 15, [r])
    assert (r["status"], r["tag"]) == ("Q", "OUT")


def test_an_out_tag_stands_with_no_line_on_the_last_report(src):
    r = prow(1, "RB", "OUT")                                # injured reserve, a suspension: on no report
    assert cli.attach_injury(Api(), 15, [r]) == 1
    assert r["status"] == "OUT" and "carry" not in r and r["p_play"] == 0.002 and src.asked == [14]
    # A line with no game status is a line: the player was listed, and sat.
    src.last[14] = {"1": {"status": None, "practice": "DNP"}}
    cli.attach_injury(Api(), 15, [r])
    assert (r["status"], r["p_play"], r["carry"]["cell"]) == ("Q", 0.34, "ALL|none|*")


def test_an_unknown_last_game_leaves_the_tag(src):
    r = prow(1, "RB", "OUT", last={**LAST, "over": False, "missed": None})      # the Monday game is in progress
    src.last[14] = {"1": {"status": "Out", "practice": "DNP"}}
    api = Api()
    cli.attach_injury(api, 15, [r])
    assert r["status"] == "OUT" and "carry" not in r and api.calls == []


def test_the_week_before_a_bye_is_read_from_its_own_roster(src):
    r = prow(1, "RB", "OUT", last={"week": 13, "game": "DAL@WSH", "over": True, "missed": None})
    src.last[13] = {"1": {"status": "Out", "practice": "DNP"}}
    api = Api(rosters={13: roster([{"id": 1, "stats": [entry(13, {})]}])})
    cli.attach_injury(api, 15, [r])
    assert (r["status"], r["tag"], r["carry"]["week"], r["p_play"]) == ("Q", "OUT", 13, 0.3)
    assert api.calls == [13] and src.asked == [13]
    # ESPN is down: the last game is not known, and the tag keeps its reading.
    cli._PLAYED.clear()
    r2 = prow(1, "RB", "OUT", last={"week": 13, "game": "DAL@WSH", "over": True, "missed": None})
    cli.attach_injury(Api(fail=True), 15, [r2])
    assert r2["status"] == "OUT" and "carry" not in r2


def test_a_questionable_tag_that_the_player_played_through(src):
    r = prow(1, "WR", "Q", proj=14.0, missed=False)
    src.last[14] = {"1": {"status": "Questionable", "practice": "LP"}}
    assert cli.attach_injury(Api(), 15, [r]) == 1
    assert r["status"] == "Q" and "tag" not in r and r["p_play"] == 0.85
    assert r["carry"] == {"kind": "played", "week": 14, "status": "Questionable", "practice": "LP", "cell": "WR|Q|LP",
                          "n": 100}
    assert (r["injury_ratio"], r["mean"]) == (0.95, 13.3)


def test_a_questionable_tag_from_after_the_game_reads_as_before(src):
    r = prow(1, "WR", "Q", proj=14.0, missed=False)
    for line in ({}, {"1": {"status": None, "practice": "FP"}}, {"1": {"status": "Out", "practice": "DNP"}}):
        src.last[14] = line
        assert cli.attach_injury(Api(), 15, [r]) == 1
        assert "carry" not in r and (r["p_play"], r["injury_ratio"], r["mean"]) == (0.7, 0.9, 12.6), line


def test_a_practice_line_of_the_coming_game_ends_the_carried_reading(src):
    r = prow(1, "WR", "Q", proj=14.0, missed=False)
    src.last[14] = {"1": {"status": "Questionable", "practice": "LP"}}
    src.current = {"1": "LP"}                               # Wednesday's report, in nflverse's copy
    cli.attach_injury(Api(), 15, [r])
    assert "carry" not in r and (r["p_play"], r["practice"], r["practice_source"]) == (0.75, "LP", "nflverse")
    # The OUT form holds through the week: no cell reads an OUT tag with a practice line.
    out = prow(2, "RB", "OUT")
    src.last[14]["2"] = {"status": "Questionable", "practice": "LP"}
    src.current["2"] = "FP"
    cli.attach_injury(Api(), 15, [out])
    assert (out["status"], out["p_play"], out["practice"]) == ("Q", 0.6, "FP")


def test_a_questionable_player_who_missed_reads_the_final_cell_with_the_general_ratio(src):
    r = prow(1, "RB", "Q", missed=True)
    src.last[14] = {"1": {"status": "Questionable", "practice": "LP"}}
    cli.attach_injury(Api(), 15, [r])
    assert "carry" not in r and (r["p_play"], r["injury_ratio"]) == (0.63, 0.9)
    # A thin practice cell goes back to the general table's cell for that practice.
    src.current = {"1": "DNP"}
    cli.attach_injury(Api(), 15, [r])
    assert (r["p_play"], r["injury_ratio"]) == (0.4, 0.8)
    # And the player who played reads the general cell alone.
    r2 = prow(2, "RB", "Q", missed=False)
    cli.attach_injury(Api(), 15, [r2])
    assert r2["p_play"] == 0.7


def test_a_second_pass_reads_espns_word_again(src):
    rows = [prow(1, "RB", "OUT"), prow(2, "WR", "Q", proj=14.0, missed=False), prow(3, "RB", "OUT", proj=0.0)]
    src.last[14] = {"1": {"status": "Questionable", "practice": "LP"}, "2": {"status": "Questionable", "practice": "LP"}}
    cli.attach_injury(Api(), 15, rows)
    first = copy.deepcopy(rows)
    assert cli.attach_injury(Api(), 15, rows) == 3
    assert rows == first and rows[0]["tag"] == "OUT"
    # The report comes out between two passes: both rows go back to ESPN's word.
    src.now = REPORT
    cli.attach_injury(Api(), 15, rows)
    assert [(r["status"], r.get("tag"), r.get("carry")) for r in rows] == [("OUT", None, None), ("Q", None, None),
                                                                           ("OUT", None, None)]
    assert [r["p_play"] for r in rows] == [0.002, 0.7, 0.002]


def test_the_switch_that_turns_the_market_off_turns_this_off(src, monkeypatch):
    monkeypatch.setenv("ESPN_NO_MARKET", "1")
    r = prow(1, "RB", "OUT")
    src.last[14] = {"1": {"status": "Questionable", "practice": "LP"}}
    before = copy.deepcopy(r)
    assert cli.attach_injury(Api(), 15, [r]) == 0 and r == before


# --- what the reader sees -----------------------------------------------------------------

def test_the_note_names_the_week_the_line_and_the_count(src):
    out, q = prow(1, "RB", "OUT"), prow(2, "WR", "Q", proj=14.0, missed=False)
    src.last[14] = {"1": {"status": None, "practice": "DNP"}, "2": {"status": "Questionable", "practice": "LP"}}
    cli.attach_injury(Api(), 15, [out, q])
    assert cli.carry_note(out) == ("ESPN's OUT tag is from week 14 (no status, DNP on that report): "
                                   "34% to play the next game (n 170)")
    assert cli.carry_note(q) == ("ESPN's Q tag is from week 14 (Questionable, LP on that report, and played): "
                                 "85% to play the next game (n 100)")
    assert cli.carry_note(prow(3, "RB", "OUT")) is None


def test_the_lineup_table_marks_a_carried_tag(src, capsys):
    rows = [prow(1, "RB", "OUT", slotId=2, slot="RB"), prow(2, "WR", "Q", proj=14.0, missed=False),
            prow(3, "RB", "OUT", proj=0.0)]
    src.last[14] = {"1": {"status": "Questionable", "practice": "LP"}, "2": {"status": "Questionable", "practice": "LP"}}
    cli.attach_injury(Api(), 15, rows)
    cli.print_lineup(rows)
    text = capsys.readouterr().out
    marks = {line.split()[1] + " " + line.split()[2]: line for line in text.splitlines() if "Player" in line}
    assert " OUT* " in marks["Player 1"] and " Q* " in marks["Player 2"]
    assert " OUT " in marks["Player 3"] and "*" not in marks["Player 3"]
    assert "  * Player 1: ESPN's OUT tag is from week 14" in text and "  * Player 2: ESPN's Q tag is from week 14" in text
    # Without the bench, a bench row's note is not printed.
    cli.print_lineup(rows, show_bench=False)
    text = capsys.readouterr().out
    assert "* Player 1:" in text and "* Player 2:" not in text


def test_the_logs_keep_espns_word(src):
    r = prow(1, "RB", "OUT", slotId=2, slot="RB")
    src.last[14] = {"1": {"status": "Questionable", "practice": "LP"}}
    cli.attach_injury(Api(), 15, [r])
    line = oddslog.starters([r])[0]
    assert line[:2] == [1, 2] and line[4] == 0.6 and line[5] == "OUT"       # the chance is the model's, the word ESPN's
    assert oddslog.starters([prow(2, "WR", "Q", slotId=4, slot="WR")])[0][5] == "Q"


# --- the last report's lines, kept on disk ------------------------------------------------

def test_report_lines_are_kept_and_a_failed_read_gives_the_last_copy(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(injury, "HERE", tmp_path / "ffmodel")
    reads: list[int] = []

    def read(season, week):
        reads.append(week)
        if week == 13:
            raise OSError("no network")
        return {"1": {"status": "Out", "practice": "DNP"}}

    monkeypatch.setattr(injury, "report_lines", read)
    path = tmp_path / ".cache" / "report-lines-2026-w14.json"
    assert injury.report_lines_cached(SEASON, 14) == {"1": {"status": "Out", "practice": "DNP"}}
    assert json.loads(path.read_text()) == {"1": {"status": "Out", "practice": "DNP"}}
    assert injury.report_lines_cached(SEASON, 14) and reads == [14]         # new enough: no second read
    assert injury.report_lines_cached(SEASON, 14, ttl=0.0) and reads == [14, 14]
    # A read that fails: {} with no copy, the old copy when there is one.
    assert injury.report_lines_cached(SEASON, 13) == {}
    old = tmp_path / ".cache" / "report-lines-2026-w13.json"
    old.write_text(json.dumps({"9": {"status": None, "practice": "FP"}}))
    assert injury.report_lines_cached(SEASON, 13, ttl=0.0) == {"9": {"status": None, "practice": "FP"}}
    assert "report lines for week 13 unavailable" in capsys.readouterr().err
    assert not list((tmp_path / ".cache").glob("*.tmp"))
