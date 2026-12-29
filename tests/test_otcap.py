"""otcap reads OpenTable availability from a browser capture. These tests use made-up
captures in the recorded response shape. No test touches the network."""

import ast
import base64
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "opentable" / "otcap.py"

_spec = importlib.util.spec_from_file_location("otcap_under_test", SRC)
assert _spec and _spec.loader
otcap = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = otcap  # dataclasses look the module up by name
_spec.loader.exec_module(otcap)

GQL = "https://www.opentable.com/dapi/fe/gql?optype=query&opname=RestaurantsAvailability"
CLOSED = {"isAvailable": False, "__typename": "UnavailableSlot"}
VARS = {"restaurantIds": [1234], "date": "2026-12-29", "time": "19:00", "partySize": 1, "forwardMinutes": 325, "backwardMinutes": 1110}


def open_slot(offset, seating=("default",), kind="Standard", **extra):
    return {
        "isAvailable": True,
        "timeOffsetMinutes": offset,
        "slotHash": "424242",
        "slotAvailabilityToken": "TOKEN-SECRET",
        "pointsType": "Standard",
        "pointsValue": 100,
        "type": kind,
        "attributes": list(seating),
        "__typename": "AvailableSlot",
        **extra,
    }


def answer(slots, rid=1234, **day):
    return {"data": {"availability": [{"restaurantId": rid, "restaurantAvailabilityToken": "RTOK", "availabilityDays": [{"dayOffset": 0, "slots": slots, **day}]}]}}


def entry(slots, variables=None, headers=None, b64=False, started="2026-12-29T21:20:00.000Z", url=GQL, **day):
    text = json.dumps(answer(slots, **day))
    content = {"mimeType": "application/json", "text": text}
    if b64:
        content = {"mimeType": "application/json", "text": base64.b64encode(text.encode()).decode(), "encoding": "base64"}
    post = json.dumps({"operationName": "RestaurantsAvailability", "variables": variables or VARS})
    return {
        "startedDateTime": started,
        "request": {"method": "POST", "url": url, "headers": headers or [], "postData": {"mimeType": "application/json", "text": post}},
        "response": {"status": 200, "headers": [], "content": content},
    }


def har(*entries):
    return json.dumps({"log": {"version": "1.2", "entries": list(entries)}})


def queries_of(text, **defaults):
    return otcap.find_queries(otcap.load_capture(text), defaults)


def test_offsets_become_clock_times_and_closed_slots_are_counted():
    (query,) = queries_of(har(entry([CLOSED, open_slot(-15), open_slot(0), CLOSED, open_slot(105, seating=("bar",))])))
    assert [(s.date, s.time, s.seating) for s in query.slots] == [
        ("2026-12-29", "18:45", ("default",)),
        ("2026-12-29", "19:00", ("default",)),
        ("2026-12-29", "20:45", ("bar",)),
    ]
    assert (query.closed, query.party, query.rid, query.anchor, query.back, query.fwd) == (2, 1, 1234, "19:00", 1110, 325)


def test_offset_past_midnight_moves_the_date():
    (query,) = queries_of(har(entry([open_slot(45)], variables=VARS | {"time": "23:30"})))
    assert (query.slots[0].date, query.slots[0].time) == ("2026-12-30", "00:15")


def test_day_offset_moves_the_date_for_a_multi_day_answer():
    body = answer([open_slot(0)])
    body["data"]["availability"][0]["availabilityDays"].append({"dayOffset": 2, "slots": [open_slot(-60)]})
    item = entry([])
    item["response"]["content"]["text"] = json.dumps(body)
    (query,) = queries_of(har(item))
    assert [(s.date, s.time) for s in query.slots] == [("2026-12-29", "19:00"), ("2026-12-31", "18:00")]


def test_base64_body_and_batched_operations():
    (query,) = queries_of(har(entry([open_slot(30)], b64=True)))
    assert query.slots[0].time == "19:30"
    one, two = entry([open_slot(0)]), entry([open_slot(15)], variables=VARS | {"partySize": 2})
    batch = {
        "startedDateTime": "",
        "request": {"url": GQL, "headers": [], "postData": {"text": json.dumps([json.loads(e["request"]["postData"]["text"]) for e in (one, two)])}},
        "response": {"headers": [], "content": {"text": json.dumps([json.loads(e["response"]["content"]["text"]) for e in (one, two)])}},
    }
    first, second = queries_of(har(batch))
    assert (first.party, first.slots[0].time, second.party, second.slots[0].time) == (1, "19:00", 2, "19:15")


def test_named_availability_answer_with_no_slots_is_kept_and_notes_survive():
    (query,) = queries_of(har(entry([CLOSED, CLOSED], noTimesReasons=["BlockedAvailability"])))
    assert (len(query.slots), query.closed) == (0, 2)
    assert query.notes["noTimesReasons"] == ["BlockedAvailability"]


def test_other_hosts_and_unrelated_answers_are_ignored():
    stray = entry([open_slot(0)], url="https://example.com/dapi/fe/gql?opname=RestaurantsAvailability")
    profile = {"startedDateTime": "", "request": {"url": "https://www.opentable.com/dapi/fe/gql?opname=HeaderUserProfile", "headers": []}, "response": {"headers": [], "content": {"text": '{"data":{"user":{"firstName":"x"}}}'}}}
    assert queries_of(har(stray, profile)) == []


def test_pasted_response_needs_the_anchor_from_flags():
    text = json.dumps(answer([open_slot(-30)]))
    (bare,) = queries_of(text)
    assert (bare.slots[0].time, bare.slots[0].offset) == (None, -30)
    (anchored,) = queries_of(text, date="2026-12-29", anchor="19:00", party=1)
    assert (anchored.slots[0].date, anchored.slots[0].time, anchored.slots[0].party) == ("2026-12-29", "18:30", 1)


def test_state_inside_server_rendered_html():
    state = {"availability": {"times": [{"dateTime": "2026-12-29T17:30", "slotHash": "9", "available": True}, {"dateTime": "2026-12-29T18:00", "available": False}]}}
    page = f"<html><script>window.__INITIAL_STATE__ = {json.dumps(state)};</script></html>"
    item = {"startedDateTime": "", "request": {"url": "https://www.opentable.com/booking/restref/availability?rid=1234&partySize=1&dateTime=2026-12-29T19%3A00", "headers": []}, "response": {"headers": [], "content": {"mimeType": "text/html", "text": page}}}
    (query,) = queries_of(har(item))
    assert [(s.time, s.party, s.rid) for s in query.slots] == [("17:30", 1, 1234)]
    assert query.closed == 1


def test_merge_keeps_one_row_and_the_newest_token():
    old = entry([open_slot(0)])
    new = entry([open_slot(60, slotAvailabilityToken="NEWER")], variables=VARS | {"time": "18:00"})
    queries = queries_of(har(old, new))
    (slot,) = otcap.merged(queries)
    assert (slot.time, slot.token) == ("19:00", "NEWER")
    assert otcap._sources(queries)[slot.key] == [1, 2]


def test_diff_names_the_slots_the_page_did_not_show():
    (query,) = queries_of(har(entry([open_slot(-90), open_slot(0), open_slot(105, seating=("bar",))])))
    hidden, extra = otcap.diff_slots(otcap.merged([query]), otcap.split_shown("7:00 PM, 9pm"))
    assert [s.time for s in hidden] == ["17:30", "20:45"]
    assert extra == ["21:00"]


@pytest.mark.parametrize(("text", "want"), [("6:30 PM", "18:30"), ("6pm", "18:00"), ("18:30", "18:30"), ("12am", "00:00"), ("12:05 p.m.", "12:05"), ("9", "09:00")])
def test_parse_clock(text, want):
    assert otcap.parse_clock(text) == want


@pytest.mark.parametrize("text", ["25:00", "13pm", "soon", "6:75"])
def test_parse_clock_rejects(text):
    with pytest.raises(ValueError):
        otcap.parse_clock(text)


def test_links_carry_the_slot_and_the_picker_fallback():
    (query,) = queries_of(har(entry([open_slot(105, seating=("bar",))])))
    details, picker = otcap.booking_links(query.slots[0])
    assert details.startswith("https://www.opentable.com/booking/details?rid=1234&datetime=2026-12-29T20%3A45&covers=1&partySize=1&seating=bar")
    assert "slotHash=424242" in details and "slotAvailabilityToken=TOKEN-SECRET" in details
    assert picker == "https://www.opentable.com/restref/client?rid=1234&restref=1234&partysize=1&datetime=2026-12-29T20%3A45"


def test_cli_slots_window_and_link(tmp_path, capsys):
    path = tmp_path / "cap.har"
    path.write_text(har(entry([open_slot(-180), open_slot(-30), open_slot(105, seating=("bar",))])))
    assert otcap.main(["slots", str(path), "--from", "5pm", "--to", "9pm"]) == 0
    out = capsys.readouterr().out
    assert "6:30 PM" in out and "8:45 PM" in out and "4:00 PM" not in out
    assert "window -1110/+325 min -> 3 open, 0 closed" in out
    assert otcap.main(["link", str(path), "--at", "8:45pm"]) == 0
    assert "booking/details?rid=1234" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="no open slot at 7:00 PM"):
        otcap.main(["link", str(path), "--at", "7pm"])


def test_report_and_json_never_print_secrets(tmp_path, capsys):
    cookie = [{"name": "Cookie", "value": "otSession=COOKIE-SECRET"}, {"name": "x-csrf-token", "value": "CSRF-SECRET"}]
    path = tmp_path / "cap.har"
    path.write_text(har(entry([open_slot(0), open_slot(15)], headers=cookie)))
    assert otcap.main(["report", str(path), "--shown", "7:00 PM"]) == 0
    assert otcap.main(["slots", str(path), "--json"]) == 0
    assert otcap.main(["diff", str(path), "--shown", ""]) == 0
    captured = capsys.readouterr()
    for secret in ("TOKEN-SECRET", "424242", "COOKIE-SECRET", "CSRF-SECRET", "RTOK"):
        assert secret not in captured.out
    assert "1 of them did not show on the page" in captured.out and "Not shown: 7:15 PM" in captured.out
    assert "holds session cookies" in captured.err


def test_requests_lists_what_was_read_and_never_prints_a_query_string(tmp_path, capsys):
    profile = {
        "startedDateTime": "",
        "request": {"method": "POST", "url": "https://www.opentable.com/dapi/fe/gql?optype=query&opname=HeaderUserProfile&k=URL-SECRET", "headers": []},
        "response": {"status": 200, "headers": [], "content": {"text": '{"data":{"user":{"firstName":"x"}}}'}},
    }
    script = {
        "startedDateTime": "",
        "request": {"method": "GET", "url": "https://www.opentable.com/static/app.js", "headers": []},
        "response": {"status": 200, "headers": [], "content": {"mimeType": "text/javascript", "text": "var a = 1;"}},
    }
    path = tmp_path / "cap.har"
    path.write_text(har(entry([open_slot(0)]), entry([open_slot(15)]), profile, script))
    assert otcap.main(["requests", str(path)]) == 0
    out = capsys.readouterr().out
    assert "3 OpenTable data request(s)" in out
    assert re.search(r"2\s+yes\s+POST\s+www\.opentable\.com/dapi/fe/gql  RestaurantsAvailability", out)
    assert re.search(r"1\s+no\s+POST\s+www\.opentable\.com/dapi/fe/gql  HeaderUserProfile", out)
    assert "1 other request(s)" in out and "URL-SECRET" not in out
    assert otcap.main(["slots", str(path)]) == 0
    assert "1 other OpenTable data request(s)" in capsys.readouterr().out


def test_requests_works_on_a_capture_with_no_availability(tmp_path, capsys):
    path = tmp_path / "empty.har"
    path.write_text(har())
    assert otcap.main(["requests", str(path)]) == 0
    assert "0 OpenTable data request(s)" in capsys.readouterr().out


def test_capture_without_availability_stops_with_a_pointer(tmp_path):
    path = tmp_path / "empty.har"
    path.write_text(har())
    with pytest.raises(SystemExit, match="no OpenTable availability answer"):
        otcap.main(["slots", str(path)])


def test_module_imports_no_network_library():
    names: set[str] = set()
    for node in ast.walk(ast.parse(SRC.read_text())):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    banned = {"socket", "ssl", "http", "urllib3", "requests", "httpx", "aiohttp", "ftplib", "smtplib", "webbrowser", "asyncio"}
    assert not {name for name in names if name.split(".")[0] in banned}
    assert "urllib.request" not in names and "urllib" not in names
