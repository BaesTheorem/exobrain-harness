"""The roster-watch auto-file lane files only what Opus approves (2026-11-01).

The lane: a gated swap (free agent or waiver claim, any position) whose drop is
on our bench or IR, with QB, TE, K and D/ST swapped like for like. Every swap in
the lane goes to `opus_review` first, and only a FILE verdict reaches espn-tx.
The positive control files; each other case changes one condition and must not
reach espn-tx. No network, no model, no ESPN writes: subprocess.run, the review
and the rival lookup are stubbed.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "fantasy"))


@pytest.fixture()
def rw(monkeypatch):
    """The module plus what the stubbed espn-tx saw: `calls`, and `rc`, the
    exit code it returns (0 means the read-back verified)."""
    loader = importlib.machinery.SourceFileLoader("roster_watch", str(ROOT / "fantasy" / "bin" / "roster-watch"))
    spec = importlib.util.spec_from_loader("roster_watch", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    box = SimpleNamespace(calls=[], rc=0, auto_file=mod.auto_file, log_race=mod.log_race,
                          verdict={"verdict": "FILE", "reason": "ok"}, reviewed=[])

    def fake_run(cmd, **kw):
        box.calls.append(cmd)
        return SimpleNamespace(returncode=box.rc, stdout='{"verified": true}', stderr="")

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod, "rivals_needing", lambda pos: ["GEB"] if pos in ("D/ST", "K") else [])

    def fake_review(ev):
        box.reviewed.append(ev)
        return box.verdict

    monkeypatch.setattr(mod, "opus_review", fake_review)
    box.mod = mod
    return box


BENCH = {"Rams D/ST": "D/ST", "Wil Lutz": "K", "Josh Downs": "WR", "RJ Harvey": "RB", "Deshaun Watson": "QB"}
SWAP = {"kind": "swap_gate", "add": "Titans D/ST", "add_pos": "D/ST", "avail": "FA", "drop": "Rams D/ST",
        "drop_pos": "D/ST", "gain": 27.3}


def test_positive_control_files_through_espn_tx(rw):
    out = rw.auto_file(dict(SWAP), BENCH)
    assert out and out["verified"] is True and out["rivals"] == ["GEB"]
    assert len(rw.calls) == 1
    cmd = rw.calls[0]
    assert cmd[1].endswith("espn-tx") and cmd[2:] == ["claim", "--fa", "Titans D/ST", "--drop", "Rams D/ST"]


def test_skill_swap_files_after_review(rw):
    ev = {"kind": "swap_gate", "add": "Treylon Burks", "add_pos": "WR", "avail": "FA", "drop": "RJ Harvey",
          "drop_pos": "RB", "gain": 316.5, "gate": 49.7}
    out = rw.auto_file(ev, BENCH)
    assert out and out["verified"] is True and len(rw.reviewed) == 1
    assert rw.calls[0][2:] == ["claim", "--fa", "Treylon Burks", "--drop", "RJ Harvey"]


def test_waiver_claim_files_without_fa_flag(rw):
    out = rw.auto_file({**SWAP, "avail": "WVR", "add": "Packers D/ST"}, BENCH)
    assert out and out["verified"] is True
    assert rw.calls[0][2:] == ["claim", "Packers D/ST", "--drop", "Rams D/ST"]


@pytest.mark.parametrize("verdict", [
    {"verdict": "HOLD", "reason": "Harvey is back next week"},
    {"verdict": "maybe", "reason": "?"},
])
def test_review_hold_never_files(rw, verdict):
    rw.verdict = verdict
    out = rw.auto_file(dict(SWAP), BENCH)
    assert out and out["held"] is True and out["verified"] is False
    assert rw.calls == []


@pytest.mark.parametrize("change", [
    {"avail": "BE"},                                           # a lineup move, not a swap
    {"drop": "Browns D/ST"},                                   # not on our bench (a starter, or spent in a pending claim)
    {"add": "Chase McLaughlin", "add_pos": "K"},               # K add for a D/ST drop: wrong position
    {"add": "Michael Penix Jr.", "add_pos": "QB", "drop": "Josh Downs", "drop_pos": "WR"},  # never a second QB
    {"add": "Treylon Burks", "add_pos": "WR", "drop": "Deshaun Watson", "drop_pos": "QB"},  # QB slot swaps like for like
])
def test_outside_the_lane_never_files_or_reviews(rw, change):
    assert rw.auto_file({**SWAP, **change}, BENCH) is None
    assert rw.calls == [] and rw.reviewed == []


def test_no_rival_still_files(rw, monkeypatch):
    monkeypatch.setattr(rw.mod, "rivals_needing", lambda pos: [])
    out = rw.auto_file(dict(SWAP), BENCH)
    assert out and out["verified"] is True


def test_parse_verdict_takes_last_json_line(rw):
    text = 'thinking {"verdict": "HOLD", "reason": "draft"}\nfinal\n{"verdict": "FILE", "reason": "clear upgrade"}'
    assert rw.mod.parse_verdict(text) == {"verdict": "FILE", "reason": "clear upgrade", "short": "clear upgrade"}
    assert rw.mod.parse_verdict("no json here")["verdict"] == "HOLD"


def test_banner_uses_the_short_reason_and_never_cuts_mid_word(rw):
    """2026-11-11: the banner's 400-character cap cut the review's reason at
    "already held a", the clause that carried the point."""
    long = "Montgomery has not practiced since 10-11 " * 10
    v = rw.mod.parse_verdict(json.dumps({"verdict": "HOLD", "reason": long, "short": "no practice since 10-11"}))
    assert v["short"] == "no practice since 10-11"
    assert "no practice since 10-11" in rw.mod.filed_note({"filed": {"held": True, "review": v}})
    # No short field: the reason is clipped at a word boundary and marked.
    v = rw.mod.parse_verdict(json.dumps({"verdict": "HOLD", "reason": long}))
    assert len(v["short"]) <= rw.mod.SHORT_MAX and v["short"].endswith("...")
    assert v["short"][:-3].split()[-1] in long.split()
    assert rw.mod.clip("short text", 140) == "short text"


def test_gain_text_is_per_game_and_ignores_the_leverage_scale(rw):
    """The same 1.46-a-game gap bannered as +66.3 then +241.1 when the
    leverage weights moved (2026-11-11). Per game, both read the same."""
    base = {"drop": "Devaughn Vele", "games": 7}
    before = rw.mod.gain_text({**base, "gain": 66.3, "gate": 45.4, "weeks": 45.4})
    after = rw.mod.gain_text({**base, "gain": 241.1, "gate": 165.0, "weeks": 165.0})
    assert before == after
    assert after.startswith("+1.46 pts a game over Devaughn Vele (gate 1.00)") and "+10 pts over the 7 games" in after
    # A different gap must read differently (the check can fail).
    assert rw.mod.gain_text({**base, "gain": 330.0, "gate": 165.0, "weeks": 165.0}).startswith("+2.00")
    assert "horizon" in rw.mod.gain_text({"gain": 5.0, "gate": 2.0})


def test_gain_text_credits_a_backup_only_his_share_of_the_games(rw):
    """2026-12-16: Mayfield for Rattler read "+18 pts over the 3 games left", the
    5.9-a-game gap times every game, where swap-scan priced the backup on 0.17 of
    them. The banner total now follows swap-scan's own share."""
    ev = {"drop": "Spencer Rattler", "games": 2, "horizon": 2.0, "gate": 2.0, "weeks": 0.34, "gain": 2.0}
    text = rw.mod.gain_text(ev)
    assert text.startswith("+5.88 pts a game over Spencer Rattler (gate 5.88)")
    assert "about +2 pts over the 2 games left" in text
    skill = {**ev, "weeks": 2.0, "gain": 11.8}   # a skill drop is priced on every game: control
    assert "about +12 pts over the 2 games left" in rw.mod.gain_text(skill)


def test_stream_event_uses_its_slot_and_drop(rw):
    ev = {"kind": "stream_gate", "slot": "K", "add": "Chase McLaughlin", "avail": "FA", "drop": "Wil Lutz",
          "ours": "Wil Lutz", "why": "offense implied 6+ higher"}
    assert rw.auto_file(ev, BENCH)["verified"] is True
    assert rw.calls[0][2:] == ["claim", "--fa", "Chase McLaughlin", "--drop", "Wil Lutz"]


def test_unverified_write_is_reported_as_not_done(rw):
    rw.rc = 1
    out = rw.auto_file(dict(SWAP), BENCH)
    assert out and out["verified"] is False


def test_every_free_agent_banner_is_logged(rw, tmp_path):
    path = tmp_path / "fa-races.jsonl"
    rw.log_race(path, {**SWAP, "filed": {"verified": True, "rivals": ["GEB"]}}, "2026-10-22 14:00")
    rw.log_race(path, {**SWAP, "add": "Ryan Flournoy", "add_pos": "WR"}, "2026-10-22 14:30")
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    assert [(r["add"], r["filed"]) for r in rows] == [("Titans D/ST", True), ("Ryan Flournoy", False)]


def test_held_swap_does_not_hide_the_next_pair(monkeypatch):
    """2026-11-10: a HOLD on Fields for Singletary (+85.8) stayed the single best
    pair, so Buccaneers D/ST for Steelers D/ST (+85.1) was never offered."""
    loader = importlib.machinery.SourceFileLoader("roster_watch_gate", str(ROOT / "fantasy" / "bin" / "roster-watch"))
    spec = importlib.util.spec_from_loader("roster_watch_gate", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)

    def cand(add, pos, gain):
        return {"add": add, "pos": pos, "avail": "WVR", "gain": gain, "owned": 5.0, "trend": 0.0}
    scan = {"gate": 45.4, "swaps": [
        {"drop": "Devin Singletary", "pos": "RB", "candidates": [cand("Malachi Fields", "WR", 85.8)]},
        {"drop": "Devaughn Vele", "pos": "WR", "candidates": [cand("Malachi Fields", "WR", 50.0)]},
        {"drop": "Steelers D/ST", "pos": "D/ST", "candidates": [cand("Buccaneers D/ST", "D/ST", 85.1)]},
    ]}
    monkeypatch.setattr(mod.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=json.dumps(scan)))
    monkeypatch.setattr(mod, "rivals_needing", lambda pos: [])
    st = {"swap_gate": {"offered": "Devin Singletary|Malachi Fields"}}   # the pre-fix state shape
    ev = mod.swap_gate_event(st)
    assert ev and ev["add"] == "Buccaneers D/ST"          # not hidden, and Fields is not re-offered for Vele
    assert mod.swap_gate_event(st) is None                # each pair once
    scan["swaps"][2]["candidates"][0]["gain"] = 10.0      # falls below the gate, then returns
    assert mod.swap_gate_event(st) is None
    scan["swaps"][2]["candidates"][0]["gain"] = 85.1
    assert mod.swap_gate_event(st)["add"] == "Buccaneers D/ST"


def test_held_pair_yields_to_a_clearly_better_add_for_the_same_drop(rw, monkeypatch):
    """2026-12-23: a HOLD on Hurst for Perine (+5.78) hid Wilson for Perine (+9.27)
    all day, because an offered drop was closed to every other add."""
    def cand(add, gain):
        return {"add": add, "pos": "RB", "avail": "FA", "gain": gain, "owned": 5.0, "trend": 0.0}
    cands = [cand("Emanuel Wilson", 7.0), cand("Ted Hurst III", 5.78)]
    scan = {"gate": 2.0, "swaps": [{"drop": "Samaje Perine", "pos": "RB", "candidates": cands}]}
    monkeypatch.setattr(rw.mod, "swap_scan", lambda fresh=False: scan)
    monkeypatch.setattr(rw.mod, "rivals_needing", lambda pos: [])
    st = {"swap_gate": {"offered": ["Samaje Perine|Ted Hurst III"]}}
    assert rw.mod.swap_gate_event(st) is None             # +1.22 over the held pair: noise, no banner
    cands[0]["gain"] = 9.27
    ev = rw.mod.swap_gate_event(st)
    assert ev and ev["add"] == "Emanuel Wilson"
    assert rw.mod.swap_gate_event(st) is None             # each pair once


def test_held_add_yields_to_a_clearly_better_drop(rw, monkeypatch):
    """The other side of the same rule: a HOLD because the drop is too valuable
    must not hide the same add with a cheaper drop."""
    def row(drop, gain):
        return {"drop": drop, "pos": "WR", "candidates": [
            {"add": "Ted Hurst III", "pos": "WR", "avail": "FA", "gain": gain, "owned": 5.0, "trend": 0.0}]}
    scan = {"gate": 2.0, "swaps": [row("Samaje Perine", 5.78), row("Spare WR", 7.0)]}
    monkeypatch.setattr(rw.mod, "swap_scan", lambda fresh=False: scan)
    monkeypatch.setattr(rw.mod, "rivals_needing", lambda pos: [])
    st = {"swap_gate": {"offered": ["Samaje Perine|Ted Hurst III"]}}
    assert rw.mod.swap_gate_event(st) is None
    scan["swaps"][1] = row("Spare WR", 8.5)
    ev = rw.mod.swap_gate_event(st)
    assert ev and ev["drop"] == "Spare WR"
    assert rw.mod.swap_gate_event(st) is None


def test_only_a_held_swap_of_low_value_is_quiet(rw):
    """2026-11-11: a held Montgomery for Vele swap bannered twice in two days;
    on the absence model it is worth 0.16 title points. A banner still goes out
    for a held swap that matters and for every case the model cannot price."""
    held = {"kind": "swap_gate", "filed": {"held": True, "verified": False, "review": {"verdict": "HOLD"}}}
    assert rw.mod.quiet_hold(held, 0.16) is True
    assert rw.mod.quiet_hold(held, 0.005) is True
    assert rw.mod.quiet_hold(held, 1.7) is False, "a held swap worth 1.7 title points must reach Alex"
    assert rw.mod.quiet_hold(held, None) is False, "not priced means banner as before"
    assert rw.mod.quiet_hold(held, rw.mod.QUIET_HOLD_BELOW) is False
    filed = {"kind": "swap_gate", "filed": {"verified": True, "review": {"verdict": "FILE"}}}
    assert rw.mod.quiet_hold(filed, 0.01) is False, "a filed swap always reports, with its Undo button"
    failed = {"kind": "swap_gate", "filed": {"verified": False, "review": {"verdict": "FILE"}}}
    assert rw.mod.quiet_hold(failed, 0.01) is False, "a file that did not verify is never quiet"
    assert rw.mod.quiet_hold({**held, "kind": "stream_gate"}, 0.01) is False
    assert rw.mod.quiet_hold({"kind": "swap_gate"}, 0.01) is False, "no review ran"


def test_hold_title_value_fails_open(rw, monkeypatch):
    from espncli import depth
    ev = {"drop": "Devaughn Vele", "drop_pos": "WR", "add": "David Montgomery", "add_pos": "RB", "add_rate": 9.52}
    seen = []
    monkeypatch.setattr(depth, "swap_title_value", lambda drop, add, drop_pos=None: seen.append((drop, add, drop_pos)) or 0.159)
    assert rw.mod.hold_title_value(ev) == 0.159
    assert seen == [("Devaughn Vele", ("David Montgomery", "RB", 9.52), "WR")]
    assert rw.mod.hold_title_value({**ev, "add_rate": None}) is None, "an event from before this field existed"

    def boom(*a, **k):
        raise RuntimeError("ESPN is down")
    monkeypatch.setattr(depth, "swap_title_value", boom)
    assert rw.mod.hold_title_value(ev) is None, "a pricing failure must never hide a banner"


# Bye-hole fill (2026-11-17): a starter with no bench cover this week gets the
# best free agent at his slot, with the weakest bench player as the drop.

HOLE = {"kind": "bye_hole", "slot": "TE", "add": "Dalton Schultz", "add_pos": "TE", "avail": "WVR",
        "drop": "Josh Downs", "player": "Trey McBride", "hole": "BYE", "week": 14, "why": "bye"}


def test_bye_hole_crosses_positions_after_review(rw):
    out = rw.auto_file(dict(HOLE), BENCH)
    assert out and out["verified"] is True and len(rw.reviewed) == 1
    assert rw.calls[0][2:] == ["claim", "Dalton Schultz", "--drop", "Josh Downs"]


def test_same_cross_position_swap_stays_blocked_outside_the_hole_lane(rw):
    assert rw.auto_file({**HOLE, "kind": "swap_gate"}, BENCH) is None
    assert rw.calls == []


def test_bye_hole_held_by_review_files_nothing(rw):
    rw.verdict = {"verdict": "HOLD", "reason": "no"}
    out = rw.auto_file(dict(HOLE), BENCH)
    assert out and out["held"] and rw.calls == []


def test_bye_hole_drop_must_be_on_the_bench(rw):
    assert rw.auto_file({**HOLE, "drop": "Ja'Marr Chase"}, BENCH) is None
    assert rw.calls == []


def test_pick_hole_add_skips_injured_and_idle(rw):
    rows = [{"name": "A", "avail": "WVR", "proj": 9.0, "opp": "BYE", "status": ""},
            {"name": "B", "avail": "FA", "proj": 8.5, "opp": "KC", "status": "IR"},
            {"name": "C", "avail": "FA", "proj": 7.0, "opp": "@SF", "status": ""},
            {"name": "D", "avail": "WVR", "proj": 7.5, "opp": "DEN", "status": "QUESTIONABLE"},
            {"name": "E", "avail": "WVR", "proj": 8.0, "opp": "NYJ", "status": ""}]
    assert rw.mod.pick_hole_add(rows, set())["name"] == "E"
    assert rw.mod.pick_hole_add(rows, {"E"})["name"] == "D"


def test_pick_hole_drop_takes_the_weakest_unspent_bench_player(rw):
    rows = [{"drop": "Rams D/ST", "drop_rate": 6.6, "pending_drop": True},
            {"drop": "Josh Downs", "drop_rate": 8.2},
            {"drop": "RJ Harvey", "drop_rate": 9.3},
            {"drop": "Ja'Marr Chase", "drop_rate": 1.0}]
    assert rw.mod.pick_hole_drop(rows, BENCH, set())["drop"] == "Josh Downs"
    assert rw.mod.pick_hole_drop(rows, BENCH, {"Josh Downs"})["drop"] == "RJ Harvey"


# --- The playoff-starter guard (2026-12-10) ---------------------------------
# Found 2026-12-09: the lane dropped the Rams D/ST, the D/ST for weeks 16 and
# 17, for a week 14 stream. A player in our best lineup for a playoff week is
# never a gated drop.

PLAYOFF_SCAN_OUT = {"bye": 0.993, "lineup": {
    "16": {"starters": [{"slot": "D/ST", "name": "Rams D/ST"}, {"slot": "QB", "name": "Jayden Daniels"}]},
    "17": {"starters": [{"slot": "D/ST", "name": "Rams D/ST"}, {"slot": "QB", "name": "Bo Nix"}]}}}


def test_playoff_guard_is_off_before_week_14_and_after_week_17(rw, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the scan must not run outside weeks 14-17")

    monkeypatch.setattr(rw.mod, "_json_cmd", boom)
    assert rw.mod.playoff_starters(13) == set()
    assert rw.mod.playoff_starters(18) == set()


def test_playoff_guard_names_every_playoff_starter(rw, monkeypatch):
    monkeypatch.setattr(rw.mod, "_json_cmd", lambda *a, **k: PLAYOFF_SCAN_OUT)
    assert rw.mod.playoff_starters(15) == {"Rams D/ST", "Jayden Daniels", "Bo Nix"}


@pytest.mark.parametrize("bye,want", [(0.90, set()), (0.99, {"Rams D/ST", "Jayden Daniels", "Bo Nix"}), (None, {"Rams D/ST", "Jayden Daniels", "Bo Nix"})])
def test_playoff_guard_waits_for_a_safe_bye_in_week_14_only(rw, monkeypatch, bye, want):
    monkeypatch.setattr(rw.mod, "_json_cmd", lambda *a, **k: {**PLAYOFF_SCAN_OUT, "bye": bye})
    assert rw.mod.playoff_starters(14) == want
    assert rw.mod.playoff_starters(16) == {"Rams D/ST", "Jayden Daniels", "Bo Nix"}   # a playoff week: always on


@pytest.mark.parametrize("out", [None, {}, {"lineup": None}, ["not", "a", "dict"]])
def test_playoff_guard_fails_closed_when_the_scan_is_unreadable(rw, monkeypatch, out):
    monkeypatch.setattr(rw.mod, "_json_cmd", lambda *a, **k: out)
    assert rw.mod.playoff_starters(16) is None


def test_a_playoff_starter_on_the_bench_never_reaches_espn_tx(rw, monkeypatch):
    """The 2026-12-09 case: Bears D/ST (free agent) for the Rams D/ST on the bench."""
    monkeypatch.setattr(rw.mod, "_json_cmd", lambda *a, **k: PLAYOFF_SCAN_OUT)
    keep = rw.mod.playoff_starters(14)
    bench = {n: pos for n, pos in BENCH.items() if n not in keep}
    ev = {**SWAP, "add": "Bears D/ST"}
    assert rw.auto_file(ev, bench) is None
    assert rw.calls == [] and rw.reviewed == []
    assert rw.auto_file({**SWAP, "add": "Cairo Santos", "add_pos": "K", "drop": "Wil Lutz", "drop_pos": "K"}, bench)["verified"]


def test_playoff_note_names_the_drop_only_when_the_guard_fired(rw):
    assert rw.mod.playoff_note({"drop": "Rams D/ST"}) == ""
    note = rw.mod.playoff_note({"drop": "Rams D/ST", "playoff_drop": True})
    assert "NOT filed" in note and "Rams D/ST" in note


def test_bye_hole_drop_skips_a_playoff_starter(rw, monkeypatch):
    """A hole with no bench cover: the drop is the weakest bench player who
    starts in no playoff week, not the weakest one."""
    def fake_json(*args, **kw):
        if "check" in args:
            return {"week": 16, "problems": [{"kind": "OUT", "slot": "TE", "player": "Trey McBride",
                                             "fix": "no usable bench option"}]}
        if "fa" in args:
            return [{"name": "Free TE", "avail": "FA", "proj": 7.5, "opp": "@NO", "status": "", "pos": "TE"}]
        return PLAYOFF_SCAN_OUT

    monkeypatch.setattr(rw.mod, "_json_cmd", fake_json)
    monkeypatch.setattr(rw.mod, "swap_scan", lambda fresh=False: {"swaps": [
        {"drop": "Rams D/ST", "drop_rate": 1.0}, {"drop": "Josh Downs", "drop_rate": 6.0}]})
    evs = rw.mod.bye_hole_events({}, dict(BENCH), set())
    assert [e["drop"] for e in evs] == ["Josh Downs"]
    assert evs[0]["add"] == "Free TE"
