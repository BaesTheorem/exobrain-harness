"""Tests for fantasy/forecast.py, the weekly prediction-and-review loop.

The load-bearing checks are the ones whose failure mode is a quiet pass: a
forecast whose 50% interval is not inside its 90% cannot be filed; a forecast
missing a rostered player cannot be filed; and the scorer must place an actual
below, inside the 50, inside the 90, or above with no gaps. The standings
order must match ESPN's (win percentage, then points for) or every rank
forecast settles against the wrong number. From 2026-12-14 the win
probability is the lineup model's: a forecast that states another number
cannot be filed, and the filed number is the dossier's. No network anywhere
here.
"""

import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from conftest import load_script

fc = load_script("fantasy/forecast.py")


def test_keys_merge_sources_by_name_and_position():
    assert fc.key_for("Ja'Marr Chase", "WR") == fc.key_for("JaMarr Chase", "WR")
    assert fc.key_for("Chris Godwin Jr.", "WR") == fc.key_for("Chris Godwin", "WR")
    assert fc.key_for("Kansas City Chiefs", "D/ST") == fc.key_for("", "D/ST", dst_nick="chiefs")
    assert fc.key_for("Josh Allen", "QB") != fc.key_for("Josh Allen", "WR")


class _Page:
    headers = {"Content-Encoding": ""}

    def __init__(self, body: bytes):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _refused():
    import urllib.error
    from email.message import Message
    return urllib.error.HTTPError("u", 403, "Forbidden", Message(), None)


def test_fetch_waits_before_it_tries_a_refused_page_again(monkeypatch):
    import urllib.error
    answers = [_refused(), urllib.error.URLError("reset"), _Page(b"<html>ok</html>")]
    waits = []

    def urlopen(req, timeout=30):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    monkeypatch.setattr(fc.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(fc.time, "sleep", waits.append)
    assert fc.fetch("https://example.invalid/page") == "<html>ok</html>"
    assert waits == [fc.RETRY_WAIT, 2 * fc.RETRY_WAIT]          # no wait before the first try, a longer one each time


def test_fetch_reports_a_page_that_stays_refused(monkeypatch):
    def urlopen(req, timeout=30):
        raise _refused()

    monkeypatch.setattr(fc.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(fc.time, "sleep", lambda _s: None)
    with pytest.raises(RuntimeError, match="could not fetch https://example.invalid/page: HTTP Error 403"):
        fc.fetch("https://example.invalid/page")


def test_a_source_with_no_rows_is_a_failed_source(monkeypatch, capsys):
    """An empty table and an exception are the same to the dossier: the source did not answer."""
    def dead(*_a):
        raise OSError("timed out")
    monkeypatch.setattr(fc, "sleeper_proj", lambda season, week: {"QB:a": 21.5})
    monkeypatch.setattr(fc, "cbs_proj", lambda season, week: {})         # the page had no row for the week
    got, failed = fc.pull_sources(2026, 16)
    assert (sorted(got), failed) == (["sleeper"], ["cbs"])
    assert "source cbs gave no rows" in capsys.readouterr().err
    monkeypatch.setattr(fc, "sleeper_proj", dead)
    monkeypatch.setattr(fc, "cbs_proj", lambda season, week: {"QB:a": 19.0})
    got, failed = fc.pull_sources(2026, 16)
    assert (sorted(got), failed) == (["cbs"], ["sleeper"])
    assert "source sleeper failed: timed out" in capsys.readouterr().err


def test_the_source_ranking_marks_a_retired_source():
    settled = [{"settled": {"source_error": {"espn": {"mae": 5.0, "n": 10}, "fantasypros": {"mae": 4.0, "n": 3}}}},
               {"settled": {"source_error": {"espn": {"mae": 7.0, "n": 10}}}}, {"settled": {}}]
    assert fc.source_error_line(settled) == "fantasypros 4.00 (n=3, retired), espn 6.00 (n=20)"
    assert fc.source_error_line([{"settled": {}}]) is None


def test_the_retired_sources_are_not_pulled():
    """Retired 2026-12-27. FantasyPros gave 10 rows for each position, then none. FFToday had no rows
    on a Tuesday. The dossier called both ok."""
    assert not hasattr(fc, "fantasypros_proj") and not hasattr(fc, "fftoday_proj")
    assert set(fc.RETIRED) == {"fantasypros", "fftoday"} and not set(fc.RETIRED) & set(fc.ANCHORS)


def test_rank_teams_is_win_pct_then_points_for():
    teams = [
        {"team": "a", "w": 1, "l": 1, "pf": 300.0},
        {"team": "b", "w": 2, "l": 0, "pf": 200.0},
        {"team": "c", "w": 1, "l": 0, "pf": 100.0},   # idle once: 1.000 pct, low PF
        {"team": "d", "w": 2, "l": 0, "pf": 250.0},
    ]
    assert [t["team"] for t in fc.rank_teams(teams)] == ["d", "b", "c", "a"]


def test_place_covers_the_whole_line():
    p50, p90 = [10.0, 14.0], [6.0, 20.0]
    assert fc.place(12.0, p50, p90) == "in50"
    assert fc.place(10.0, p50, p90) == "in50"
    assert fc.place(7.0, p50, p90) == "in90"
    assert fc.place(20.0, p50, p90) == "in90"
    assert fc.place(5.9, p50, p90) == "below"
    assert fc.place(25.0, p50, p90) == "above"


def test_interval_ok_requires_nesting():
    assert fc.interval_ok([10, 14], [6, 20])
    assert fc.interval_ok([10, 10], [6, 20])          # a point 50 inside a real 90 is allowed
    assert not fc.interval_ok([5, 14], [6, 20])       # 50 pokes out below
    assert not fc.interval_ok([10, 21], [6, 20])      # 50 pokes out above
    assert not fc.interval_ok([14, 10], [6, 20])      # reversed
    assert not fc.interval_ok([10, 10], [10, 10])     # cannot fail, so not a prediction
    assert not fc.interval_ok([10], [6, 20])


def good_forecast():
    return {
        "week": 2,
        "players": [
            {"name": "Ja'Marr Chase", "p50": [14, 24], "p90": [6, 34], "median": 18.5, "why": "volume"},
            {"name": "Rams D/ST", "p50": [3, 9], "p90": [-2, 16], "median": 6, "why": "streamer"},
        ],
        "team_total": {"p50": [112, 136], "p90": [95, 155], "median": 124, "why": "sum"},
        "opp_total": {"p50": [98, 122], "p90": [80, 142], "median": 110, "why": "sum"},
        "standing": {"median": 1, "p50": [1, 2], "p90": [1, 4], "p_first": 0.5, "p_top2": 0.75, "why": "PF lead"},
    }


ROSTER = ["Ja'Marr Chase", "Rams D/ST"]
MODEL_P = 0.7       # the dossier's computed win probability in these tests


def test_validate_accepts_a_complete_forecast():
    assert fc.validate_forecast(good_forecast(), ROSTER, MODEL_P) == []


def test_validate_rejects_missing_player_and_bad_nesting():
    f = good_forecast()
    f["players"].pop()                                  # Rams missing
    f["players"][0]["p90"] = [8, 34]
    f["players"][0]["p50"] = [7, 24]                    # the 50 pokes below the 90
    joined = "\n".join(fc.validate_forecast(f, ROSTER, MODEL_P))
    assert "without a forecast" in joined
    assert "intervals must satisfy" in joined


def test_validate_rejects_a_player_not_on_the_roster_and_no_why():
    f = good_forecast()
    f["players"][0]["name"] = "Puka Nacua"
    f["players"][1]["why"] = ""
    errs = fc.validate_forecast(f, ROSTER, MODEL_P)
    assert any("not on the roster" in e for e in errs)
    assert any("needs a 'why'" in e for e in errs)


# ---- the win probability is computed, never stated --------------------------

def test_a_stated_win_probability_that_differs_from_the_model_is_refused():
    for stated in (0.62, 0.71, 0.5, 1.0, "high", True):
        f = {**good_forecast(), "win_prob": stated}
        errs = fc.validate_forecast(f, ROSTER, MODEL_P)
        assert len(errs) == 1 and "win_prob is computed, not stated" in errs[0], stated


def test_a_stated_win_probability_that_repeats_the_model_is_not_an_override():
    # the dossier prints three places and a forecast can echo two of them
    assert fc.validate_forecast({**good_forecast(), "win_prob": 0.70}, ROSTER, 0.704) == []
    assert fc.validate_forecast({**good_forecast(), "win_prob": 0.704}, ROSTER, 0.704) == []
    assert fc.validate_forecast({**good_forecast(), "win_prob": 0.69}, ROSTER, 0.704) != []
    assert fc.validate_forecast({**good_forecast(), "win_prob": None}, ROSTER, 0.704) == []


def test_a_dossier_without_a_model_cannot_be_filed_against():
    errs = fc.validate_forecast(good_forecast(), ROSTER)
    assert len(errs) == 1 and "no computed win probability" in errs[0]
    # and a stated number does not stand in for the missing model
    errs = fc.validate_forecast({**good_forecast(), "win_prob": 0.6}, ROSTER, None)
    assert len(errs) == 1 and "no computed win probability" in errs[0]


def test_held_keeps_a_probability_off_zero_and_one():
    assert fc.held(1.0) == 0.999 and fc.held(0.0) == 0.001
    assert fc.held(0.6234) == 0.623
    assert fc.held(0.9996) == 0.999


def test_model_block_reads_the_kickoff_view_and_is_none_without_a_model():
    mv = {"win": {"p": 0.58, "view": "kickoff", "mu_me": 121.4, "sd_me": 24.0, "mu_opp": 116.2, "sd_opp": 25.5,
                  "sd_diff": 33.9}, "win_set": {"p": 0.71}, "win_if_opp_unfixed": 0.74, "win_if_opp_fixed": 0.55,
          "horizon": {"hour": 18.0, "k_hole": 0.868, "k_up": 0.576, "team_weeks": 144}}
    m = fc.model_block(mv)
    assert m is not None
    assert (m["win_prob"], m["view"], m["as_set"]) == (0.58, "kickoff", 0.71)
    assert (m["our_total"], m["opp_total"], m["margin_sd"]) == (121.4, 116.2, 33.9)
    assert (m["if_opp_unfixed"], m["if_opp_fixed"]) == (0.74, 0.55)
    assert m["horizon"]["k_hole"] == 0.868
    assert fc.model_block({}) is None and fc.model_block({"win": {}}) is None
    # without a capture table the headline is the lineups as set, and the block says so
    assert fc.model_block({"win": {"p": 0.6}})["view"] == "as set"
    assert m["error"] is None
    # a fault in the kickoff view (`horizon_error` from cli.kickoff_or_error) is named in the block
    bad = fc.model_block({"win": {"p": 0.71}, "win_set": {"p": 0.71}, "horizon_error": "KeyError: 'slotId'"})
    assert (bad["view"], bad["error"], bad["horizon"]) == ("as set", "KeyError: 'slotId'", None)


def dossier(model: dict | None = None) -> dict:
    return {
        "me": [{"name": "Ja'Marr Chase", "id": 1, "pos": "WR", "slot": "WR", "consensus": 17.4, "proj": {"espn": 19.0}},
               {"name": "Rams D/ST", "id": 2, "pos": "D/ST", "slot": "D/ST", "consensus": 6.1, "proj": {"espn": 6.5}}],
        "model": model, "built": "2026-12-15T18:00-06:00", "team_id": 12, "team": "Us", "opponent": "Them",
        "opponent_id": 7, "baseline": {"win_prob": 0.66}, "sources_ok": ["espn"], "sources_failed": [],
        "market_lines": {}, "standings": [],
    }


def test_record_files_the_models_number_and_marks_its_source(tmp_path, monkeypatch):
    monkeypatch.setattr(fc, "FORECASTS", tmp_path)
    api = SimpleNamespace(season=2026)
    model = {"win_prob": 0.5837, "view": "kickoff", "our_total": 121.4, "our_sd": 24.0, "opp_total": 116.2, "opp_sd": 25.5}
    rec = json.loads(fc.record(api, good_forecast(), dossier(model)).read_text())
    assert rec["forecast"]["win_prob"] == 0.584
    assert rec["win_prob_source"] == "model"
    assert rec["model"]["our_total"] == 121.4 and rec["model"]["built"] == "2026-12-15T18:00-06:00"
    # a sure thing in the model is still filed as a probability
    rec = json.loads(fc.record(api, good_forecast(), dossier({**model, "win_prob": 1.0})).read_text())
    assert rec["forecast"]["win_prob"] == 0.999
    # a forecast that repeats the model to two places is accepted, and the model's own number is what is filed
    rec = json.loads(fc.record(api, {**good_forecast(), "win_prob": 0.58}, dossier(model)).read_text())
    assert rec["forecast"]["win_prob"] == 0.584


def test_record_files_a_number_for_the_lineups_as_set_under_its_own_source(tmp_path, monkeypatch):
    monkeypatch.setattr(fc, "FORECASTS", tmp_path)
    api = SimpleNamespace(season=2026)
    model = {"win_prob": 0.71, "view": "as set", "error": "KeyError: 'slotId'", "our_total": 124.0, "our_sd": 24.0,
             "opp_total": 109.0, "opp_sd": 25.5}
    rec = json.loads(fc.record(api, good_forecast(), dossier(model)).read_text())
    assert rec["win_prob_source"] == "model-as-set" and rec["forecast"]["win_prob"] == 0.71
    assert rec["model"]["error"] == "KeyError: 'slotId'"
    # it is computed all the same: a stated number is refused
    with pytest.raises(SystemExit):
        fc.record(api, {**good_forecast(), "win_prob": 0.6}, dossier(model))


def test_record_refuses_a_hand_override_and_a_dossier_without_a_model(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(fc, "FORECASTS", tmp_path)
    api = SimpleNamespace(season=2026)
    with pytest.raises(SystemExit):
        fc.record(api, {**good_forecast(), "win_prob": 0.62}, dossier({"win_prob": 0.5}))
    assert "win_prob is computed, not stated" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        fc.record(api, good_forecast(), dossier(None))
    assert "no computed win probability" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []       # nothing was filed


class SettleApi:
    season = 2026

    def league(self, *views, period=None):
        return {"status": {"latestScoringPeriod": 17}}


def settle(tmp_path, monkeypatch, rec, us=130.2, them=99.1):
    path = tmp_path / "2026-w16.json"
    path.write_text(json.dumps(rec))
    mv = {"me": {"rows": [{"id": 1, "actual": 21.0}, {"id": 2, "actual": 4.0}], "espn_total": us, "actual": us},
          "opp": {"rows": [], "espn_total": them, "actual": them}}
    monkeypatch.setattr(fc, "matchup_view", lambda api, week, data, my_id: mv)
    monkeypatch.setattr(fc, "standings_now", lambda data: [{"team_id": 12}, {"team_id": 7}])
    monkeypatch.setattr(fc, "settle_market", lambda rec: {})
    return fc.settle_week(SettleApi(), path)["settled"]


def filed(model=None, source=None):
    f = {**good_forecast(), "week": 16, "win_prob": 0.584}
    f["players"][0].update(id=1, pos="WR", slot="WR", sources={})
    f["players"][1].update(id=2, pos="D/ST", slot="D/ST", sources={})
    rec = {"season": 2026, "week": 16, "team_id": 12, "opponent_id": 7, "opponent": "Them", "forecast": f,
           "baseline": {"players": {}, "team_total": {"q05": 90, "q25": 106, "q50": 120, "q75": 137, "q95": 150},
                        "opp_total": None, "win_prob": 0.66, "rank": {"q05": 1, "q25": 1, "q75": 3, "q95": 4},
                        "p_first": 0.6, "p_top2": 0.7},
           "settled": None}
    if model:
        rec["model"] = model
    if source:
        rec["win_prob_source"] = source
    return rec


def test_settle_scores_the_models_totals_and_the_drift(tmp_path, monkeypatch):
    oddslog = pytest.importorskip("espncli.oddslog")
    monkeypatch.setattr(oddslog, "LOG", tmp_path)
    (tmp_path / "odds-2026.jsonl").write_text("".join(json.dumps(r) + "\n" for r in (
        {"at": "2026-12-22T18:00-06:00", "week": 16, "opp": 7, "p": 0.584, "p_set": 0.7, "locked": 0},
        {"at": "2026-12-24T19:00-06:00", "week": 16, "opp": 7, "p": 0.55, "p_set": 0.56, "locked": 0})))
    model = {"win_prob": 0.584, "our_total": 121.4, "our_sd": 24.0, "opp_total": 116.2, "opp_sd": 25.5}
    s = settle(tmp_path, monkeypatch, filed(model, "model"), us=130.2, them=95.0)
    assert s["result"]["win_prob_source"] == "model" and s["result"]["won"] is True
    assert s["result"]["mist_brier"] == round((0.584 - 1) ** 2, 4)
    # the model's bands: ours 121.4 +/- 16.2 holds 130.2; theirs 116.2 +/- 17.2 does not hold 95.0, its 90 band does
    assert s["team_total"]["model"]["where"] == "in50" and s["team_total"]["model"]["error"] == 8.8
    assert s["opp_total"]["model"]["where"] == "in90" and s["opp_total"]["model"]["error"] == -21.2
    assert s["horizon"]["filed"] == 0.584 and s["horizon"]["at_lock"] == 0.55 and s["horizon"]["change"] == -0.034
    assert s["horizon"]["days"] == {"Tue": 0.584, "Thu": 0.55}
    assert fc.horizon_summary([{"settled": s}])["n"] == 1


def test_settle_reads_a_week_filed_before_the_change_as_judgment(tmp_path, monkeypatch):
    oddslog = pytest.importorskip("espncli.oddslog")
    monkeypatch.setattr(oddslog, "LOG", tmp_path)                    # no odds log for that week
    s = settle(tmp_path, monkeypatch, filed(), us=93.2, them=109.3)
    assert s["result"]["win_prob_source"] == "judgment" and s["result"]["won"] is False
    assert "model" not in s["team_total"] and "model" not in s["opp_total"]
    assert s["horizon"] is None
    assert fc.win_by_source([{"settled": s}]) == {"judgment": {"n": 1, "brier": round(0.584 ** 2, 4)}}
    assert fc.horizon_summary([{"settled": s}]) == {"n": 0}


def test_model_intervals_are_the_bands_of_a_normal():
    p50, p90, med = fc.model_intervals(120.0, 20.0)
    assert med == 120.0
    assert p50 == [106.5, 133.5] and p90 == [87.1, 152.9]
    assert fc.interval_ok(p50, p90)
    assert fc.model_intervals(None, 20.0) is None and fc.model_intervals(120.0, 0) is None


def _settled(source, p, won, horizon=None):
    return {"settled": {"result": {"win_prob_source": source, "mist_brier": round((p - won) ** 2, 4), "won": bool(won)},
                        "horizon": horizon}}


def test_a_settled_week_says_how_its_win_probability_came_to_be(tmp_path, monkeypatch, capsys):
    oddslog = pytest.importorskip("espncli.oddslog")
    monkeypatch.setattr(oddslog, "LOG", tmp_path)
    model = {"win_prob": 0.584, "our_total": 121.4, "our_sd": 24.0, "opp_total": 116.2, "opp_sd": 25.5}
    for source, said in (("model", "(computed, Brier"), ("model-as-set", "(computed for the lineups as set, Brier"),
                         (None, "(judged, Brier")):
        rec = {**filed(model if source else None, source), "team": "Us"}
        rec["settled"] = settle(tmp_path, monkeypatch, rec)
        fc.render_settled(rec)
        assert said in capsys.readouterr().out, source


def test_win_by_source_keeps_the_two_forecasters_apart():
    recs = [_settled("judgment", 0.62, 0), _settled("judgment", 0.8, 1), _settled("model", 0.55, 1)]
    recs[0]["settled"]["result"].pop("win_prob_source")      # a file from before the change has no source
    by = fc.win_by_source(recs)
    assert by["judgment"] == {"n": 2, "brier": round((0.62 ** 2 + 0.2 ** 2) / 2, 4)}
    assert by["model"] == {"n": 1, "brier": round(0.45 ** 2, 4)}
    # a week filed from the lineups as set is a third forecaster, and it stays out of the kickoff view's score
    by = fc.win_by_source([*recs, _settled("model-as-set", 0.71, 0)])
    assert by["model"] == {"n": 1, "brier": round(0.45 ** 2, 4)}
    assert by["model-as-set"] == {"n": 1, "brier": round(0.71 ** 2, 4)}


def test_horizon_summary_is_the_drift_test():
    assert fc.horizon_summary([_settled("judgment", 0.62, 0)]) == {"n": 0}
    a = {"filed": 0.60, "at_lock": 0.50, "change": -0.10, "days": {"Tue": 0.60, "Sat": 0.52}}
    b = {"filed": 0.40, "at_lock": 0.50, "change": 0.10, "days": {"Tue": 0.40}}
    hs = fc.horizon_summary([_settled("model", 0.60, 1, a), _settled("model", 0.40, 0, b), _settled("judgment", 0.7, 1)])
    assert hs["n"] == 2                       # the week without an odds log is not in the test
    assert hs["mean_change"] == 0.0 and hs["mean_abs_change"] == 0.1 and hs["se"] == pytest.approx(0.071, abs=0.001)
    assert hs["brier_filed"] == 0.16 and hs["brier_at_lock"] == 0.25
    assert hs["brier_by_day"] == {"Tue": {"n": 2, "brier": 0.16}, "Sat": {"n": 1, "brier": round(0.48 ** 2, 4)}}
    # a forecast that falls every week shows as a mean change below zero
    falls = [_settled("model", 0.62, 0, {"filed": 0.62, "at_lock": 0.50, "change": -0.12, "days": {}})] * 3
    assert fc.horizon_summary(falls)["mean_change"] == -0.12


def test_horizon_block_reads_the_week_before_its_first_lock(tmp_path, monkeypatch):
    oddslog = pytest.importorskip("espncli.oddslog")
    log = tmp_path / "odds-2026.jsonl"
    monkeypatch.setattr(oddslog, "LOG", tmp_path)

    def line(at, p, locked=0, week=16, opp=7, p_set=None):
        return json.dumps({"at": at, "week": week, "opp": opp, "p": p, "p_set": p_set, "locked": locked, "starters": 18})

    log.write_text("\n".join([
        line("2026-12-22T18:00-06:00", 0.61, p_set=0.72),          # Tuesday
        line("2026-12-23T09:00-06:00", 0.60),                      # Wednesday, then again later that day
        line("2026-12-23T21:00-06:00", 0.58, p_set=0.66),
        line("2026-12-22T18:00-06:00", 0.10, week=15),             # another week
        line("2026-12-23T18:00-06:00", 0.20, opp=3),               # another rival
        '{"at": "2026-12-24T12:00-06:00", "week": 16, "opp": 7, "p": 0.5',   # a torn line
        line("2026-12-24T19:30-06:00", 0.55, p_set=0.57),          # Thursday, before the lock
        line("2026-12-24T20:00-06:00", 0.71, locked=2),            # after the first lock: not a forecast any more
    ]) + "\n")
    hz = fc.horizon_block(2026, 16, 7, 0.61)
    assert hz is not None
    assert hz["filed"] == 0.61 and hz["at_lock"] == 0.55 and hz["change"] == -0.06
    assert hz["at_lock_time"] == "2026-12-24T19:30-06:00" and hz["as_set_at_lock"] == 0.57
    assert hz["days"] == {"Tue": 0.61, "Wed": 0.58, "Thu": 0.55}
    assert hz["days_as_set"] == {"Tue": 0.72, "Wed": 0.66, "Thu": 0.57}
    assert fc.horizon_block(2026, 14, 7, 0.62) is None            # a week with no log has no drift number
    assert datetime.fromisoformat(hz["at_lock_time"]).weekday() == 3


def test_score_interval_reports_error_against_the_median():
    sc = fc.score_interval(21.0, [14, 24], [6, 34], 18.5)
    assert sc["where"] == "in50" and sc["in50"] and sc["in90"]
    assert sc["error"] == 2.5
    assert sc["width50"] == 10.0 and sc["width90"] == 28.0


def test_coverage_counts_both_forecasters():
    settled = {"settled": {
        "players": [
            {"name": "a", "mist": fc.score_interval(10, [8, 12], [5, 15], 10), "baseline": fc.score_interval(10, [12, 14], [11, 15], 13)},
            {"name": "b", "mist": fc.score_interval(20, [8, 12], [5, 15], 10)},
            {"name": "gone", "unsettled": "dropped"},
        ],
        "team_total": {"mist": fc.score_interval(120, [110, 130], [100, 140], 120), "baseline": fc.score_interval(120, [100, 110], [95, 125], 105)},
        "opp_total": {"mist": fc.score_interval(100, [110, 130], [100, 140], 120), "baseline": None},
    }}
    c = fc.coverage([settled])
    assert c["mist"]["n"] == 4
    assert c["mist"]["cov50"] == 0.5          # a and team_total inside the 50
    assert c["mist"]["cov90"] == 0.75         # plus opp_total on the 90 edge; b is above
    assert c["baseline"]["n"] == 2
    assert c["baseline"]["cov50"] == 0.0
    assert c["baseline"]["cov90"] == 0.5


def test_quantiles_are_monotone_and_prior_has_mean_one():
    q = fc.quantiles([float(x) for x in range(1, 101)])
    assert q["q05"] <= q["q25"] <= q["q50"] <= q["q75"] <= q["q95"]
    xs = fc.prior_samples("WR", n=4000)
    assert 0.9 < sum(xs) / len(xs) < 1.1
    assert fc.ratio_samples("WR", {"WR": [1.0] * 10}) is not None   # too few samples -> prior, not the 10
    assert len(fc.ratio_samples("WR", {"WR": [1.0] * 10})) > 10


# ---- the playbook rewrite -------------------------------------------------

from datetime import date  # noqa: E402

START = date(2026, 9, 8)   # the Tuesday that opened week 1 in 2026

LOG = """---
updated: 2026-09-01
---
# Playbook

## Season operations

Some prose that must survive untouched.

## Season log

- **2026-09-17 (chat).** Newest entry.
  Continuation line.

  > [!alex] correction
  > Alex wrote this and it must stay attached.

- **2026-09-14 (final, 10:16 PM).** Week 1 final.
- **2026-09-07 (draft night).** Preseason entry.
- **2026-08-16.** Oldest.

## Open questions

- one
"""


def test_week_of_and_labels():
    assert fc.week_of(date(2026, 9, 7), START) == 0
    assert fc.week_of(date(2026, 9, 8), START) == 1
    assert fc.week_of(date(2026, 9, 14), START) == 1
    assert fc.week_of(date(2026, 9, 15), START) == 2
    assert fc.week_label(2, START) == "Week 2 (Sep 15 to Sep 21)"
    assert fc.week_label(0, START).startswith("Preseason (through Sep 7)")


def test_rebuild_groups_by_week_and_keeps_every_bullet_and_callout():
    out = fc.rebuild_log(LOG, [], START)
    assert out.count("- **2026-") == 4
    assert "> Alex wrote this and it must stay attached." in out
    assert "Some prose that must survive untouched." in out
    assert "## Open questions\n\n- one" in out
    heads = [ln for ln in out.splitlines() if ln.startswith("### ")]
    assert heads == ["### Week 2 (Sep 15 to Sep 21)", "### Week 1 (Sep 8 to Sep 14)", "### Preseason (through Sep 7)"]
    # newest week first, and inside a week the newest bullet first
    assert out.index("2026-09-17") < out.index("2026-09-14") < out.index("2026-09-07") < out.index("2026-08-16")
    # the preseason header sits above both preseason bullets
    assert out.index("### Preseason") < out.index("2026-09-07")


def test_rebuild_is_idempotent_and_places_forecast_blocks():
    rec = {
        "season": 2026, "week": 2, "issued": "2026-09-17T15:10:00-05:00", "opponent": "Team B",
        "forecast": {**good_forecast(), "win_prob": 0.7, "method": "anchored on the pack"},
        "baseline": {"team_total": {"q25": 106.0, "q75": 137.0}, "opp_total": {"q25": 87.0, "q75": 117.0},
                     "win_prob": 0.736, "rank": {"q25": 1, "q75": 3}, "p_first": 0.615, "p_top2": 0.716},
        "settled": None,
    }
    for p in rec["forecast"]["players"]:
        p["slot"], p["consensus"], p["espn"] = "WR", 17.4, 19.0
    once = fc.rebuild_log(LOG, [rec], START)
    twice = fc.rebuild_log(once, [rec], START)
    assert once == twice
    assert once.count("<!-- forecast:2026-w02 -->") == 1 and once.count("<!-- /forecast:2026-w02 -->") == 1
    assert once.count("#### Review: pending, settles Tuesday 2026-09-22") == 1
    # the block sits under the week 2 header and above week 2's bullets
    assert once.index("### Week 2") < once.index("<!-- forecast:2026-w02 -->") < once.index("- **2026-09-17")
    assert "| WR | Ja'Marr Chase | 18.5 | 14 to 24 | 6 to 34 | 17.4 | 19 |" in once
    # a review note renders inside the review block once settled text exists or not
    rec["review_note"] = "Judgment: Watson's miss was variance."
    rec["settled"] = {
        "settled_at": "2026-09-22T18:05:00-05:00",
        "result": {"won": True, "us": 130.2, "them": 99.1, "mist_brier": 0.09, "baseline_brier": 0.07},
        "standing": {"rank": 1, "mist": {"where": "in50"}, "baseline": {"where": "in50"},
                     "first_brier_mist": 0.25, "first_brier_baseline": 0.15},
        "coverage": {"mist": {"n": 4, "cov50": 0.5, "cov90": 1.0, "mae": 3.1},
                     "baseline": {"n": 4, "cov50": 0.25, "cov90": 0.75, "mae": 4.0}},
        "players": [{"name": "Ja'Marr Chase", "slot": "WR", "mist": fc.score_interval(21.0, [14, 24], [6, 34], 18.5),
                     "baseline": fc.score_interval(21.0, [10, 22], [5, 33], 15)},
                    {"name": "Rams D/ST", "unsettled": "dropped"}],
        "team_total": {"mist": fc.score_interval(130.2, [112, 136], [95, 155], 124), "baseline": None},
        "opp_total": {"mist": fc.score_interval(99.1, [98, 122], [80, 142], 110), "baseline": None},
    }
    third = fc.rebuild_log(once, [rec], START)
    assert "#### Review (settled Tue 2026-09-22 6:05 PM): WON 130.2 to 99.1, finished #1" in third
    assert "Judgment: Watson's miss was variance." in third
    assert third.count("- **2026-") == 4
    assert fc.rebuild_log(third, [rec], START) == third
    # a week stated by hand carries no model line; a computed week names its source and the drift
    assert "| **Win probability** | 0.70 |" in third and "(computed)" not in third
    assert "Win probability through the week" not in third
    rec["win_prob_source"] = "model"
    rec["model"] = {"our_total": 121.4, "opp_total": 116.2, "as_set": 0.78, "if_opp_unfixed": 0.8, "if_opp_fixed": 0.66}
    rec["settled"]["horizon"] = {"filed": 0.7, "at_lock": 0.66, "change": -0.04, "days": {"Tue": 0.7, "Sat": 0.67}}
    fourth = fc.rebuild_log(third, [rec], START)
    assert "| **Win probability (computed)** | 0.70 |" in fourth
    assert "for the lineups that will play at kickoff (us 121.4, them 116.2). The lineups as set at issue: 0.78." in fourth
    assert "If the rival fixes nothing 0.80, if the rival fixes all 0.66." in fourth
    assert ("Win probability through the week: filed 0.70; Tue 0.70, Sat 0.67; "
            "last before the first lock 0.66 (change -0.04).") in fourth
    assert fc.rebuild_log(fourth, [rec], START) == fourth
    # a week filed from the lineups as set says so in the table and in the line below it
    rec["win_prob_source"] = "model-as-set"
    rec["model"] = {**rec["model"], "view": "as set", "error": "KeyError: 'slotId'"}
    fifth = fc.rebuild_log(fourth, [rec], START)
    assert "| **Win probability (computed for the lineups as set)** | 0.70 |" in fifth
    assert ("for the lineups as set at issue (us 121.4, them 116.2), because the kickoff view did not run "
            "(KeyError: 'slotId'). It does not count the moves that managers make before kickoff.") in fifth
    assert "that will play at kickoff" not in fifth


def _week(us_med, opp_med, us, them, half=6.745):
    # a 50% band of 2 * half points reads as an SD of 10 per side
    return {"forecast": {"team_total": {"median": us_med, "p50": [us_med - half, us_med + half]},
                         "opp_total": {"median": opp_med, "p50": [opp_med - half, opp_med + half]}},
            "settled": {"result": {"us": us, "them": them}}}


def test_margin_check_reads_the_score_not_only_the_result():
    sd = 2 ** 0.5 * 10
    # exactly on the forecast: no bias, and an rms z of 1 when every miss is one SD
    on = [_week(120, 110, 120 + sd, 110), _week(120, 110, 120 - sd, 110)]
    mc = fc.margin_check(on)
    assert mc["n"] == 2 and mc["mean_err"] == 0.0 and mc["rms_z"] == 1.0
    # a timid forecast: real margins beat the filed margin, so mean z is positive
    timid = fc.margin_check([_week(110, 110, 130, 110)] * 4)
    assert timid["mean_z"] > 0
    # a week with no bands is skipped, not scored as zero
    assert fc.margin_check([{"forecast": {"team_total": {}, "opp_total": {}},
                             "settled": {"result": {"us": 1, "them": 0}}}])["n"] == 0
