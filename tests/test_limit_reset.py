"""limit-reset: parses the account's grants, picks the right one, claims at most once."""

import importlib.machinery
import importlib.util
import json
import pathlib

import pytest

_PATH = pathlib.Path(__file__).resolve().parent.parent / "bin" / "limit-reset"
_loader = importlib.machinery.SourceFileLoader("limit_reset", str(_PATH))
_spec = importlib.util.spec_from_loader("limit_reset", _loader)
assert _spec is not None
lr = importlib.util.module_from_spec(_spec)
_loader.exec_module(lr)

NOW = 1_800_000_000.0


@pytest.fixture(autouse=True)
def _no_real_usage_log(monkeypatch, tmp_path):
    """A test that reaches read_status must never append to the real meter history."""
    monkeypatch.setattr(lr, "USAGE_LOG", str(tmp_path / "usage.jsonl"))


def _iso(ts):
    import datetime as dt
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat()


def _grant(id="g1", kind="weekly", left=1, ends=NOW + 3 * 86400, clears=("seven_day",),
           usable=True, requires_limit=True, **extra):
    g = {"id": id, "label": f"{kind} reset", "resets_total": 2, "resets_left": left,
         "ends_at": _iso(ends), "clears": list(clears), "usable_now": usable,
         "use_requires_limit": requires_limit, "type": kind if kind in ("weekly", "full") else None}
    g.update(extra)
    return g


def _status(grants=(), at_limit=False, exhausted=()):
    return lr.parse_status({
        "seven_day": {"utilization": 100 if "seven_day" in exhausted else 37, "resets_at": _iso(NOW + 86400)},
        "cedar_ember": {"eligible": bool(grants), "ineligible_reason": None if grants else "no_grant",
                        "at_limit": at_limit, "exhausted": list(exhausted), "grants": list(grants)},
    })


def test_live_shape_with_no_grant_parses_to_nothing():
    """The real response on 2026-10-26: eligible false, no_grant, empty grants."""
    s = _status()
    assert s["grants"] == [] and s["ineligible_reason"] == "no_grant"
    assert lr.decide(s, NOW, 6.0) == ("none", None)


def test_missing_blocks_fail_safe():
    s = lr.parse_status({"seven_day": {}})
    assert s["grants"] == [] and s["at_limit"] is False
    assert lr.decide(s, NOW, 6.0) == ("none", None)


def test_kind_from_clears_when_type_missing():
    assert lr.grant_kind({"clears": ["seven_day"], "label": ""}) == "weekly"
    assert lr.grant_kind({"clears": [], "label": "", "type": "full"}) == "full"
    assert lr.grant_kind({"clears": ["seven_day"], "label": "Fable reset"}) == "fable"


def test_at_limit_picks_narrowest_grant_that_clears_the_window():
    s = _status(grants=[_grant("full", "full", clears=("seven_day", "seven_day_opus")),
                        _grant("wk")], at_limit=True, exhausted=["seven_day"])
    why, g = lr.decide(s, NOW, 6.0)
    assert (why, g["id"]) == ("at_limit", "wk")


def test_at_limit_skips_grant_that_does_not_clear_the_window():
    s = _status(grants=[_grant("wk")], at_limit=True, exhausted=["seven_day_opus"])
    assert lr.decide(s, NOW, 6.0) == ("none", None)


def test_five_hour_is_not_a_known_window():
    """The 5-hour window is gone (2026-11-01): a stray five_hour entry is dropped."""
    g = lr.parse_grant({"id": "x", "resets_left": 1, "clears": ["five_hour"], "type": "session"})
    assert g is not None and g["clears"] == [] and g["type"] is None
    assert "five_hour" not in lr.WINDOWS


@pytest.mark.parametrize("field,value", [("usable_now", False), ("paused", True),
                                         ("resets_left", 0), ("unavailable_reason", "cooldown")])
def test_unusable_grants_are_never_picked(field, value):
    s = _status(grants=[_grant(**{field: value})], at_limit=True, exhausted=["seven_day"])
    assert lr.decide(s, NOW, 6.0) == ("none", None)


def test_expired_grant_is_never_picked():
    s = _status(grants=[_grant(ends=NOW - 60, requires_limit=False)], at_limit=True, exhausted=["seven_day"])
    assert lr.decide(s, NOW, 6.0) == ("none", None)


def test_anytime_grant_is_used_only_inside_the_expiry_window():
    soon = _status(grants=[_grant("a", requires_limit=False, ends=NOW + 2 * 3600)])
    later = _status(grants=[_grant("b", requires_limit=False, ends=NOW + 2 * 86400)])
    assert lr.decide(soon, NOW, 6.0)[0] == "expiring"
    assert lr.decide(later, NOW, 6.0) == ("none", None)


def test_grant_that_needs_a_limit_is_not_used_early():
    s = _status(grants=[_grant(requires_limit=True, ends=NOW + 3600)])
    assert lr.decide(s, NOW, 6.0) == ("none", None)


def test_claim_posts_the_offered_grant_id_with_a_request_id(monkeypatch):
    sent = {}

    def fake_request(path, body=None, timeout=25):
        sent["path"], sent["body"] = path, body
        return {"result": "reset", "cleared": ["seven_day"], "resets_left": 1}
    monkeypatch.setattr(lr, "_request", fake_request)
    monkeypatch.setattr(lr, "_org_uuid", lambda: "org-1")
    res = lr.claim_grant("g1")
    assert sent["path"] == "/api/organizations/org-1/reset_rate_limits"
    assert sent["body"]["program"] == "cedar_ember" and sent["body"]["grant_id"] == "g1"
    assert len(sent["body"]["request_id"]) >= 32
    assert res["result"] == "reset" and res["cleared"] == ["seven_day"]


def test_claim_without_org_never_posts(monkeypatch):
    monkeypatch.setattr(lr, "_org_uuid", lambda: None)
    monkeypatch.setattr(lr, "_request", lambda *a, **k: pytest.fail("posted without an org"))
    assert lr.claim_grant("g1")["result"] == "auth_error"


def test_unknown_claim_result_reads_as_unavailable(monkeypatch):
    monkeypatch.setattr(lr, "_request", lambda *a, **k: {"result": "something_new"})
    monkeypatch.setattr(lr, "_org_uuid", lambda: "org-1")
    assert lr.claim_grant("g1")["result"] == "unavailable"


def test_watch_claims_once_and_notifies_once(monkeypatch, tmp_path):
    monkeypatch.setattr(lr, "STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(lr, "LOG", str(tmp_path / "log"))
    monkeypatch.setattr(lr, "read_status", lambda: _status(
        grants=[_grant("wk"), _grant("full", "full", clears=("seven_day", "seven_day_opus"))],
        at_limit=True, exhausted=["seven_day"]))
    claims, banners = [], []
    monkeypatch.setattr(lr, "claim_grant", lambda gid: claims.append(gid) or {"result": "reset", "cleared": ["seven_day"], "resets_left": 0})
    monkeypatch.setattr(lr, "_notify", lambda lines, ctx: banners.append(lines))
    import argparse
    assert lr.cmd_watch(argparse.Namespace(expiring_hours=6.0, quiet=True)) == 0
    assert claims == ["wk"]
    assert len(banners) == 1 and any("Used a weekly reset" in ln for ln in banners[0])
    assert sum("New limit reset" in ln for ln in banners[0]) == 2
    state = json.load(open(tmp_path / "state.json"))
    assert set(state["seen"]) == {"wk", "full"}
    # A second run: nothing new, nothing claimed again when the server says not at limit.
    monkeypatch.setattr(lr, "read_status", lambda: _status(grants=[_grant("full", "full", clears=("seven_day", "seven_day_opus"))]))
    assert lr.cmd_watch(argparse.Namespace(expiring_hours=6.0, quiet=True)) == 0
    assert claims == ["wk"] and len(banners) == 1


def test_watch_warns_once_about_a_limit_only_grant_that_expires_soon(monkeypatch, tmp_path):
    monkeypatch.setattr(lr, "STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(lr, "LOG", str(tmp_path / "log"))
    monkeypatch.setattr(lr, "read_status", lambda: _status(grants=[_grant("g", ends=NOW + 10 * 3600)]))
    import datetime as dt

    class _Now(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(NOW, tz) if tz else cls.fromtimestamp(NOW)
    monkeypatch.setattr(lr.dt, "datetime", _Now)
    banners = []
    monkeypatch.setattr(lr, "_notify", lambda lines, ctx: banners.append(lines))
    import argparse
    lr.cmd_watch(argparse.Namespace(expiring_hours=6.0, quiet=True))
    lr.cmd_watch(argparse.Namespace(expiring_hours=6.0, quiet=True))
    warnings = [ln for b in banners for ln in b if "only works at a limit" in ln]
    assert len(warnings) == 1


def test_auth_error_exits_2_without_a_claim(monkeypatch, tmp_path):
    monkeypatch.setattr(lr, "LOG", str(tmp_path / "log"))

    def boom():
        raise lr.AuthError("HTTP 401")
    monkeypatch.setattr(lr, "read_status", boom)
    monkeypatch.setattr(lr, "claim_grant", lambda gid: pytest.fail("claimed on a 401"))
    assert lr.main(["claim", "--auto", "--quiet"]) == 2


def _local_midnight(days_ahead):
    import datetime as dt
    d = dt.datetime.fromtimestamp(NOW).date() + dt.timedelta(days=days_ahead)
    return d.isoformat(), dt.datetime.combine(d, dt.time.min).timestamp()


def test_date_only_expiry_is_the_start_of_that_day():
    iso, midnight = _local_midnight(3)
    g = lr.parse_grant({"id": "d", "resets_left": 1, "ends_at": iso, "clears": ["seven_day"],
                        "usable_now": True, "use_requires_limit": False})
    assert g["ends_date_only"] is True and g["ends_ts"] == midnight
    assert "no time given" in lr.describe_grant(g)


def test_date_only_anytime_grant_is_used_the_day_before():
    """Alex, 2026-10-26: no expiry time given means redeem the day before."""
    iso, midnight = _local_midnight(3)
    s = lr.parse_status({"seven_day": {}, "cedar_ember": {"eligible": True, "grants": [
        {"id": "d", "resets_left": 1, "ends_at": iso, "clears": ["seven_day"], "usable_now": True,
         "use_requires_limit": False, "type": "weekly"}]}})
    day_before_morning = midnight - 20 * 3600
    two_days_before = midnight - 40 * 3600
    assert lr.decide(s, two_days_before, 6.0) == ("none", None)
    assert lr.decide(s, day_before_morning, 6.0)[0] == "expiring"


def test_timed_expiry_keeps_the_short_window():
    s = _status(grants=[_grant("t", requires_limit=False, ends=NOW + 20 * 3600)])
    assert lr.decide(s, NOW, 6.0) == ("none", None)


def test_read_status_records_each_window_of_a_usage_read(monkeypatch, tmp_path):
    log = tmp_path / "usage.jsonl"
    monkeypatch.setattr(lr, "USAGE_LOG", str(log))
    data = {"seven_day": {"utilization": 42.5, "resets_at": "2026-12-23T23:00:00Z"},
            "seven_day_opus": {"utilization": 10.0, "resets_at": None}, "cedar_ember": {}}
    monkeypatch.setattr(lr, "_request", lambda *a, **k: data)
    assert lr.read_status()["windows"]["seven_day"]["utilization"] == 42.5
    lr.read_status()
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    assert len(rows) == 2
    assert rows[0]["seven_day"] == {"utilization": 42.5, "resets_at": "2026-12-23T23:00:00Z"}
    assert rows[0]["seven_day_opus"]["utilization"] == 10.0
    assert "seven_day_sonnet" not in rows[0] and isinstance(rows[0]["ts"], float)


def test_a_usage_log_that_cannot_be_written_does_not_stop_the_read(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setattr(lr, "USAGE_LOG", str(blocker / "usage.jsonl"))
    monkeypatch.setattr(lr, "LOG", str(tmp_path / "log"))
    monkeypatch.setattr(lr, "_request", lambda *a, **k: {"seven_day": {"utilization": 1.0}})
    assert lr.read_status()["windows"]["seven_day"]["utilization"] == 1.0
    assert "usage log write failed" in (tmp_path / "log").read_text()


def _watch_fault(monkeypatch, tmp_path, exc, last_read_hours_ago):
    import datetime as dt
    monkeypatch.setattr(lr, "LOG", str(tmp_path / "log"))
    monkeypatch.setattr(lr, "STATE", str(tmp_path / "state.json"))
    if last_read_hours_ago is not None:
        last = dt.datetime.now() - dt.timedelta(hours=last_read_hours_ago)
        (tmp_path / "state.json").write_text(json.dumps({"last_read": last.isoformat(timespec="seconds")}))

    def boom():
        raise exc
    monkeypatch.setattr(lr, "read_status", boom)
    monkeypatch.setattr(lr, "claim_grant", lambda gid: pytest.fail("claimed after a failed read"))
    return lr.main(["watch", "--quiet"])


def _http(code):
    import urllib.error
    return urllib.error.HTTPError("u", code, "x", {}, None)  # type: ignore[arg-type]


@pytest.mark.parametrize("exc", [
    lambda: __import__("urllib.error").error.URLError("[Errno 8] nodename nor servname"),
    lambda: TimeoutError("handshake"),
    lambda: lr.AuthError("HTTP 401 from /api/oauth/usage"),
    lambda: _http(429),
    lambda: _http(503),
])
def test_watch_defers_a_transient_fault_while_the_last_read_is_recent(monkeypatch, tmp_path, exc):
    assert _watch_fault(monkeypatch, tmp_path, exc(), last_read_hours_ago=2) == 0


def test_watch_fails_when_the_last_good_read_is_stale(monkeypatch, tmp_path):
    import urllib.error
    assert _watch_fault(monkeypatch, tmp_path, urllib.error.URLError("dns"), last_read_hours_ago=30) == 2
    fresh = tmp_path / "never-read"
    fresh.mkdir()
    assert _watch_fault(monkeypatch, fresh, urllib.error.URLError("dns"), last_read_hours_ago=None) == 2


@pytest.mark.parametrize("exc", [lambda: lr.AuthError("HTTP 403 from /x"), lambda: _http(404), lambda: ValueError("bad json")])
def test_watch_still_fails_on_a_fault_that_is_not_transient(monkeypatch, tmp_path, exc):
    assert _watch_fault(monkeypatch, tmp_path, exc(), last_read_hours_ago=1) == 2
