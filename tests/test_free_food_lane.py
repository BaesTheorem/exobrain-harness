"""The free food lane of the local events scan: the proof in the text, the distance, the log and the digest.

No test uses the network, sends a message, or touches the real log.
"""

import importlib.machinery
import importlib.util
import json
import sys
from datetime import date, datetime
from typing import Any

import pytest
from conftest import REPO

_loader = importlib.machinery.SourceFileLoader("free_food", str(REPO / "local-events" / "bin" / "free-food"))
_spec = importlib.util.spec_from_loader("free_food", _loader)
assert _spec
ff: Any = importlib.util.module_from_spec(_spec)
sys.dont_write_bytecode, _before = True, sys.dont_write_bytecode
_loader.exec_module(ff)
sys.dont_write_bytecode = _before

LANE = json.loads((REPO / "local-events" / "free-food-lane.json").read_text())
NOW = datetime(2027, 1, 1, 9, 25, tzinfo=ff.TZ)


@pytest.mark.parametrize(("text", "serves"), [
    ("Free pizza and soda for all attendees.", "meal"),
    ("Participants will earn two clock hours, and a light meal will be provided.", "meal"),
    ("Thank you to our sponsor for sponsoring food and drinks for this event.", "snacks"),
    ("Neighbor Nights feature our pay-what-you-can community meal.", "meal"),
    ("We'll provide snacks and drinks to keep the energy up.", "snacks"),
    ("Join us for a workshop and Complimentary Dinner in Overland Park.", "meal"),
    ("Hang out with advocacy groups and eat free vegan food!", "snacks"),
    ("Light refreshments will be served.", "snacks"),
])
def test_a_sentence_that_says_the_host_gives_food_is_proof(text, serves):
    got = ff.judge("Event", text)
    assert (got["verdict"], got["serves"]) == ("yes", serves)
    assert got["proof"] == text


@pytest.mark.parametrize("text", [
    "Food will be available for purchase.",
    "We will have dinner after, and each person will pay for their own.",
    "Registration is free. The bar has good food.",
    "Free parking, and food trucks on site.",
    "Lunch is not provided.",
    "Gluten-free snacks are on the menu.",
    "Our free potluck dinner: bring a dish.",
    "Every third Saturday we bring you seafood, brunch classics, and nonstop vibes.",
    "You will get a free dessert when you buy an entree.",
    "This free class teaches meal prep.",
])
def test_food_that_the_guest_pays_for_is_not_proof(text):
    got = ff.judge("Event", text)
    assert got is None or got["verdict"] == "maybe"


def test_a_private_event_and_an_event_with_no_food_are_dropped():
    assert ff.judge("Celebrating a couple", "We will have a short ceremony, dinner, music, and games!") is None
    assert ff.judge("Career fair", "Meet with employers.") is None


def test_the_end_of_a_block_ends_the_sentence():
    assert ff.judge("Event", ff.words("<ul><li>Admission is free</li><li>Food trucks</li></ul>"))["verdict"] == "maybe"


def test_the_flags_for_a_sales_talk_and_a_vegan_option():
    got = ff.judge("Retirement seminar", "A complimentary dinner will be served, with vegan choices.")
    assert got["pitch"] and got["vegan"]
    assert not ff.judge("Data meetup", "Free pizza for all. Our members work in insurance.")["pitch"]


def test_the_distance_is_to_the_line_and_not_to_its_end():
    assert ff.km_from_line(39.0849, -94.5853, LANE["line"]) < 0.2        # Union Station, mid-line
    assert ff.km_from_line(38.9822, -94.6708, LANE["line"]) > LANE["reach_km"]      # Overland Park
    assert ff.km_from_line(None, None, LANE["line"]) is None


def test_two_sites_with_one_event_give_one_key():
    assert ff.same("Neighbor Night at PH Coffee", "2027-01-08") == ff.same("Neighbor Night (free community dinner) @PH Coffee", "2027-01-08")
    assert ff.same("At Home", "2027-01-08") != ff.same("At Work", "2027-01-08")


def made(n: int, **more: Any) -> dict[str, Any]:
    return {"id": f"x-{n}", "name": f"Dinner {n} talk", "date": "2027-01-10", "time": f"{n % 12 + 1}:00 PM", "venue": "Hall", "address": "", "lat": 39.08, "lon": -94.58,
            "url": f"https://example.org/{n}", "source": "luma", "verdict": "yes", "serves": "meal", "proof": "Free dinner.", "pitch": False, "vegan": False,
            "km": 0.5, "near": True} | more


def test_two_listings_at_one_place_and_minute_merge():
    assert len(ff.merge([made(1), made(1, id="y", name="Other name"), made(2)])) == 2


def test_the_digest_fits_in_one_discord_message():
    text = ff.digest([made(n, name="N" * 80, proof="p" * 200, url="https://example.org/" + "u" * 90) for n in range(40)], 3, ["luma"])
    assert len(text) < 2000
    assert "more are in the Free Food view" in text and "3 more are too far" in text and "luma" in text


@pytest.fixture
def desk(tmp_path, monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr(ff, "LOG", tmp_path / "log.json")
    monkeypatch.setattr(ff, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(ff, "send", sent.append)
    monkeypatch.setattr(ff.subprocess, "run", lambda *a, **k: None)
    found = {"events": [made(1), made(2, near=False), made(3, verdict="maybe"), made(4, date="2027-02-20")], "read": 9, "unread": [], "failed": []}
    monkeypatch.setattr(ff, "collect", lambda lane, today: found)
    return tmp_path, sent, found


def test_a_new_event_is_logged_and_sent_one_time(desk):
    path, sent, _ = desk
    ff.watch(LANE, NOW, False)
    ff.watch(LANE, NOW, False)
    assert len(sent) == 1 and "Dinner 1 talk" in sent[0] and "Dinner 2" not in sent[0]
    rows = json.loads((path / "log.json").read_text())
    assert [(r["id"], r["lane"], r["freeFood"]) for r in rows] == [("x-1", "free-food", "meal"), ("x-2", "free-food", "meal")]


def test_an_event_in_the_log_keeps_its_entry_and_gets_the_mark(desk):
    path, _, _ = desk
    old = {"id": "web-1", "name": "Dinner 1 talk", "date": "2027-01-10", "lane": "georgist", "notes": "mine"}
    (path / "log.json").write_text(json.dumps([old]))
    ff.watch(LANE, NOW, False)
    assert json.loads((path / "log.json").read_text())[0] == old | {"freeFood": "meal"}


def test_a_failed_send_and_a_dry_run_keep_the_state(desk, monkeypatch):
    path, _, _ = desk
    ff.watch(LANE, NOW, True)
    assert not (path / "log.json").exists() and not (path / "state.json").exists()

    def fail(_):
        raise ff.subprocess.CalledProcessError(1, "discord-dm")
    monkeypatch.setattr(ff, "send", fail)
    assert ff.watch(LANE, NOW, False) == 0
    assert not (path / "state.json").exists()


def test_no_answer_from_any_source_is_a_deferral(desk):
    path, sent, found = desk
    found.update(events=[], failed=[{"source": s, "why": "offline"} for s in ff.SOURCES])
    assert ff.watch(LANE, NOW, False) == 0
    assert not sent and not (path / "state.json").exists()


def test_a_source_that_is_silent_for_a_week_is_reported_one_time(desk):
    path, sent, found = desk
    (path / "state.json").write_text(json.dumps({"alerted": {}, "ok": {"luma": "2026-12-20"}, "stale": []}))
    found.update(events=[], failed=[{"source": "luma", "why": "403"}])
    ff.watch(LANE, NOW, False)
    ff.watch(LANE, NOW, False)
    assert len(sent) == 1 and "luma" in sent[0]


def test_the_lane_skips_by_name(monkeypatch, tmp_path):
    monkeypatch.setattr(ff, "CACHE", tmp_path / "cache.json")
    rows = [ff.event(str(n), name, datetime(2027, 1, 9, 12), "", "", (39.08, -94.58), f"u{n}", "luma", "Free pizza for all.")
            for n, name in enumerate(["Restaurant Week dinner", "Ramadan Dinner", "VENDORS wanted", "New Employee Orientation", "Tech meetup"])]
    monkeypatch.setattr(ff, "SOURCES", {"luma": (lambda lane: rows, None)})
    assert [e["name"] for e in ff.collect(LANE, date(2027, 1, 1))["events"]] == ["Tech meetup"]


def test_a_page_is_opened_one_time_and_a_failed_page_again(monkeypatch, tmp_path):
    monkeypatch.setattr(ff, "CACHE", tmp_path / "cache.json")
    opened: list[str] = []

    def read(e):
        opened.append(e["id"])
        if e["id"] == "bad":
            raise OSError("429")
        return "Free pizza for all."
    rows = [ff.event(i, f"{i} meetup", datetime(2027, 1, 9, h), "", "", (39.08, -94.58), i, "luma") for h, i in enumerate(["good", "bad"], 12)]
    monkeypatch.setattr(ff, "SOURCES", {"luma": (lambda lane: rows, read)})
    first = ff.collect(LANE, date(2027, 1, 1))
    again = ff.collect(LANE, date(2027, 1, 1))
    assert sorted(opened) == ["bad", "bad", "good"]
    assert first["unread"] == ["bad"] and [e["id"] for e in again["events"]] == ["good"]


def test_a_429_stops_the_requests_to_that_host(monkeypatch):
    asked: list[str] = []

    def refuse(req, timeout):
        asked.append(req.full_url)
        raise ff.urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", None, None)
    monkeypatch.setattr(ff, "refused", set())
    monkeypatch.setattr(ff.urllib.request, "urlopen", refuse)
    for _ in range(3):
        with pytest.raises(OSError, match="429"):
            ff.fetch("https://example.org/a")
    assert len(asked) == 1


def test_meetup_runs_under_the_python_of_the_job(monkeypatch):
    """launchd finds the system Python first, and the meetup tool cannot run on that one."""
    seen: list[list[str]] = []
    monkeypatch.setattr(ff.subprocess, "run", lambda cmd, **k: seen.append(cmd) or type("P", (), {"stdout": "[]"}))
    ff.meetup_json("search", "pizza")
    assert seen[0][0] == sys.executable


def test_the_second_listing_of_a_sent_event_is_not_sent(desk):
    """The two listings have different names, and one source can fail in the first run."""
    _, sent, found = desk
    first, second = made(1), made(1, id="eb-1", name="A different name")
    for listed in ([first], [second, first], [second]):
        found["events"] = ff.merge([dict(e) for e in listed])
        ff.watch(LANE, NOW, False)
    assert len(sent) == 1
