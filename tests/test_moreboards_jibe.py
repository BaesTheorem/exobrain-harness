"""The Jibe lane of moreboards.py while the vendor (iCIMS) is down, and after."""

from __future__ import annotations

import json

import pytest
from conftest import load_script

mb = load_script("job-search/moreboards.py")

TABLE = ("| __Job Title__ | __Location__ |\n| :--- | :--- |\n"
         "| IT Support Technician | Olathe, KS, US |\n| IT Support Technician | Chandler, AZ, US |")
LIST_PAGE = "<script>var content = " + json.dumps({"a": [{"fields": {"content": TABLE}}]}) + "; var z = {};</script>"
API = json.dumps({"jobs": [{"data": {"title": "Help Desk", "full_location": "Olathe, KS", "slug": "7"}}]})


@pytest.fixture
def web(monkeypatch):
    """Serve planted answers by URL prefix and record each request."""
    answers: dict[str, str | Exception] = {}
    calls: list[str] = []

    def http(url, body=None, headers=None):
        calls.append(url)
        got = next(v for k, v in answers.items() if url.startswith(k))
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr(mb, "http", http)
    monkeypatch.setattr(mb, "_jibe_down", {})
    monkeypatch.setattr(mb, "_garmin_rows", [])
    return answers, calls


def test_working_api_is_used(web):
    answers, calls = web
    answers["https://careers.garmin.com/api"] = API
    rows = mb.jibe("garmin")("help desk", 3)
    assert [r["title"] for r in rows] == ["Help Desk"]
    assert len(calls) == 1


def test_garmin_outage_reads_static_list(web):
    answers, calls = web
    answers["https://careers.garmin.com/api"] = "<!doctype html>"
    answers[mb.GARMIN_LIST] = LIST_PAGE
    fetch = mb.jibe("garmin")
    rows = fetch("help desk", 3)
    assert fetch("security", 3) == rows
    assert len(calls) == 2  # one API try and one list page, whatever the query count
    assert len({r["url"] for r in rows}) == 2
    assert [mb.gate(r, 1, 1)[0] for r in rows] == ["lead", "decline"]


@pytest.mark.parametrize("answer", ["<!doctype html>", TimeoutError("timed out")])
def test_other_outage_fails_once_with_reason(web, answer):
    answers, calls = web
    answers["https://jobs.bjc.org/api"] = answer
    fetch = mb.jibe("bjc")
    for q in ("a", "b"):
        with pytest.raises(RuntimeError, match="down or moved|no answer"):
            fetch(q, 3)
    assert len(calls) == 1


def test_garmin_without_list_is_an_error(web):
    answers, _ = web
    answers["https://careers.garmin.com/api"] = "<!doctype html>"
    answers[mb.GARMIN_LIST] = "<html>Job search is back</html>"
    with pytest.raises(RuntimeError, match="no static job list"):
        mb.jibe("garmin")("x", 3)
