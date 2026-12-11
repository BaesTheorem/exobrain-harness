"""Tests for news/news_lean.py: the lean labels of outlets.json against the AllSides page that each one cites.

Every page is planted text in one of the three layouts that the Internet Archive holds (2024, 2025, 2026).
No test reaches the network: `check` gets a planted fetch, NEWS_OFFLINE=1 is set, and the outlet file and the
state folder are temporary. Each wrong label of the first build of the table (2026-12-11) is one test.
"""

import json
from datetime import datetime

import pytest

from conftest import load_script

nl = load_script("news/news_lean.py")

DAY = "2026-12-11"

# 2026: the rating is an image with alt text, and the confidence sentence names the outlet.
PAGE_2026 = """<html><head><title>{name} Media Bias | AllSides</title></head><body>
<img src="/bias.png" alt="{rating} bias" width="144" height="24"/><a class="see-details" href="/media-bias/x">What does this mean?</a>
<p>As of <!-- -->December<!-- --> <!-- -->2026<!-- -->, AllSides has<!-- --> <strong>high</strong> confidence in our <!-- -->{rating}<!-- --> <!-- -->rating for<!-- --> {name}.</p>
<p>Until 2019 this source had a media bias rating of Center. AllSides rates the opinion section as Right.</p>
</body></html>"""

# 2024: the rating is text in the header.
PAGE_2024 = """<html><head><title>{name}</title></head><body>
<div>{name} AllSides Media Bias Rating™: {rating}</div><div>{rating} What does this mean?</div>
</body></html>"""

# 2025: the browser drew the header. The first HTML has a "Not Rated" image, and the rating is in the page data.
PAGE_2025 = """<html><head><title>{name}</title></head><body>
<img src="/bias-not-yet-rated.png" alt="Not Rated bias" width="144" height="24"/><a class="see-details" href="/media-bias/not-rated">What does this mean?</a>
<astro-island props="{{&quot;biasImage&quot;:[0,{{&quot;url&quot;:[0,&quot;https://img.example/bias.png&quot;],&quot;alt&quot;:[0,&quot;AllSides Media Bias Rating: {rating}&quot;]}}]}}"></astro-island>
<span>AllSides has <strong>high</strong> confidence in this rating.</span>
</body></html>"""


def outlet(name, lean, slug, snap="2026-08-08", **more):
    return {"name": name, "aliases": [], "lean": lean, "lean_source": f"https://www.allsides.com/news-source/{slug}",
            "lean_snapshot": snap, **more}


def planted(pages):
    """A fetch that serves `pages` (a part of the address -> a page) and records each address."""
    calls = []

    def fetch(url):
        calls.append(url)
        for part, page in pages.items():
            if part in url:
                return 200, page
        return 0, "TimeoutError: timed out"

    return fetch, calls


@pytest.fixture
def table(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWS_OFFLINE", "1")
    monkeypatch.setenv("NEWS_STATE_DIR", str(tmp_path / "state"))
    path = tmp_path / "outlets.json"
    data = {"meta": {"lean_scale": ["Left", "Lean Left", "Center", "Lean Right", "Right"]}, "outlets": [
        outlet("The Nation", "Left", "nation-media-bias"),
        outlet("National Review", "Lean Right", "national-review-news-media-bias"),
        {"name": "KCUR", "aliases": [], "lean": "Not rated"},
    ]}
    path.write_text(json.dumps(data, indent=1) + "\n")
    monkeypatch.setattr(nl, "OUTLETS_FILE", path)
    return path


def test_the_rating_is_read_from_each_layout():
    r = nl.read_rating(PAGE_2026.format(name="The Nation", rating="Left"))
    assert (r.rating, r.name, r.conflict) == ("Left", "The Nation", False)
    assert set(r.places) == {"badge", "confidence"}, "the history sentence and the opinion rating set no rating"
    r = nl.read_rating(PAGE_2024.format(name="The Free Press", rating="Lean Right"))
    assert (r.rating, r.name) == ("Lean Right", "The Free Press") and set(r.places) == {"header", "mark"}
    r = nl.read_rating(PAGE_2025.format(name="Wall Street Journal (News)", rating="Center"))
    assert (r.rating, r.name) == ("Center", "Wall Street Journal (News)")
    assert r.places == {"data": "Center"}, 'the "Not Rated" image of the first HTML is not a rating'


def test_the_page_data_is_read_only_when_the_page_shows_no_rating():
    page = PAGE_2026.format(name="CNBC", rating="Lean Left").replace(
        "</body>", '<div data-x="&quot;alt&quot;:[0,&quot;AllSides Media Bias Rating: Right&quot;]"></div></body>')
    r = nl.read_rating(page)
    assert r.rating == "Lean Left" and "data" not in r.places, "the data of a second source on the page does not make a conflict"


def test_two_ratings_on_one_page_are_a_conflict_and_no_page_rating_is_empty():
    page = PAGE_2026.format(name="CNBC", rating="Lean Left").replace("confidence in our <!-- -->Lean Left", "confidence in our <!-- -->Center")
    r = nl.read_rating(page)
    assert r.conflict and r.rating == ""
    r = nl.read_rating("<html><head><title>News Source</title></head><body>Nothing here.</body></html>")
    assert (r.rating, r.conflict, r.name) == ("", False, "News Source")


def test_a_page_with_almost_the_same_name_is_a_different_outlet():
    assert not nl.same_outlet({"name": "The Register", "aliases": []}, "Clarksdale Press Register")
    assert nl.same_outlet({"name": "NBC News", "aliases": ["NBC"]}, "NBC News Digital")
    assert nl.same_outlet({"name": "AP", "aliases": ["Associated Press"]}, "Associated Press")
    assert nl.same_outlet({"name": "The New York Times", "aliases": []}, "New York Times (News)")
    assert not nl.same_outlet({"name": "PBS", "aliases": []}, "PBS NewsHour"), "a different page name needs an alias"
    assert not nl.same_outlet({"name": "PBS", "aliases": []}, "")


def test_each_error_of_the_first_build_has_a_verdict():
    nation = PAGE_2026.format(name="The Nation", rating="Left")
    fetch, _ = planted({"nation-media-bias": nation})
    assert nl.check_one(outlet("The Nation", "Left", "nation-media-bias"), fetch=fetch).verdict == "agree"

    # National Review had "Right", from a fact-check page. The news page says Lean Right.
    fetch, _ = planted({"national-review-news": PAGE_2026.format(name="National Review (News)", rating="Lean Right")})
    row = nl.check_one(outlet("National Review", "Right", "national-review-news-media-bias"), fetch=fetch)
    assert row.verdict == "differs" and "Lean Right" in row.remark

    # The Register had the label of the Clarksdale Press Register.
    fetch, _ = planted({"register-media-bias": PAGE_2026.format(name="Clarksdale Press Register", rating="Center")})
    row = nl.check_one(outlet("The Register", "Center", "register-media-bias"), fetch=fetch)
    assert row.verdict == "other-outlet" and "Clarksdale" in row.remark

    # Newsmax has only its opinion page in the archive. The entry must say so.
    fetch, _ = planted({"newsmax-opinion": PAGE_2026.format(name="Newsmax (Opinion)", rating="Right")})
    assert nl.check_one(outlet("Newsmax", "Right", "newsmax-opinion-media-bias"), fetch=fetch).verdict == "opinion-page"
    noted = outlet("Newsmax", "Right", "newsmax-opinion-media-bias", lean_note="The label is the rating of the opinion page.")
    assert nl.check_one(noted, fetch=fetch).verdict == "agree"

    fetch, _ = planted({})
    row = nl.check_one(outlet("The Nation", "Left", "nation-media-bias"), fetch=fetch)
    assert row.verdict == "no-answer" and "timed out" in row.remark
    fetch, _ = planted({"nation-media-bias": "<html><title>News Source</title><body></body></html>"})
    assert nl.check_one(outlet("The Nation", "Left", "nation-media-bias"), fetch=fetch).verdict == "no-rating"


def test_newest_reads_the_newer_copy_and_calls_a_new_rating_changed():
    old = PAGE_2026.format(name="Semafor", rating="Lean Left")
    new = PAGE_2026.format(name="Semafor", rating="Center")
    fetch, calls = planted({"/20260809id_/": old, "/20270301120000id_/": new})
    entry = outlet("Semafor", "Lean Left", "semafor-media-bias", snap="2026-08-09")

    row = nl.check_one(entry, newest=True, day="2027-03-02", fetch=fetch, find=lambda slug, day: "20270301120000")
    assert row.verdict == "changed" and "Center" in row.remark and "20270301" in row.remark
    assert "/20270301120000id_/" in calls[-1] and calls[-1].endswith("/news-source/semafor-media-bias")

    row = nl.check_one(entry, newest=True, day="2027-03-02", fetch=fetch, find=lambda slug, day: "20260809101010")
    assert row.verdict == "agree" and "/20260809id_/" in calls[-1], "no newer copy: the cited copy is read"
    row = nl.check_one(entry, newest=True, day="2027-03-02", fetch=fetch, find=lambda slug, day: "")
    assert row.verdict == "agree", "the archive gave no stamp: the cited copy is read"


def test_a_full_clean_pass_writes_the_date_and_no_label(table):
    good = {"nation-media-bias": PAGE_2026.format(name="The Nation", rating="Left"),
            "national-review-news": PAGE_2024.format(name="National Review (News)", rating="Lean Right")}
    fetch, calls = planted(good)
    before = json.loads(table.read_text())
    rows = nl.check(day=DAY, fetch=fetch, pause=0)
    after = json.loads(table.read_text())
    assert [r.verdict for r in rows] == ["agree", "agree"] and len(calls) == 2, "an outlet with no source is not read"
    assert after["meta"]["lean_checked"] == DAY
    assert after["outlets"] == before["outlets"], "check changes no label"
    assert "2 labels read: 2 agree with the page, 0 to read by hand, 0 with no answer." in nl.render(rows)


def test_a_pass_with_a_finding_or_a_filter_writes_nothing(table):
    bad = {"nation-media-bias": PAGE_2026.format(name="The Nation", rating="Lean Left"),
           "national-review-news": PAGE_2026.format(name="National Review (News)", rating="Lean Right")}
    fetch, _ = planted(bad)
    before = table.read_bytes()
    rows = nl.check(day=DAY, fetch=fetch, pause=0)
    assert [r.verdict for r in rows] == ["differs", "agree"] and table.read_bytes() == before
    text = nl.render(rows)
    assert text.startswith("DIFFERS") and "The Nation" in text and "1 to read by hand" in text

    fetch, calls = planted({"nation-media-bias": PAGE_2026.format(name="The Nation", rating="Left")})
    rows = nl.check(only="the nation", day=DAY, fetch=fetch, pause=0)
    assert [r.verdict for r in rows] == ["agree"] and len(calls) == 1
    assert table.read_bytes() == before, "a pass over one outlet is not a full check"


def test_the_reminder_goes_out_one_time_when_the_check_is_old(table):
    sent = []

    def notify(message, title, link, context):
        sent.append(message)
        return True

    def set_checked(day):
        data = json.loads(table.read_text())
        data["meta"]["lean_checked"] = day
        table.write_text(json.dumps(data, indent=1) + "\n")

    assert nl.remind(datetime(2026, 12, 11, 9, 0), notify)[0] == "no-date" and not sent
    set_checked("2026-12-01")
    assert nl.remind(datetime(2026, 12, 11, 9, 0), notify)[0] == "fresh" and not sent
    set_checked("2026-06-01")
    result, detail = nl.remind(datetime(2026, 12, 11, 9, 0), notify)
    assert result == "reminded" and len(sent) == 1 and "193 days" in detail and "news-lean check --newest" in detail
    assert nl.remind(datetime(2026, 12, 12, 9, 0), notify)[0] == "waiting" and len(sent) == 1, "one banner, not one each day"
    assert nl.remind(datetime(2027, 1, 11, 9, 0), notify)[0] == "reminded" and len(sent) == 2, "again after 30 days"


def test_a_banner_that_did_not_go_out_is_tried_again(table):
    data = json.loads(table.read_text())
    data["meta"]["lean_checked"] = "2026-06-01"
    table.write_text(json.dumps(data, indent=1) + "\n")
    calls = []

    def down(message, title, link, context):
        calls.append(message)
        return False

    assert nl.remind(datetime(2026, 12, 11, 9, 0), down)[0] == "waiting"
    assert nl.remind(datetime(2026, 12, 11, 9, 15), down)[0] == "waiting" and len(calls) == 2, "no state was written, so the next tick tries again"


def test_offline_stops_the_real_fetch(monkeypatch):
    monkeypatch.setenv("NEWS_OFFLINE", "1")
    assert nl.get("https://web.archive.org/web/2026id_/https://www.allsides.com/news-source/x") == (0, "offline")
    assert nl.newest_stamp("x", DAY) == ""
