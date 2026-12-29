"""fantasy/bin/season: one command stops or starts every part of the season.

No test here reaches launchctl, Cloudflare, GitHub or claude.ai: run(), cf()
and gh() are replaced, and a call that a test did not expect fails it.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def season(monkeypatch, tmp_path) -> Any:
    loader = importlib.machinery.SourceFileLoader("season_t", str(ROOT / "fantasy" / "bin" / "season"))
    spec = importlib.util.spec_from_loader("season_t", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)

    def refuse(*args, **_kwargs):
        raise AssertionError(f"a test reached a real system: {args}")
    for name in ("run", "cf", "gh"):
        monkeypatch.setattr(mod, name, refuse)
    monkeypatch.setattr(mod, "OFF_FLAG", tmp_path / "cache" / "season-off.json")
    monkeypatch.setattr(mod, "AGENTS", tmp_path)
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)
    return mod


def test_the_jobs_come_from_the_plists_and_nudge_watch_stays_off(season):
    labels = season.labels()
    assert {"com.exobrain.lineup-watch", "com.exobrain.roster-watch", "com.exobrain.chat-watch", "com.exobrain.ff-dash",
            "com.exobrain.standings-post", "com.mist.routine.fantasy-lineup", "com.mist.routine.fantasy-tuesday"} <= set(labels)
    assert "com.exobrain.nudge-watch" not in labels, "Alex stopped it before the season ended"
    assert "com.exobrain.sunday-poweron" not in labels, "a root daemon: it reads the flag file"
    assert all(season.source_plist(lb).exists() for lb in labels)


def test_the_crons_are_the_ones_that_the_deploy_scripts_set(season):
    for name, folder in (("fantasy-hub", "cloud"), ("scorebug", "scorebug")):
        cron = re.search(r"^CRON = (\[.*\])$", (ROOT / "fantasy" / folder / "deploy").read_text(), re.M)
        assert cron and json.loads(cron.group(1)) == [season.WORKERS[name]]


def test_off_stops_the_cloud_first_and_on_starts_the_mac_first(season):
    off = [s.kind for s in season.steps(False)]
    on = [s.kind for s in season.steps(True)]
    assert "launchd" not in off[:off.index("launchd")] and set(off[off.index("launchd"):]) == {"launchd"}
    assert off[0] == "Cloudflare", "the hub is the part that reacts to a silent Mac"
    assert on[0] == "launchd" and "launchd" not in on[len(season.labels()):]
    assert sorted(off) == sorted(on)


def test_the_hub_cron_waits_for_a_heartbeat(season, monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(season, "cf", lambda method, path, body=None: calls.append((method, path, body)) or {})
    monkeypatch.setattr(season, "heartbeat", lambda: calls.append(("heartbeat",)) or True)
    season.set_worker("fantasy-hub", True)
    assert [c[:2] for c in calls] == [("POST", "fantasy-hub/subdomain"), ("heartbeat",), ("PUT", "fantasy-hub/schedules")]
    assert calls[-1][2] == [{"cron": "*/15 * * * *"}]

    calls.clear()
    monkeypatch.setattr(season, "heartbeat", lambda: False)
    with pytest.raises(RuntimeError, match="no heartbeat"):
        season.set_worker("fantasy-hub", True)
    assert not any(c[:2] == ("PUT", "fantasy-hub/schedules") for c in calls), "a hub with no heartbeat sends a DM"


def stream(*results: str) -> str:
    """A stream-json transcript: the model's words first, then the tool results."""
    says = {"type": "assistant", "message": {"content": [{"type": "text", "text": "DONE. All four are enabled: false."}]}}
    rows = [{"type": "user", "message": {"content": [{"type": "tool_result", "content": r}]}} for r in results]
    return "\n".join(json.dumps(m) for m in [says, *rows]) + "\nnot json\n"


def test_routine_states_come_from_the_tool_results_not_from_the_model(season):
    a, b, c, d = season.ROUTINES
    out = season.routine_states(stream(
        'HTTP 200\n' + json.dumps({"trigger": {"id": a, "enabled": True}}) + "\n\n→ View: https://example.test",
        'HTTP 200\n' + json.dumps({"trigger": {"id": b, "enabled": False}}),
        "Permission for this tool use was denied.",
        'HTTP 200\n' + json.dumps({"trigger": {"id": "trig_other", "enabled": True}})))
    assert out == {a: "on", b: "off", c: "unknown", d: "unknown"}


def test_a_job_is_disabled_and_unloaded_and_on_copies_a_missing_plist(season, monkeypatch, tmp_path):
    up = {"com.exobrain.lineup-watch"}
    calls: list[list[str]] = []

    def launchctl(cmd, **_kwargs):
        calls.append(cmd[1:])
        verb, label = cmd[1], Path(cmd[-1]).name.removesuffix(".plist")
        if verb == "bootout":
            up.discard(label)
        if verb == "bootstrap":
            up.add(label)
        return subprocess.CompletedProcess(cmd, 0 if verb != "print" or label in up else 113, "", "")
    monkeypatch.setattr(season, "run", launchctl)

    season.set_job("com.exobrain.lineup-watch", False)
    assert [c[0] for c in calls if c[0] != "print"] == ["disable", "bootout"] and not up

    calls.clear()
    season.set_job("com.exobrain.lineup-watch", True)
    assert [c[0] for c in calls if c[0] != "print"] == ["enable", "bootstrap"] and up
    copy = tmp_path / "com.exobrain.lineup-watch.plist"
    assert copy.read_bytes() == season.source_plist("com.exobrain.lineup-watch").read_bytes() and not copy.is_symlink()


@pytest.mark.parametrize(("wrong", "code"), [((), 0), (("claude.ai",), 3), (("launchd",), 1), (("claude.ai", "GitHub"), 1)])
def test_the_exit_code_separates_the_cloud_routines_from_a_real_failure(season, monkeypatch, capsys, wrong, code):
    monkeypatch.setattr(season, "read_all", lambda: [(k, "x", "unknown" if k in wrong else "on")
                                                     for k in ("claude.ai", "Cloudflare", "GitHub", "launchd")])
    assert season.main(["status"]) == code
    assert f"{4 - len(wrong)} of 4 parts are as intended" in capsys.readouterr().out


def test_off_leaves_the_standings_chart_on(season, monkeypatch, capsys):
    chart = "com.exobrain.standings-post"
    assert season.KEEP_ON == {chart} and chart in season.labels()
    state = {lb: "on" for lb in season.labels()}
    monkeypatch.setattr(season, "set_job", lambda lb, on: state.update({lb: "on" if on else "off"}))
    for name in ("set_worker", "set_workflow"):
        monkeypatch.setattr(season, name, lambda _name, _on: None)
    monkeypatch.setattr(season, "read_all", lambda: [("launchd", lb, s) for lb, s in state.items()])

    assert season.main(["off"]) == 0
    assert [lb for lb, s in state.items() if s == "on"] == [chart]
    assert f"{chart} stays on" in capsys.readouterr().out

    state[chart] = "off"
    assert season.main(["status"]) == 1, "a chart that is stopped is a fault"
    assert "<- not on" in capsys.readouterr().out
    assert season.main(["off"]) == 0 and state[chart] == "on", "a second `off` starts it again"


def test_one_failed_part_does_not_stop_the_others(season, monkeypatch, capsys):
    done: list[str] = []

    def fail(_on):
        raise OSError("no network")
    monkeypatch.setattr(season, "steps", lambda _on: [season.Step("GitHub", "a", fail),
                                                      season.Step("launchd", "b", lambda _on: done.append("b"))])
    monkeypatch.setattr(season, "read_all", lambda: [("GitHub", "a", "on"), ("launchd", "b", "off")])
    assert season.is_on() and season.main(["is-on"]) == 0
    assert season.main(["off"]) == 1 and done == ["b"]
    assert "a FAILED, OSError: no network" in capsys.readouterr().out
    assert not season.is_on() and season.main(["is-on"]) == 1
    season.write_intent(True)
    assert season.is_on()


def test_the_power_on_daemon_and_the_briefings_read_the_same_switch(season):
    flag = str(Path(__file__).resolve().parent.parent / "fantasy" / ".cache" / "season-off.json")
    fresh = importlib.machinery.SourceFileLoader("season_u", str(ROOT / "fantasy" / "bin" / "season"))
    spec = importlib.util.spec_from_loader("season_u", fresh)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    fresh.exec_module(mod)
    assert str(mod.OFF_FLAG) == flag
    assert ".cache/season-off.json" in (ROOT / "fantasy" / "bin" / "sunday-poweron").read_text()
    for skill in ("daily-briefing", "news-briefing"):
        assert 'fantasy/bin/season" is-on' in (ROOT / ".claude" / "skills" / skill / "SKILL.md").read_text()
