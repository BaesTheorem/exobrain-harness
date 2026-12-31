"""Keyword windows cover the rotation, and the aggregator reports what it cannot see."""

from __future__ import annotations

import datetime as dt
import gzip
import json
import re
import sys

import pytest
from conftest import load_script

angles = load_script("job-search/angles.py")
agg = load_script("job-search/aggregator.py")

TODAY = dt.date.today().isoformat()


def lanes(capsys) -> dict[str, str]:
    angles.cmd_next()
    return {ln.split()[0]: ln for ln in capsys.readouterr().out.splitlines() if ln.strip()}


def test_window_is_longer_than_the_rotation():
    # One failed scan adds a day to the wait.
    assert angles.WINDOW >= angles.rotation_days(json.loads(angles.POOLS.read_text())) + 1


def test_every_title_lane_runs_all_three_titles(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(angles, "STATE", tmp_path / "used.json")
    out = lanes(capsys)
    titles = json.loads((tmp_path / "used.json").read_text())["today"]["titles"]
    for lane in ("hiringcafe", "dice", "nicheboards", "indeed", "moreboards", "jobspy", "freehire", "linkedin"):
        assert all(t in out[lane] for t in titles), lane
        assert f"--days {angles.WINDOW}" in out[lane] or "past_week" in out[lane], lane


def job(title, loc, ats="iCIMS", url="https://x.example/1", scraped=TODAY):
    return {"title": title, "company": "Acme", "ats": ats, "location": loc, "url": url,
            "first_seen": TODAY + "T00:00:00Z", "scraped_at": scraped + "T00:00:00Z"}


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(agg, "STATE", tmp_path / "seen.json")
    monkeypatch.setattr(agg, "comp_floor", lambda: 1)
    monkeypatch.setattr(agg, "onsite_floor", lambda: 1)

    def go(rows):
        files = {"jobs_manifest.json": json.dumps({"chunks": ["c"], "totalJobs": len(rows),
                                                   "last_updated": TODAY + "T00:00:00+00:00"}).encode(),
                 "c": gzip.compress(json.dumps(rows).encode()),
                 agg.WORKDAY_LIST: b'["a|wd1|x", "b|wd1|y"]'}
        monkeypatch.setattr(agg, "fetch", files.__getitem__)
        monkeypatch.setattr(sys, "argv", ["aggregator.py"])
        agg.main()
        return capsys.readouterr().out, json.loads(agg.STATE.read_text())

    return go


@pytest.mark.parametrize("loc", ["Not specified", "3 Locations", ""])
def test_in_lane_title_without_location_is_printed(run, loc):
    out, _ = run([job("Help Desk Analyst", loc)])
    assert "Help Desk Analyst @ Acme" in out.split("LOCATION UNKNOWN")[1]


def test_known_location_still_decides(run):
    out, _ = run([job("Help Desk Analyst", "Boston, MA"), job("Nurse", "Not specified", url="https://x.example/2")])
    assert "@ Acme" not in out


@pytest.mark.parametrize(("title", "shown"), [("Armed Security Officer", False), ("Information Security Analyst", True)])
def test_guard_jobs_stay_out(run, title, shown):
    out, _ = run([job(title, "Not specified")])
    assert (f"{title} @ Acme" in out) is shown


def test_rows_past_the_cap_stay_unseen(run, monkeypatch):
    monkeypatch.setattr(agg, "UNKNOWN_CAP", 1)
    rows = [job("Help Desk Analyst", "", url=f"https://x.example/{i}") for i in range(3)]
    out, seen = run(rows)
    assert "~ TRUNCATED: 2 more" in out
    assert len(seen) == 1


def test_coverage_names_a_dead_platform_and_counts_workday_boards(run):
    old = (dt.date.today() - dt.timedelta(days=9)).isoformat()
    url = "https://a.wd1.myworkdayjobs.com/x/job/Remote/T_1"
    out, _ = run([job("Nurse", "", scraped=old), job("Nurse", "Remote", ats="Workday", url=url)])
    assert f"~ COVERAGE GAP: iCIMS not scraped since {old}" in out
    assert re.search(r"Workday boards .*: 1 of 2 listed", out)
    assert "GAP: Workday" not in out
