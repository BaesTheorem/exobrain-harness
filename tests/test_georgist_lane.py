"""The Georgist lane of the local events scan: group calendars, city meetings and the note property.

No test uses the network. A group feed is a fixed text.
"""

import importlib.machinery
import importlib.util
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import REPO, load_script

sys.path.insert(0, str(REPO / "kc-civic"))

from georgist import cli  # noqa: E402

_loader = importlib.machinery.SourceFileLoader("georgist_events", str(REPO / "local-events" / "bin" / "georgist-events"))
_spec = importlib.util.spec_from_loader("georgist_events", _loader)
assert _spec
lane: Any = importlib.util.module_from_spec(_spec)
sys.dont_write_bytecode, _before = True, sys.dont_write_bytecode     # no .pyc file next to the command
_loader.exec_module(lane)
sys.dont_write_bytecode = _before

TODAY = date(2026, 12, 30)


def calendar(*events: str) -> str:
    return "BEGIN:VCALENDAR\r\n" + "".join(f"BEGIN:VEVENT\r\n{e}\r\nEND:VEVENT\r\n" for e in events) + "END:VCALENDAR\r\n"


# ---------------------------------------------------------------- the kinds of calendar

@pytest.mark.parametrize(("key", "value", "want"), [
    ("DTSTART;TZID=America/Chicago", "20270114T120000", ("2027-01-14", "12:00")),
    ("DTSTART", "20270114T180000Z", ("2027-01-14", "12:00")),
    ("DTSTART", "20270115T030000Z", ("2027-01-14", "21:00")),                       # after midnight in UTC only
    ("DTSTART;TZID=America/New_York", "20270114T190000", ("2027-01-14", "18:00")),
    ("DTSTART;VALUE=DATE", "20270114", ("2027-01-14", "")),
])
def test_an_ical_event_gets_its_kansas_city_time(key, value, want):
    [e] = lane.ical("Group", calendar(f"{key}:{value}\r\nSUMMARY:Office hour"))
    assert (e["date"], e["time"]) == want


def test_ical_text_is_unfolded_and_a_cancelled_event_stays_out():
    raw = calendar("DTSTART:20270114T180000Z\r\nDTEND:20270114T190000Z\r\nSUMMARY:Advocacy\\, office\r\n  hour\r\nLOCATION:Zoom\r\nURL:https://g.example/1\r\nDESCRIPTION:Bring a <b>question</b>",
                   "DTSTART:20270115T180000Z\r\nSUMMARY:Not now\r\nSTATUS:CANCELLED", "SUMMARY:No date")
    [e] = lane.ical("Bike Group", raw)
    assert (e["name"], e["end"], e["online"], e["url"], e["about"]) == ("Advocacy, office hour", "13:00", True, "https://g.example/1", "Bring a question")
    assert e["id"] == "georgist-bike-group-2027-01-14-advocacy-office-hour"


def test_squarespace_events_get_a_full_address():
    raw = json.dumps({"upcoming": [{"title": "Studio review", "startDate": 1801418400000, "endDate": 1801425600000, "fullUrl": "/events/review",
                                    "location": {"addressTitle": "Design Center", "addressLine1": "1018 Baltimore"}}], "past": [{"title": "Old"}]})
    [e] = lane.squarespace("Design Center", raw, "https://dc.example/events")
    want = datetime.fromtimestamp(1801418400, lane.TZ)
    assert (e["date"], e["time"], e["venue"], e["url"]) == (f"{want:%Y-%m-%d}", f"{want:%H:%M}", "Design Center 1018 Baltimore", "https://dc.example/events/review")
    assert lane.squarespace("Design Center", json.dumps({"upcoming": None}), "https://dc.example/events") == []


def listing(*names: str) -> str:
    items = [{"@type": "ListItem", "item": {"@type": "Event", "name": n, "startDate": "2027-02-02", "url": f"https://e.example/{i}",
                                            "location": {"@type": "Place", "name": "Hall", "address": {"addressLocality": "Kansas City"}}}} for i, n in enumerate(names)]
    return f'<script type="application/ld+json">{{broken</script><script type="application/ld+json">{json.dumps({"itemListElement": items})}</script>'


def test_a_search_page_gives_only_the_events_about_land(monkeypatch):
    monkeypatch.setattr(lane, "fetch", lambda url: listing("Zoning reform night", "Wine and paint", "Real Estate Investor Mixer", "Tenant union meeting"))
    got, text = lane.read_group({"name": "Search", "kind": "jsonld", "url": "https://e.example/d"})
    assert [e["name"] for e in got] == ["Zoning reform night", "Tenant union meeting"] and text is None
    assert got[0]["venue"] == "Hall, Kansas City"


def test_a_page_gives_its_main_text_from_the_marker_on():
    raw = "<nav>Menu Events</nav><main><h1>News</h1><p>Old</p><h2>Upcoming Events</h2><script>x()</script><p>Forum &amp; talk</p></main><footer>Foot</footer>"
    assert lane.page(raw, "Upcoming Events") == "Upcoming Events Forum & talk"
    assert lane.page(raw, "No such marker").startswith("News Old")
    assert lane.page("<header>Menu</header><p>Body</p>", "") == "Body"


# ---------------------------------------------------------------- everything together

def test_one_dead_group_does_not_stop_the_others(monkeypatch):
    feeds = {"https://a.example": calendar("DTSTART:20270114T180000Z\r\nSUMMARY:In the window\r\nURL:https://a.example/1",
                                           "DTSTART:20261201T180000Z\r\nSUMMARY:In the past\r\nURL:https://a.example/2",
                                           "DTSTART:20270801T180000Z\r\nSUMMARY:Too late\r\nURL:https://a.example/3",
                                           "DTSTART:20270114T180000Z\r\nSUMMARY:In the window\r\nURL:https://a.example/1"),
             "https://b.example": "<html>Sign in</html>", "https://c.example": "<main>Forum on February 2</main>", "https://empty.example": ""}

    def fetch(url: str) -> str:
        if url not in feeds:
            raise OSError("no route to host")
        return feeds[url]

    monkeypatch.setattr(lane, "fetch", fetch)
    monkeypatch.setattr(lane, "tracked", lambda days: [{"name": "Finance", "date": "2027-01-05"}])
    groups = [{"name": n, "kind": k, "url": f"https://{u}.example"} for n, k, u in
              (("A", "ical", "a"), ("B", "ical", "b"), ("C", "page", "c"), ("D", "ical", "dead"), ("E", "ical", "empty"))]
    out = lane.collect(groups, 90, TODAY)
    assert [e["name"] for e in out["events"]] == ["In the window"]
    assert [p["text"] for p in out["pages"]] == ["Forum on February 2"]
    assert [f["group"] for f in out["failed"]] == ["B", "D"]                       # a sign-in page is a fault, an empty feed is not
    assert out["city"] == [{"name": "Finance", "date": "2027-01-05"}]

    def down(days: int) -> list:
        raise RuntimeError("exit 1")

    monkeypatch.setattr(lane, "tracked", down)
    out = lane.collect(groups[:1], 90, TODAY)
    assert out["city"] == [] and out["failed"] == [{"group": "georgist-watch", "why": "exit 1"}] and len(out["events"]) == 1


def test_the_lane_file_is_complete_and_has_no_private_text():
    raw = (REPO / "local-events" / "georgist-lane.json").read_text(encoding="utf-8")
    data = json.loads(raw)
    assert data["cap"] == 5 and data["topics"] and data["meetup"]
    assert {g["kind"] for g in data["groups"]} <= {"ical", "squarespace", "jsonld", "page"}
    assert all(g["url"].startswith("https://") for g in data["groups"]) and len({g["name"] for g in data["groups"]}) == len(data["groups"])
    assert "@" not in raw and not re.search(r"\d{3}[-. ]\d{4}", raw)


# ---------------------------------------------------------------- the meetings of tracked items

def item(key: str, weight: int, nxt: dict | None = None, **k: Any) -> dict:
    return {"key": key, "short": f"Item {key}", "importance": weight, "position": "support", "track": True, "url": f"https://city.example/{key}", "next": nxt, **k}


def meeting(day: str = "2027-01-05", kind: str = "committee hearing", body: str = "Finance Committee", time: str = "09:00") -> dict:
    return {"date": day, "time": time, "body": body, "place": "City Hall", "url": "https://city.example/m", "kind": kind, "source": "agenda"}


def test_city_meetings_join_the_items_of_one_hearing():
    items = {i["key"]: i for i in (
        item("1", 5, meeting()), item("2", 4, meeting(), my_position="oppose"),
        item("3", 3, meeting()),                                                    # too small
        item("4", 2, meeting("2027-01-14", body="Council"), my_position="support"),  # small, but the owner has a position
        item("5", 5, meeting("2027-06-01")),                                        # after the window
        item("6", 5, meeting(), closed="2026-12-01"), item("7", 5, meeting(), track=False), item("8", 5, meeting(), family="1"),
        item("9", 5, meeting("2027-01-10", kind="comment deadline")))}              # a date to write, with no place to go
    got = cli.city_events(items, TODAY, 90, 4)
    assert [(e["date"], e["name"], e["weight"]) for e in got] == [("2027-01-05", "Finance Committee", 5), ("2027-01-14", "Council", 2)]
    assert [(i["name"], i["position"], i["yours"]) for i in got[0]["items"]] == [("Item 1", "support", False), ("Item 2", "oppose", True)]
    assert got[0]["id"] == "kccivic-2027-01-05-finance-committee" and got[0]["venue"] == "City Hall"


def test_each_open_house_counts_and_a_very_small_project_does_not():
    houses = [meeting("2027-01-20", "open house", "Open house, Zoning map", "17:00"), meeting("2026-12-01", "open house", "Open house, Zoning map", "17:00"),
              meeting("2027-02-03", "open house", "Open house, Zoning map", "17:00")]
    items = {"a": item("a", 3, houses[0], meetings=houses), "b": item("b", 1, None, meetings=[meeting("2027-01-21", "open house", "Trail party")])}
    got = cli.city_events(items, TODAY, 90, 4)
    assert [(e["date"], e["kind"]) for e in got] == [("2027-01-20", "open house"), ("2027-02-03", "open house")]
    assert [len(e["items"]) for e in got] == [1, 1]


# ---------------------------------------------------------------- the note of an event

def test_the_note_says_which_events_belong_to_the_lane(tmp_path: Path, monkeypatch):
    sync = load_script("local-events/sync-to-vault.py")
    log = tmp_path / "log.json"
    log.write_text(json.dumps([{"id": "1", "name": "Zoning night", "date": "2999-01-14", "lane": "georgist"}, {"id": "2", "name": "Concert", "date": "2999-01-15"}]))
    monkeypatch.setattr(sync, "LOG", str(log))
    monkeypatch.setattr(sync, "VAULT_FOLDER", str(tmp_path / "Local Events"))
    sync.main()
    texts = {p.name: p.read_text() for p in (tmp_path / "Local Events").glob("*.md")}
    assert "\ngeorgist: true\n" in texts["Zoning night (2999-01-14).md"] and "\ngeorgist: false\n" in texts["Concert (2999-01-15).md"]
