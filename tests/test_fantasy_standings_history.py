"""fantasy/standings_history.py: playoff weeks move teams inside their bracket only.

Until 2026-12-24 the script counted playoff games as standings games, and the
week 15 chart put a consolation team above the playoff line. The league here
has 13 teams, six title places and a 14-week regular season. The week 15
results and the week 16 pairings copy what ESPN built, by seed.
"""

import importlib.machinery
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest
from conftest import REPO, load_script

sh = load_script("fantasy/standings_history.py")
_loader = importlib.machinery.SourceFileLoader("standings_post", str(REPO / "fantasy" / "bin" / "standings-post"))
_spec = importlib.util.spec_from_loader("standings_post", _loader)
assert _spec
sp = importlib.util.module_from_spec(_spec)
_loader.exec_module(sp)
SEEDS = list(range(1, 14))
WEEK15 = [(4, 5), (3, 6), (7, 8), (9, 10), (11, 12)]  # every better seed won


def test_ladder_order_gives_espns_next_pairings():
    p = sh.play_round(SEEDS, WEEK15, 6, final=False)
    assert p[:6] == [1, 2, 3, 4, 5, 6]
    assert [set(p[6:8]), set(p[8:10]), set(p[10:12]), p[12]] == [{7, 9}, {8, 11}, {10, 13}, 12]


def test_upsets_put_the_finalists_on_top():
    p = sh.play_round(SEEDS, [(5, 4), (6, 3)], 6, final=False)
    assert p[:6] == [1, 2, 6, 5, 4, 3]
    p = sh.play_round(p, [(5, 1), (2, 6)], 6, final=False)
    assert set(p[:2]) == {5, 2}
    assert sh.play_round(p, [(2, 5)], 6, final=True)[:2] == [2, 5]


def test_last_week_moves_only_the_pairs():
    assert sh.play_round(SEEDS, [(8, 7)], 6, final=True)[6:] == [8, 7, 9, 10, 11, 12, 13]


def league(playoff_games):
    ids = [sh.MY_TEAM_ID] + [i for i in range(1, 14) if i != sh.MY_TEAM_ID]
    side = lambda s, pts: {"teamId": ids[s - 1], "totalPoints": pts}  # noqa: E731 - local shorthand
    # Each regular week: better seeds win, and seed s always scores 200 - s.
    sched = [{"matchupPeriodId": w, "winner": "HOME", "home": side(s, 200 - s), "away": side(14 - s, 186 + s)}
             for w in range(1, 15) for s in range(1, 7)]
    sched += [{"matchupPeriodId": w, "winner": "HOME", "home": side(a, 100), "away": side(b, 90)}
              for w, games in playoff_games.items() for a, b in games]
    return {"teams": [{"id": i, "name": f"T{ids.index(i) + 1}"} for i in ids], "schedule": sched,
            "settings": {"name": "L", "scheduleSettings": {"matchupPeriodCount": 14, "playoffTeamCount": 6}}}


def test_playoff_games_do_not_change_records():
    before = sh.history(league({}))["weeks"][-1]["table"]
    after = sh.history(league({15: WEEK15}))["weeks"][-1]
    assert after["playoff"]
    key = lambda t: {r["team"]: (r["record"], r["pf"]) for r in t}  # noqa: E731 - local shorthand
    assert key(before) == key(after["table"])
    assert {r["team"] for r in before[:6]} == {r["team"] for r in after["table"][:6]}


def test_captions_through_the_playoffs():
    h = sh.history(league({15: WEEK15}))
    seeds = [r["team"] for r in h["weeks"][13]["table"]]
    text = sp.caption(h)
    assert f"Semifinals: {seeds[0]} vs {seeds[3]}, {seeds[1]} vs {seeds[2]}." in text
    assert f"this week: {seeds[4]}, {seeds[5]}." in text


LOGIN = "espn: ESPN rejected the cookies (auth expired), and one `ff refresh` did not fix it. Log into espn.com in Chrome."


def test_the_league_comes_from_the_client_that_refreshes_the_login(monkeypatch):
    asked = []

    def espn(cmd, **_kwargs):
        asked.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"teams": []}), "")
    monkeypatch.setattr(sh.subprocess, "run", espn)
    assert sh.load_league() == {"teams": []}
    assert Path(asked[0][1]) == REPO / "fantasy" / "bin" / "espn" and asked[0][2] == "raw"

    monkeypatch.setattr(sh.subprocess, "run", lambda cmd, **_kwargs: subprocess.CompletedProcess(cmd, 1, "", LOGIN + "\n"))
    with pytest.raises(SystemExit, match="Log into espn.com"):
        sh.load_league()


def test_the_third_failed_run_sends_one_alert_with_espns_words(monkeypatch, tmp_path):
    def fail(_html):
        raise subprocess.CalledProcessError(1, ["standings_history.py"], stderr=LOGIN)
    alerts: list[str] = []
    monkeypatch.setattr(sp, "OUT", tmp_path)
    monkeypatch.setattr(sp, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(sp, "history", fail)
    monkeypatch.setattr(sp, "notify", alerts.append)
    monkeypatch.setattr(sp.sys, "argv", ["standings-post"])
    assert [sp.main() for _ in range(3)] == [0, 0, 0]
    assert len(alerts) == 1 and "Log into espn.com in Chrome" in alerts[0]
