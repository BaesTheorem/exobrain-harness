"""testflight-expiry: which builds stop soon, one digest in seven days, and no state change on a deferral."""

import argparse
import datetime as dt
import importlib.machinery
import importlib.util
import json
import pathlib
import sys
import types

import pytest

# The script has no .py suffix, so the loader gets its path directly.
_PATH = pathlib.Path(__file__).resolve().parent.parent / "bin" / "testflight-expiry"
_loader = importlib.machinery.SourceFileLoader("testflight_expiry", str(_PATH))
_spec = importlib.util.spec_from_loader("testflight_expiry", _loader)
assert _spec is not None
te = importlib.util.module_from_spec(_spec)
sys.modules["testflight_expiry"] = te   # dataclasses read the module of a class from sys.modules
_loader.exec_module(te)

UTC = dt.timezone.utc
NOW = dt.datetime(2027, 1, 10, 18, 0, tzinfo=UTC)
MANIFEST = {"com.example.grid": "Gridpoint", "com.example.coffee": "Coffee", "com.example.new": "New App"}


def _app(app_id, name, bundle):
    return {"id": app_id, "attributes": {"name": name, "bundleId": bundle}}


def _build(version, stops=None, uploaded=None):
    return {"version": version, "expirationDate": stops.isoformat() if stops else None,
            "uploadedDate": uploaded.isoformat() if uploaded else None}


def _asc(grid_left=dt.timedelta(days=9), coffee_left=dt.timedelta(days=40), retired_left=dt.timedelta(days=3)):
    apps = [_app("1", "Gridpoint AH", "com.example.grid"), _app("2", "Coffee Order Ahead", "com.example.coffee"),
            _app("3", "Retired App", "com.example.retired")]
    newest = {"1": _build("202610191558", NOW + grid_left), "2": _build("202612301039", NOW + coffee_left),
              "3": _build("202610231231", NOW + retired_left)}
    return apps, newest


@pytest.fixture
def world(monkeypatch, tmp_path):
    """The script with a planted App Store Connect answer, a state file in tmp, and a recorded send."""
    w = types.SimpleNamespace(asc=_asc(), sent=[], send_ok=True, error=None)

    def read():
        if w.error:
            raise w.error
        return w.asc

    def send(message, context):
        w.sent.append((message, context))
        return w.send_ok

    monkeypatch.setattr(te, "read_asc", read)
    monkeypatch.setattr(te, "manifest_bundles", lambda: dict(MANIFEST))
    monkeypatch.setattr(te, "send", send)
    monkeypatch.setattr(te, "STATE", tmp_path / "state" / "state.json")
    return w


def _args(**kw):
    base = {"notify": True, "dry_run": False, "days": te.WARN_DAYS, "json": False}
    return argparse.Namespace(**{**base, **kw})


def _state() -> dict:
    return json.loads(te.STATE.read_text())


# --- the stop time of a build ---

def test_apples_expiration_date_is_the_stop_time():
    stops = dt.datetime(2027, 3, 30, 16, 49, tzinfo=UTC)
    assert te.stop_time(_build("1", stops, uploaded=dt.datetime(2026, 1, 1, tzinfo=UTC))) == stops


def test_with_no_expiration_date_the_stop_time_is_the_upload_plus_90_days():
    up = dt.datetime(2026, 12, 30, 16, 49, tzinfo=UTC)
    assert te.stop_time(_build("1", uploaded=up)) == up + dt.timedelta(days=90)
    assert te.stop_time({}) is None


# --- rows ---

def test_rows_use_the_manifest_name_and_mark_a_record_outside_the_manifest():
    rows = te.build_rows(*_asc(), MANIFEST)
    by = {r.bundle: r for r in rows}
    assert by["com.example.grid"].name == "Gridpoint" and by["com.example.grid"].in_manifest
    assert by["com.example.retired"].name == "Retired App" and not by["com.example.retired"].in_manifest
    assert by["com.example.grid"].build == "202610191558"


def test_a_manifest_app_with_no_record_gets_a_row_with_no_build():
    rows = te.build_rows(*_asc(), MANIFEST)
    new = next(r for r in rows if r.bundle == "com.example.new")
    assert new.in_manifest and new.stop is None and new.build == ""
    assert rows[-1] is new   # rows with no stop time come last


def test_rows_are_in_the_sequence_of_their_stop_time():
    rows = te.build_rows(*_asc(), MANIFEST)
    assert [r.name for r in rows[:3]] == ["Retired App", "Gridpoint", "Coffee"]


def test_an_app_with_no_build_has_no_stop_time():
    apps, newest = _asc()
    del newest["2"]
    coffee = next(r for r in te.build_rows(apps, newest, MANIFEST) if r.name == "Coffee")
    assert coffee.stop is None and te.due_rows([coffee], NOW) == []


# --- which apps are due ---

def test_the_window_includes_exactly_14_days_and_not_one_second_more():
    at = te.Row("A", "a", True, "1", NOW + dt.timedelta(days=14))
    after = te.Row("B", "b", True, "1", NOW + dt.timedelta(days=14, seconds=1))
    assert te.due_rows([at, after], NOW) == [at]


def test_a_build_that_stopped_is_due():
    gone = te.Row("A", "a", True, "1", NOW - dt.timedelta(days=2))
    assert te.due_rows([gone], NOW) == [gone]


def test_a_record_outside_the_manifest_is_not_due():
    rows = te.build_rows(*_asc(), MANIFEST)
    assert [r.name for r in te.due_rows(rows, NOW)] == ["Gridpoint"]   # the retired app has 3 days and stays out


def test_the_days_argument_sets_the_window():
    rows = te.build_rows(*_asc(), MANIFEST)
    assert [r.name for r in te.due_rows(rows, NOW, 60)] == ["Gridpoint", "Coffee"]
    assert te.due_rows(rows, NOW, 5) == []


# --- when a digest goes out ---

def test_no_digest_when_no_app_is_due():
    assert not te.digest_wanted([], {}, NOW)


def test_the_first_digest_goes_out_and_then_none_for_seven_days():
    due = [te.Row("A", "a", True, "1", NOW + dt.timedelta(days=9))]
    assert te.digest_wanted(due, {}, NOW)
    sent = {"digest_at": NOW.isoformat()}
    assert not te.digest_wanted(due, sent, NOW + dt.timedelta(days=6, hours=23))
    assert te.digest_wanted(due, sent, NOW + dt.timedelta(days=7))


def test_a_state_with_a_bad_time_does_not_stop_the_digest():
    due = [te.Row("A", "a", True, "1", NOW + dt.timedelta(days=9))]
    assert te.digest_wanted(due, {"digest_at": "not a time"}, NOW)
    assert te.digest_wanted(due, {"digest_at": None}, NOW)


# --- the text ---

def test_the_text_says_days_left_or_stopped():
    assert te.when(NOW + dt.timedelta(days=9, hours=5), NOW).endswith(", 9 days left")
    assert te.when(NOW + dt.timedelta(days=1, hours=5), NOW).endswith(", 1 day left")
    assert te.when(NOW + dt.timedelta(hours=5), NOW).endswith(", less than 1 day left")
    assert te.when(NOW - dt.timedelta(hours=5), NOW).startswith("stopped ")


def test_the_digest_groups_apps_with_the_same_stop_day_and_names_the_upload_command():
    stop = NOW + dt.timedelta(days=9)
    due = [te.Row("Gridpoint", "a", True, "1", stop), te.Row("KQi Air", "b", True, "1", stop),
           te.Row("Coffee", "c", True, "1", NOW + dt.timedelta(days=12))]
    message, context = te.digest(due, NOW)
    assert "3 apps" in message and "Gridpoint, KQi Air" in message
    assert message.count("9 days left") == 1 and "12 days left: Coffee" in message
    assert 'bin/testflight-fleet --only "Gridpoint" "KQi Air" "Coffee"' in context
    assert "no automatic uploads" in context


def test_the_digest_for_one_app_is_singular():
    message, _ = te.digest([te.Row("Coffee", "c", True, "1", NOW + dt.timedelta(days=2))], NOW)
    assert "1 app soon" in message


# --- a full run ---

def test_a_run_sends_one_digest_and_a_second_run_sends_none(world):
    assert te.run(_args(), NOW) == 0
    assert len(world.sent) == 1 and "Gridpoint" in world.sent[0][0] and "Retired" not in world.sent[0][0]
    state = _state()
    assert state["digest_at"] == NOW.isoformat(timespec="seconds") and state["digest_apps"] == ["Gridpoint"]
    assert te.run(_args(), NOW + dt.timedelta(hours=7)) == 0
    assert len(world.sent) == 1
    assert _state()["checked_at"] == (NOW + dt.timedelta(hours=7)).isoformat(timespec="seconds")
    assert te.run(_args(), NOW + dt.timedelta(days=7)) == 0
    assert len(world.sent) == 2


def test_the_days_argument_of_a_run_sets_the_window_of_the_digest(world):
    assert te.run(_args(days=60), NOW) == 0
    assert "Gridpoint" in world.sent[0][0] and "Coffee" in world.sent[0][0]
    assert _state()["digest_apps"] == ["Gridpoint", "Coffee"]


def test_a_run_with_nothing_due_sends_nothing_and_records_the_check(world):
    world.asc = _asc(grid_left=dt.timedelta(days=60))
    assert te.run(_args(), NOW) == 0
    assert world.sent == [] and "digest_at" not in _state() and "checked_at" in _state()


def test_a_run_with_no_notify_flag_writes_no_state_and_sends_nothing(world, capsys):
    assert te.run(_args(notify=False), NOW) == 0
    assert world.sent == [] and not te.STATE.exists()
    out = capsys.readouterr().out
    assert "Gridpoint" in out and "(not in the manifest)" in out and "no build on TestFlight" in out


def test_a_dry_run_prints_the_digest_and_writes_nothing(world, capsys):
    assert te.run(_args(dry_run=True), NOW) == 0
    assert world.sent == [] and not te.STATE.exists()
    assert "digest (not sent):" in capsys.readouterr().out


def test_a_deferral_exits_0_and_does_not_change_the_state(world, capsys):
    assert te.run(_args(), NOW) == 0
    before = te.STATE.read_text()
    world.error = te.Deferred("App Store Connect answered 503")
    assert te.run(_args(), NOW + dt.timedelta(days=8)) == 0
    assert te.STATE.read_text() == before and len(world.sent) == 1
    assert "deferred: App Store Connect answered 503" in capsys.readouterr().out


def test_a_deferral_fails_after_more_than_eight_days_with_no_full_read(world):
    assert te.run(_args(), NOW) == 0
    world.error = te.Deferred("no answer")
    assert te.run(_args(), NOW + dt.timedelta(days=8, seconds=1)) == 1
    assert te.run(_args(notify=False), NOW + dt.timedelta(days=30)) == 0   # a table run by hand does not fail


def test_the_first_run_with_no_network_exits_0(world):
    world.error = te.Deferred("no answer")
    assert te.run(_args(), NOW) == 0 and not te.STATE.exists()


def test_a_send_that_fails_exits_1_and_the_next_run_sends_again(world):
    world.send_ok = False
    assert te.run(_args(), NOW) == 1
    assert "digest_at" not in _state() and "checked_at" in _state()
    world.send_ok = True
    assert te.run(_args(), NOW + dt.timedelta(hours=7)) == 0
    assert len(world.sent) == 2 and _state()["digest_apps"] == ["Gridpoint"]


def test_json_output_has_one_object_for_each_row(world, capsys):
    assert te.run(_args(notify=False, json=True), NOW) == 0
    rows = json.loads(capsys.readouterr().out)
    assert {r["name"] for r in rows} == {"Gridpoint", "Coffee", "Retired App", "New App"}
    assert next(r for r in rows if r["name"] == "New App")["stops"] is None
    grid = next(r for r in rows if r["name"] == "Gridpoint")
    assert grid["stops"] == (NOW + dt.timedelta(days=9)).isoformat() and grid["build"] == "202610191558"


# --- the read of App Store Connect ---

def _ready(answers):
    """A stand-in for bin/testflight-ready: call() gives the planted answers in sequence."""
    calls = []

    def call(tok, method, path, body=None):
        calls.append(path)
        answer = answers[min(len(calls), len(answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    tf = types.SimpleNamespace(env=dict, token=lambda env: "token")
    return types.SimpleNamespace(tf=tf, call=call, calls=calls)


def test_read_asc_asks_for_the_newest_build_of_each_app(monkeypatch):
    apps = {"data": [_app("1", "A", "a"), _app("2", "B", "b")]}
    one = {"data": [{"attributes": {"version": "7"}}]}
    ready = _ready([(200, apps), (200, one), (200, {"data": []})])
    monkeypatch.setattr(te, "sibling", lambda name: ready)
    got_apps, newest = te.read_asc()
    assert [a["id"] for a in got_apps] == ["1", "2"] and newest == {"1": {"version": "7"}}
    assert "filter[app]=1" in ready.calls[1] and "sort=-uploadedDate" in ready.calls[1] and "limit=1" in ready.calls[1]


@pytest.mark.parametrize("answer", [(503, {"error": "busy"}), (429, {"error": "slow down"}),
                                    OSError("no route to host"), TimeoutError("timed out"), ValueError("not JSON")])
def test_read_asc_defers_when_apple_gives_no_answer(monkeypatch, answer):
    monkeypatch.setattr(te, "sibling", lambda name: _ready([answer]))
    with pytest.raises(te.Deferred):
        te.read_asc()


def test_read_asc_stops_on_a_refused_key(monkeypatch):
    monkeypatch.setattr(te, "sibling", lambda name: _ready([(401, {"error": "NOT_AUTHORIZED"})]))
    with pytest.raises(SystemExit) as stop:
        te.read_asc()
    assert "401" in str(stop.value)


# --- the state file ---

def test_a_state_file_that_is_not_json_reads_as_empty(world):
    te.STATE.parent.mkdir(parents=True)
    te.STATE.write_text("{ broken")
    assert te.load_state() == {}
    te.STATE.write_text("[1, 2]")
    assert te.load_state() == {}


def test_save_state_leaves_no_temporary_file(world):
    te.save_state({"checked_at": NOW.isoformat()})
    assert [p.name for p in te.STATE.parent.iterdir()] == ["state.json"]
