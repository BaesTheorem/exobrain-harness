"""fantasy/bin/routine-guard: the weekday gate in front of the on-time wrapper.

The catch-up rule (2026-12-16): the network was down for the whole Tuesday
window on 2026-12-15, the wrapper never runs outside its window, and the
week's fantasy-tuesday run was lost. A day written 2>3 lets Wednesday run it,
only when the marker shows that Tuesday's run did not finish.
"""

import os
import subprocess
import time
from pathlib import Path

GUARD = Path(__file__).resolve().parent.parent / "fantasy" / "bin" / "routine-guard"
ROUTINE = "test-routine"


def at(day: str) -> int:
    """Epoch seconds for 19:00 local time on `day` (YYYY-MM-DD)."""
    return int(time.mktime(time.strptime(f"{day} 19:00", "%Y-%m-%d %H:%M")))


def guard(tmp_path: Path, days: str, day: str, marker: str | None = None) -> str:
    home = tmp_path / "home"
    (home / ".mist" / "routine-markers").mkdir(parents=True, exist_ok=True)
    mk = home / ".mist" / "routine-markers" / f"{ROUTINE}.lastrun"
    if marker is None:
        mk.unlink(missing_ok=True)
    else:
        mk.write_text(marker + "\n")
    stub = tmp_path / "ontime.sh"
    stub.write_text('echo "RAN $*"\n')
    (tmp_path / "zzz-file").write_text("")   # a bare * must not expand to this
    env = {**os.environ, "HOME": str(home), "ROUTINE_GUARD_NOW": str(at(day)), "ROUTINE_ONTIME": str(stub)}
    res = subprocess.run(["/bin/bash", str(GUARD), days, ROUTINE, "18:00", "23:30"], env=env,
                         cwd=tmp_path, capture_output=True, text=True, timeout=20, check=True)
    return res.stdout


# 2026-12-14 is a Monday, 12-15 a Tuesday, 12-16 a Wednesday, 12-17 a Thursday.

def test_the_scheduled_day_runs(tmp_path):
    assert f"RAN {ROUTINE} 18:00 23:30" in guard(tmp_path, "2>3", "2026-12-15", "2026-12-08")
    assert "RAN" in guard(tmp_path, "2", "2026-12-15")
    assert "RAN" in guard(tmp_path, "0,1,4", "2026-12-14")
    assert "RAN" in guard(tmp_path, "*", "2026-12-17")


def test_the_catch_up_day_runs_only_when_the_due_run_did_not_finish(tmp_path):
    out = guard(tmp_path, "2>3", "2026-12-16", "2026-12-08")
    assert "CATCH-UP" in out and "RAN" in out, "12-15 never finished: Wednesday runs it"
    assert "RAN" in guard(tmp_path, "2>3", "2026-12-16", None), "no marker at all: run"
    done = guard(tmp_path, "2>3", "2026-12-16", "2026-12-15")
    assert "RAN" not in done and "SKIP" in done, "Tuesday finished: no second run"
    again = guard(tmp_path, "2>3", "2026-12-16", "2026-12-16")
    assert "RAN" not in again, "the catch-up already ran today"


def test_other_days_and_plain_lists_do_not_catch_up(tmp_path):
    assert "RAN" not in guard(tmp_path, "2>3", "2026-12-17", "2026-12-08"), "Thursday is neither day"
    assert "RAN" not in guard(tmp_path, "2", "2026-12-16", "2026-12-08"), "no > in the list: no catch-up"
    assert "RAN" not in guard(tmp_path, "0,1,4", "2026-12-15")
