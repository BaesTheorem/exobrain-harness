"""Fixture tests for fantasy/espncli, the read-only ESPN CLI.

The lineup check's failure mode is a quiet "everything OK", so it gets a
known-bad roster (an OUT starter, a starter on bye, two empty slots, a bench
player out-projecting a starter) and must flag every one. No network: the
fake client serves canned league data and pro-team schedules.
"""

import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "fantasy"))

from espncli import cli, client, value  # noqa: E402

FUTURE = 4_102_444_800_000  # 2100-01-01 in ms: a kickoff that has not happened
PAST = 946_684_800_000      # 2000-01-01: a kickoff that has


def pro_fixture():
    def game(week, home, away, date):
        return {str(week): [{"homeProTeamId": home, "awayProTeamId": away, "date": date}]}
    return {
        12: {"id": 12, "abbrev": "KC", "name": "Kansas City Chiefs", "bye": 5, "games": game(1, 12, 7, FUTURE + 3_600_000)},
        7: {"id": 7, "abbrev": "DEN", "name": "Denver Broncos", "bye": 5, "games": game(1, 12, 7, FUTURE + 3_600_000)},
        8: {"id": 8, "abbrev": "DET", "name": "Detroit Lions", "bye": 6, "games": game(1, 8, 18, FUTURE)},
        18: {"id": 18, "abbrev": "NO", "name": "New Orleans Saints", "bye": 6, "games": game(1, 8, 18, FUTURE)},
        2: {"id": 2, "abbrev": "BUF", "name": "Buffalo Bills", "bye": 1, "games": {}},
        25: {"id": 25, "abbrev": "SF", "name": "San Francisco 49ers", "bye": 9, "games": game(1, 25, 14, PAST)},
        14: {"id": 14, "abbrev": "LAR", "name": "Los Angeles Rams", "bye": 9, "games": game(1, 25, 14, PAST)},
    }


def entry(pid, name, pos_id, team, slot, proj, status="ACTIVE", eligible=None, actual=None):
    stats = [{"seasonId": 2026, "scoringPeriodId": 1, "statSourceId": 1, "statSplitTypeId": 1, "appliedTotal": proj},
             {"seasonId": 2026, "scoringPeriodId": 0, "statSourceId": 1, "statSplitTypeId": 0, "appliedTotal": proj * 17}]
    if actual is not None:
        stats.append({"seasonId": 2026, "scoringPeriodId": 1, "statSourceId": 0, "statSplitTypeId": 1, "appliedTotal": actual})
    default_elig = {1: [0, 20, 21], 2: [2, 23, 20, 21], 3: [4, 23, 20, 21], 4: [6, 23, 20, 21], 5: [17, 20], 16: [16, 20]}
    return {"lineupSlotId": slot, "playerPoolEntry": {"player": {
        "id": pid, "fullName": name, "defaultPositionId": pos_id, "proTeamId": team,
        "injuryStatus": status, "eligibleSlots": eligible or default_elig[pos_id], "stats": stats,
        "ownership": {"percentOwned": 50.0}}}}


def league_fixture():
    mine = [
        entry(1, "Patrick Mahomes", 1, 12, 0, 20.0),
        entry(2, "Out Back", 2, 8, 2, 15.0, status="OUT"),
        entry(3, "Bye Back", 2, 2, 2, 12.0),
        entry(4, "Kansas Receiver", 3, 12, 4, 14.0),
        # second WR slot deliberately empty
        entry(5, "Questionable End", 4, 18, 6, 8.0, status="QUESTIONABLE"),
        entry(6, "Flex Broncos", 3, 7, 23, 9.0),
        entry(7, "Chiefs D/ST", 16, 12, 16, 5.0),
        # kicker slot deliberately empty, and no kicker on the bench
        entry(8, "Bench Lion", 2, 8, 20, 13.0),
        entry(9, "Bench Bronco", 3, 7, 20, 16.0),
        entry(10, "Bench Saint", 2, 18, 20, 3.0),
        entry(11, "Locked Niner", 3, 25, 20, 7.0, actual=21.4),
    ]
    theirs = [entry(21, "Their QB", 1, 7, 0, 18.0), entry(22, "Their RB", 2, 18, 2, 12.0),
              entry(23, "Their WR", 3, 8, 4, 11.0)]
    return {
        "scoringPeriodId": 1,
        "status": {"currentMatchupPeriod": 1, "finalScoringPeriod": 17},
        "settings": {"name": "Test League", "size": 2, "rosterSettings": {"lineupSlotCounts": {
            "0": 1, "2": 2, "4": 2, "6": 1, "16": 1, "17": 1, "20": 7, "21": 1, "23": 1}},
            "scheduleSettings": {"matchupPeriodCount": 14}},
        "teams": [{"id": 12, "name": "Chaos Legion", "abbrev": "LMAO", "owners": ["{S}"], "roster": {"entries": mine}},
                  {"id": 14, "name": "Other Team", "abbrev": "OT", "owners": ["{T}"], "roster": {"entries": theirs}}],
        "members": [{"id": "{S}", "firstName": "Some", "lastName": "Owner"}],
        "schedule": [{"id": 1, "matchupPeriodId": 1, "winner": "UNDECIDED",
                      "home": {"teamId": 12, "totalPoints": 0.0}, "away": {"teamId": 14, "totalPoints": 0.0}}],
    }


class FakeEspn(client.Espn):
    def __init__(self, data=None, pro=None):
        self.creds = {"league_id": 1, "season": 2026, "espn_s2": "x", "SWID": "{S}", "team_id": 12}
        self.season, self.league_id, self.fresh = 2026, 1, True
        self._pro = pro or pro_fixture()
        self._index = []
        self.data = data or league_fixture()
        self.events = []

    def _get(self, url, headers=None, timeout=60, retries=1):
        raise AssertionError(f"tests must not touch the network: {url}")

    def league(self, *views, period=None, filt=None, path=""):
        return self.data

    def public(self, path, **params):
        """The NFL scoreboard. Empty by default: no game is in progress, so
        a player with an actual is done and his points are banked."""
        return {"events": self.events}


def run_json(api, cmd, **kw):
    args = Namespace(json=True, fresh=True, week=1, team=None, **kw)
    cli.COMMANDS[cmd](api, args)


def test_stat_value_needs_the_season_to_tell_dst_rows_apart():
    p = {"stats": [
        {"seasonId": 2025, "scoringPeriodId": 0, "statSourceId": 1, "statSplitTypeId": 0, "appliedTotal": 128.8},
        {"seasonId": 2026, "scoringPeriodId": 0, "statSourceId": 1, "statSplitTypeId": 0, "appliedTotal": 129.1},
        {"seasonId": 2025, "scoringPeriodId": 0, "statSourceId": 0, "statSplitTypeId": 0, "appliedTotal": 173.0},
    ]}
    assert client.season_proj(p, 2026) == 129.1
    assert client.season_proj(p, 2025) == 128.8
    assert client.season_actual(p, 2025) == 173.0
    assert client.season_actual(p, 2026) is None


def test_norm_strips_suffixes_and_punctuation():
    assert client.norm("LeQuint Allen Jr.") == "lequint allen"
    assert client.norm("Ka'imi Fairbairn") == "ka imi fairbairn"
    assert client.norm("Amon-Ra St. Brown") == client.norm("amon ra st brown")


def test_find_players_ranks_exact_then_fantasy_positions():
    api = FakeEspn()
    api._index = [
        {"id": 1, "name": "Josh Allen", "pos": "QB", "team": 2},
        {"id": 2, "name": "Keenan Allen", "pos": "WR", "team": 18},
        {"id": 3, "name": "Brevin Allen", "pos": "", "team": 0},
        {"id": 4, "name": "Josh Allen", "pos": "", "team": 0},  # the linebacker
    ]
    assert api.resolve_one("josh allen")["id"] == 1
    assert api.resolve_one("keenan")["id"] == 2
    with pytest.raises(client.EspnError):
        api.resolve_one("allen")
    assert api.resolve_one("2")["id"] == 2


def test_initials_never_leak_a_name():
    assert client.initials({"firstName": "Some", "lastName": "Owner"}) == "S.O."
    assert client.initials({"displayName": "someone"}) == "S."
    assert client.initials(None) == "?"


def test_variance_rule_sides():
    assert cli.variance_line(3.0).startswith("favorite")
    assert cli.variance_line(-3.0).startswith("underdog")
    assert cli.variance_line(2.9).startswith("coin flip")


def test_opponent_kickoff_and_bye_from_pro_schedule():
    api = FakeEspn()
    assert api.opponent(12, 1) == "DEN"
    assert api.opponent(7, 1) == "@KC"
    assert api.opponent(2, 1) == "BYE"
    assert api.kickoff(2, 1) is None
    assert api.kickoff(8, 1) > cli.now()


def test_lineup_check_flags_every_planted_problem(capsys):
    run_json(FakeEspn(), "check")
    out = json.loads(capsys.readouterr().out)
    kinds = sorted((p["kind"], p["slot"]) for p in out["problems"])
    assert kinds == [("BYE", "RB"), ("EMPTY", "K"), ("EMPTY", "WR"), ("OUT", "RB"), ("QUESTIONABLE", "TE")]
    fixes = {(p["kind"], p["slot"]): p["fix"] for p in out["problems"]}
    assert "Bench Bronco" in fixes[("EMPTY", "WR")]          # best eligible bench WR
    assert "Bench Lion" in fixes[("OUT", "RB")]              # best usable bench RB
    assert "nobody eligible" in fixes[("EMPTY", "K")]        # no kicker anywhere
    assert "no usable bench" in fixes[("QUESTIONABLE", "TE")]
    top = out["nudges"][0]
    assert (top["bench"], top["slot"], top["gain"]) == ("Bench Bronco", "FLEX", 7.0)
    assert out["first_kickoff"]["game"] == "LAR @ SF"        # the earliest game on the slate
    assert out["margin"] == pytest.approx(83.0 - 41.0)
    assert out["rule"].startswith("favorite")


def test_lineup_check_is_clean_on_a_clean_roster(capsys):
    data = league_fixture()
    ok = [entry(1, "QB", 1, 12, 0, 20.0), entry(2, "RB1", 2, 8, 2, 15.0), entry(3, "RB2", 2, 18, 2, 12.0),
          entry(4, "WR1", 3, 12, 4, 14.0), entry(5, "WR2", 3, 7, 4, 13.0), entry(6, "TE", 4, 18, 6, 8.0),
          entry(7, "FLX", 3, 7, 23, 9.0), entry(8, "DST", 16, 12, 16, 5.0), entry(9, "K", 5, 12, 17, 8.0)]
    data["teams"][0]["roster"]["entries"] = ok
    run_json(FakeEspn(data), "check")
    out = json.loads(capsys.readouterr().out)
    assert out["problems"] == [] and out["nudges"] == []


def test_matchup_reads_lineups_and_locked_actuals(capsys):
    run_json(FakeEspn(), "matchup")
    out = json.loads(capsys.readouterr().out)
    assert out["me"]["team"] == "Chaos Legion" and out["opp"]["team"] == "Other Team"
    assert out["me"]["projected"] == 83.0 and out["opp"]["projected"] == 41.0
    locked = next(r for r in out["me"]["rows"] if r["name"] == "Locked Niner")
    assert locked["actual"] == 21.4 and "locked" in locked["kick"]
    unlocked = next(r for r in out["me"]["rows"] if r["name"] == "Patrick Mahomes")
    assert unlocked["actual"] is None


def test_matchup_margin_is_pregame_until_someone_locks(capsys):
    run_json(FakeEspn(), "matchup")
    out = json.loads(capsys.readouterr().out)
    # Locked Niner is on the bench, so no starter has banked points yet.
    assert out["margin_source"] == "pregame" and out["live_margin"] is None
    assert out["margin"] == out["pregame_margin"] == pytest.approx(42.0)


def test_matchup_margin_goes_live_once_a_starter_has_banked_points(capsys):
    data = league_fixture()
    # Their QB already played (team 25 kicked off in the past) and went off.
    data["teams"][1]["roster"]["entries"][0] = entry(21, "Their QB", 1, 25, 0, 18.0, actual=40.8)
    data["schedule"][0]["home"]["totalProjectedPointsLive"] = 83.0
    data["schedule"][0]["away"]["totalProjectedPointsLive"] = 86.4
    run_json(FakeEspn(data), "matchup")
    out = json.loads(capsys.readouterr().out)
    assert out["pregame_margin"] == pytest.approx(42.0)      # the stale read
    assert out["margin_source"] == "live"
    assert out["live_margin"] == out["margin"] == pytest.approx(-3.4)
    # Since 2026-10-15 the rule text reads the side off the win probability,
    # the same number the swap list is built on, not the margin band.
    side = "favorite" if out["win"]["p"] >= 0.6 else "underdog" if out["win"]["p"] <= 0.4 else "close"
    assert out["rule"].startswith(side)


def scoreboard_event(home, away, state, period=None, clock=None):
    """One NFL scoreboard event, the shape `nfl_events` parses."""
    return {"id": "9", "shortName": f"{away} @ {home}", "date": "2026-09-20T23:20Z",
            "status": {"period": period, "displayClock": clock, "type": {"state": state, "shortDetail": "x"}},
            "competitions": [{"competitors": [
                {"homeAway": "home", "team": {"abbreviation": home, "id": "12"}, "score": "10", "records": []},
                {"homeAway": "away", "team": {"abbreviation": away, "id": "7"}, "score": "7", "records": []}],
                "odds": [], "venue": {"fullName": "v", "indoor": False}, "broadcast": "NBC"}]}


def test_clock_remaining_reads_a_game_in_progress():
    assert value.clock_remaining("pre", None, None) == 0.0          # not kicked off
    assert value.clock_remaining("post", 4, "0:00") == 0.0          # final
    assert value.clock_remaining("in", 1, "15:00") == 1.0           # opening kickoff
    assert value.clock_remaining("in", 3, "7:30") == pytest.approx(0.375)
    assert value.clock_remaining("in", 5, "10:00") == value.OT_SHARE


def test_a_starter_mid_game_is_not_banked_at_his_first_quarter_points(capsys):
    # Found live on 2026-09-20: a starter with 2.3 points in the first quarter
    # was banked at 2.3 with sd 0, reading the matchup at 1% with 55 minutes
    # of his game still to play.
    data = league_fixture()
    # Team 25 kicked off in the past, so ESPN is reporting points for him.
    data["teams"][0]["roster"]["entries"][0] = entry(1, "Starting QB", 1, 25, 0, 20.0, actual=2.3)
    api = FakeEspn(data)
    api.events = [scoreboard_event("SF", "LAR", "in", period=1, clock="11:48")]
    run_json(api, "matchup")
    live = json.loads(capsys.readouterr().out)
    left = (3 * 900 + 11 * 60 + 48) / 3600
    assert live["in_progress"]["SF"] == pytest.approx(left, abs=1e-3)

    # Positive control: the same roster with that game final banks him at 2.3,
    # so the difference between the two reads is exactly what the clock buys.
    api2 = FakeEspn(data)
    api2.events = [scoreboard_event("SF", "LAR", "post", period=4, clock="0:00")]
    run_json(api2, "matchup")
    done = json.loads(capsys.readouterr().out)
    assert done["in_progress"] == {}
    assert live["win"]["mu_me"] - done["win"]["mu_me"] == pytest.approx(left * 20.0, abs=0.1)
    assert live["win"]["sd_me"] > done["win"]["sd_me"]
    assert live["win"]["p"] > done["win"]["p"]


def test_implied_totals_from_home_spread(monkeypatch):
    api = FakeEspn()
    event = {"id": "1", "shortName": "NE @ SEA", "date": "2026-09-10T00:20Z",
             "status": {"type": {"state": "pre", "shortDetail": "9/9 - 8:20 PM EDT"}},
             "weather": {"displayValue": "Mostly sunny", "temperature": 74},
             "competitions": [{"competitors": [
                 {"homeAway": "home", "team": {"abbreviation": "SEA", "id": "26"}, "score": "0", "records": []},
                 {"homeAway": "away", "team": {"abbreviation": "NE", "id": "17"}, "score": "0", "records": []}],
                 "odds": [{"details": "SEA -3.5", "overUnder": 44.5, "spread": -3.5}],
                 "venue": {"fullName": "Lumen Field", "indoor": False}, "broadcast": "NBC"}]}
    monkeypatch.setattr(api, "public", lambda path, **kw: {"events": [event]})
    g = cli.nfl_events(api, 1)[0]
    assert (g["implied_home"], g["implied_away"]) == (24.0, 20.5)
    assert g["kickoff"].hour == 19 and g["kickoff"].tzname() == "CDT"


def test_short_status_and_signed():
    assert cli.short_status("ACTIVE") == ""
    assert cli.short_status("INJURY_RESERVE") == "IR"
    assert cli.signed(-0.0) == "+0.0"
    assert cli.signed(None) == "-"


def test_pending_sees_an_incoming_trade_offer():
    """The bug this pins: pending() matched only `teamId == ours`.

    On a pending row `teamId` is the team that PROPOSED it, so every incoming
    offer was invisible and the list came back empty. Empty reads as "nothing
    in flight", which is what the routines and the never-drop-a-player-in-a-
    trade guard act on, so the failure was silent in the direction that loses
    a player. Found live 2026-09-14 with a Kenneth Walker III offer sitting in
    the queue while the command printed nothing.
    """
    from espncli.tx import EspnWriter

    api = FakeEspn()
    incoming = {"id": "in-1", "type": "TRADE_PROPOSAL", "status": "PENDING", "teamId": 1,
                "items": [{"playerId": 100, "fromTeamId": 1, "toTeamId": 12},
                          {"playerId": 200, "fromTeamId": 12, "toTeamId": 1}]}
    outgoing = {"id": "out-1", "type": "TRADE_PROPOSAL", "status": "PENDING", "teamId": 12,
                "items": [{"playerId": 300, "fromTeamId": 12, "toTeamId": 14}]}
    elsewhere = {"id": "other-1", "type": "TRADE_PROPOSAL", "status": "PENDING", "teamId": 3,
                 "items": [{"playerId": 400, "fromTeamId": 3, "toTeamId": 14}]}
    api.data = {"pendingTransactions": [incoming, outgoing, elsewhere]}

    got = EspnWriter(api).pending()
    assert [t["id"] for t in got] == ["in-1", "out-1"], "an offer we did not send is still ours to answer"
    assert [t["direction"] for t in got] == ["in", "out"]


def test_check_reports_win_probability_and_the_opponents_holes(capsys):
    """The opponent side of the matchup is modeled too (2026-09-20): an OUT or
    bye starter on their side is listed. Since 2026-10-15 the win probability
    prices it at their manager's fix rate (one half with no week closed yet),
    between the two ends it also reports: they fix it, or they leave it."""
    data = league_fixture()
    data["teams"][1]["roster"]["entries"] += [entry(24, "Their Out WR", 3, 8, 4, 15.0, status="OUT"),
                                              entry(25, "Their Bench WR", 3, 18, 20, 9.0)]
    run_json(FakeEspn(data), "check")
    out = json.loads(capsys.readouterr().out)
    assert 0 < out["win"]["p"] < 1 and out["win"]["sd_me"] > 0
    # the fixture's opponent fills only some starter slots; since 2026-10-20 the rest read as EMPTY holes
    assert [(p["kind"], p["player"]) for p in out["opp_problems"] if p["kind"] != "EMPTY"] == [("OUT", "Their Out WR")]
    assert all(p["player"] == "(empty)" for p in out["opp_problems"] if p["kind"] == "EMPTY")
    assert out["opp_fix"] == {"fixed": 0, "faced": 0, "rate": 0.5}
    assert out["win_if_opp_fixed"] < out["win"]["p"] < out["win_if_opp_unfixed"], "their zero is our gain"
    # the fill for our OUT RB now carries the win probability it produces
    fix = next(p["fix"] for p in out["problems"] if p["kind"] == "OUT")
    assert "win " in fix and "Bench Lion" in fix


def test_a_rejected_cookie_is_refreshed_once_and_retried(monkeypatch):
    """Rule inventory R163 (2026-10-15): the refresh lives in the client now."""
    import io
    import urllib.error
    import urllib.request

    calls = {"n": 0}

    def fake_urlopen(req, timeout=60):
        calls["n"] += 1
        if calls["n"] == 1:
            raise urllib.error.HTTPError(req.full_url, 401, "no", {}, io.BytesIO(b""))
        assert "espn_s2=NEW" in req.headers.get("Cookie", "")
        return io.BytesIO(b'{"ok": true}')

    api = client.Espn.__new__(client.Espn)
    api.creds = {"espn_s2": "OLD", "SWID": "{S}", "season": 2026, "league_id": 1}
    client.Espn._refreshed = False

    def fake_refresh(self):
        client.Espn._refreshed = True
        self.creds = {**self.creds, "espn_s2": "NEW"}
        return True

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(client.Espn, "_refresh_cookies", fake_refresh)
    url = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/2026"
    assert api._get(url, api._auth()) == {"ok": True}
    assert calls["n"] == 2
    client.Espn._refreshed = False


class _Resp:
    """A urlopen result: a body, headers, and the context-manager protocol."""

    def __init__(self, body: bytes, headers: dict | None = None):
        self._body, self.headers = body, headers or {}

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _bare_client():
    api = client.Espn.__new__(client.Espn)
    api.creds = {"espn_s2": "x", "SWID": "{S}", "season": 2026, "league_id": 1}
    return api


def test_get_asks_for_gzip_and_reads_both_forms(monkeypatch):
    """ESPN compresses only on request (12.2 MB against 1.6 MB on the lineup
    read, 2026-12-26). The request must ask, and the read must take a gzip
    body and a plain body alike, because a proxy can drop the encoding."""
    import gzip
    import urllib.request

    payload = {"teams": [{"id": 12}], "note": "x" * 5000}
    packed = gzip.compress(json.dumps(payload).encode())
    assert len(packed) < 200, "the fixture must be a body that gzip changes"
    seen = []

    def gz(req, timeout=60):
        seen.append(req.get_header("Accept-encoding"))
        return _Resp(packed, {"Content-Encoding": "gzip"})

    api = _bare_client()
    monkeypatch.setattr(urllib.request, "urlopen", gz)
    assert api._get("https://example.invalid/a") == payload
    assert seen == ["gzip"]

    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=60: _Resp(json.dumps(payload).encode(), {"Content-Type": "application/json"}))
    assert api._get("https://example.invalid/a") == payload

    # A plain body that is labelled gzip is a fault, not data: it must not parse.
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=60: _Resp(json.dumps(payload).encode(), {"Content-Encoding": "gzip"}))
    with pytest.raises(client.EspnError, match="cut the response short"):
        api._get("https://example.invalid/a", retries=0)


def test_a_cut_gzip_body_is_retried_then_reported(monkeypatch):
    """The 9 MB injury report was cut mid-body one time in three. Compressed,
    the same cut ends the gzip stream early, and that must take the retry
    path too and never reach the caller as half a document."""
    import gzip
    import urllib.request

    packed = gzip.compress(json.dumps({"injuries": list(range(4000))}).encode())
    calls = {"n": 0}

    def cut_once(req, timeout=60):
        calls["n"] += 1
        return _Resp(packed[: len(packed) // 2] if calls["n"] == 1 else packed, {"Content-Encoding": "gzip"})

    api = _bare_client()
    monkeypatch.setattr(urllib.request, "urlopen", cut_once)
    assert len(api._get("https://example.invalid/injuries")["injuries"]) == 4000
    assert calls["n"] == 2

    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=60: _Resp(packed[: len(packed) // 2], {"Content-Encoding": "gzip"}))
    with pytest.raises(client.EspnError, match="cut the response short"):
        api._get("https://example.invalid/injuries", retries=2)


def test_a_gzip_error_body_is_readable_in_the_message(monkeypatch):
    import gzip
    import io
    import urllib.error
    import urllib.request

    def refuse(req, timeout=60):
        raise urllib.error.HTTPError(req.full_url, 404, "no", {"Content-Encoding": "gzip"},
                                     io.BytesIO(gzip.compress(b'{"messages":["Resource not found."]}')))

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    with pytest.raises(client.EspnError, match="Resource not found"):
        _bare_client()._get("https://example.invalid/missing")


def test_bye_holes_are_last_weeks_starters_whose_team_is_off():
    """The fix rate's raw count (rule inventory R5), shared by league-scan and
    the win probability since 2026-10-15."""
    rows = [{"id": 1, "opp": "BYE", "slotId": 4},       # started last week, left in: a hole, not fixed
            {"id": 2, "opp": "BYE", "slotId": 20},      # started last week, benched: fixed
            {"id": 3, "opp": "BYE", "slotId": 4},       # did not start last week: not counted
            {"id": 4, "opp": "KC", "slotId": 4}]
    assert cli.bye_holes({1, 2, 4}, rows) == (2, 1)
    assert cli.bye_holes(set(), rows) == (0, 0)


def test_playing_proj_ignores_a_zeroed_week_for_a_questionable_player():
    # Walker, week 11 2026: DNP Wednesday, ESPN 0.0 for the week, 164.2 rest
    # of season. The playing half must not be 0, or the cover math benches him.
    walker = {"proj": 0.0, "season_proj": 164.17, "season_actual": 196.4, "bye": 5}
    assert 18 < cli.playing_proj(walker, 11) < 25
    # A live weekly projection is used as it is.
    assert cli.playing_proj({**walker, "proj": 22.0}, 11) == 22.0
    # No role at all stays zero.
    assert cli.playing_proj({"proj": 0.0, "season_proj": 0.0, "bye": 5}, 11) == 0.0


def test_a_row_with_no_line_takes_sleeper_in_the_markets_half(monkeypatch):
    # Week 11 2026: Nix had no line at 2:03 AM and kept ESPN's 20.8 alone,
    # so he out-read Daniels' blend (20.3) and lineup-watch started him.
    monkeypatch.setattr(cli, "sleeper_cached", lambda season, week: {"QB:bonix": 17.9, "RB:kennethwalker": 0.0})
    api = Namespace(season=2026)
    rows = [
        {"name": "Bo Nix", "pos": "QB", "proj": 20.8, "mean": 20.8, "actual": None},
        {"name": "Jayden Daniels", "pos": "QB", "proj": 19.6, "market": 20.5, "mean": 20.3, "actual": None},
        {"name": "Kenneth Walker III", "pos": "RB", "proj": 3.0, "mean": 3.0, "actual": None},
        {"name": "Jaguars D/ST", "pos": "D/ST", "proj": 7.0, "mean": 7.0, "actual": None},
    ]
    assert cli.attach_standin(api, 11, rows) == 1
    nix, daniels, walker, dst = rows
    assert nix["standin"] == 17.9 and nix["mean"] == cli.blend(20.8, 17.9) < daniels["mean"]
    assert daniels["mean"] == 20.3 and "standin" not in daniels   # a real line is never replaced
    assert walker["mean"] == 3.0 and "standin" not in walker      # a Sleeper zero is a status, not points
    assert dst["mean"] == 7.0 and "standin" not in dst            # off the league's scale there


def test_pending_claims_count_only_when_they_process_before_kickoff(monkeypatch):
    # Week 14 2026: Barner (TE) and Sanders (K) sat in the waiver queue for
    # McBride's and Aubrey's byes, and the win model read our TE and K as
    # zeros (37% where the filed claims made it about 61%).
    from datetime import datetime, timedelta  # noqa: PLC0415

    wed = datetime(2026, 12, 9, 2, 0, tzinfo=client.TZ)
    kicks = {1: wed + timedelta(days=4), 2: wed - timedelta(hours=1)}
    api = FakeEspn()
    monkeypatch.setattr(api, "pending_transactions", lambda: [
        {"direction": "out", "type": "WAIVER", "processDate": wed.timestamp() * 1000,
         "items": [{"type": "ADD", "playerId": 1, "toTeamId": 12}, {"type": "DROP", "playerId": 9, "fromTeamId": 12}]},
        {"direction": "out", "type": "WAIVER", "processDate": wed.timestamp() * 1000,
         "items": [{"type": "ADD", "playerId": 2, "toTeamId": 12}, {"type": "DROP", "playerId": 8, "fromTeamId": 12}]},
        {"direction": "in", "type": "TRADE_PROPOSAL", "processDate": 0,
         "items": [{"type": "TRADE", "playerId": 3, "fromTeamId": 14, "toTeamId": 12}]},
    ])
    monkeypatch.setattr(api, "player_cards", lambda ids, period=None: [{"player": {"id": i}} for i in ids])
    monkeypatch.setattr(cli, "entry_row", lambda api, e, week: {
        "id": e["playerPoolEntry"]["player"]["id"], "name": f"P{e['playerPoolEntry']['player']['id']}",
        "slotId": e["lineupSlotId"], "kickoff": kicks.get(e["playerPoolEntry"]["player"]["id"])})
    got = cli.pending_claims(api, 14)
    assert got is not None
    assert [r["id"] for r in got["adds"]] == [1]          # 2 kicks off before the claim runs; the trade is not ours to count
    assert got["adds"][0]["pending"] and got["adds"][0]["slotId"] == client.BENCH
    assert got["drops"] == {8, 9}


def test_pending_claims_unreadable_queue_counts_nothing(monkeypatch):
    api = FakeEspn()

    def boom():
        raise client.EspnError("queue down")
    monkeypatch.setattr(api, "pending_transactions", boom)
    assert cli.pending_claims(api, 14) is None


def test_a_player_who_changed_clubs_keeps_the_points_of_a_week_he_played():
    """entry_row reads the kickoff from the club of today. A player who was
    released after he played has no game on that club, so a week he started
    read as no points: a false zero for his manager and a false bye hole.
    Found 2026-12-29 by the control in research/season_retro.py."""
    api = FakeEspn()
    played = entry(40, "Released Kicker", 5, 0, 17, 8.0, actual=16.0)        # pro team 0: a free agent today
    played["playerPoolEntry"]["player"]["stats"][-1]["stats"] = {"80": 1.0}   # ESPN holds stats: he was in a game
    row = cli.entry_row(api, played, 1)
    assert row["actual"] == 16.0
    assert row["locked"] is True
    assert row["opp"] != "BYE"
    # Control 1: a club with no game and no stat entry is a bye, with no points.
    bye = cli.entry_row(api, entry(41, "Bye Kicker", 5, 2, 17, 8.0), 1)
    assert bye["actual"] is None and bye["opp"] == "BYE" and bye["locked"] is False
    # Control 2: an entry with no stats is ESPN's mark for a player who was not in the game.
    out = cli.entry_row(api, entry(42, "Inactive Kicker", 5, 0, 17, 8.0, actual=0.0), 1)
    assert out["actual"] is None and out["opp"] == "BYE"
    # Control 3: a game that has not started stays unread, whatever the entry holds.
    early = cli.entry_row(api, entry(43, "Early Lion", 2, 8, 2, 12.0), 1)
    assert early["actual"] is None and early["locked"] is False
