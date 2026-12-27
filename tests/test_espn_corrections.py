"""Tests for fantasy/espncli/corrections.py and `espn corrections`.

The failure that matters is a quiet "no corrections": a filter that ESPN
stopped applying, a team-quarterback row priced as a defense, a log that
records a correction that was never reported. Each test here plants one
known correction and asks for the exact points, team, state and result. No
network: the fake client serves planted rows.
"""

import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "fantasy"))

from espncli import cli, client, corrections  # noqa: E402

SEASON = 2026
WR, DEF, QB_LINE = 501, -16002, 502     # player ids: a receiver, a team defense, a quarterback
MINE, RIVAL = 12, 7


@pytest.fixture(autouse=True)
def scratch_log(tmp_path, monkeypatch):
    """No test writes the real log in fantasy/forecasts/."""
    monkeypatch.setattr(corrections, "LOG_DIR", tmp_path)
    return tmp_path


def settings():
    items = [
        {"statId": 3, "points": 0.04, "pointsOverrides": {}},                 # passing yards
        {"statId": 42, "points": 0.1, "pointsOverrides": {}},                 # receiving yards
        {"statId": 53, "points": 1.0, "pointsOverrides": {}},                 # reception
        {"statId": 99, "points": 0.0, "pointsOverrides": {"16": 1.0}},        # D/ST sack
        {"statId": 96, "points": 0.0, "pointsOverrides": {"16": 2.0}},        # D/ST fumble recovery
    ]
    return {"settings": {"scoringSettings": {"scoringItems": items}}}


def correction(pid, new, old, event="401000001"):
    return {"id": pid, "stats": [{"id": "01" + event, "seasonId": SEASON, "statSourceId": 0, "statSplitTypeId": 1,
                                  "stats": {str(k): v for k, v in new.items()},
                                  "updatedStatOriginalValues": {str(k): v for k, v in old.items()}}]}


def roster_entry(pid, name, pos_id, slot, line, total, week):
    return {"lineupSlotId": slot, "playerId": pid, "playerPoolEntry": {"player": {
        "id": pid, "fullName": name, "defaultPositionId": pos_id, "proTeamId": 12,
        "stats": [{"seasonId": SEASON, "scoringPeriodId": week, "statSourceId": 0, "statSplitTypeId": 1,
                   "appliedTotal": total, "stats": {str(k): v for k, v in line.items()}}]}}}


def league(week, home_entries, away_entries, home_total, away_total, winner="AWAY"):
    def side(team, entries, total):
        return {"teamId": team, "totalPoints": total, "rosterForCurrentScoringPeriod": {"entries": entries}}
    return {"teams": [{"id": MINE, "name": "Chaos Legion"}, {"id": RIVAL, "name": "Other Team"}],
            "schedule": [{"id": 1, "matchupPeriodId": week, "winner": winner,
                          "home": side(MINE, home_entries, home_total), "away": side(RIVAL, away_entries, away_total)},
                         {"id": 2, "matchupPeriodId": week + 1, "winner": "UNDECIDED",
                          "home": side(MINE, [], 0.0), "away": side(RIVAL, [], 0.0)}]}


INDEX = [{"id": WR, "name": "Planted Receiver", "pos": "WR", "team": 12},
         {"id": DEF, "name": "Bills D/ST", "pos": "D/ST", "team": 2},
         {"id": QB_LINE, "name": "Planted Passer", "pos": "QB", "team": 12},
         {"id": -15002, "name": "Bills TQB", "pos": "", "team": 2},
         {"id": 900, "name": "Planted Linebacker", "pos": "", "team": 12}]


class FakeApi(client.Espn):
    def __init__(self, rows, leagues=None, cur=16, cards=None):
        self.creds = {"league_id": 1, "season": SEASON, "espn_s2": "x", "SWID": "{S}", "team_id": MINE}
        self.season, self.league_id, self.fresh = SEASON, 1, True
        self._pro = {12: {"id": 12, "abbrev": "KC", "name": "Kansas City Chiefs", "bye": 5, "games": {}},
                     2: {"id": 2, "abbrev": "BUF", "name": "Buffalo Bills", "bye": 1, "games": {}}}
        self._index = [dict(p) for p in INDEX]
        self.rows, self.leagues, self.cur, self.cards = rows, leagues or {}, cur, cards or []
        self.league_reads, self.asked = [], []

    def _get(self, url, headers=None, timeout=60, retries=1, net_waits=4):
        raise AssertionError(f"tests must not touch the network: {url}")

    def league(self, *views, period=None, filt=None, path=""):
        if views == ("mSettings",):
            return settings()
        if views == ("mStatus",):
            return {"scoringPeriodId": self.cur}
        self.league_reads.append(period)
        if period not in self.leagues:
            raise client.EspnError(f"no league data for week {period}")
        return self.leagues[period]

    def stat_corrections(self, week):
        self.asked.append(week)
        return self.rows.get(week, [])

    def player_cards(self, ids, period=None):
        return [c for c in self.cards if c["player"]["id"] in ids]


def run(api, capsys, **kw):
    args = Namespace(json=True, fresh=True, week=kw.pop("week", None), new=kw.pop("new", False))
    cli.cmd_corrections(api, args)
    return json.loads(capsys.readouterr().out)


# ---- prices ---------------------------------------------------------------

def test_a_stat_line_scores_with_the_override_of_the_position():
    table = corrections.scoring_table(settings())
    assert corrections.points({99: 3.0}, table, 16) == 3.0                    # a defense gets the D/ST sack
    assert corrections.points({99: 3.0}, table, 2) == 0.0                     # a running back does not
    assert corrections.points({"3": 250.0, "53": 2.0}, table, 1) == pytest.approx(12.0)
    assert corrections.points({7777: 5.0}, table, 1) == 0.0                   # a stat the league does not score


def test_parse_keeps_changed_lines_only_and_puts_the_earlier_values_back():
    rows = [correction(WR, {42: 49.0, 53: 4.0, 58: 7.0}, {42: 54.0, 53: 5.0, 44: 1.0}, event="401873125"),
            {"id": 77, "stats": [{"id": "01401000009", "stats": {"42": 10.0}}]}]          # a line with no change
    (item,) = corrections.parse(rows)
    assert (item["player_id"], item["event"], item["changed"]) == (WR, "401873125", [42, 44, 53])
    assert item["new"] == {42: 49.0, 53: 4.0, 58: 7.0}
    assert item["old"] == {42: 54.0, 53: 5.0, 58: 7.0, 44: 1.0}               # the stat that the correction removed is back


def test_a_position_the_league_does_not_roster_gets_no_points():
    table = corrections.scoring_table(settings())
    index = {p["id"]: p for p in INDEX}
    items = corrections.parse([correction(-15002, {3: 315.0}, {3: 0.0}),      # ESPN's team quarterback: 315 passing yards
                               correction(900, {107: 2.0}, {107: 1.0}),       # a linebacker's tackle
                               correction(QB_LINE, {3: 240.0}, {3: 250.0}),
                               correction(DEF, {99: 6.0}, {99: 5.0})])
    priced = {p["player_id"]: p for p in corrections.price(items, table, index)}
    assert priced[-15002]["pts"] == 0.0 and priced[-15002]["pos"] == ""
    assert priced[900]["pts"] == 0.0
    assert priced[QB_LINE]["pts"] == pytest.approx(-0.4) and priced[QB_LINE]["pos"] == "QB"
    assert priced[DEF]["pts"] == 1.0 and priced[DEF]["stats"][0]["stat"] == "D/ST sack"


def test_a_second_change_to_the_same_line_is_a_different_correction():
    first = corrections.parse([correction(WR, {42: 49.0}, {42: 54.0})])[0]
    again = corrections.parse([correction(WR, {42: 47.0}, {42: 54.0})])[0]
    assert corrections.key_of(15, first) == f"15:{WR}:401000001:42=49"
    assert corrections.key_of(15, first) != corrections.key_of(15, again)
    assert corrections.key_of(15, first) != corrections.key_of(14, first)


# ---- the report -----------------------------------------------------------

def flip_week(week=15, line=None, home_total=100.0, winner="AWAY", wr_total=8.9):
    """We hold a receiver whose correction costs 1.5 points. With it we lose
    100.0 to 101.0. Without it we had 101.5 and the win. The bench line is
    in no total."""
    line = line or {42: 49.0, 53: 4.0}
    mine = [roster_entry(WR, "Planted Receiver", 3, 4, line, wr_total, week),
            roster_entry(601, "Other Starter", 2, 2, {42: 0.0}, home_total - wr_total, week),
            roster_entry(603, "Bench Player", 3, 20, {42: 200.0}, 20.0, week)]
    theirs = [roster_entry(602, "Rival Starter", 2, 2, {42: 0.0}, 101.0, week)]
    return league(week, mine, theirs, home_total, 101.0, winner)


def test_a_correction_on_a_starter_that_changes_the_winner_is_reported(capsys):
    api = FakeApi({15: [correction(WR, {42: 49.0, 53: 4.0}, {42: 54.0, 53: 5.0})]}, {15: flip_week()})
    out = run(api, capsys, week=15)
    (week,) = out["weeks"]
    (row,) = week["rows"]
    assert (row["name"], row["pos"], row["nfl"], row["pts"]) == ("Planted Receiver", "WR", "KC", -1.5)
    assert (row["team_id"], row["slot"], row["starter"], row["in_score"]) == (MINE, "WR", True, True)
    (res,) = week["results"]
    assert (res["home"]["without"], res["home"]["with"], res["home"]["now"]) == (101.5, 100.0, 100.0)
    assert (res["away"]["without"], res["away"]["with"]) == (101.0, 101.0)
    assert (res["winner_without"], res["winner_with"], res["changed"]) == ("HOME", "AWAY", True)
    assert res["home"]["total_off"] == 0.0 and week["mine"] == MINE


def test_a_correction_that_is_not_in_the_score_yet_goes_on_for_the_total_with_it(capsys):
    """The league's line still holds the earlier values: ESPN's total is the one without the correction."""
    old_line = {42: 54.0, 53: 5.0}
    data = flip_week(line=old_line, home_total=101.5, winner="HOME", wr_total=10.4)
    api = FakeApi({15: [correction(WR, {42: 49.0, 53: 4.0}, old_line)]}, {15: data})
    week = run(api, capsys, week=15)["weeks"][0]
    assert week["rows"][0]["in_score"] is False
    (res,) = week["results"]
    assert (res["home"]["now"], res["home"]["without"], res["home"]["with"]) == (101.5, 101.5, 100.0)
    assert res["home"]["total_off"] == 0.0
    assert (res["espn_winner"], res["winner_with"], res["changed"]) == ("HOME", "AWAY", True)


def test_a_line_that_holds_neither_value_moves_no_total(capsys):
    data = flip_week(line={42: 51.0, 53: 4.0})
    api = FakeApi({15: [correction(WR, {42: 49.0, 53: 4.0}, {42: 54.0, 53: 5.0})]}, {15: data})
    week = run(api, capsys, week=15)["weeks"][0]
    assert week["rows"][0]["in_score"] is None
    (res,) = week["results"]
    assert (res["home"]["without"], res["home"]["with"], res["changed"]) == (100.0, 100.0, False)
    assert res["home"]["unknown"] == ["Planted Receiver"]


def test_a_bench_line_and_a_free_agent_change_no_result(capsys):
    data = flip_week()
    data["schedule"][0]["home"]["rosterForCurrentScoringPeriod"]["entries"][0]["lineupSlotId"] = 20      # to the bench
    api = FakeApi({15: [correction(WR, {42: 49.0, 53: 4.0}, {42: 54.0, 53: 5.0}),
                        correction(DEF, {99: 6.0}, {99: 5.0})]}, {15: data})
    week = run(api, capsys, week=15)["weeks"][0]
    rows = {r["player_id"]: r for r in week["rows"]}
    assert (rows[WR]["slot"], rows[WR]["starter"]) == ("BE", False)
    assert (rows[DEF]["team_id"], rows[DEF]["team"], rows[DEF]["in_score"], rows[DEF]["nfl"]) == (None, None, None, "BUF")
    assert week["results"] == []


def test_equal_totals_are_a_tie():
    assert [corrections._winner(100.0, 100.0), corrections._winner(100.5, 100.0), corrections._winner(99.0, 100.0)] == ["TIE", "HOME", "AWAY"]  # noqa: SLF001 -- the rule under test


def test_an_undecided_matchup_gets_no_result(capsys):
    api = FakeApi({15: [correction(WR, {42: 49.0, 53: 4.0}, {42: 54.0, 53: 5.0})]},
                  {15: flip_week(winner="UNDECIDED")})
    week = run(api, capsys, week=15)["weeks"][0]
    assert len(week["rows"]) == 1 and week["results"] == []


def test_a_total_that_differs_from_its_starter_lines_is_reported(capsys):
    data = flip_week()
    data["schedule"][0]["home"]["totalPoints"] = 101.5           # ESPN's total did not follow the corrected line
    api = FakeApi({15: [correction(WR, {42: 49.0, 53: 4.0}, {42: 54.0, 53: 5.0})]}, {15: data})
    cli.cmd_corrections(api, Namespace(json=False, fresh=True, week=15, new=False))
    text = capsys.readouterr().out
    assert "ESPN's total for Chaos Legion is +1.50 from its own starter lines" in text


def test_a_week_with_no_points_makes_no_league_read(capsys):
    api = FakeApi({14: [correction(900, {107: 2.0}, {107: 1.0}), correction(-15002, {3: 315.0}, {3: 0.0})]})
    out = run(api, capsys, week=14)
    assert out["weeks"] == [{"week": 14, "listed": 2, "no_points": 2, "rows": [], "results": []}]
    assert api.league_reads == []


def test_the_default_span_is_the_current_week_and_the_two_before_it(capsys):
    api = FakeApi({}, cur=16)
    out = run(api, capsys)
    assert api.asked == [14, 15, 16] and [w["week"] for w in out["weeks"]] == [14, 15, 16]
    api = FakeApi({}, cur=2)
    run(api, capsys)
    assert api.asked == [1, 2]


def test_a_player_that_the_index_lacks_is_read_from_his_card(capsys):
    card = {"player": {"id": 4242, "fullName": "Planted Kicker", "defaultPositionId": 5, "proTeamId": 12}}
    api = FakeApi({15: [correction(4242, {53: 1.0}, {53: 0.0})]}, {15: flip_week()}, cards=[card])
    (row,) = run(api, capsys, week=15)["weeks"][0]["rows"]
    assert (row["name"], row["pos"], row["pts"], row["team"]) == ("Planted Kicker", "K", 1.0, None)


def test_the_text_report_names_the_change_and_the_new_winner(capsys):
    api = FakeApi({15: [correction(WR, {42: 49.0, 53: 4.0}, {42: 54.0, 53: 5.0}),
                        correction(900, {107: 2.0}, {107: 1.0})]}, {15: flip_week()})
    cli.cmd_corrections(api, Namespace(json=False, fresh=True, week=15, new=False))
    text = capsys.readouterr().out
    assert "ESPN lists 2 player lines, 1 with points in this league" in text
    assert "*Planted Receiver" in text and "-1.50" in text and "Chaos Legion (WR)" in text and "in the score" in text
    assert "Receiving yards 54 -> 49, Reception 5 -> 4" in text
    assert "Other Team 101.00 at Chaos Legion 100.00 (without the corrections 101.00 at 101.50): THE WINNER CHANGED" in text
    assert "1 more lines have no points in this league" in text


# ---- the log --------------------------------------------------------------

def test_new_reports_a_correction_one_time_and_a_changed_one_again(capsys, scratch_log):
    rows = {15: [correction(WR, {42: 49.0, 53: 4.0}, {42: 54.0, 53: 5.0})]}
    api = FakeApi(rows, {15: flip_week()})
    first = run(api, capsys, week=15, new=True)
    assert len(first["weeks"][0]["rows"]) == 1
    second = run(api, capsys, week=15, new=True)
    assert second["weeks"][0]["rows"] == [] and second["weeks"][0]["results"] == []
    assert api.league_reads == [15]                                # the second run needed no lineups
    assert len(run(api, capsys, week=15)["weeks"][0]["rows"]) == 1  # a plain run still shows it
    api.rows = {15: [correction(WR, {42: 47.0, 53: 4.0}, {42: 54.0, 53: 5.0})]}     # ESPN changed the line again
    third = run(api, capsys, week=15, new=True)
    assert [r["pts"] for r in third["weeks"][0]["rows"]] == [-1.7]
    lines = [json.loads(x) for x in (scratch_log / f"corrections-{SEASON}.jsonl").read_text().splitlines()]
    assert [x["pts"] for x in lines] == [-1.5, -1.7]
    assert lines[0]["stats"] == {"42": [54.0, 49.0], "53": [5.0, 4.0]}
    assert (lines[0]["week"], lines[0]["team_id"], lines[0]["slot_id"], lines[0]["in_score"]) == (15, MINE, 4, True)


def test_a_plain_run_records_nothing(capsys, scratch_log):
    api = FakeApi({15: [correction(WR, {42: 49.0, 53: 4.0}, {42: 54.0, 53: 5.0})]}, {15: flip_week()})
    run(api, capsys, week=15)
    assert not (scratch_log / f"corrections-{SEASON}.jsonl").exists()
    assert len(run(api, capsys, week=15, new=True)["weeks"][0]["rows"]) == 1      # still new to the log


def test_a_failed_league_read_records_nothing(capsys, scratch_log):
    api = FakeApi({15: [correction(WR, {42: 49.0, 53: 4.0}, {42: 54.0, 53: 5.0})]}, leagues={})
    with pytest.raises(client.EspnError):
        cli.cmd_corrections(api, Namespace(json=True, fresh=True, week=15, new=True))
    assert not (scratch_log / f"corrections-{SEASON}.jsonl").exists()


def test_the_log_holds_ids_and_no_name(scratch_log):
    api = FakeApi({15: [correction(WR, {42: 49.0, 53: 4.0}, {42: 54.0, 53: 5.0})]}, {15: flip_week()})
    rep = corrections.report(api, [15], new_only=True)
    assert corrections.record(SEASON, corrections.rows_of(rep)) == 1
    text = (scratch_log / f"corrections-{SEASON}.jsonl").read_text()
    assert "Planted" not in text and "Chaos" not in text and "Other Team" not in text
    assert sorted(json.loads(text)) == ["at", "event", "in_score", "key", "player_id", "pos", "pts", "slot_id",
                                        "stats", "team_id", "week"]


def test_a_cut_log_line_is_not_a_record(scratch_log):
    f = scratch_log / f"corrections-{SEASON}.jsonl"
    f.write_text('{"key": "15:1:e:42=49"}\n{"key": "15:2:e:4\n')
    assert corrections.recorded(SEASON) == {"15:1:e:42=49"}


# ---- the request ----------------------------------------------------------

class Wire(client.Espn):
    def __init__(self, answer):
        self.creds = {"league_id": 1, "season": SEASON, "espn_s2": "s2", "SWID": "{S}"}
        self.season, self.league_id, self.fresh = SEASON, 1, True
        self.answer, self.sent = answer, []

    def _get(self, url, headers=None, timeout=60, retries=1, net_waits=4):
        self.sent.append((url, headers or {}))
        return self.answer


def test_the_request_is_the_one_of_espns_own_page():
    api = Wire([correction(WR, {42: 49.0}, {42: 54.0})])
    assert len(api.stat_corrections(15)) == 1
    ((url, headers),) = api.sent
    assert url == f"{client.READS}/seasons/{SEASON}/players?view=mStatCorrections"
    assert json.loads(headers["X-Fantasy-Filter"]) == {
        "filterStatCorrectionsForScoringPeriodId": {"value": 15},
        "filterStatsForCurrentSeasonScoringPeriodId": {"value": [15]},
        "filterStatsForSourceIds": {"value": [0]}}                 # flat: under `players` the path returns the whole pool


def test_an_answer_that_is_the_whole_pool_is_an_error_and_not_zero_corrections():
    with pytest.raises(client.EspnError, match="did not apply the stat-correction filter for week 15"):
        Wire([{"id": i} for i in range(client.MAX_CORRECTIONS + 1)]).stat_corrections(15)
    with pytest.raises(client.EspnError, match="did not apply"):
        Wire({"players": []}).stat_corrections(15)
    assert Wire([]).stat_corrections(15) == []
