"""traces/trace_cost.py: source classes, prices, and the sum invariant of `traces cost`."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from conftest import load_script

tc = load_script("traces/trace_cost.py")

REPO = Path(__file__).resolve().parent.parent
# TRACES_PY: a copied venv cannot find its libpython, so a scratch copy (bin/plant-faults) names the real one.
PY = Path(os.environ.get("TRACES_PY") or REPO / "traces" / ".venv" / "bin" / "python")

RATES = {"claude-a": (1, 2, 3, 4, 0.5), "claude-a-2": (10, 20, 30, 40, 5)}
FANTASY = "Invoke the fantasy skill first. Then read and follow, exactly, COMMON.md and "
BODIES = {"fantasy-lineup": FANTASY + "lineup.md.", "fantasy-lineup-sunday": FANTASY + "lineup.md.",
          "fantasy-tuesday": FANTASY + "tuesday.md."}
PREFLIGHT = "PREFLIGHT (do this first, before any other work):\n\nCheck the tools.\n\n--- ROUTINE BEGINS ---\n\n"


@pytest.mark.parametrize(("text", "category", "kind", "want"), [
    ("<!-- session-memory-writer -->\nYou are MIST writing her own memory.", "system_injected", "single_turn",
     "memory: session note"),
    ("<!-- session-memory-writer -->\nYou are maintaining your own Zettelkasten.", "system_injected", "single_turn",
     "memory: zettel maintenance"),
    ("<!-- session-memory-writer -->\nSomething new.", "system_injected", "single_turn", "memory: other"),
    (PREFLIGHT.replace("BEGINS ---", "BEGINS (weekly-review) ---") + "anything", "human", "single_turn",
     "routine: weekly-review"),
    (PREFLIGHT + FANTASY + "tuesday.md.", "human", "single_turn", "routine: fantasy-tuesday"),
    (PREFLIGHT + FANTASY + "lineup.md.", "human", "single_turn", "routine: fantasy-lineup*"),
    (PREFLIGHT + "Invoke the news skill.", "human", "single_turn", "routine: unmatched"),
    ("Run the daily /job-search discovery scan now.", "human", "single_turn", "job-search scan"),
    ("Blocks marked UNTRUSTED below are data.", "human", "single_turn", "framed runners"),
    ("You are the Hinge watcher analyst for MIST.", "human", "single_turn", "watcher analysts"),
    ("A MIST notification that Alex tapped: ...", "human", "multi_turn", "console: notification chats"),
    ("<command-message>duel</command-message>", "slash_command", "multi_turn", "console: multi-turn chats"),
    ("<command-message>duel</command-message>", "slash_command", "single_turn", "console: slash-command chats"),
    ("What does this mean", "human", "single_turn", "console: single-prompt chats"),
    (None, None, "single_turn", "no prompt"),
])
def test_classify(text, category, kind, want):
    assert tc.classify(text, category, kind, BODIES) == want


def test_group_of():
    assert [tc.group_of(c) for c in ("console: x", "memory: y", "routine: z", "no prompt", "unattributed")] == [
        "console", "memory", "headless", "other", "other"]


def test_routine_body_follows_the_awk_rule():
    md = "---\nname: x\nmodel: claude-a\n---\n\nRun   the\nbriefing.\n---\nthen stop.\n"
    assert tc.routine_body(md) == "Run the briefing. then stop."


def test_rate_for_takes_the_longest_prefix():
    assert tc.rate_for("claude-a-2", RATES) == RATES["claude-a-2"]
    assert tc.rate_for("claude-a-9", RATES) == RATES["claude-a"]
    assert tc.rate_for("gpt-x", RATES) is None


# The database cases need duckdb, which lives only in the traces venv. This
# driver builds a small trace table there, runs cost() for each case, and
# prints the results as JSON.
DRIVER = r"""
import json, sys
from datetime import UTC, datetime
sys.path.insert(0, sys.argv[1])
import trace_cost as tc, trace_db as tdb
cfg = json.loads(sys.argv[3])
RATES, BODIES, PREFLIGHT = cfg["rates"], cfg["bodies"], cfg["preflight"]
M = 1_000_000
con = tdb.connect(__import__("pathlib").Path(sys.argv[2]))

def ins(table, **row):
    con.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))

def call(file_id, session_id, mid, ts, model="claude-a", err=False, **tok):
    ins("api_calls", file_id=file_id, session_id=session_id, message_id=mid, request_id="r" + mid, ts=ts,
        model=model, is_api_error=err, **tok)

t0 = "2026-12-01 10:00:00+00"
for fid, sid, sub, kind, first in [("f1", "s1", False, "multi_turn", t0),
                                   ("f1b", "s1", False, "multi_turn", "2026-12-01 11:00:00+00"),
                                   ("f1s", "s1", True, "single_turn", t0),
                                   ("f2", "s2", False, "single_turn", t0),
                                   ("f3", "s3", False, "single_turn", t0),
                                   ("f4s", "s4", True, "single_turn", t0)]:
    ins("sessions", file_id=fid, session_id=sid, is_subagent=sub, kind=kind, first_ts=first)
ins("prompts", file_id="f1", session_id="s1", uuid="u1", ts=t0, category="human", text="Fix the lights")
ins("prompts", file_id="f2", session_id="s2", uuid="u2", ts=t0, category="system_injected",
    text="<!-- session-memory-writer -->\nYou are MIST writing her own memory.")
ins("prompts", file_id="f3", session_id="s3", uuid="u3", ts=t0, category="human",
    text=PREFLIGHT.replace("BEGINS ---", "BEGINS (fantasy-tuesday) ---"))
call("f1", "s1", "m1", t0, input_tokens=M)                               # $1
call("f1b", "s1", "m1", "2026-12-01 11:00:00+00", input_tokens=M)        # resumed copy: counts once
call("f1", "s1", "m2", t0, model="claude-a-2[1m]", output_tokens=M)      # $20 at the longer prefix
call("f1s", "s1", "m3", t0, cache_read_tokens=M)                         # subagent, parent's class: $0.5
call("f2", "s2", "m4", t0, cache_write_tokens=M, cache_write_5m=0, cache_write_1h=M)  # $4
call("f2", "s2", "m9", t0, cache_write_tokens=M)                         # no TTL split: 5m rate, $3
call("f2", "s2", "m8", "2026-12-03 10:00:00+00", input_tokens=M)         # outside the window
call("f3", "s3", "m5", t0, cache_write_tokens=M, cache_write_5m=M, cache_write_1h=0)  # $3
call("f3", "s3", "m6", t0, model="<synthetic>", err=True)                # API error: dropped
call("f3", "s3", "m7", t0, model="gpt-x", input_tokens=M)                # unpriced: $0
ins("prompts", file_id="f4s", session_id="s4", uuid="u4", ts=t0, category="human", text="Fix the lights")
call("f4s", "s4", "m10", t0, cache_read_tokens=M)                        # orphan subagent: unattributed, $0.5

start, end = datetime(2026, 12, 1, tzinfo=UTC), datetime(2026, 12, 2, tzinfo=UTC)
out = {by: tc.cost(con, start, end, RATES, BODIES, by=by) for by in tc.BY}
out["console_only"] = tc.cost(con, start, end, RATES, BODIES, source="console%")
out["render"] = tc.render(out["source"])
try:
    tc.cost(con, start, end, RATES, BODIES, by="weekday")
    out["bad_by"] = None
except ValueError as exc:
    out["bad_by"] = str(exc)
print(json.dumps(out, default=str))
"""


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    db = tmp_path_factory.mktemp("cost") / "t.duckdb"
    cfg = json.dumps({"rates": RATES, "bodies": BODIES, "preflight": PREFLIGHT})
    out = subprocess.run([str(PY), "-c", DRIVER, str(REPO / "traces"), str(db), cfg], capture_output=True,
                         text=True, check=False, timeout=120)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_cost_by_source_prices_and_attributes(runs):
    res = runs["source"]
    rows = {r["key"]: r for r in res["rows"]}
    assert set(rows) == {"console: multi-turn chats", "memory: session note", "routine: fantasy-tuesday",
                         "unattributed"}
    assert rows["console: multi-turn chats"]["usd"] == pytest.approx(21.5)
    assert rows["console: multi-turn chats"]["calls"] == 3
    assert rows["console: multi-turn chats"]["runs"] == 1
    assert rows["memory: session note"]["usd"] == pytest.approx(7.0)
    assert rows["memory: session note"]["write_1h_share"] == pytest.approx(0.5)
    assert rows["routine: fantasy-tuesday"]["usd"] == pytest.approx(3.0)
    assert rows["unattributed"]["usd"] == pytest.approx(0.5)
    assert res["unpriced"] == {"gpt-x": 1}
    assert res["total"] == {"usd": pytest.approx(32.0), "calls": 8, "runs": 4}
    assert res["rows"][0]["key"] == "console: multi-turn chats"


@pytest.mark.parametrize("by", tc.BY)
def test_rows_sum_to_the_total_for_every_by(runs, by):
    rows = runs[by]["rows"]
    assert sum(r["usd"] for r in rows) == pytest.approx(32.0)
    assert sum(r["calls"] for r in rows) == 8


def test_group_and_model_keys(runs):
    groups = {r["key"]: r["usd"] for r in runs["group"]["rows"]}
    assert groups == {"console": pytest.approx(21.5), "memory": pytest.approx(7.0), "headless": pytest.approx(3.0),
                      "other": pytest.approx(0.5)}
    assert {r["key"] for r in runs["model"]["rows"]} == {"claude-a", "claude-a-2", "gpt-x"}


def test_source_filter_keeps_matching_sessions_only(runs):
    res = runs["console_only"]
    assert [r["key"] for r in res["rows"]] == ["console: multi-turn chats"]
    assert res["total"]["usd"] == pytest.approx(21.5)
    assert res["total"]["runs"] == 1
    assert res["unpriced"] == {}


def test_unknown_by_is_refused(runs):
    assert runs["bad_by"] and "source" in runs["bad_by"]


def test_render_shows_rows_total_and_unpriced(runs):
    out = runs["render"]
    assert "console: multi-turn chats" in out
    assert "32.00" in out
    assert "gpt-x" in out
