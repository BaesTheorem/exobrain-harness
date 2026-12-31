"""The wide Workday lane: rotation, the slug guard, the challenge hold, checkpoints, the queue and the recall check."""

from __future__ import annotations

import datetime as dt
import email.message
import http.client
import json
import urllib.error

import pytest
from conftest import load_script

wide = load_script("job-search/workday_wide.py")

TODAY = dt.date.today()
OLD = (TODAY - dt.timedelta(days=20)).isoformat()


def http_error(code: int, kind: str = "application/json", **headers) -> urllib.error.HTTPError:
    msg = email.message.Message()
    msg["Content-Type"] = kind
    for k, v in headers.items():
        msg[k.replace("_", "-")] = v
    return urllib.error.HTTPError("https://x.example", code, "refused", msg, None)


def posting(title: str, loc: str = "Remote", req: str = "R-1", label: str = "Posted 20 Days Ago") -> dict:
    return {"title": title, "locationsText": loc, "postedOn": label, "bulletFields": [req],
            "externalPath": f"/job/{req}"}


def detail_of(title: str, loc: str = "Remote", start: str = OLD, req: str = "R-1") -> dict:
    return {"title": title, "loc": loc, "start": start, "req": req, "time_type": "Full time",
            "can_apply": True, "posted": True, "url": f"https://acme.wd5.myworkdayjobs.com/Careers/job/{req}",
            "lo": None, "hi": None, "basis": "not stated", "jd_chars": 900}


@pytest.fixture
def lane(tmp_path, monkeypatch):
    """The lane with no network: one board list, canned answers per tenant."""
    answers: dict[str, object] = {}
    calls: list[str] = []

    def req(url, body=None, timeout=20):
        tenant = url.split("//")[1].split(".")[0]
        calls.append(tenant)
        got = answers.get(tenant, [])
        if isinstance(got, Exception):
            raise got
        offset = (body or {}).get("offset", 0)
        return {"total": len(got), "jobPostings": got[offset:offset + 20]}

    monkeypatch.setattr(wide.P, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(wide, "TERMS", ("analyst",))
    monkeypatch.setattr(wide, "CYCLE_DAYS", 1)  # the day's slice is the whole list
    monkeypatch.setattr(wide.W, "_req", req)
    monkeypatch.setattr(wide.W, "detail", lambda board, path: detail_of("Security Analyst", req=path.split("/")[-1]))
    monkeypatch.setattr(wide, "curated", lambda: set())
    monkeypatch.setattr(wide, "tracker_index", lambda: [])
    monkeypatch.setattr(wide.employer_block, "load", lambda: {})
    monkeypatch.setattr(wide, "fetch", lambda url: json.dumps(lane.slugs).encode())
    lane.slugs = ["acme|wd5|Careers", "bolt|wd1|External", "core|wd3|Jobs"]
    lane.answers, lane.calls, lane.dir = answers, calls, tmp_path
    return lane


def run(boards: int = 0, no_save: bool = False, force: bool = False) -> int:
    return wide.poll(wide.argparse.Namespace(boards=boards, budget=wide.BUDGET, pause=0.0, no_save=no_save,
                                             force=force))


def state(lane) -> dict:
    return json.loads((lane.dir / "workday-wide.json").read_text())


@pytest.mark.parametrize("slug", ["evil.example/x|wd1|site", "acme|wd1|a/b", "acme|xx1|site", "acme|wd1", "Acme|wd1|site",
                                  "acme|wd1|site?x=1", "acme.evil|wd1|site"])
def test_a_slug_that_can_change_the_host_is_rejected(slug):
    assert not wide.SLUG.fullmatch(slug)


def test_board_list_keeps_only_safe_slugs(lane):
    lane.slugs = ["acme|wd5|Careers", "evil.example/x|wd1|site", 7, "bolt|wd1|External_Careers"]
    st = {"list": {}, "boards": {}, "queue": {}}
    assert wide.board_list(st, TODAY) == ["acme|wd5|Careers", "bolt|wd1|External_Careers"]
    assert st["list"]["rejected"] == 2


def test_board_list_uses_its_copy_when_the_list_is_not_reachable(lane, monkeypatch):
    def down(url):
        raise OSError("no route")
    monkeypatch.setattr(wide, "fetch", down)
    st = {"list": {"fetched": "2031-01-01", "slugs": ["acme|wd5|Careers"]}, "boards": {}, "queue": {}}
    assert wide.board_list(st, TODAY) == ["acme|wd5|Careers"]
    with pytest.raises(OSError):
        wide.board_list({"list": {}, "boards": {}, "queue": {}}, TODAY)


def test_a_list_that_lost_most_boards_does_not_replace_the_copy(lane):
    lane.slugs = ["acme|wd5|Careers"]
    st = {"list": {"fetched": "2031-01-01", "slugs": [f"t{i}|wd1|s" for i in range(10)]}, "boards": {}, "queue": {}}
    assert len(wide.board_list(st, TODAY)) == 10


def test_pick_reads_the_oldest_board_first_and_a_new_board_before_that():
    boards = {"a|wd1|s": {"last": "2031-03-02"}, "b|wd1|s": {"last": "2031-03-01"}}
    assert wide.pick(["a|wd1|s", "b|wd1|s", "c|wd1|s"], boards, 2) == ["c|wd1|s", "b|wd1|s"]


def test_boards_of_the_daily_lane_are_left_out():
    assert wide.eligible(["acme|wd5|Careers", "bolt|wd1|External"], {("acme", "careers")}) == ["bolt|wd1|External"]


@pytest.mark.parametrize(("title", "loc", "want"), [
    ("Security Analyst", "Remote", True),
    ("IAM Analyst", "3 Locations", True),
    ("IT Analyst", "Overland Park, KS", True),
    ("IT Analyst", "Austin, TX", False),
    ("Financial Analyst", "Remote", False),
    ("Senior Security Analyst", "Remote", False),
    ("Security Analyst", "Canada - Remote", False),
    ("Armed Security Officer", "Kansas City, MO", False),
    # "analyst" or "specialist" alone is not enough on a board that no person picked
    ("Functional Analyst", "Remote", False),
    ("Proposal Analyst", "Remote", False),
    ("Technical Application Specialist", "Remote", False),
    ("Technology Analyst", "Remote", True),
    ("Application Support Engineer", "Remote", True),
    ("Cloud Support Engineer", "2 Locations", True),
    ("M365 Administrator", "", True),
    ("Retail Systems Administrator", "Remote", True),
    ("Fit Model", "Remote", False),  # "IT" is a capital word, never a part of one
    ("Decision Support Analyst", "Remote", False),  # analytics
])
def test_wanted_keeps_lane_titles_at_a_possible_place(title, loc, want):
    assert wide.wanted(title, loc) is want


def test_challenge_is_told_apart_from_a_workday_error():
    def boom(e):
        raise e
    with pytest.raises(wide.Challenge):
        wide.guarded(boom, http_error(403, "text/html"))
    with pytest.raises(wide.Challenge):
        wide.guarded(boom, http_error(200, "application/json", cf_mitigated="challenge"))
    with pytest.raises(wide.Challenge):
        wide.guarded(json.loads, "<html>Just a moment</html>")
    with pytest.raises(urllib.error.HTTPError):
        wide.guarded(boom, http_error(404))
    with pytest.raises(urllib.error.HTTPError):
        wide.guarded(boom, http_error(403))  # Workday's own JSON refusal


def test_poll_queues_a_new_row_and_records_the_recall_check(lane, capsys):
    lane.answers["acme"] = [posting("Security Analyst"), posting("Financial Analyst", req="R-2")]
    assert run() == 0
    st = state(lane)
    assert st["boards"]["acme|wd5|Careers"]["reqs"] == ["R-1"]
    assert [q["title"] for q in st["queue"].values()] == ["Security Analyst"]
    line = json.loads((lane.dir / "recall.jsonl").read_text())
    assert (line["board"], line["tracked"], line["age"]) == ("acme|wd5|Careers", False, 20)
    assert "1 leads" in capsys.readouterr().out


def test_a_second_read_asks_a_detail_only_for_a_new_row(lane, monkeypatch):
    lane.answers["acme"] = [posting("Security Analyst")]
    run()
    asked = []
    monkeypatch.setattr(wide.W, "detail",
                        lambda board, path: asked.append(path) or detail_of("IAM Analyst", req=path.split("/")[-1]))
    lane.answers["acme"] = [posting("Security Analyst"), posting("IAM Analyst", req="R-9")]
    run(force=True)
    assert asked == ["/job/R-9"]
    # A posting is a recall sample at its first sighting, on any read of the board.
    assert [json.loads(ln)["req"] for ln in (lane.dir / "recall.jsonl").read_text().splitlines()] == ["R-1", "R-9"]
    assert state(lane)["boards"]["acme|wd5|Careers"]["reqs"] == ["R-1", "R-9"]


def test_a_young_posting_is_no_recall_sample(lane, monkeypatch):
    monkeypatch.setattr(wide.W, "detail", lambda board, path: detail_of("Security Analyst", start=TODAY.isoformat()))
    lane.answers["acme"] = [posting("Security Analyst")]
    run()
    assert not (lane.dir / "recall.jsonl").exists()


def test_a_tracked_posting_counts_as_found_in_the_recall_check(lane, monkeypatch):
    monkeypatch.setattr(wide, "tracker_index", lambda: [("", "acmeholdings", "security analyst")])
    lane.answers["acme"] = [posting("Security Analyst")]
    run()
    assert json.loads((lane.dir / "recall.jsonl").read_text())["tracked"] is True


def test_a_posting_counts_as_tracked_by_the_employer_name_of_the_detail_page():
    index = [("", "northfieldhealth", "security analyst")]
    assert not wide.tracked(index, "nfh", "Security Analyst", "R-1")
    assert wide.tracked(index, "nfh", "Security Analyst", "R-1", "Northfield Health, Inc.")
    assert not wide.tracked(index, "nfh", "IAM Analyst", "R-1", "Northfield Health, Inc.")


def test_a_blocked_employer_never_reaches_the_queue(lane, monkeypatch, capsys):
    monkeypatch.setattr(wide.employer_block, "load", lambda: {"acme": {"why": "test"}})
    monkeypatch.setattr(wide.W, "detail",
                        lambda board, path: {**detail_of("Security Analyst"), "company": "Acme Health, Inc."})
    lane.slugs = ["zzz|wd5|Careers"]  # the tenant name does not show the employer
    lane.answers["zzz"] = [posting("Security Analyst")]
    run()
    assert state(lane)["queue"] == {} and not (lane.dir / "recall.jsonl").exists()
    out = capsys.readouterr().out
    assert "blocked employer" in out and "0 leads | 1 declined" in out


def test_show_leaves_out_an_employer_that_was_blocked_after_the_poll(lane, monkeypatch, capsys):
    monkeypatch.setattr(wide.W, "detail",
                        lambda board, path: {**detail_of("Security Analyst"), "company": "Acme Health, Inc."})
    lane.answers["acme"] = [posting("Security Analyst")]
    run()
    capsys.readouterr()
    wide.show(None)
    assert "employer: Acme Health, Inc." in capsys.readouterr().out
    monkeypatch.setattr(wide.employer_block, "load", lambda: {"acme": {"why": "test"}})
    wide.show(None)
    out = capsys.readouterr().out
    assert "Security Analyst" not in out and "0 survivors | 0 leads | 0 already tracked" in out


def test_challenges_in_a_row_stop_the_run_and_start_a_hold(lane, capsys):
    lane.slugs = [f"t{i}|wd1|s" for i in range(9)]
    for i in range(9):
        lane.answers[f"t{i}"] = http_error(403, "text/html")
    run()
    assert len(lane.calls) == wide.CHALLENGE_STOP
    st = state(lane)
    # Each challenged board goes to the back of the rotation at once.
    assert all(b == {"last": TODAY.isoformat()} for b in st["boards"].values())
    assert len(st["boards"]) == wide.CHALLENGE_STOP - 1
    assert st["hold"] == {"days": wide.HOLD_DAYS, "until": (TODAY + dt.timedelta(days=wide.HOLD_DAYS)).isoformat()}
    assert "stopped early" in capsys.readouterr().out
    # The next day's slot sends nothing while the hold lasts.
    assert st.pop("slice_done") == TODAY.isoformat()
    (lane.dir / "workday-wide.json").write_text(json.dumps(st))
    run()
    assert len(lane.calls) == wide.CHALLENGE_STOP
    assert "on hold until" in capsys.readouterr().out
    wide.show(None)
    assert "~ WORKDAY WIDE: polls are on hold until" in capsys.readouterr().out


def test_a_second_challenge_stop_makes_the_hold_longer_and_a_clean_run_ends_it(lane):
    yesterday = (TODAY - dt.timedelta(days=1)).isoformat()
    (lane.dir / "workday-wide.json").write_text(json.dumps(
        {"list": {}, "boards": {}, "queue": {}, "hold": {"days": wide.HOLD_DAYS, "until": yesterday}}))
    lane.slugs = [f"t{i}|wd1|s" for i in range(9)]
    for i in range(9):
        lane.answers[f"t{i}"] = http_error(503, "text/html")
    run()
    assert state(lane)["hold"]["days"] == 2 * wide.HOLD_DAYS
    lane.answers.clear()
    run(force=True)
    assert "hold" not in state(lane)


def test_challenged_detail_requests_stop_the_run_too(lane, monkeypatch, capsys):
    def refused(board, path):
        raise http_error(403, "text/html")
    monkeypatch.setattr(wide.W, "detail", refused)
    lane.answers["acme"] = [posting("Security Analyst", req=f"R-{i}") for i in range(8)]
    run()
    assert "hold" in state(lane)
    assert "acme|wd5|Careers" not in state(lane)["boards"]  # not read: the next run asks again
    assert f"{wide.CHALLENGE_STOP} challenge pages" in capsys.readouterr().out


def test_a_missing_board_counts_as_read_and_a_server_error_does_not(lane):
    lane.answers["acme"] = http_error(404)
    lane.answers["bolt"] = http_error(500)
    lane.answers["core"] = [posting("Security Analyst")]
    run()
    boards = state(lane)["boards"]
    assert boards["acme|wd5|Careers"]["gone"] == 404
    assert "bolt|wd1|External" not in boards
    assert boards["core|wd3|Jobs"]["reqs"] == ["R-1"]


def test_a_board_that_fails_two_times_in_a_row_goes_to_the_back(lane):
    lane.answers["bolt"] = http_error(500)
    run()
    assert state(lane)["fails"] == {"bolt|wd1|External": 1}
    run(force=True)
    st = state(lane)
    assert st["boards"]["bolt|wd1|External"] == {"last": TODAY.isoformat()} and st["fails"]["bolt|wd1|External"] == 2
    lane.answers["bolt"] = [posting("Security Analyst")]
    run(force=True)
    st = state(lane)
    assert st["boards"]["bolt|wd1|External"]["reqs"] == ["R-1"] and st["fails"] == {}


def test_a_board_that_is_not_public_goes_to_the_back_at_once(lane, capsys):
    lane.answers["acme"] = http_error(403)  # Workday's own JSON refusal
    run()
    st = state(lane)
    assert st["boards"]["acme|wd5|Careers"] == {"last": TODAY.isoformat()} and "hold" not in st
    assert "2 ok | 0 gone | 1 not public | 0 failed | 0 challenged" in capsys.readouterr().out


def test_one_challenged_board_goes_to_the_back_and_the_run_goes_on(lane, capsys):
    lane.answers["acme"] = http_error(403, "text/html")
    lane.answers["core"] = [posting("Security Analyst")]
    run()
    st = state(lane)
    assert st["boards"]["acme|wd5|Careers"] == {"last": TODAY.isoformat()}
    assert st["boards"]["core|wd3|Jobs"]["reqs"] == ["R-1"]
    assert "hold" not in st and "1 challenged" in capsys.readouterr().out


@pytest.mark.parametrize("fault", [http.client.IncompleteRead(b""), AttributeError("a list, not an object"),
                                   UnicodeEncodeError("ascii", "\u00e9", 0, 1, "ordinal not in range")])
def test_an_answer_that_cannot_be_read_fails_one_board_and_not_the_run(lane, fault, capsys):
    lane.answers["acme"] = fault
    lane.answers["core"] = [posting("Security Analyst")]
    assert run() == 0
    st = state(lane)
    assert "acme|wd5|Careers" not in st["boards"] and st["boards"]["core|wd3|Jobs"]["reqs"] == ["R-1"]
    assert "2 ok | 0 gone | 0 not public | 1 failed" in capsys.readouterr().out


def test_a_detail_page_that_cannot_be_read_leaves_the_row_for_the_next_cycle(lane, monkeypatch):
    def broken(board, path):
        if path.endswith("R-1"):
            raise http.client.IncompleteRead(b"")
        return detail_of("IAM Analyst", req="R-2")
    monkeypatch.setattr(wide.W, "detail", broken)
    lane.answers["acme"] = [posting("Security Analyst"), posting("IAM Analyst", req="R-2")]
    run()
    assert state(lane)["boards"]["acme|wd5|Careers"]["reqs"] == ["R-2"]


def test_a_row_with_empty_fields_does_not_fail_its_board(lane):
    lane.answers["acme"] = [{"title": None, "locationsText": None, "postedOn": None, "bulletFields": None,
                             "externalPath": None}, posting("Security Analyst")]
    run()
    assert state(lane)["boards"]["acme|wd5|Careers"]["reqs"] == ["R-1"]


def test_a_run_with_a_board_count_is_not_the_slice_of_the_day(lane):
    lane.answers["acme"] = [posting("Security Analyst")]
    run(boards=1)
    st = state(lane)
    assert list(st["boards"]) == ["acme|wd5|Careers"] and "slice_done" not in st
    lane.calls.clear()
    run()
    assert lane.calls == ["bolt", "core"] and state(lane)["slice_done"] == TODAY.isoformat()


def test_no_network_changes_nothing(lane):
    for t in ("acme", "bolt", "core"):
        lane.answers[t] = OSError("no route")
    assert run() == 0
    assert not (lane.dir / "workday-wide.json").exists()


def test_a_dead_network_stops_the_run_with_no_hold(lane, capsys):
    lane.slugs = [f"t{i}|wd1|s" for i in range(9)]
    lane.answers["t0"] = [posting("Security Analyst")]
    for i in range(1, 9):
        lane.answers[f"t{i}"] = OSError("no route")
    run()
    assert len(lane.calls) == 1 + wide.NET_STOP
    st = state(lane)
    assert "hold" not in st and list(st["boards"]) == ["t0|wd1|s"]
    assert "slice_done" not in st and st["last_run"] == TODAY.isoformat()
    assert "network failures in a row" in capsys.readouterr().out
    # The network is there again at the next slot, which reads the boards that are left.
    for i in range(1, 9):
        lane.answers[f"t{i}"] = []
    lane.calls.clear()
    run()
    assert lane.calls[:8] == [f"t{i}" for i in range(1, 9)]  # the boards that were not read go first
    assert state(lane)["slice_done"] == TODAY.isoformat()


def test_a_board_that_workday_does_not_know_waits_before_the_next_request():
    recent = (TODAY - dt.timedelta(days=3)).isoformat()
    long_ago = (TODAY - dt.timedelta(days=wide.GONE_RECHECK)).isoformat()
    boards = {"a|wd1|s": {"last": recent, "gone": 404}, "b|wd1|s": {"last": long_ago, "gone": 422},
              "c|wd1|s": {"last": recent, "reqs": []}}
    assert wide.due(["a|wd1|s", "b|wd1|s", "c|wd1|s", "d|wd1|s"], boards, TODAY) == ["b|wd1|s", "c|wd1|s", "d|wd1|s"]


def test_a_poll_that_dies_leaves_its_checkpoint_and_the_next_poll_reads_the_rest(lane, monkeypatch):
    monkeypatch.setattr(wide, "CHECKPOINT", 1)
    monkeypatch.setattr(wide, "CYCLE_DAYS", 1)
    lane.answers["acme"] = [posting("Security Analyst")]
    lane.answers["bolt"] = RuntimeError("killed")
    with pytest.raises(RuntimeError):
        run(boards=0)
    st = state(lane)
    assert list(st["boards"]) == ["acme|wd5|Careers"] and "last_run" not in st
    assert len((lane.dir / "recall.jsonl").read_text().splitlines()) == 1
    lane.answers["bolt"] = []
    lane.calls.clear()
    run(boards=0)
    assert lane.calls == ["bolt", "core"]  # the slice is 3 boards, and 1 was read before the death
    assert state(lane)["slice_done"] == TODAY.isoformat()
    assert len((lane.dir / "recall.jsonl").read_text().splitlines()) == 1


def test_each_entry_in_terms_is_one_search_and_the_rows_merge(lane, monkeypatch):
    monkeypatch.setattr(wide, "TERMS", ("analyst", "technical support"))
    lane.answers["acme"] = [posting("Security Analyst")]
    asked = []
    rows, matched, cut = wide.search(wide.board_of("acme|wd5|Careers"),
                                     lambda url, body: asked.append(body["searchText"]) or wide.W._req(url, body))
    assert asked == ["analyst", "technical support"]
    assert (list(rows), matched, cut) == (["R-1"], 2, False)


def test_a_row_that_waited_too_long_is_counted_as_unread(lane, capsys):
    old = (TODAY - dt.timedelta(days=wide.QUEUE_DAYS + 1)).isoformat()
    row = {"found": old, "board": "zeta|wd1|s", "verdict": "lead", "why": "", "title": "IT Analyst", "req": "R-7"}
    (lane.dir / "workday-wide.json").write_text(json.dumps({"list": {}, "boards": {}, "queue": {"https://z/1": row}}))
    lane.answers["acme"] = []
    run()
    st = state(lane)
    assert st["queue"] == {} and st["unread"] == 1
    assert "1 rows left the queue unread" in st["last_summary"]


def test_one_poll_a_day(lane, capsys):
    lane.answers["acme"] = [posting("Security Analyst")]
    run()
    before = len(lane.calls)
    run()
    assert len(lane.calls) == before
    assert "already" in capsys.readouterr().out


def test_one_board_gets_a_limited_number_of_detail_requests_per_read(lane, monkeypatch, capsys):
    asked = []
    monkeypatch.setattr(wide.W, "detail",
                        lambda board, path: asked.append(path) or detail_of("IT Analyst", req=path.split("/")[-1]))
    lane.answers["acme"] = [posting("IT Analyst", loc="", req=f"R-{i}") for i in range(wide.DETAILS + 5)]
    run()
    assert len(asked) == wide.DETAILS
    assert len(state(lane)["boards"]["acme|wd5|Careers"]["reqs"]) == wide.DETAILS
    assert "~ DETAIL CAP: 1 boards" in capsys.readouterr().out
    assert "1 boards over the detail limit" in state(lane)["last_summary"]  # the scan sees it through show
    run(force=True)  # the next read asks the rows that were left
    assert len(asked) == wide.DETAILS + 5
    assert "DETAIL CAP" not in capsys.readouterr().out  # 5 new rows: no row waits


def test_a_board_with_exactly_the_limit_of_new_rows_leaves_no_row(lane, monkeypatch, capsys):
    monkeypatch.setattr(wide.W, "detail", lambda board, path: detail_of("IT Analyst", req=path.split("/")[-1]))
    lane.answers["acme"] = [posting("IT Analyst", loc="", req=f"R-{i}") for i in range(wide.DETAILS)]
    run()
    assert len(state(lane)["boards"]["acme|wd5|Careers"]["reqs"]) == wide.DETAILS
    assert "DETAIL CAP" not in capsys.readouterr().out


def test_a_second_poll_at_the_same_time_sends_nothing(lane, capsys):
    import fcntl
    lane.answers["acme"] = [posting("Security Analyst")]
    with (lane.dir / "workday-wide.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert run() == 0
    assert lane.calls == [] and "in progress" in capsys.readouterr().out


def test_no_save_writes_nothing(lane):
    lane.answers["acme"] = [posting("Security Analyst")]
    run(no_save=True)
    assert list(lane.dir.iterdir()) == []


def test_search_stops_at_the_page_cap_and_says_so(lane):
    lane.answers["acme"] = [posting(f"Role {i}", req=f"R-{i}") for i in range(20 * wide.PAGES + 5)]
    rows, matched, cut = wide.search(wide.board_of("acme|wd5|Careers"), wide.W._req)
    assert (len(rows), matched, cut) == (20 * wide.PAGES, 20 * wide.PAGES + 5, True)


def test_show_drops_a_row_once_the_tracker_holds_it(lane, monkeypatch, capsys):
    lane.answers["acme"] = [posting("Security Analyst")]
    run()
    capsys.readouterr()
    before = (lane.dir / "workday-wide.json").read_text()
    wide.show(None)
    out = capsys.readouterr().out
    assert "[acme|wd5|Careers] Security Analyst" in out and "0 survivors | 1 leads | 0 already tracked" in out
    monkeypatch.setattr(wide, "tracker_index", lambda: [("https://acme.wd5.myworkdayjobs.com/careers/job/r-1", "", "")])
    wide.show(None)
    out = capsys.readouterr().out
    assert "[acme|wd5|Careers]" not in out and "0 survivors | 0 leads | 1 already tracked" in out
    assert (lane.dir / "workday-wide.json").read_text() == before


def test_show_prints_survivors_first_and_stops_at_its_limit(lane, capsys):
    def row(i, verdict):
        return {"found": TODAY.isoformat(), "board": f"t{i}|wd1|s", "verdict": verdict, "why": "w", "title": f"IT Analyst {i}",
                "loc": "Remote", "time_type": "Full time", "req": f"R-{i}", "start": OLD, "age": 20, "lo": None, "hi": None,
                "basis": "not stated", "can_apply": True, "url": f"https://t{i}.wd1.myworkdayjobs.com/s/job/R-{i}"}
    queue = {f"u{i}": row(i, "pass" if i == 7 else "lead") for i in range(wide.SHOW_MAX + 2)}
    (lane.dir / "workday-wide.json").write_text(json.dumps(
        {"list": {}, "boards": {}, "queue": queue, "last_run": TODAY.isoformat()}))
    wide.show(None)
    out = capsys.readouterr().out
    assert out.count("[t") == wide.SHOW_MAX
    assert out.index("IT Analyst 7") < out.index("LEADS")
    assert "~ WORKDAY WIDE: 2 more rows wait in the queue" in out
    assert f"1 survivors | {wide.SHOW_MAX - 1} leads | 0 already tracked" in out


def test_show_leaves_out_a_queued_row_that_the_title_filter_no_longer_takes(lane, capsys):
    row = {"found": TODAY.isoformat(), "board": "abc|wd3|s", "verdict": "pass", "why": "clears floor",
           "title": "Technical Application Specialist", "loc": "Remote", "time_type": "Full time", "req": "R-5",
           "start": OLD, "age": 20, "lo": None, "hi": None, "basis": "not stated", "can_apply": True,
           "url": "https://abc.wd3.myworkdayjobs.com/s/job/R-5"}
    (lane.dir / "workday-wide.json").write_text(json.dumps(
        {"list": {}, "boards": {}, "queue": {"u": row}, "last_run": TODAY.isoformat()}))
    wide.show(None)
    out = capsys.readouterr().out
    assert "Application Specialist" not in out and "0 survivors | 0 leads | 0 already tracked" in out


def test_show_says_when_the_poll_is_stale(lane, capsys):
    (lane.dir / "workday-wide.json").write_text(json.dumps(
        {"list": {}, "boards": {}, "queue": {}, "last_run": (TODAY - dt.timedelta(days=5)).isoformat()}))
    wide.show(None)
    assert "~ WORKDAY WIDE: the last poll finished" in capsys.readouterr().out


def test_age_reads_the_start_date_first_then_the_label():
    assert wide.age_days(OLD, "Posted Today", TODAY) == 20
    assert wide.age_days("", "Posted 30+ Days Ago", TODAY) == 30
    assert wide.age_days("", "Posted Yesterday", TODAY) == 1
    assert wide.age_days("", "", TODAY) is None
    assert wide.age_days(None, None, TODAY) is None  # a detail page with no start date
