"""The Scorebug publisher: fantasy/dashboard/server.py.

The publisher runs the snapshot in a thread for as long as the job is up, so
two things must hold. A run that exits 0 with a fault on its stderr (the
kickoff view raised, and the games show the lineups as set) leaves a record
and, for a kickoff fault, one alert. And no run ends the thread: launchd
restarts a dead process, not a dead thread, and the error log holds two
deaths from a snapshot that passed its timeout.

No network, no snapshot and no notification: each test gets its own copy of
the module with `subprocess` and `time` replaced, and a command that a test
did not plan fails the test.
"""

import importlib.util
import subprocess
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

PATH = Path(__file__).resolve().parent.parent / "fantasy" / "dashboard" / "server.py"
KICK = "kickoff view failed, the lineups as set stand: KeyError: 'hazard'"
TABLE = "snapshot: season table skipped (Network error reaching ESPN)"
TUE, MON, NEXT_TUE = datetime(2026, 12, 15, 18, 0), datetime(2026, 12, 21, 22, 0), datetime(2026, 12, 22, 9, 0)


class Stop(BaseException):
    """Ends `loop` from the test's `sleep`."""


def unplanned(*a, **k):
    raise AssertionError(f"a test ran a real command: {a[0] if a else k}")


@pytest.fixture
def mod(monkeypatch):
    spec = importlib.util.spec_from_file_location("ff_dash_server", PATH)
    assert spec is not None and spec.loader is not None
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "subprocess", SimpleNamespace(run=unplanned))
    monkeypatch.setattr(m, "time", SimpleNamespace(sleep=unplanned))
    return m


def done(rc=0, out='{"ok": true}', err=""):
    return lambda *a, **k: SimpleNamespace(returncode=rc, stdout=out, stderr=err)


def test_the_contained_faults_are_the_stderr_lines_one_time_each_in_order(mod):
    assert mod.contained("") == [] and mod.contained("\n  \n") == []        # a clean run: nothing
    six_games = "\n".join([KICK] * 3 + [TABLE] + [KICK] * 3) + "\n"
    assert mod.contained(six_games) == [KICK, TABLE]                        # one line for each fault, first seen first
    assert mod.contained("  " + "x" * 400) == ["x" * 300]                    # cut, with the indent gone


def test_a_fault_costs_one_log_line_and_its_end_costs_one(mod, capsys):
    assert mod.note_faults("", "t0") == [] and capsys.readouterr().err == ""           # clean from the start: no line
    assert mod.note_faults(KICK, "t1") == [KICK]
    assert capsys.readouterr().err == f"t1 snapshot contained a fault: {KICK}\n"
    assert mod.note_faults(KICK + "\n" + KICK, "t2") == [] and capsys.readouterr().err == ""  # it stays: no new line
    assert mod.note_faults(KICK + "\n" + TABLE, "t3") == [TABLE]                              # a second fault: its line only
    assert capsys.readouterr().err == f"t3 snapshot contained a fault: {TABLE}\n"
    assert mod.status["faults"] == [KICK, TABLE]                                              # and /status has both
    assert mod.note_faults(TABLE, "t4") == [] and capsys.readouterr().err == ""               # one of two ends: no line
    assert mod.note_faults("", "t5") == [] and mod.status["faults"] == []
    assert capsys.readouterr().err == "t5 snapshot runs clean again\n"
    assert mod.note_faults(KICK, "t6") == [KICK]                                              # and it is new when it returns
    assert capsys.readouterr().err == f"t6 snapshot contained a fault: {KICK}\n"


def test_a_kickoff_fault_pings_once_for_a_kind_and_a_fantasy_week(mod, monkeypatch):
    sent = []
    monkeypatch.setattr(mod, "send", lambda msg, kind, context: sent.append((msg, kind, context)))
    assert mod.ping([TABLE], TUE) == [] and not sent                        # a skipped table can clear by itself: no ping
    assert mod.ping([TABLE, KICK], TUE) == ["KeyError"]
    msg, kind, context = sent[0]
    assert msg == ("Scorebug: the kickoff view failed (KeyError: 'hazard'). The games show the lineups as set until "
                   "the fault is repaired.")
    assert kind == "KeyError" and KICK in context
    assert mod.ping([KICK], TUE) == [] and mod.ping([KICK.replace("hazard", "wire")], MON) == []  # same kind, same week
    assert len(sent) == 1                                                   # Monday night is still Tuesday's week
    other = KICK.replace("KeyError: 'hazard'", "ZeroDivisionError: float division by zero")
    assert mod.ping([KICK, other], MON) == ["ZeroDivisionError"] and len(sent) == 2   # a second kind goes out
    assert mod.ping([KICK], NEXT_TUE) == ["KeyError"] and len(sent) == 3    # and the next week starts on Tuesday
    assert mod.ping(["kickoff view failed, the lineups as set stand: KeyError:"], NEXT_TUE) == []  # no text, same kind


def test_the_ping_is_a_banner_and_a_discord_dm_with_no_command_in_it(mod, monkeypatch):
    calls = []
    monkeypatch.setattr(mod, "subprocess", SimpleNamespace(run=lambda argv, **k: calls.append((argv, k))))
    assert mod.ping([KICK], TUE) == ["KeyError"]
    (argv, kw), = calls
    assert argv[0] == str(mod.NOTIFY) and argv[1].startswith("Scorebug: the kickoff view failed (KeyError")
    assert "--discord" in argv and argv[argv.index("--id") + 1] == "scorebug-kickoff-view-KeyError"
    assert argv[argv.index("--context") + 1].endswith(f"Log: {mod.ERROR_LOG}")
    assert kw["timeout"] == 20 and kw["check"] is False                     # a slow sender cannot hold the publisher
    assert not any("cmd:" in a for a in argv)                               # the fault text is data, never a target


def test_a_ping_that_cannot_go_out_is_logged_and_not_sent_again(mod, monkeypatch, capsys):
    tries = []

    def send(msg, kind, context):
        tries.append(kind)
        raise subprocess.TimeoutExpired(cmd="mist-notify", timeout=20)

    monkeypatch.setattr(mod, "send", send)
    assert mod.ping([KICK], TUE) == ["KeyError"]                            # it does not raise
    assert "kickoff fault ping failed: TimeoutExpired" in capsys.readouterr().err
    assert mod.ping([KICK], TUE) == [] and tries == ["KeyError"]            # the mark came first: one try


def test_a_run_that_exits_0_with_a_kickoff_fault_leaves_a_record_and_one_ping(mod, monkeypatch, capsys):
    sent = []
    monkeypatch.setattr(mod, "send", lambda msg, kind, context: sent.append(kind))
    monkeypatch.setattr(mod, "subprocess", SimpleNamespace(run=done(err=KICK + "\n" + KICK + "\n")))
    mod.once()
    assert mod.status["faults"] == [KICK] and mod.status["result"] == '{"ok": true}' and sent == ["KeyError"]
    assert capsys.readouterr().err == f"{mod.status['last']} snapshot contained a fault: {KICK}\n"
    mod.once()                                                              # the same fault two minutes later
    assert sent == ["KeyError"] and capsys.readouterr().err == ""
    monkeypatch.setattr(mod, "subprocess", SimpleNamespace(run=done()))
    mod.once()
    assert mod.status["faults"] == [] and capsys.readouterr().err.endswith("snapshot runs clean again\n")


def test_a_run_that_fails_is_logged_and_says_nothing_of_the_contained_faults(mod, monkeypatch, capsys):
    monkeypatch.setattr(mod, "send", unplanned)
    mod.status["faults"] = [KICK]
    monkeypatch.setattr(mod, "subprocess", SimpleNamespace(run=done(rc=1, out="", err="Network error reaching ESPN")))
    mod.once()
    assert capsys.readouterr().err == f"{mod.status['last']} snapshot failed: Network error reaching ESPN\n"
    assert mod.status["faults"] == [KICK]                                   # a run that did not finish clears nothing


def test_a_run_that_raises_does_not_end_the_loop(mod, monkeypatch, capsys):
    runs, naps = [], []

    def run(*a, **k):
        runs.append(a[0])
        if len(runs) == 1:
            raise subprocess.TimeoutExpired(cmd="snapshot.py --post", timeout=600)   # what ended the thread before
        return SimpleNamespace(returncode=0, stdout='{"ok": true}', stderr="")

    def sleep(seconds):
        naps.append(seconds)
        if len(naps) == 2:
            raise Stop

    monkeypatch.setattr(mod, "subprocess", SimpleNamespace(run=run))
    monkeypatch.setattr(mod, "time", SimpleNamespace(sleep=sleep))
    with pytest.raises(Stop):
        mod.loop()
    assert len(runs) == 2 and mod.status["result"] == '{"ok": true}'        # the run after the timeout went out
    err = capsys.readouterr().err
    assert err.count("snapshot run raised: TimeoutExpired") == 1 and err.count("\n") == 1
    assert set(naps) <= {mod.GAME_GAP, mod.IDLE_GAP}
