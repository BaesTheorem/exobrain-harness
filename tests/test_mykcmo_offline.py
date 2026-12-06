"""mykcmo: a scheduled run with no network is a deferral (exit 0, no banner), and a real failure still fails.

The two launchd jobs (the daily update requests and the API key watch) ended with a traceback and exit 1 when
the Mac had no network. No test here reaches the network or the city: the API calls are replaced.
"""

import sys
import types
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mykcmo"))

import auto_updates  # noqa: E402
import civicapi  # noqa: E402
import refresh_key  # noqa: E402

NO_DNS = urllib.error.URLError(OSError(8, "nodename nor servname provided, or not known"))
HTTP_500 = urllib.error.HTTPError("https://example.invalid", 500, "Server Error", None, None)  # type: ignore[arg-type]


@pytest.fixture
def calls(monkeypatch):
    """Records each notification or subprocess the job starts, and starts none."""
    made = []
    monkeypatch.setattr(auto_updates.subprocess, "run", lambda *a, **k: made.append(a))
    monkeypatch.setattr(refresh_key, "notify", lambda *a, **k: made.append(a))
    monkeypatch.setattr(refresh_key, "refresh", lambda: made.append("refresh") or 0)
    monkeypatch.setattr(auto_updates, "load_env", lambda: None)
    return made


def fake_server(monkeypatch, behavior):
    mod = types.ModuleType("server")
    mod.request_311_updates = behavior  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "server", mod)


def raises(exc):
    def f(*a, **k):
        raise exc
    return f


def test_update_job_defers_when_offline(monkeypatch, calls, capsys):
    fake_server(monkeypatch, raises(NO_DNS))
    assert auto_updates.main() == 0
    assert calls == []
    assert "offline, deferred" in capsys.readouterr().out


def test_update_job_defers_on_a_timeout(monkeypatch, calls):
    fake_server(monkeypatch, raises(TimeoutError("timed out")))
    assert auto_updates.main() == 0
    assert calls == []


def test_update_job_still_fails_on_a_server_error(monkeypatch, calls):
    fake_server(monkeypatch, raises(HTTP_500))
    with pytest.raises(urllib.error.HTTPError):
        auto_updates.main()


def test_update_job_reports_a_failed_request(monkeypatch, calls):
    # Positive control: the job is not quiet about a request that the city refused.
    fake_server(monkeypatch, lambda **k: {"ok": False, "results": [{"ok": False, "error": "refused", "raw": "x"}]})
    assert auto_updates.main() == 1
    assert len(calls) == 1


def test_key_watch_defers_when_offline(monkeypatch, calls, capsys):
    monkeypatch.setattr(civicapi, "check", raises(NO_DNS))
    monkeypatch.setattr(sys, "argv", ["refresh_key.py", "--auto", "--notify"])
    assert refresh_key.main() == 0
    assert calls == []
    assert "offline, probe deferred" in capsys.readouterr().err


def test_key_check_by_hand_says_offline(monkeypatch, calls):
    monkeypatch.setattr(civicapi, "check", raises(NO_DNS))
    assert refresh_key.check() == refresh_key.OFFLINE != 0


def test_key_watch_still_alerts_on_a_server_error(monkeypatch, calls):
    monkeypatch.setattr(civicapi, "check", raises(HTTP_500))
    monkeypatch.setattr(sys, "argv", ["refresh_key.py", "--auto", "--notify"])
    assert refresh_key.main() == 1
    assert len(calls) == 1 and "refresh" not in calls


def test_key_watch_still_refreshes_a_rejected_key(monkeypatch, calls):
    monkeypatch.setattr(civicapi, "check", raises(civicapi.KeyRejected("Invalid API Signature")))
    monkeypatch.setattr(sys, "argv", ["refresh_key.py", "--auto", "--notify"])
    assert refresh_key.main() == 0
    assert calls[0] == "refresh" and len(calls) == 2
