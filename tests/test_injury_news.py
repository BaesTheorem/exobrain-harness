"""ffmodel.injury's same-day practice sources: the official report page, the
news reader, and the rule that picks between them. The sentences are real
Rotowire lines from the 2026 season; each one is a case the reader got wrong
before the rule that now handles it."""

import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "fantasy"))

from ffmodel import injury  # noqa: E402
from ffmodel.injury import (  # noqa: E402
    item_practice,
    name_key,
    news_code,
    news_practice,
    official_line,
    parse_official,
    pick_practice,
    sentence_days,
)

WED, THU, FRI, SUN = date(2026, 12, 9), date(2026, 12, 10), date(2026, 12, 11), date(2026, 12, 13)
WEEK = date(2026, 12, 8)   # the Tuesday that opens week 14


def days(text, pub, **kw):
    return [(d.isoformat(), c) for d, c in sentence_days(text, pub, **kw)]


# ---- headlines ----

def test_past_tense_headlines_give_codes():
    assert news_code("Watson (ribs) was limited at Wednesday's walkthrough, X reports.") == "LP"
    assert news_code("Gordon (ankle) won't practice Wednesday, X reports.") == "DNP"
    assert news_code("Gordon (ankle) isn't practicing Thursday, X reports.") == "DNP"
    assert news_code("Daniels (ankle) was a full participant in practice Thursday.") == "FP"
    assert news_code("Daniels (ankle) practiced fully Thursday.") == "FP"
    assert news_code("Boston (quadriceps) was listed as a non-participant on Thursday's practice estimate.") == "DNP"


def test_predictions_and_game_lines_give_none():
    assert news_code("Blough said that Daniels (ankle) is set to be a full participant in "
                     "Thursday's practice, X reports.") is None
    assert news_code("Gordon (ankle) was limited to 17 snaps Sunday.") is None
    assert news_code("Gordon rushed seven times for 32 yards") is None
    assert news_code("Higgins (hamstring) sat out Sunday's win over the Saints.") is None
    assert news_code(None) is None


def test_a_coach_word_for_the_day_counts_and_the_forecast_after_it_does_not():
    line = ("Quinn said that Daniels (ankle) will be a limited participant in Wednesday's practice "
            "but is expected to practice fully Thursday and Friday, X reports.")
    assert days(line, WED) == [("2026-12-09", "LP")]


def test_a_headline_with_no_weekday_takes_the_items_date():
    assert days("Strange (concussion) did not practice.", THU) == [("2026-12-10", "DNP")]
    assert days("Judkins (foot) was present for Thursday's practice but didn't participate in "
                "individual drills.", THU) == [("2026-12-10", "DNP")]


# ---- each statement takes its own day ----

def test_two_days_in_one_sentence():
    assert days("Evans didn't practice Wednesday before he was listed as limited on Thursday's injury report.",
                FRI, headline=False, last_name="Evans") == [("2026-12-09", "DNP"), ("2026-12-10", "LP")]
    assert days("Burrow was limited Wednesday before logging a full practice Thursday.",
                FRI, headline=False, last_name="Burrow") == [("2026-12-09", "LP"), ("2026-12-10", "FP")]


def test_a_run_of_days_takes_the_last_and_a_comma_is_not_a_run():
    assert days("Mahomes was listed as a full practice participant Wednesday through Friday.",
                SUN, headline=False, last_name="Mahomes") == [("2026-12-11", "FP")]
    assert days("Smith approached the contest with a questionable tag after logging a DNP/LP/LP practice "
                "regimen Wednesday through Friday.", SUN, headline=False, last_name="Smith") == [("2026-12-11", "LP")]
    assert days("With Mayfield having progressed from sitting out Wednesday to being limited Thursday, "
                "Friday's participation is another positive sign.", FRI, headline=False,
                last_name="Mayfield") == [("2026-12-09", "DNP"), ("2026-12-10", "LP")]


def test_upgraded_from_limited_to_full():
    assert days("Montgomery returned to practice Thursday after missing a month, and he upgraded from "
                "limited participation to full for Friday's practice.", FRI, headline=False,
                last_name="Montgomery") == [("2026-12-11", "FP")]


def test_a_clause_that_borrows_the_practice_word():
    got = days("Kubiak labeled Bowers day-to-day last Monday, and he then missed Wednesday's practice before "
               "being limited Thursday and Friday and entering the weekend listed as questionable.",
               SUN, headline=False, last_name="Bowers")
    assert got == [("2026-12-09", "DNP"), ("2026-12-11", "LP")]


def test_a_weekday_that_belongs_to_a_game_or_stands_too_far_away_is_not_taken():
    assert days("Henderson missed practice all last week leading up to Wednesday's season-opening loss.",
                date(2026, 12, 14), headline=False, last_name="Henderson") == []
    assert days("Despite Boston having missed six straight practices, the door was still left open for the "
                "wideout (who didn't play in a loss to the Raiders in Week 12) to suit up Sunday.",
                SUN, headline=False, last_name="Boston") == []
    assert days("After turning in a pair of limited practices Wednesday and Thursday, Tate upgraded to full "
                "participation to close the week.", SUN, headline=False, last_name="Tate") == []


def test_speculation_in_a_story_gives_nothing():
    for line, who in (
        ("That's not to say Smith will go down as a full participant Wednesday.", "Smith"),
        ("Assuming Evans is able to log at least a limited practice Thursday, it will mark his first work.", "Evans"),
        ("McConkey appears poised to be listed as at least a limited practice participant Wednesday.", "McConkey"),
        ("He will have a chance to ramp up to a full practice on Friday.", "Dowdle"),
        ("It remains to be seen whether Godwin goes down as a full participant or limited participant Thursday.",
         "Godwin"),
    ):
        assert days(line, THU, headline=False, last_name=who) == [], line


def test_a_negated_statement_gives_nothing():
    assert days("Smith was not a full participant Thursday, working on the side at practice.", THU) == []
    assert days("Brown didn't log a full practice Thursday.", THU) == []
    assert days("Jones has yet to log a full practice this week, but he was limited at Thursday's session.",
                THU) == [("2026-12-10", "LP")]
    assert days("The team could use him, but Hollins never made it back to full practice participation, instead "
                "logging limited sessions Wednesday through Friday.", FRI, headline=False,
                last_name="Hollins") == [("2026-12-11", "LP")]
    assert days("Thompson (hip) doesn't carry an injury designation, having practiced fully Friday.",
                FRI) == [("2026-12-11", "FP")]


def test_a_club_that_did_not_practice_is_not_the_players_line():
    assert days("The Steelers did not practice Friday because of poor weather in Paris, but if they had "
                "Dowdle would have been limited with the knee injury.", FRI, headline=False,
                last_name="Dowdle") == []


def test_a_story_sentence_about_teammates_does_not_count():
    line = ("Chase and Higgins were both full participants in Friday's practice and also are listed as "
            "questionable, so if Young is cleared he could see more work.")
    assert days(line, FRI, headline=False, last_name="Young") == []
    assert days(line, FRI, headline=False, last_name="Chase") == [("2026-12-11", "FP")]


def test_sentences_keep_an_initial_in_its_sentence():
    assert injury._sentences("Coach said he expects A.J. Brown to be a full participant. He sat out Wednesday.", 3) == [
        "Coach said he expects A.J. Brown to be a full participant.", "He sat out Wednesday."]


# ---- items ----

def test_item_reads_the_story_under_the_day_rules():
    item = {"published": "2026-12-11T21:00:00Z",
            "headline": "Gordon (ankle) is listed as questionable for Sunday's game against the Bears.",
            "story": "Gordon didn't practice Wednesday or Thursday. He was limited at Friday's practice."}
    assert item_practice(item, WEEK, 3, "Gordon") == ("LP", FRI)
    assert item_practice(item, WEEK, 1, "Gordon") == ("DNP", THU)
    assert item_practice(item, WEEK, 0, "Gordon") is None


def test_item_drops_a_day_of_an_earlier_week_and_a_day_still_to_come():
    old = {"published": "2026-12-09T20:00:00Z", "headline": "Higgins (hamstring) is practicing Wednesday.",
           "story": "His injury has kept him out despite logging a full practice on the Friday leading into Week 13."}
    assert item_practice(old, WEEK, 3, "Higgins") is None
    ahead = {"published": "2026-12-10T16:00:00Z", "headline": "Dowdle (knee) was limited at Wednesday's practice.",
             "story": "Dowdle logged a full practice Friday of last week."}
    assert item_practice(ahead, WEEK, 3, "Dowdle") == ("LP", WED)


def test_the_headline_wins_its_day_and_the_story_adds_a_later_one():
    item = {"published": "2026-12-10T22:00:00Z", "headline": "Kelce (ankle) was a full participant in Wednesday's practice.",
            "story": "Kelce was deemed a limited participant Wednesday, but the tight end's full participation "
                     "Thursday paves the way for him to play."}
    assert item_practice(item, WEEK, 3, "Kelce") == ("FP", THU)
    assert item_practice(item, WEEK, 0, "Kelce") == ("FP", WED)


def test_news_practice_takes_the_latest_practice_day():
    items = [
        {"published": "2026-12-09T16:00:00Z", "headline": "Gordon (ankle) won't practice Wednesday."},
        {"published": "2026-12-10T21:00:00Z", "headline": "Gordon (ankle) was limited at Thursday's practice."},
        {"published": "2026-12-11T01:00:00Z", "headline": "Gordon is set to be a full participant Friday."},
        {"published": "2026-12-02T16:00:00Z", "headline": "Gordon (ankle) was a full participant in practice."},
    ]
    week_ms = 1796709600000   # 2026-12-08 00:00 CST
    assert news_practice(items, week_ms) == ("LP", "2026-12-10", "2026-12-10T21:00:00Z")
    assert news_practice(items[3:], week_ms) is None


# ---- the official report ----

PAGE = """
<section class="nfl-o-injury-report__unit"><span class="nfl-c-matchup-strip__team-abbreviation"> BUF </span>
<span class="nfl-c-matchup-strip__team-abbreviation"> GB </span>
<table><tbody>
<tr><td scope="row" tabindex="0"><a href="/players/christian-watson/" class="x"> Christian Watson </a></td><td>WR</td><td>Ribs</td><td>Limited Participation in Practice</td><td></td></tr>
<tr><td scope="row"><a href="/players/a-b/"> D.J. O&#x27;Neal Jr. </a></td><td>RB</td><td></td><td>Did Not Participate In Practice</td><td>Questionable</td></tr>
</tbody></table></section>
<section class="nfl-o-injury-report__unit"><span class="nfl-c-matchup-strip__team-abbreviation"> CHI </span>
<span class="nfl-c-matchup-strip__team-abbreviation"> MIA </span>
<table><tbody>
<tr><td scope="row"><a href="/players/x/"> Ollie Gordon </a></td><td>FB</td><td>Ankle</td><td>Full Participation in Practice</td><td></td></tr>
<tr><td scope="row"><a href="/players/y/"> Sam Twin </a></td><td>WR</td><td></td><td>Full Participation in Practice</td><td></td></tr>
<tr><td scope="row"><a href="/players/z/"> Sam Twin </a></td><td>WR</td><td></td><td>Did Not Participate In Practice</td><td></td></tr>
</tbody></table></section>
"""


def test_name_key_drops_case_punctuation_and_suffix():
    assert name_key("Ollie Gordon II", "rb") == "ollie gordon|RB"
    assert name_key("Ja'Marr Chase", "WR") == name_key("JaMarr Chase", "WR")
    assert name_key("D.J. Moore") == name_key("DJ Moore") == "dj moore"
    assert name_key("Amon-Ra St. Brown") == "amon ra st brown"


def test_parse_official_reads_lines_games_and_drops_a_shared_key():
    rows = parse_official(PAGE)
    assert rows["christian watson|WR"] == {"name": "Christian Watson", "pos": "WR", "practice": "LP",
                                           "status": None, "game": "BUF@GB"}
    assert rows["dj oneal|RB"]["practice"] == "DNP" and rows["dj oneal|RB"]["status"] == "Questionable"
    assert rows["ollie gordon|FB"]["game"] == "CHI@MIA"
    assert "sam twin|WR" not in rows


def test_official_line_falls_back_to_a_name_the_report_lists_once():
    rows = parse_official(PAGE)
    assert official_line(rows, "Ollie Gordon II", "RB")["practice"] == "FP"
    assert official_line(rows, "Christian Watson", "WR")["practice"] == "LP"
    assert official_line(rows, "Nobody Here", "WR") is None


def test_official_cached_tracks_when_a_games_lines_change(tmp_path, monkeypatch):
    monkeypatch.setattr(injury, "HERE", tmp_path / "ffmodel")
    pages = [parse_official(PAGE), parse_official(PAGE),
             parse_official(PAGE.replace("Limited Participation in Practice", "Full Participation in Practice"))]
    monkeypatch.setattr(injury, "official", lambda season, week: pages.pop(0))
    first = injury.official_cached(2026, 14, ttl=0)
    assert set(first["changed"]) == {"BUF@GB", "CHI@MIA"}
    second = injury.official_cached(2026, 14, ttl=0)
    assert second["changed"] == first["changed"]
    third = injury.official_cached(2026, 14, ttl=0)
    assert third["changed"]["BUF@GB"] > first["changed"]["BUF@GB"]
    assert third["changed"]["CHI@MIA"] == first["changed"]["CHI@MIA"]
    assert third["rows"]["christian watson|WR"]["practice"] == "FP"
    log = [json.loads(x) for x in (tmp_path / ".cache" / "official-changes.jsonl").read_text().splitlines()]
    assert [x["games"] for x in log] == [["BUF@GB", "CHI@MIA"], ["BUF@GB"]] and log[0]["first_read"] is True
    # Each changed game's lines are kept too: the harness's only record of a line from before the final report.
    kept = [json.loads(x) for x in (tmp_path / ".cache" / "official-lines.jsonl").read_text().splitlines()]
    assert [(x["week"], x["game"]) for x in kept] == [(14, "BUF@GB"), (14, "CHI@MIA"), (14, "BUF@GB")]
    assert kept[0]["lines"]["christian watson|WR"][0] == "LP" and kept[2]["lines"]["christian watson|WR"][0] == "FP"
    assert all(first["rows"][k]["game"] == "CHI@MIA" for k in kept[1]["lines"]) and kept[1]["lines"]
    assert {k: [r["practice"], r["status"]] for k, r in third["rows"].items() if r["game"] == "BUF@GB"} == kept[2]["lines"]

    def down(season, week):
        raise OSError("offline")

    monkeypatch.setattr(injury, "official", down)
    assert injury.official_cached(2026, 14, ttl=0)["rows"] == third["rows"]
    assert injury.official_cached(2026, 15, ttl=0) == {}


# ---- which source speaks ----

def test_pick_practice():
    news_today = ("FP", "2026-12-10", "2026-12-10T21:05:00Z")      # 3:05 PM CST
    news_wed = ("DNP", "2026-12-09", "2026-12-09T22:00:00Z")
    before_report = 1796940000.0   # 2026-12-10 16:00 CST
    after_report = 1796943600.0    # 2026-12-10 17:00 CST
    assert pick_practice("LP", None, None, "2026-12-10") == ("LP", "report")
    assert pick_practice(None, None, None, "2026-12-10") == (None, "none")
    assert pick_practice(None, None, news_wed, "2026-12-10") == ("DNP", "news")
    # a line about an earlier day never beats the report
    assert pick_practice("LP", before_report, news_wed, "2026-12-10") == ("LP", "report")
    # today's line stands while the club's report has not changed since it was published
    assert pick_practice("LP", 1796850000.0, news_today, "2026-12-10") == ("FP", "news")
    # and gives way once the report changes
    assert pick_practice("LP", after_report, news_today, "2026-12-10") == ("LP", "report")
    # nflverse holds yesterday at best, so a line about yesterday ties it and wins
    assert pick_practice("LP", None, news_wed, "2026-12-09") == ("DNP", "news")
