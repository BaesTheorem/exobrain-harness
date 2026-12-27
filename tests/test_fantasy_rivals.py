"""fantasy/espncli/rivals.py: a league scan that fails must show in the read.

Until 2026-12-26 `build` caught each fault of the league scan and went on with
no engagement data. The scan then read 13 MB for each closed week and ran into
its 180 s limit, so the board had empty TIER and FIX columns and nothing said
why. No network here: the scan's process is a stub.
"""

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "fantasy"))

from espncli import rivals  # noqa: E402

OUT = {"at": 0, "week": 16, "me": 1, "board": [{"team_id": 1, "priority": 4}], "events": {}, "changes": [], "wire": [],
       "opponent": None, "race": [], "market": {"in_review": []}, "names": {}, "base_rates": {}}


def _scan(monkeypatch, stdout="", stderr="", code=0, raises=None):
    def run(cmd, **kw):
        assert kw["timeout"] == rivals.SCAN_LIMIT
        if raises:
            raise raises
        return subprocess.CompletedProcess(cmd, code, stdout, stderr)
    monkeypatch.setattr(rivals.subprocess, "run", run)
    return rivals.engagement()


def test_a_good_scan_gives_a_row_for_each_team_and_no_cause(monkeypatch):
    scan, cause = _scan(monkeypatch, stdout='{"teams": [{"team_id": 3, "tier": "active"}, {"team_id": 5, "tier": "absent"}]}')
    assert (sorted(scan), scan[5]["tier"], cause) == ([3, 5], "absent", None)


def test_a_scan_that_runs_into_the_limit_gives_the_cause(monkeypatch):
    scan, cause = _scan(monkeypatch, raises=subprocess.TimeoutExpired("league-scan", rivals.SCAN_LIMIT))
    assert (scan, cause) == ({}, "no answer in 180 s")


def test_a_scan_that_dies_gives_its_exit_code_and_keeps_its_text_local(monkeypatch, capsys):
    scan, cause = _scan(monkeypatch, stdout="", stderr="HTTP Error 401: leagues/8675309", code=1)
    assert (scan, cause) == ({}, "exit 1, no table")           # the cause goes to the Worker: no text from the scan in it
    assert "8675309" in capsys.readouterr().err                # the detail is on stderr for the local log
    scan, cause = _scan(monkeypatch, stdout='{"error": "x"}')
    assert (scan, cause) == ({}, "exit 0, no table")


def test_the_brief_says_that_the_scan_failed(monkeypatch):
    assert not any("LEAGUE SCAN" in line for line in rivals.brief({**OUT, "scan_error": None}))
    lines = rivals.brief({**OUT, "scan_error": "no answer in 180 s"})
    assert lines[1] == "LEAGUE SCAN FAILED (no answer in 180 s): tier and fix rate are missing from this read."
