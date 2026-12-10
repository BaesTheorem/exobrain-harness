"""bin/launchd-history: launchd's log lines become runs, one time each."""

import importlib.machinery
import importlib.util
import pathlib

_PATH = pathlib.Path(__file__).resolve().parent.parent / "bin" / "launchd-history"
_loader = importlib.machinery.SourceFileLoader("launchd_history", str(_PATH))
_spec = importlib.util.spec_from_loader("launchd_history", _loader)
assert _spec is not None
lh = importlib.util.module_from_spec(_spec)
_loader.exec_module(lh)
lh.UID = 501

DAY = "2026-12-10"


def line(hms, label, pid, msg, uid=501):
    who = f"gui/{uid}/{label}" + (f" [{pid}]" if pid else "")
    return f"{DAY} {hms}.000100 ({who}) <Notice>: {msg}\n"


def spawn(hms, label, pid, why="interval"):
    return line(hms, label, pid, f"Successfully spawned mist-launch[{pid}] because {why}")


def done(hms, label, pid, how="exit(0)", ms=1000):
    return line(hms, label, pid, f"exited due to {how}, ran for {ms}ms")


def store(tmp_path, monkeypatch, listing=""):
    """A fresh store, with a fixed `launchctl list` so no test asks the real launchd."""
    fake = tmp_path / "launchctl-list.txt"
    fake.write_text("PID\tStatus\tLabel\n" + listing)
    monkeypatch.setenv("LAUNCHD_HISTORY_LAUNCHCTL_LIST", str(fake))
    return lh.connect(tmp_path / "runs.db")


def write_log(tmp_path, text, name="launchd.log"):
    logs = tmp_path / "logs"
    logs.mkdir(exist_ok=True)
    (logs / name).write_text(text)
    return logs


def rows(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM runs ORDER BY start")]


def test_classify_names_each_kind_of_end():
    assert lh.classify("exit(0)") == ("ok", 0, None)
    assert lh.classify("exit(75)") == ("defer", 75, None)
    assert lh.classify("exit(1)")[:2] == ("fail", 1)
    assert lh.classify("SIGKILL | sent by launchd[1]")[0] == "kill"
    assert lh.classify("SIGTERM | sent by launchd[1]")[0] == "term"
    assert lh.classify("exit reason (namespace: 1 code: 0x9) - JETSAM_REASON_MEMORY_IDLE_EXIT")[0] == "term"
    assert lh.classify("exit reason (namespace: 1 code: 0x2) - JETSAM_REASON_MEMORY_HIGHWATER")[0] == "kill"


def test_parse_line_ignores_apple_apps_and_other_users():
    assert lh.parse_line(spawn("10:00:00", "com.exobrain.a", 11).encode())["kind"] == "spawn"
    assert lh.parse_line(done("10:00:01", "com.exobrain.a", 11).encode())["cls"] == "ok"
    assert lh.parse_line(spawn("10:00:00", "com.apple.mdworker", 12).encode()) is None
    assert lh.parse_line(spawn("10:00:00", "application.com.x.1.2", 13).encode()) is None
    assert lh.parse_line(spawn("10:00:00", "com.exobrain.a", 14).replace("gui/501", "gui/502").encode()) is None
    assert lh.parse_line(line("10:00:00", "com.exobrain.a", 15, "service state: running").encode()) is None


def test_ingest_two_times_gives_the_same_rows(tmp_path, monkeypatch):
    conn = store(tmp_path, monkeypatch)
    logs = write_log(tmp_path, spawn("10:00:00", "com.exobrain.a", 11) + done("10:00:03", "com.exobrain.a", 11, ms=3000)
                     + spawn("10:05:00", "com.exobrain.a", 12) + done("10:05:02", "com.exobrain.a", 12, "exit(1)", 2000))
    first = lh.ingest(conn, logs)
    assert first["ok"] and first["added"] == 4
    before = rows(conn)
    # A full second read: wipe the mark so every line is offered again.
    conn.execute("DELETE FROM meta WHERE k = 'high_water'")
    conn.commit()
    assert lh.ingest(conn, logs)["added"] == 0
    assert rows(conn) == before
    assert [(r["cls"], r["code"], r["duration_ms"], r["reason"]) for r in before] == [
        ("ok", 0, 3000, "interval"), ("fail", 1, 2000, "interval")]


def test_an_end_line_alone_still_makes_a_run(tmp_path, monkeypatch):
    conn = store(tmp_path, monkeypatch)
    lh.ingest(conn, write_log(tmp_path, done("10:00:10", "com.exobrain.a", 11, ms=10000)))
    (run,) = rows(conn)
    assert run["cls"] == "ok" and round(run["end"] - run["start"]) == 10 and run["reason"] is None


def test_a_run_whose_process_is_not_there_becomes_gone(tmp_path, monkeypatch):
    conn = store(tmp_path, monkeypatch, listing="77\t0\tcom.exobrain.server\n")
    logs = write_log(tmp_path, spawn("10:00:00", "com.exobrain.server", 77) + spawn("10:00:00", "com.exobrain.lost", 78))
    lh.ingest(conn, logs)
    assert {r["label"]: r["cls"] for r in rows(conn)} == {"com.exobrain.server": "run", "com.exobrain.lost": "gone"}


def test_lines_that_rotated_out_unread_are_recorded_as_a_gap(tmp_path, monkeypatch):
    conn = store(tmp_path, monkeypatch)
    lh.ingest(conn, write_log(tmp_path, spawn("01:00:00", "com.exobrain.a", 11) + done("01:00:01", "com.exobrain.a", 11)))
    assert lh.status(conn)["gaps"] == []
    lh.ingest(conn, write_log(tmp_path, spawn("09:00:00", "com.exobrain.a", 12) + done("09:00:01", "com.exobrain.a", 12)))
    (gap,) = lh.status(conn)["gaps"]
    assert round((gap[1] - gap[0]) / 3600) == 8


def test_bins_show_the_worst_run_and_mark_the_span_with_no_data(tmp_path, monkeypatch):
    conn = store(tmp_path, monkeypatch, listing="90\t0\tcom.exobrain.server\n")
    logs = write_log(tmp_path,
                     spawn("10:00:00", "com.exobrain.a", 11) + done("10:00:01", "com.exobrain.a", 11)
                     + spawn("10:10:00", "com.exobrain.a", 12) + done("10:10:01", "com.exobrain.a", 12, "exit(2)")
                     + spawn("11:30:00", "com.exobrain.a", 13) + done("11:30:01", "com.exobrain.a", 13, "exit(75)")
                     + spawn("11:40:00", "com.exobrain.server", 90))
    lh.ingest(conn, logs)
    now = lh.stamp_to_epoch(f"{DAY} 12:00:00".encode(), b"0")
    out = lh.bins(conn, hours=4, count=4, now=now)       # cells: 08-09, 09-10, 10-11, 11-12
    assert out["blank"] == "??.."                          # the log starts at 10:00
    a = out["labels"]["com.exobrain.a"]
    assert a["cells"] == "??FD" and a["counts"] == [0, 0, 2, 1]
    assert (a["runs"], a["bad"], a["deferred"], a["streak"]) == (3, 1, 1, 2)
    assert a["last"]["cls"] == "defer" and round(a["last_ok"] - now) == -7199
    assert out["labels"]["com.exobrain.server"]["cells"] == "??.R"


def test_a_missing_log_folder_is_reported_and_stores_nothing(tmp_path, monkeypatch):
    conn = store(tmp_path, monkeypatch)
    res = lh.ingest(conn, tmp_path / "nowhere")
    assert not res["ok"] and rows(conn) == []
