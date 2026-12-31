"""The yield report counts an application, an invitation and an interview from the record."""

from __future__ import annotations

import datetime as dt
import json

from conftest import load_script

runlog = load_script("job-search/runlog.py")


def note(**kw) -> dict[str, str]:
    base = {"type": "job-listing", "applied": "true", "status": "applied", "source": "board"}
    return base | {k: str(v) for k, v in kw.items()}


def test_interviewed_false_is_not_a_screen():
    assert runlog.stage(note(interviewed="false")) == {"applied"}


def test_an_invitation_counts_when_no_interview_took_place():
    got = runlog.stage(note(interviewed="false", invite_date="2031-03-04", status="withdrawn"))
    assert got == {"applied", "invited"}


def test_a_held_screen_counts_after_a_rejection():
    assert runlog.stage(note(interviewed="true", status="rejected")) == {"applied", "invited", "interviewed"}


def test_interviewing_status_alone_is_an_invitation():
    assert runlog.stage(note(status="interviewing")) == {"applied", "invited"}


def test_a_closed_note_without_an_application_counts_nowhere():
    assert runlog.stage(note(applied="false", status="closed", interviewed="true")) == set()


def test_fields_reads_quoted_values_and_stops_at_the_frontmatter_end():
    text = ("---\ntype: 'job-listing'\nstatus: \"rejected\"\ninvite_date: 2031-03-04\nposted:\n---\n"
            "status: applied\ninterviewed: true\n")
    f = runlog.fields(text)
    assert (f["type"], f["status"], f["invite_date"], f["posted"]) == ("job-listing", "rejected", "2031-03-04", "")
    assert "interviewed" not in f


def test_funnel_counts_each_stage_by_source():
    rows = [note(source="LinkedIn", interviewed="false"), note(source="linkedin", invite_date="2031-01-02"),
            note(source="linkedin", interviewed="true"), note(source="linkedin", applied="false", status="skipped"),
            note(source="https://x.example/job", applied="false", status="candidate")]
    f = runlog.funnel(rows, runlog.source_of)
    assert +f["linkedin"] == {"notes": 4, "skipped": 1, "applied": 3, "invited": 2, "interviewed": 1}
    assert f["url"]["notes"] == 1 and f["url"]["applied"] == 0


def test_delay_is_date_added_minus_posted():
    assert runlog.delay({"date_added": "2031-03-10", "posted": "2031-03-03"}) == 7
    assert runlog.delay({"date_added": "2031-03-01", "posted": "2031-03-03"}) == 0  # a repost
    assert runlog.delay({"date_added": "2031-03-01", "posted": ""}) is None
    assert runlog.delay({"date_added": "2031-03-01"}) is None


def test_delay_table_keeps_the_window_and_counts_undated_rows():
    rows = [{"source": "a", "date_added": "2031-03-10", "posted": "2031-03-01"},
            {"source": "a", "date_added": "2031-03-10", "posted": "2031-03-10"},
            {"source": "b", "date_added": "2031-03-10"},
            {"source": "a", "date_added": "2031-01-01", "posted": "2030-12-01"}]
    by, undated = runlog.delay_table(rows, "2031-03-01")
    assert sorted(by["a"]) == [0, 9] and sorted(by["ALL"]) == [0, 9] and undated == 1


def test_low_yield_needs_enough_postings_to_show_it():
    total = runlog.collections.Counter(notes=1676, applied=147)
    assert round(runlog.wilson_upper(0, 64), 3) == 0.057
    assert runlog.low_yield(runlog.collections.Counter(notes=64, applied=0), total)
    assert runlog.low_yield(runlog.collections.Counter(notes=95, applied=1), total)
    # No application in 23 postings is still in the range of an average source.
    assert not runlog.low_yield(runlog.collections.Counter(notes=23, applied=0), total)
    assert not runlog.low_yield(runlog.collections.Counter(notes=594, applied=50), total)
    assert not runlog.low_yield(total, total)  # no other source to compare with


def test_recall_counts_split_the_window(tmp_path, monkeypatch):
    monkeypatch.setattr(runlog.P, "state_dir", lambda: tmp_path)
    lines = [{"ts": "2031-03-05", "board": "a|wd1|s", "req": "R-1", "tracked": True},
             {"ts": "2031-03-06", "board": "a|wd1|s", "req": "R-2", "tracked": False},
             {"ts": "2031-01-01", "board": "b|wd1|s", "req": "R-1", "tracked": False},
             # a poll that died wrote this line a second time
             {"ts": "2031-03-07", "board": "a|wd1|s", "req": "R-2", "tracked": False}]
    (tmp_path / "recall.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
    assert runlog.recall_counts("2031-03-01") == {"window": [2, 1], "all": [3, 1]}


def test_report_prints_the_funnel_the_delay_and_the_recall(tmp_path, monkeypatch, capsys):
    today = dt.date.today()
    old = (today - dt.timedelta(days=9)).isoformat()
    rows = [note(interviewed="false", date_added=today.isoformat(), posted=old) for _ in range(5)]
    rows.append(note(invite_date=today.isoformat(), date_added=today.isoformat(), posted=today.isoformat(),
                     law_firm="true"))
    monkeypatch.setattr(runlog, "tracker_rows", lambda: rows)
    monkeypatch.setattr(runlog.P, "state_dir", lambda: tmp_path)
    (tmp_path / "recall.jsonl").write_text(json.dumps({"ts": today.isoformat(), "tracked": False}) + "\n")
    runlog.report(30)
    out = capsys.readouterr().out.splitlines()

    def cells(start: str) -> list[str]:
        return next(ln for ln in out if ln.strip().startswith(start)).split()

    assert cells("board")[1:] == ["6", "0", "6", "1", "0", "0", "100.0"]
    assert cells("law firm")[2:] == ["1", "1", "1", "100%"]
    assert cells("other")[1:] == ["5", "5", "0", "0%"]
    assert cells("ALL")[1:] == ["6", "0", "6", "1", "0", "0", "100.0"]
    delay_row = [ln for ln in out if ln.strip().startswith("board")][1].split()
    assert delay_row[1:] == ["6", "9", "17%", "0%", "83%"]
    assert cells("last 30 days")[3:] == ["1", "0", "0%"]
    assert not any("by discovery lane" in ln for ln in out)  # no note has the field yet


def test_report_prints_the_lane_funnel_from_the_lane_field(tmp_path, monkeypatch, capsys):
    rows = [note(lane="workday-wide"), note(lane="Workday-Wide", invite_date="2031-03-02"),
            note(lane="dice", applied="false", status="skipped"), note()]
    monkeypatch.setattr(runlog, "tracker_rows", lambda: rows)
    monkeypatch.setattr(runlog.P, "state_dir", lambda: tmp_path)
    runlog.report(30)
    out = capsys.readouterr().out
    table = out[out.index("by discovery lane"):].splitlines()
    assert [ln.split()[0] for ln in table[2:5]] == ["workday-wide", "dice", "ALL"]
    assert table[2].split()[1:] == ["2", "0", "2", "1", "0", "0", "100.0"]
    assert table[4].split()[1:4] == ["3", "1", "2"]  # the note with no lane field is not in this table
