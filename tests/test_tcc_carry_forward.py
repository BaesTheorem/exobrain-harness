"""maintenance/tcc_carry_forward.py: which identity the Full Disk Access report asks about.

The TCC databases are never opened here: a temporary database stands in.
"""
from __future__ import annotations

import importlib.util
import plistlib
import sqlite3
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def tcc(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("tcc_under_test", REPO / "maintenance" / "tcc_carry_forward.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    db = tmp_path / "TCC.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE access (service TEXT, client TEXT, auth_value INTEGER)")
        conn.execute("INSERT INTO access VALUES ('kTCCServiceSystemPolicyAllFiles', 'com.anthropic.claude-code', 2)")
    monkeypatch.setattr(mod, "SYSTEM_TCC_DB", db)
    monkeypatch.setattr(mod, "STATE_FILE", tmp_path / "state" / "tcc-report")
    return mod


def _bundle(tmp_path):
    live = tmp_path / "claude.app" / "Contents" / "MacOS" / "claude"
    live.parent.mkdir(parents=True)
    live.write_text("x")
    (live.parent.parent / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.anthropic.claude-code"}))
    return live


def test_report_reads_the_bundle_id_of_a_bundled_cli(tcc, tmp_path):
    live = _bundle(tmp_path)
    tcc.write_report(live, 0, 0)
    report = dict(ln.split("=", 1) for ln in tcc.STATE_FILE.read_text().splitlines())
    assert report["claude_fda"] == "allowed"
    assert report["claude_client"] == "com.anthropic.claude-code"
    assert report["claude_path"] == str(live), "the hook compares this with the path on PATH"


def test_a_bare_binary_is_still_known_by_its_path(tcc, tmp_path):
    bare = tmp_path / "versions" / "2.1.300"
    assert tcc.tcc_client(bare) == str(bare)
    assert tcc.read_fda(tcc.tcc_client(bare)) == "unset"


def test_an_unreadable_bundle_falls_back_to_the_path(tcc, tmp_path):
    live = _bundle(tmp_path)
    (live.parent.parent / "Info.plist").write_text("not a plist")
    assert tcc.tcc_client(live) == str(live)
