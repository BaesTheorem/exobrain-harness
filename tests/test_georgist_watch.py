"""georgist-watch: dates and stages from Council history, quotes, the owner's text, reminders and catch-up.

No test uses the network or a model. The model is a function that returns a fixed reply.
"""

import json
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from conftest import load_script

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "kc-civic"))

from georgist import boards, city, cli, digest, judge, papers, speak, store, testimony, tif, vault, watch, weekly  # noqa: E402

TODAY = date(2026, 12, 30)


@pytest.fixture(autouse=True)
def own_store(tmp_path, monkeypatch):
    monkeypatch.setenv("GEORGIST_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("GEORGIST_VAULT", str(tmp_path / "vault"))
    monkeypatch.setenv("GEORGIST_NOW", "2026-12-30T17:45:00")
    (tmp_path / "speaker.md").write_text("name: Robin Example\nneighborhood: Test Heights\n\nA resident. Nothing else is approved.\n")
    monkeypatch.setattr(testimony, "SPEAKER", tmp_path / "speaker.md")      # the real files are private, and no test reads them
    for part in (judge, testimony):
        monkeypatch.setattr(part, "LENS", tmp_path / "lens.md")

    def no_network(url: str, timeout: int = 90) -> bytes:
        raise TimeoutError(f"a test has no network: {url}")

    monkeypatch.setattr(papers, "download", no_network)
    monkeypatch.setattr(papers, "WAITS", (0,))
    framing = load_script("security/untrusted_frame.py")

    def frame_only(cmd: list[str], *a: Any, **k: Any) -> Any:
        """The framing is local text work, and the same code does it here with no new process. A banner, a DM or a model call from a test is a fault."""
        assert Path(cmd[0]).name == "mist-frame", f"a test tried to start {cmd}"
        out = framing.preamble() if "--preamble" in cmd else framing.frame(k["input"], source=cmd[cmd.index("--source") + 1])
        return SimpleNamespace(stdout=f"{out}\n", returncode=0)

    monkeypatch.setattr(subprocess, "run", frame_only)
    return tmp_path


def row(day: str, body: str, name: str, text: str = "", flag: str | None = None, n: int = 0) -> dict:
    row.n = n or getattr(row, "n", 0) + 1
    return {"MatterHistoryId": row.n, "MatterHistoryActionDate": f"{day}T00:00:00", "MatterHistoryActionBodyName": body,
            "MatterHistoryActionName": name, "MatterHistoryActionText": text or name, "MatterHistoryPassedFlagName": flag}


NPD = "Neighborhood Planning and Development Committee"


# ---------------------------------------------------------------- Council titles, dates, stages

def test_title_gives_sponsor_and_version():
    assert city.split_title("Sponsor: Member A\r\n\r\nCOMMITTEE SUBSTITUTE\r\n\r\nRezoning an area") == ("Member A", "COMMITTEE SUBSTITUTE", "Rezoning an area")
    assert city.split_title("Sponsor(s): Members A and B\n\nCOMMITTEE SUBSTITUTE, AS AMENDED\n\nApproving it") == (
        "Members A and B", "COMMITTEE SUBSTITUTE, AS AMENDED", "Approving it")
    assert city.split_title("2nd COMMITTEE SUBSTITUTE\nRESOLUTION - Directing") == ("", "2nd COMMITTEE SUBSTITUTE", "RESOLUTION - Directing")
    assert city.split_title("Amending Chapter 88") == ("", "", "Amending Chapter 88")


@pytest.mark.parametrize(("text", "want"), [
    ("referredto the Finance Committee due back on 1/5/2027", "2027-01-05"),
    ("Held on Docket - Held on Docket until January 28, 2027", "2027-01-28"),
    ("Held on Docket - for 1 week (12.17.2026)", "2026-12-17"),
    ("Held on Docket - Due to Council 12.24.2026", "2026-12-24"),
    ("Held for one week.", "2026-12-17"),
    ("Held on Docket for 2 weeks", "2026-12-24"),
    ("1 week - December 17, 2026", "2026-12-17"),
    ("Held off Docket", None),
    ("This matter was last heard on 3/3/2026", None),
])
def test_due_date(text, want):
    got = city.due_date(text, date(2026, 12, 10))
    assert (got.isoformat() if got else None) == want


def test_a_failed_motion_does_not_end_a_file_that_goes_back_on_the_docket():
    rows = [row("2026-12-17", "Council", "Convene into Closed Session", flag="Fail"), row("2026-12-17", "Council", "Failed"),
            row("2026-12-17", "Council", "Held on Docket", "Held on Docket until January 28, 2027", "Pass")]
    step = city.next_step({"MatterStatusName": "Held"}, rows, [], TODAY)
    assert step["stage"] == "held" and step["next"]["date"] == "2027-01-28" and step["next"]["kind"] == "council vote"


@pytest.mark.parametrize(("rows", "status", "want"), [
    ([row("2026-04-02", "Council", "Adopted as Substituted", flag="Pass")], "Agenda Ready", "passed"),
    ([row("2026-04-02", "Council", "Passed", flag="Fail")], "Held", "failed"),
    ([row("2026-07-14", "Finance Committee", "Release"), row("2026-07-16", "Council", "Released")], "Held", "released"),
    ([row("2026-04-02", "Council", "Passed", flag="Pass"), row("2026-04-02", "Council", "Re-referred")], "Referred", "in committee"),
    ([row("2026-12-10", "Council", "Held off Docket")], "Held", "held off"),
    ([row("2026-12-10", NPD, "Hold on Agenda")], "Agenda Ready", "held"),
    ([row("2026-12-10", "Council", "referred")], "Agenda Ready", "in committee"),
    ([row("2026-12-10", NPD, "Adv and Do Pass as Cmte Sub, Debate")], "Agenda Ready", "to council"),
    ([], "Filed", "filed"),
])
def test_stage(rows, status, want):
    assert city.stage({"MatterStatusName": status}, rows) == want


def listed(key: str, *lines: tuple[str, str]) -> list[dict]:
    """The agenda rows of one file: (day, the end of its line on that agenda)."""
    return city.agenda_index([{"date": day, "time": "13:30", "body": NPD, "place": "Chamber", "url": f"https://a.example/{day}.pdf", "cancelled": False,
                               "items": [{"file": key, "title": f"Setting a fee on idle lots {end}", "part": "held in committee"}]} for day, end in lines])[key]


def test_an_agenda_wins_over_the_date_in_the_history():
    rows = [row("2026-12-10", NPD, "Hold on Agenda", f"Hold on Agendato the {NPD} due back on 1/12/2027")]
    asked = city.next_step({"MatterStatusName": "Agenda Ready"}, rows, [], TODAY)["next"]
    assert (asked["date"], asked["body"], asked["source"]) == ("2027-01-12", NPD, "history")
    agenda = listed("260001", ("2027-01-05", ""), ("2026-12-01", ""))
    got = city.next_step({"MatterStatusName": "Agenda Ready"}, rows, agenda, TODAY)["next"]
    assert (got["date"], got["time"], got["source"], got["kind"]) == ("2027-01-05", "13:30", "agenda", "committee hearing")


@pytest.mark.parametrize(("end", "want"), [
    ("***** This item will be held until Tuesday, January 26, 2027 *****", "2027-01-26"),
    ("***** This item will be held until Tuesday, January 12 ,2027 *****", "2027-01-12"),
    ("***HELD UNTIL 1/13/27***", "2027-01-13"),
    ("(CD-CPC-2026-00112) ***HELD UNTIL 1.19.2027***", "2027-01-19"),
    ("(CD-CPC-2026-00112)\n\nHeld until 1/19/2027", "2027-01-19"),
    ("*** This ordinance will be held one week***", "2027-01-12"),
    ("***** Subject to approval of the committee, this item will be held for two weeks *****", "2027-01-19"),
    ("***This item will be held until January 26, 2027, subject to the approval of the committee***", "2027-01-26"),
    ("** Hold on agenda 1.20.2027", "2027-01-20"),
    ("***** This item will be held off docket *****", ""),
    ("Held on Docket 10.8.2026", None),                          # an old note
    ("Held until 1/5/2027", None),                               # the note of the agenda before this one
    ("at an election to be held on April 6, 2027, a question of a tax", None),
    ("the first meeting of the board will be held on Monday, August 2, 2027, at 10:00 a.m.", None),
    ("with the money held until June 30, 2027 and then paid to the taxing districts of the plan", None),
    ("", None),
])
def test_hold_note(end, want):
    assert city.hold_note(f"Sponsor: Member A\n\nSetting a fee on idle lots {end}", date(2027, 1, 5)) == want


def test_a_hold_note_moves_the_date_and_a_real_line_wins_again():
    rows = [row("2026-12-10", NPD, "Hold on Agenda", f"Hold on Agendato the {NPD} due back on 1/5/2027")]
    note = "***HELD UNTIL 1/26/2027***"
    first = city.next_step({}, rows, listed("260001", ("2027-01-05", note)), TODAY)["next"]
    assert (first["date"], first["time"], first["source"], first["said"], first["paper"]) == (
        "2027-01-26", "", "hold note", "2027-01-05", "https://a.example/2027-01-05.pdf")
    then = city.next_step({}, rows, listed("260001", ("2027-01-05", note), ("2027-01-26", "")), TODAY)["next"]
    assert (then["date"], then["time"], then["source"]) == ("2027-01-26", "13:30", "agenda") and "hold" not in then
    off = city.next_step({}, rows, listed("260001", ("2027-01-05", "***This item will be held off docket***")), TODAY)
    assert off == {"stage": "held off", "next": None, "lost": {"date": "2027-01-05", "why": "off the docket"}}


def test_the_council_does_not_vote_in_each_part_of_its_agenda(monkeypatch):
    lines = [(None, "FINAL READINGS:"), (None, "DEBATE DOCKET"), ("261023", "Sale"), (None, "SECOND READINGS:"), (None, "FINANCE COMMITTEE"), ("261024", "Tax"),
             (None, "FIRST READINGS:"), (None, "PLANNING COMMITTEE"), ("261080", "Plan"), ("261081", "Honor"), (None, "SAME DAY RESOLUTION(S)"), ("261081", "Honor"),
             (None, "COMMUNICATIONS:"), ("261082", "An audit"), (None, "MISCELLANEOUS BUSINESS:")]
    raw = [{"EventItemAgendaSequence": n, "EventItemMatterFile": f, "EventItemTitle": t} for n, (f, t) in enumerate(lines, 1)]
    reads = []
    monkeypatch.setattr(city, "get", lambda path, params=None: reads.append(path) or [*raw[8:], *raw[:8]])      # the API does not keep the order
    monkeypatch.setattr(city, "legistar_events", lambda a, b: [{
        "EventId": 7, "EventDate": "2027-01-07T00:00:00", "EventTime": "2:00 PM", "EventBodyName": "Council", "EventLastModifiedUtc": "x"}])
    cache = {"7": {"stamp": "x|", "date": "2027-01-07", "items": [{"file": "261023", "title": "Sale"}]}}          # from a version with no parts
    index = city.agenda_index(city.read_agendas(cache, TODAY))
    assert {k: v[0]["kind"] for k, v in index.items()} == {
        "261023": "council vote", "261024": "second reading", "261080": "referral", "261081": "council vote", "261082": "report"}
    city.read_agendas(cache, TODAY)
    assert len(reads) == 1, "an agenda with no change is not read again"


def test_a_cancelled_meeting_gives_no_date():
    ev = {"date": "2027-01-05", "time": "", "body": NPD, "place": "", "url": "", "items": [{"file": "260001", "title": ""}]}
    off, on = {**ev, "cancelled": True}, {**ev, "cancelled": False}
    assert city.agenda_index([off]) == {} and list(city.agenda_index([on])) == ["260001"]
    day = ("2027-01-05", NPD.lower())
    assert city.settled_days([off, {**on, "date": "2027-01-12", "items": [{"file": "", "title": "No items yet"}]}]) == {day: "cancelled"}
    assert city.settled_days([on, off]) == {day: "not listed"}, "the same committee also has a meeting that day that the city did not cancel"
    assert city.settled_days([off, {**on, "items": []}]) == {}, "that second meeting has no agenda yet"


def test_the_agenda_status_of_the_clerk_cancels_a_meeting(monkeypatch):
    """On 2026-10-06 only this field said that the city cancelled a committee meeting. Two files kept that day as their next date."""
    monkeypatch.setattr(city, "get", lambda path, params=None: [])
    monkeypatch.setattr(city, "legistar_events", lambda a, b: [{
        "EventId": 7, "EventDate": "2027-01-05T00:00:00", "EventTime": "9:00 AM", "EventBodyName": f"{NPD} ", "EventAgendaStatusName": "Canceled",
        "EventLocation": "26th Floor, Council Chamber"}])
    known = city.settled_days(city.read_agendas({}, TODAY))
    rows = [row("2026-12-10", NPD, "Hold on Agenda", f"Hold on Agendato the {NPD} due back on 1/5/2027")]
    assert city.next_step({}, rows, [], TODAY, known) == {"stage": "held", "next": None, "lost": {"date": "2027-01-05", "why": "cancelled"}}
    later = [row("2026-12-10", NPD, "Hold on Agenda", f"Hold on Agendato the {NPD} due back on 1/12/2027")]
    assert city.next_step({}, later, [], TODAY, known)["next"]["date"] == "2027-01-12"


def test_the_link_to_a_file_uses_the_number_that_the_public_site_accepts():
    """LegislationDetail.aspx?ID=<MatterId>&GUID=<MatterGuid> answers "Invalid parameters!" (checked on 2026-12-30)."""
    assert city.web_url({"MatterId": 50662, "MatterGuid": "91B0712A"}) == "https://kansascity.legistar.com/gateway.aspx?m=l&id=50662"


def test_live_files_only():
    assert city.is_live({"MatterFile": "260001", "MatterStatusName": "Held"})
    assert not city.is_live({"MatterFile": "TMP-5012", "MatterStatusName": "Agenda Ready"})
    assert not city.is_live({"MatterFile": "941034", "MatterStatusName": "Historical"})
    assert not city.is_live({"MatterFile": None, "MatterStatusName": "Held"})


def test_the_city_api_gets_a_name_without_a_web_address():
    from kccivic import legistar
    assert "http" not in legistar.UA and "@" not in legistar.UA and "exobrain-harness" in legistar.UA


# ---------------------------------------------------------------- quotes

SOURCE = {"Ordinance text": "A semiannual fee not to exceed\n   $200.00 for Vacant   Unimproved Property, and an estimated 12,200 parcels."}


def test_a_quote_survives_line_breaks_and_curly_marks():
    assert papers.find_quote("fee not to exceed $200.00 for Vacant Unimproved Property", SOURCE) == "Ordinance text"
    assert papers.find_quote("“a semiannual fee” ... 12,200 parcels", SOURCE) == "Ordinance text"


def test_a_changed_digit_or_order_fails_a_quote():
    assert papers.find_quote("fee not to exceed $250.00 for Vacant Unimproved Property", SOURCE) is None
    assert papers.find_quote("12,200 parcels ... A semiannual fee", SOURCE) is None
    assert papers.find_quote("fee", SOURCE) is None


def test_excerpt_keeps_the_start_and_the_money():
    filler = "\n\n".join(f"Whereas the committee met again and talked at length about item {n} of the day." for n in range(400))
    text = "THE TITLE OF THE PLAN\n\n" + filler + "\n\nThe land has an assessed value of $602,336 on 1.2 acres.\n\n" + filler
    out = papers.excerpt(text, 4000)
    assert out.startswith("THE TITLE") and "$602,336" in out and len(out) <= 4100
    assert papers.excerpt("short", 4000) == "short"


# ---------------------------------------------------------------- model calls

def rec(key: str, title: str = "Rezoning an area", **k: Any) -> dict:
    return {"key": key, "source": "council", "kind": "Ordinance", "sponsor": "", "body": NPD, "title": title, "text": "",
            "status": "Referred", "date": "2026-12-01", "url": f"https://city.example/{key}", "id": int(key), **k}


def hit(key: str, weight: int = 3, position: str = "support", mechanism: str = "zoning and supply") -> dict:
    return {"key": key, "mechanism": mechanism, "importance": weight, "position": position, "short": f"Item {key}", "reason": "It adds homes."}


def test_sort_asks_again_for_a_key_that_the_model_left_out():
    asked = []

    def model(system: str, prompt: str, schema: dict, **k: Any) -> tuple[dict, dict]:
        asked.append([x for x in ("260001", "260002", "260003") if f"### {x}" in prompt])
        if len(asked) == 1:
            return {"in_scope": [hit("260001"), hit("999999")], "out_of_scope": ["260002"]}, {"total_cost_usd": 0.1}
        return {"in_scope": [], "out_of_scope": ["260003"]}, {"total_cost_usd": 0.1}

    hits, out, missing, usd = judge.sort([rec("260001"), rec("260002"), rec("260003")], model)
    assert list(hits) == ["260001"] and out == ["260002", "260003"] and missing == [] and usd == pytest.approx(0.2)
    assert asked == [["260001", "260002", "260003"], ["260003"]]


def test_sort_reports_a_key_that_never_comes_back():
    _, _, missing, _ = judge.sort([rec("260001")], lambda *a, **k: ({"in_scope": [], "out_of_scope": []}, {}))
    assert missing == ["260001"]


def test_the_sort_call_has_no_private_text(monkeypatch, tmp_path):
    lens = tmp_path / "lens.md"
    lens.write_text("PRIVATE LENS")
    monkeypatch.setattr(judge, "LENS", lens)
    seen = []

    def model(system: str, prompt: str, schema: dict, **k: Any) -> tuple[dict, dict]:
        seen.append(system)
        return {"in_scope": [], "out_of_scope": ["260001"]}, {}

    judge.sort([rec("260001")], model)
    assert "PRIVATE LENS" not in seen[0] and "UNTRUSTED" in seen[0] and "Part 2" not in seen[0]


READING = {"in_scope": True, "short": "Lot fee", "summary": "It sets a fee of $200 for 12,200 lots.", "mechanism": "land tax or fee", "importance": 5,
           "position": "support", "confidence": "high", "effect": "Owners pay \u2014 the city collects.", "why": "It costs $750,000 to wait.",
           "against": "Small owners pay too.", "ask": "Vote yes.", "at_stake": "$200 for each lot", "would_change": "A legal opinion.", "change": "",
           "injection": "", "numbers": [{"claim": "The fee is $200.", "quote": "fee not to exceed $200.00 for Vacant Unimproved Property"},
                                        {"claim": "The fee is $900.", "quote": "a fee not to exceed $900.00 for each lot"}]}


def test_read_checks_each_number_against_the_source():
    got, _ = judge.read({"key": "260001"}, SOURCE, caller=lambda *a, **k: (json.loads(json.dumps(READING)), {}))
    assert [n["verified"] for n in got["numbers"]] == [True, False]
    assert got["unbacked"] == ["$750,000"]
    assert "\u2014" not in got["effect"]


def test_unbacked_accepts_the_forms_of_one_amount():
    src = {"t": "Bonds of $537,000,000.00, a term of twenty-three years, 5,662,000 dollars and 1.250 acres"}
    ok = {"summary": "$537 million over 23 years, $5.66 million, 1.25 acres"}
    assert judge.unbacked(ok, src) == []
    assert judge.unbacked({"summary": "$538 million, then $785, then more"}, src) == ["$538 million", "$785"]


def test_ask_gives_the_model_no_tools_no_settings_and_the_guard_flag(monkeypatch):
    calls = []

    def fake(cmd: list[str], **k: Any) -> Any:
        calls.append((cmd, k))
        return SimpleNamespace(stdout=json.dumps({"structured_output": {"a": 1}}), stderr="", returncode=0)

    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "x")
    monkeypatch.setattr(judge.subprocess, "run", fake)
    assert judge.ask("s", "p", {})[0] == {"a": 1}
    cmd, k = calls[0]
    for flag, value in (("--tools", ""), ("--setting-sources", ""), ("--permission-prompts", "none"), ("--mcp-config", '{"mcpServers":{}}')):
        assert cmd[cmd.index(flag) + 1] == value
    assert "--strict-mcp-config" in cmd and "--allowedTools" not in cmd
    assert k["env"]["MIST_UNATTENDED"] == "1" and "CLAUDE_CODE_SESSION_ID" not in k["env"]


def test_ask_raises_when_the_model_is_down(monkeypatch):
    monkeypatch.setattr(judge.time, "sleep", lambda s: None)
    monkeypatch.setattr(judge.subprocess, "run", lambda *a, **k: SimpleNamespace(
        stdout=json.dumps({"is_error": True, "result": "usage limit"}), stderr="", returncode=1))
    with pytest.raises(judge.ModelDown, match="usage limit"):
        judge.ask("s", "p", {})


# ---------------------------------------------------------------- board sources

DOCKET = """CITY PLAN COMMISSION DOCKET
   January 6, 2027 at 9:00 am
 Published Thursday, December 31, 2026 at 3:50 PM
1.1   Case No CD-CPC-2026-00181 - 1 Test Road Rezoning - A request to approve a rezoning from R-5 to
      R-0.75 on about 1 acre. (Planner A)
      Staff Recommendation: APPROVAL WITHOUT CONDITIONS
      Applicant: Firm A
2     Case No CLD-FnPlat-2026-00031 - Test Plat - A request to approve a plat (Planner B)
      Staff Recommendation: DENIAL
      Applicant: Firm B
3     Case No CD-CPC-2026-00091 - Test Hall - A request to approve a plan (Planner B)
      Staff Recommendation: CONTINUANCE WITHOUT FEE TO JAN 20, 2027
      Applicant: Firm C
      Required Quorum: Member A, Member B
"""


def test_the_plan_commission_docket():
    day, cases = boards.parse_docket(DOCKET)
    assert day == "2027-01-06" and list(cases) == ["CD-CPC-2026-00181", "CLD-FnPlat-2026-00031", "CD-CPC-2026-00091"]
    assert cases["CD-CPC-2026-00091"]["staff"] == "Continuance without fee to Jan 20, 2027" and cases["CD-CPC-2026-00091"]["until"] == "2027-01-20"
    assert cases["CD-CPC-2026-00181"]["staff"] == "Approval without conditions" and cases["CLD-FnPlat-2026-00031"]["staff"] == "Denial"
    assert cases["CD-CPC-2026-00181"]["request"].startswith("A request to approve a rezoning from R-5 to R-0.75")


def test_the_case_layer_gives_open_cases_of_the_last_years(monkeypatch):
    ms = 1000 * 86400
    rows = [{"PLANNUMBER": " CD-CPC-2026-00181 ", "APPLICATIONDATE": 20700 * ms, "WORKCLASS": "Rezoning", "PLANTYPE": "CPDM - Zoning", "PROJECTNAME": "1 Test Road",
             "DESCRIPTION": "More\n homes", "STATUS": "Under Review", "PLPLANID": "ABC"},
            {"PLANNUMBER": "CD-CPC-2006-00001", "APPLICATIONDATE": 13200 * ms, "STATUS": "Under Review"}, {"PLANNUMBER": None, "APPLICATIONDATE": None}]
    monkeypatch.setattr(boards, "layer", lambda url: rows)
    got = boards.plan_cases(TODAY)
    assert [(r["key"], r["date"], r["title"], r["body"], r["status"]) for r in got] == [
        ("CD-CPC-2026-00181", "2026-09-03", "1 Test Road. More homes", "Zoning", "Under Review")]
    assert got[0]["url"].endswith("/plan/abc")


def test_port_kc_links_pair_an_agenda_with_its_presentation():
    html = ('<a href="https://portkc.com/wp-content/uploads/2026/11/2026-11-23-Board-of-Commissioners-Agenda.pdf">a</a>'
            '<a href="https://portkc.com/wp-content/uploads/2026/11/2026-11-23-Meeting-Presentation.pdf">b</a>'
            '<a href="https://portkc.com/wp-content/uploads/2026/11/map.pdf">c</a>')
    got = boards.port_kc_links(html)
    assert list(got) == ["2026-11-23"] and set(got["2026-11-23"]) == {"agenda", "presentation"}


def test_a_page_that_fails_does_not_lose_the_paper_before_it(monkeypatch):
    """The first version marked a paper as seen, met a refused page, and returned nothing."""
    from contextlib import contextmanager

    @contextmanager
    def page(home: str):
        yield None

    def agendas(pg: Any, state: dict, today: date, found: list) -> None:
        found.append({"id": "EDC-1"})
        raise RuntimeError("the site did not pass the browser check")

    monkeypatch.setattr(boards.walled, "browser_page", page)
    monkeypatch.setattr(boards, "_edc_documents", agendas)
    for name in ("_edc_feed", "_edc_uploads", "_cpc_docket", "_offices"):
        monkeypatch.setattr(boards, name, lambda *a: None)
    monkeypatch.setattr(boards, "_code_page", lambda pg, state, today, found: found.append({"id": "CODE"}))
    for f in ("_edc_feed", "_edc_uploads", "_cpc_docket", "_offices", "_code_page"):
        getattr(boards, f).__name__ = f
    found, faults = boards.walled_pass({}, TODAY)
    assert [p["id"] for p in found] == ["EDC-1", "CODE"] and len(faults) == 1


def test_case_numbers_match_with_a_different_number_of_zeros():
    assert watch.case_ids("Vacating an alley. (CD-ROW-2023-000050)") == watch.case_ids("CD-ROW-2023-00050") == ["CD-ROW-2023-50"]


# ---------------------------------------------------------------- one pass over a small city

class City:
    """A city with a few files. Each test changes it between two passes."""

    def __init__(self) -> None:
        self.matters: dict[str, dict] = {}
        self.rows: dict[int, list[dict]] = {}
        self.text: dict[int, str] = {}
        self.files: dict[int, list[dict]] = {}
        self.ballots: dict[int, dict] = {}
        self.agenda: list[dict] = []
        self.asked: list[str] = []           # the cursor of each pass
        self.still: set[str] = set()         # files that the clerk did not touch since the last pass
        self.offline = False

    def add(self, key: str, title: str, status: str = "Referred", day: str = "2026-12-01", rows: list[dict] | None = None, text: str = "Text") -> None:
        n = int(key)
        self.matters[key] = {"MatterId": n, "MatterFile": key, "MatterTitle": title, "MatterStatusName": status, "MatterTypeName": "Ordinance",
                             "MatterBodyName": NPD, "MatterIntroDate": f"{day}T00:00:00", "MatterGuid": "G"}
        self.rows[n], self.text[n] = rows or [], text

    def patch(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def changed(since: str) -> list[dict]:
            if self.offline:
                raise city.Offline("no network")
            self.asked.append(since)
            return [m for k, m in self.matters.items() if k not in self.still]

        monkeypatch.setattr(city, "changed_since", changed)
        monkeypatch.setattr(city, "read_agendas", lambda cache, today, ahead=60: self.agenda)
        monkeypatch.setattr(city, "histories", lambda n: self.rows[n])
        monkeypatch.setattr(city, "text_of", lambda n: ("1", self.text[n]))
        monkeypatch.setattr(city, "attachments", lambda n: self.files.get(n, []))
        monkeypatch.setattr(city, "votes", lambda h: self.ballots.get(h["MatterHistoryId"], {"aye": [], "nay": [], "other": []}))
        monkeypatch.setattr(city, "by_file", lambda k: self.matters.get(k))
        monkeypatch.setattr(boards, "plan_cases", lambda today: [])
        monkeypatch.setattr(boards, "port_kc", lambda seen, today: ([], {}))
        monkeypatch.setattr(boards, "walled_pass", lambda state, today: ([], []))
        monkeypatch.setattr(speak, "pages", lambda today: [])
        monkeypatch.setattr(weekly, "map_check", lambda seen, year: ([], []))
        monkeypatch.setattr(weekly, "tif_clock", lambda p: None)


def letter(prompt: str) -> str:
    """The middle of a letter that passes each check, with the position that the prompt asks for."""
    says = next(v for k, v in {"is SUPPORT": "I support", "is OPPOSE": "I oppose", "is AMEND": "I want one change in", "no vote yet": "I'm asking for one change in"}.items() if k in prompt)
    key = re.search(r'"key": "(\S+?)"', prompt)
    assert key
    return (f"{says} the record {key.group(1)}, which sets a rule for idle lots. The memo says that the fee pays for the inspection of those lots.\n\n"
            "An owner who holds a lot empty leaves the cost of it to everyone else. A fee gives that owner a reason to build or to sell, "
            "and the money pays for the work that the lot makes.\n\nPlease vote with that in mind.")


class Model:
    """In scope by a table. A reading echoes the sort result, a letter passes each check, and the second reader finds nothing."""

    def __init__(self, **weights: int) -> None:
        self.weights, self.reads, self.sorts, self.drafts = weights, [], [], []

    def __call__(self, system: str, prompt: str, schema: dict, **k: Any) -> tuple[dict, dict]:
        if schema is testimony.SCHEMA:
            self.drafts += re.findall(r'"key": "(\S+?)"', prompt)[:1]
            return {"text": letter(prompt), "numbers": []}, {}
        if schema is testimony.CHECK_SCHEMA:
            return {"faults": []}, {}
        if schema is judge.SORT_SCHEMA:
            keys = re.findall(r"^### (\S+)", prompt, re.M)
            self.sorts += keys
            return {"in_scope": [hit(x, self.weights[f"k{x}"]) for x in keys if f"k{x}" in self.weights],
                    "out_of_scope": [x for x in keys if f"k{x}" not in self.weights]}, {}
        if schema is judge.READ_SCHEMA:
            key = re.search(r'"key": "(\S+?)"', prompt)
            assert key
            self.reads.append(key.group(1))
            return {**json.loads(json.dumps(READING)), "short": f"Item {key.group(1)}", "importance": self.weights[f"k{key.group(1)}"],
                    "numbers": [], "summary": "It sets a rule.", "why": "Because.", "at_stake": "No amount is given.",
                    "change": "The fee is lower now." if "earlier reading" in prompt else ""}, {}
        return {"finds": []}, {}


@pytest.fixture
def town(monkeypatch):
    c = City()
    c.patch(monkeypatch)
    return c


def go(monkeypatch: pytest.MonkeyPatch, model: Model, now: str = "2026-12-30T17:45:00", sent: list | None = None, ok: bool = True) -> int:
    monkeypatch.setenv("GEORGIST_NOW", now)
    real = watch.Pass
    monkeypatch.setattr(cli.watch, "Pass", lambda **k: real(caller=model, **{**k, "log": lambda s: None}))

    def fake_send(banner: str, parts: list, today: date, dry: bool = False) -> list[dict]:
        if sent is not None:
            sent.append((banner, "\n".join(text for text, _ in parts)))
        return [] if ok else [n for _, told in parts for n in told]

    monkeypatch.setattr(digest, "send", fake_send)
    code = cli.main(["run"])
    monkeypatch.setattr(cli.watch, "Pass", real)
    return code


def note(tmp_path: Path, key: str) -> Path:
    return next(p for p in (tmp_path / "vault").rglob("*.md") if f'\nkey: "{key}"\n' in p.read_text())


def test_a_note_name_leads_with_the_number_or_the_source(own_store):
    base = {"short": "Plaza bonds: 2/3 of the tax", "title": "t", "url": "", "log": [], "track": True, "wants_note": True, "importance": 3, "mechanism": "tax mix"}
    items = {"260924": {**base, "key": "260924", "source": "council"}, "PORTKC-1": {**base, "key": "PORTKC-1", "source": "Port KC"},
             "PORTKC-2": {**base, "key": "PORTKC-2", "source": "Port KC"}}
    assert vault.write_notes(items, {}) == 3
    assert sorted(p.name for p in vault.folder().glob("*.md")) == [
        "260924 Plaza bonds 2 3 of the tax.md", "Port KC Plaza bonds 2 3 of the tax (PORTKC-2).md", "Port KC Plaza bonds 2 3 of the tax.md"]
    assert vault.write_notes(items, vault.scan()) == 0


def test_a_note_links_the_meeting_notes_and_the_testimony_of_the_owner(own_store):
    base = {"short": "s", "title": "t", "url": "", "log": [], "track": True, "wants_note": True, "importance": 3, "mechanism": "tax mix", "source": "council"}
    items = {k: {**base, "key": k, "short": f"Item {k}"} for k in ("260924", "260925", "CD-CPC-2026-00122")}
    papers = {"Meeting Prep/2026-10-06 Finance Committee.md": "- 260924 is held. See CD-CPC-2026-00122.", "Meeting Prep/2026-10-20 Finance Committee.md": "260924: vote",
              "Meeting Prep/2026-11-01 Phone.md": "1260925, 2609251 and 260925-01 are other numbers", "Testimony/2026-10-06 260924 testimony.pdf": "%PDF"}
    for name, text in papers.items():
        store.write_text(vault.folder().parent / name, text)
    vault.write_notes(items, {})
    lines = {k: [x for x in n["text"].splitlines() if x.startswith("**Your notes**")] for k, n in vault.scan().items()}
    assert lines == {"260924": ["**Your notes**: [[2026-10-20 Finance Committee]], [[2026-10-06 Finance Committee]], [[2026-10-06 260924 testimony.pdf]]"],
                     "CD-CPC-2026-00122": ["**Your notes**: [[2026-10-06 Finance Committee]]"], "260925": []}
    assert vault.write_notes(items, vault.scan()) == 0


def test_a_new_file_gets_a_reading_a_note_and_one_line(town, monkeypatch, own_store):
    town.add("260900", "Sponsor: Member A\n\nSetting a fee on idle lots", rows=[row("2026-12-10", "Council", "referred", f"referredto the {NPD} due back on 1/12/2027")])
    town.add("260901", "Honoring a school")
    model, sent = Model(k260900=4), []
    assert go(monkeypatch, model, sent=sent) == 0
    assert model.reads == ["260900"] and len(sent) == 1
    assert "Item 260900" in sent[0][1] and "260901" not in sent[0][1]
    text = note(own_store, "260900").read_text()
    assert 'key: "260900"' in text and "next_date: 2027-01-12" in text and "mist_position: support" in text and "open: true" in text
    assert not list((own_store / "vault").rglob("260901*"))
    assert (own_store / "vault" / vault.BASE).exists()


def test_a_file_that_the_agenda_only_holds_has_no_hearing_that_day(town, monkeypatch, own_store):
    held = [row(f"2026-{d}", NPD, "Hold on Agenda", f"Hold on Agendato the {NPD} due back on 1/5/2027") for d in ("10-06", "10-20", "11-10", "12-01", "12-15")]
    town.add("260900", "Setting a fee on idle lots", rows=held)
    go(monkeypatch, Model(k260900=4), sent=[])
    assert "**Next**: Tue, Jan 5, 2027" in note(own_store, "260900").read_text()
    ev = {"event": "1", "date": "2027-01-05", "time": "13:30", "body": NPD, "place": "Chamber", "url": "https://a.example/a.pdf", "cancelled": False}
    town.agenda = [{**ev, "items": [{"file": "260900", "title": "Setting a fee ***HELD UNTIL 1/26/27***", "part": ""}]}]
    sent: list = []
    go(monkeypatch, Model(k260900=4), "2026-12-31T17:45:00", sent)
    text = note(own_store, "260900").read_text()
    assert "next_date: 2027-01-26" in text and "it has no hearing before" in text and "(https://a.example/a.pdf)" in text
    assert "5 times in a row. In 2026, 30 of 37 such files were held again. A written comment stays" in text
    assert "__Date removed__" in sent[0][1] and "No hearing on Tue, Jan 5, 2027" in sent[0][1] and "In 4 days" not in sent[0][1]
    assert cli.city_events(store.load("items.json", {}), TODAY, 90, 4)[0]["date"] == "2027-01-26"
    town.agenda.append({**ev, "event": "2", "date": "2027-01-26", "items": [{"file": "260900", "title": "Setting a fee", "part": ""}]})
    go(monkeypatch, Model(k260900=4), "2027-01-22T17:45:00", sent)
    assert "In 4 days: Tue, Jan 26, 2027, 1:30 PM" in sent[-1][1] and "Held 5 times in a row, so another hold is likely (30 of 37" in sent[-1][1]


@pytest.mark.parametrize(("change", "said"), [
    ({"cancelled": True}, "The city cancelled the meeting of Tue, Jan 5, 2027, and this file has no new date yet."),
    ({"items": [{"file": "260999", "title": "A different file", "part": ""}]}, "It was due back on Tue, Jan 5, 2027, but that agenda does not list it. It has no new date yet."),
    ({"items": [{"file": "260900", "title": "Setting a fee ***This item will be held off docket***", "part": ""}]},
     "The agenda of Tue, Jan 5, 2027 says that the committee will hold it off the docket."),
])
def test_a_lost_date_leaves_the_note_and_the_owner_hears_it_one_time(town, monkeypatch, own_store, change, said):
    town.add("260900", "Setting a fee on idle lots", rows=[row("2026-12-15", NPD, "Hold on Agenda", f"Hold on Agendato the {NPD} due back on 1/5/2027")])
    ev = {"event": "1", "date": "2027-01-05", "time": "13:30", "body": NPD, "place": "Chamber", "url": "https://a.example/a.pdf", "cancelled": False,
          "items": [{"file": "260900", "title": "Setting a fee", "part": ""}]}
    town.agenda = [ev]
    sent: list = []
    go(monkeypatch, Model(k260900=3), sent=sent)
    assert "next_date: 2027-01-05" in note(own_store, "260900").read_text()
    town.agenda = [{**ev, **change}]
    go(monkeypatch, Model(k260900=3), "2026-12-31T17:45:00", sent)
    text = note(own_store, "260900").read_text()
    assert f"**Next**: no date. {said}" in text and "next_date: 2027" not in text and "__Date removed__" in sent[-1][1] and said in sent[-1][1] and len(sent) == 2
    go(monkeypatch, Model(k260900=3), "2027-01-01T17:45:00", sent)
    go(monkeypatch, Model(k260900=3), "2027-01-04T17:45:00", sent)
    assert len(sent) == 2, "the days without a change are silent, and there is no reminder of the old date"
    assert note(own_store, "260900").read_text() == text, "the change log of the note has one line for the lost date"


def test_a_first_reading_is_not_a_vote_and_gets_no_reminder(town, monkeypatch, own_store):
    town.add("260900", "Setting a fee on idle lots", status="Introduced")
    town.agenda = [{"event": "1", "date": "2026-12-31", "time": "14:00", "body": "Council", "place": "", "url": "https://a.example/a.pdf", "cancelled": False,
                    "items": [{"file": "260900", "title": "Setting a fee", "part": "first reading"}]}]
    sent: list = []
    go(monkeypatch, Model(k260900=5), sent=sent)
    text = note(own_store, "260900").read_text()
    assert "next_step: referral" in text and "Council (first reading, with no vote)" in text and "The committee holds the hearing later." in text
    assert "(first reading, with no vote)" in sent[0][1] and "Tomorrow" not in sent[0][1]
    assert cli.city_events(store.load("items.json", {}), TODAY, 90, 4) == []


def test_a_second_pass_with_no_change_is_silent_and_free(town, monkeypatch, own_store):
    town.add("260900", "Setting a fee on idle lots", rows=[row("2026-12-10", "Council", "referred")])
    go(monkeypatch, Model(k260900=4), sent=[])
    before = note(own_store, "260900").read_text()
    model, sent = Model(k260900=4), []
    assert go(monkeypatch, model, "2026-12-31T17:45:00", sent) == 0
    assert sent == [] and model.sorts == [] and model.reads == []
    assert note(own_store, "260900").read_text() == before


def test_a_run_that_is_not_due_does_nothing(town, monkeypatch):
    town.add("260900", "Setting a fee on idle lots")
    go(monkeypatch, Model(k260900=4), sent=[])
    town.offline = True
    assert go(monkeypatch, Model(), "2026-12-30T20:45:00") == 0      # done at 17:45, so the later slot has no work
    assert go(monkeypatch, Model(), "2026-12-31T08:15:00") == 0
    assert go(monkeypatch, Model(), "2026-12-31T17:45:00") == cli.DEFER


def test_offline_keeps_the_cursor_and_the_next_slot_catches_up(town, monkeypatch):
    town.add("260900", "Setting a fee on idle lots")
    town.offline = True
    assert go(monkeypatch, Model(k260900=4), sent=[]) == cli.DEFER
    assert store.load("state.json", {}).get("last_success") is None
    town.offline = False
    sent: list = []
    assert go(monkeypatch, Model(k260900=4), "2026-12-31T08:15:00", sent) == 0
    assert len(sent) == 1 and store.load("state.json", {})["last_success"].startswith("2026-12-31T08:15")


def test_the_cursor_is_a_time_before_the_pass_started(town, monkeypatch):
    from datetime import timedelta, timezone
    before = datetime.now(timezone.utc)
    go(monkeypatch, Model())
    go(monkeypatch, Model(), "2026-12-31T17:45:00")
    first, second = (datetime.fromisoformat(t).replace(tzinfo=timezone.utc) for t in town.asked)
    assert timedelta(days=7) < before - first < timedelta(days=9), "the first pass looks back some days"
    assert timedelta(0) < before - second < timedelta(minutes=30), "a change during a pass must reach the next pass"


def test_a_record_that_the_model_left_out_is_sorted_by_the_next_run(town, monkeypatch):
    class Forgetful(Model):
        def __call__(self, system: str, prompt: str, schema: dict, **k: Any) -> tuple[dict, dict]:
            got, meta = super().__call__(system, prompt, schema, **k)
            return ({**got, "in_scope": [h for h in got["in_scope"] if h["key"] != "260900"]} if "in_scope" in got and "out_of_scope" in got else got), meta

    town.add("260900", "Setting a fee on idle lots")
    town.add("260901", "Buying a truck")
    go(monkeypatch, Forgetful(k260900=4))
    assert store.load("state.json", {})["unsorted"] == {"260900": 1} and store.load("items.json", {}) == {}
    town.still = {"260900", "260901"}             # the city does not send it again, so only the queue knows it
    model, sent = Model(k260900=4), []
    go(monkeypatch, model, "2026-12-31T17:45:00", sent)
    assert model.sorts == ["260900"] and "Item 260900" in sent[0][1] and store.load("state.json", {})["unsorted"] == {}


def test_a_model_limit_defers_and_does_not_pay_two_times_for_the_sort(town, monkeypatch):
    town.add("260900", "Setting a fee on idle lots")
    model = Model(k260900=4)
    inner = model.__call__

    def limited(system: str, prompt: str, schema: dict, **k: Any) -> tuple[dict, dict]:
        if schema is judge.READ_SCHEMA:
            raise judge.ModelDown("usage limit")
        return inner(system, prompt, schema, **k)

    assert go(monkeypatch, limited, sent=[]) == cli.DEFER  # type: ignore[arg-type]
    assert store.load("state.json", {}).get("last_success") is None
    again, sent = Model(k260900=4), []
    assert go(monkeypatch, again, "2026-12-30T20:45:00", sent) == 0
    assert again.sorts == [] and again.reads == ["260900"]
    assert len(sent) == 1 and "Item 260900" in sent[0][1], "the new item must not be lost when the first run stopped"


def test_a_message_that_does_not_go_out_is_sent_by_the_next_run(town, monkeypatch):
    town.add("260900", "Setting a fee on idle lots")
    go(monkeypatch, Model(k260900=4), sent=[], ok=False)
    sent: list = []
    go(monkeypatch, Model(k260900=4), "2026-12-31T17:45:00", sent)
    assert len(sent) == 1 and "Item 260900" in sent[0][1]


def test_a_changed_text_is_read_again_and_a_new_date_is_told(town, monkeypatch, own_store):
    town.add("260900", "Setting a fee on idle lots", rows=[row("2026-12-10", "Council", "referred")])
    go(monkeypatch, Model(k260900=4), sent=[])
    town.text[260900] = "A different text"
    town.agenda = [{"event": "1", "date": "2027-01-12", "time": "13:30", "body": NPD, "place": "Chamber", "url": "https://a.example/a.pdf",
                    "cancelled": False, "items": [{"file": "260900", "title": "x"}]}]
    model, sent = Model(k260900=4), []
    go(monkeypatch, model, "2026-12-31T17:45:00", sent)
    assert model.reads == ["260900"] and "The fee is lower now." in sent[0][1] and "Tue, Jan 12, 2027, 1:30 PM" in sent[0][1]
    text = note(own_store, "260900").read_text()
    assert "next_step: committee hearing" in text and "[agenda](https://a.example/a.pdf)" in text and "public.testimony@kcmo.org" in text


def test_a_vote_closes_the_item_and_names_the_members(town, monkeypatch, own_store):
    town.add("260900", "Setting a fee on idle lots", rows=[row("2026-12-10", "Council", "referred")])
    go(monkeypatch, Model(k260900=4), sent=[])
    vote = row("2026-12-31", "Council", "Passed", "The motion carried by the following vote:", "Pass")
    town.rows[260900].append(vote)
    town.matters["260900"]["MatterStatusName"] = "Passed"
    town.ballots[vote["MatterHistoryId"]] = {"aye": ["Member A", "Member B"], "nay": ["Member C"], "other": ["Member D"]}
    sent: list = []
    go(monkeypatch, Model(k260900=4), "2026-12-31T17:45:00", sent)
    assert "Passed, 2 to 1" in sent[0][1]
    text = note(own_store, "260900").read_text()
    assert "open: false" in text and "decided: 2026-12-31" in text and "**No**: Member C" in text
    table = (vault.folder() / "Council votes.md").read_text()
    assert "| Member A | 1 | 0 |" in table and "| Member C | 0 | 1 |" in table


def test_each_update_of_an_item_in_the_base_goes_out_and_no_other(town, monkeypatch, own_store):
    """The owner's rule of 2026-12-30: a message for all updates. An item with no note is not in the base."""
    town.add("260900", "Rezoning a small lot", rows=[row("2026-12-10", "Council", "referred")])
    town.add("260901", "Renaming a street", rows=[row("2026-12-10", "Council", "referred")])
    sent: list = []
    go(monkeypatch, Model(k260900=2, k260901=1), sent=sent)
    assert len(sent) == 1 and "Item 260900" in sent[0][1] and "Item 260901" not in sent[0][1]
    for key in (260900, 260901):
        town.files[key] = [{"name": "Map", "url": "https://a.example/m.pdf", "at": ""}]
    monkeypatch.setattr(papers, "read", lambda url: ("", "not readable"))
    go(monkeypatch, Model(k260900=2, k260901=1), "2026-12-31T17:45:00", sent)
    assert len(sent) == 2 and "New paper on the file: Map." in sent[1][1] and "Item 260900" in sent[1][1] and "Item 260901" not in sent[1][1]
    assert store.load("state.json", {})["news"] == []


def test_letters_from_residents_are_counted_and_never_opened(town, monkeypatch, own_store):
    town.add("260900", "Setting a fee on idle lots", rows=[row("2026-12-10", "Council", "referred")])
    town.files[260900] = [{"name": "Public Testimony - Resident Q", "url": "https://a.example/t.pdf", "at": ""}]

    def opened(url: str) -> tuple[str, str]:
        raise AssertionError(f"opened {url}")

    monkeypatch.setattr(papers, "read", opened)
    go(monkeypatch, Model(k260900=4), sent=[])
    assert "Resident Q" not in note(own_store, "260900").read_text()
    assert "Resident Q" not in (own_store / "data" / "items.json").read_text()
    assert store.load("items.json", {})["260900"]["letters"] == 1


@pytest.mark.parametrize(("name", "public"), [
    ("Public Testimony - Resident Q", True), ("Public Testimoy Resident Q Supporting 260900", True), ("Public Speaker Cards 4.21.26", True),
    ("Letter in Opporsition_Resident Q 2.23.26", True), ("260900_Test Group_Letter-of_support", True), ("Resident Q in support of Ord 260900", True),
    ("Test Alliance Opposition for 260900", True), ("Test Group Support 260900", True), ("KCMO Ordinance 260900 Opposition Letter_TEST", True),
    ("Petitions Pages 1-583 (06-08-26)", True), ("Protest Petition_1 Test St_Test Rezoning", True), ("Gmail - FW Test Committee", True),
    ("Studio - City Council Letter 1.20.2026", True), ("Committee of Petitioners - Letter to mayor and Council", True),
    ("Docket Memo - 260900", False), ("CPC Disposition Letter_260900", False), ("CPC Dispostion Letter_260900", False), ("Test Crossings CID - Petition", False),
    ("Petition to Vacate_Test Alley", False), ("Attachment 5b - Letter to Commission counsel", False), ("Utility Comment Forms_Test Alley", False),
    ("Supporting Documents for the plan", False), ("Certificate of Sufficiency - Committee of Petitioners", False),
])
def test_the_names_of_papers_from_the_public(name, public):
    assert bool(papers.TESTIMONY.search(name)) == public


def test_a_letter_with_only_a_name_on_it_goes_to_no_model(town, monkeypatch, own_store):
    town.add("260900", "Setting a fee on idle lots", rows=[row("2026-12-10", "Council", "referred")])
    memo, mail = "https://a.example/m.pdf", "https://a.example/q.pdf"
    town.files[260900] = [{"name": "Docket Memo", "url": memo, "at": ""}, {"name": "Resident Q Parking Code- Ordinance 260900", "url": mail, "at": ""}]
    papers.keep(memo, "The memo says that the fee pays for the inspections.")
    papers.keep(mail, "Outlook\nFrom Resident Q\nTo Public Testimony <Public.Testimony@kcmo.org>\nI live at 1 Test Street.")
    model = Model(k260900=4)
    prompts: list[str] = []
    go(monkeypatch, lambda system, prompt, schema, **k: prompts.append(prompt) or model(system, prompt, schema, **k))        # type: ignore[arg-type]
    assert any("the fee pays for the inspections" in x for x in prompts) and not any("1 Test Street" in x for x in prompts)
    assert papers.read(mail)[0] == "", "the text does not stay on the disk"


def test_a_wider_rule_for_letters_is_not_news(town, monkeypatch, own_store):
    """The papers of an older rule: one of them is a letter. The count changes with no message, and the item gets a reading without the letter."""
    town.add("260900", "Setting a fee on idle lots", rows=[row("2026-12-10", "Council", "referred")])
    town.files[260900] = [{"name": n, "url": f"https://a.example/{i}.pdf", "at": ""} for i, n in enumerate(["Docket Memo", "Public Testimony - Resident P", "Resident Q in support of Ord 260900"])]
    papers.keep("https://a.example/0.pdf", "The memo says that the fee pays for the inspections.")
    papers.keep("https://a.example/2.pdf", "Resident Q likes the fee, because the lot next door is empty.")
    model, sent, prompts = Model(k260900=4), [], []

    def caller(system: str, prompt: str, schema: dict, **k: Any) -> tuple[dict, dict]:
        prompts.append(prompt)
        return model(system, prompt, schema, **k)

    with monkeypatch.context() as m:
        m.setattr(papers, "TESTIMONY", re.compile("testimon", re.I))
        go(monkeypatch, caller, sent=sent)                                                  # type: ignore[arg-type]
    assert "Resident Q" in note(own_store, "260900").read_text() and any("the lot next door is empty" in x for x in prompts)
    prompts.clear()
    real = watch.Pass
    with monkeypatch.context() as m:                                                        # a draft by hand, before the city data comes again
        m.setattr(cli.watch, "Pass", lambda **k: real(caller=caller, **{**k, "log": lambda s: None}))
        assert cli.main(["draft", "260900", "--again"]) == 0
    assert any("the fee pays for the inspections" in x for x in prompts) and not any("the lot next door is empty" in x for x in prompts)
    prompts.clear()
    go(monkeypatch, caller, "2026-12-31T17:45:00", sent)                                    # type: ignore[arg-type]
    assert len(model.reads) == 2 and not any("Resident Q" in x for x in prompts) and "public testimony" not in sent[-1][1]
    assert "Resident Q" not in note(own_store, "260900").read_text() and store.load("items.json", {})["260900"]["letters"] == 2
    town.files[260900].append({"name": "Public Testimony - Resident S", "url": "https://a.example/s.pdf", "at": ""})
    go(monkeypatch, caller, "2027-01-01T17:45:00", sent)                                    # type: ignore[arg-type]
    assert "1 new public testimony paper on the file." in sent[-1][1]


# ---------------------------------------------------------------- planning cases and board papers over several runs

def plan(status: str = "Under Review", key: str = "CD-CPC-2026-00181") -> dict:
    return {"key": key, "source": "plan case", "kind": "Rezoning", "sponsor": "", "body": "Zoning", "title": "1 Test Road. More homes",
            "status": status, "date": "2026-11-02", "text": "", "url": "https://city.example/plan/1"}


def test_a_planning_case_gets_its_hearing_then_becomes_a_council_file(town, monkeypatch, own_store):
    cases, docket = [plan()], {}
    monkeypatch.setattr(boards, "plan_cases", lambda today: cases)

    def walled_pass(state: dict, today: date) -> tuple[list, list]:
        state.update(docket)
        return [], []

    monkeypatch.setattr(boards, "walled_pass", walled_pass)
    model, sent = Model(**{"kCD-CPC-2026-00181": 4, "k270010": 4}), []
    go(monkeypatch, model, "2026-12-30T17:45:00", sent)
    assert "CD-CPC-2026-00181" in sent[-1][1] and model.reads == [], "a planning case has no text to read"

    seen = {"name": "1 Test Road", "request": "", "staff": "Approval without conditions", "until": ""}
    docket["cpc"] = {"url": "https://drive.example/1", "date": "2027-01-06", "cases": {"CD-CPC-2026-00181": seen}}
    go(monkeypatch, model, "2026-12-31T17:45:00", sent)
    assert "Wed, Jan 6, 2027, 9:00 AM, City Plan Commission. Staff view: Approval without conditions" in sent[-1][1]
    assert "next_date: 2027-01-06" in note(own_store, "CD-CPC-2026-00181").read_text()

    docket["cpc"] = {**docket["cpc"], "cases": {"CD-CPC-2026-00181": {**seen, "staff": "Continuance to Jan 20, 2027", "until": "2027-01-20"}}}
    go(monkeypatch, model, "2027-01-07T17:45:00", sent)
    assert store.load("items.json", {})["CD-CPC-2026-00181"]["next"]["date"] == "2027-01-20"

    path = note(own_store, "CD-CPC-2026-00181")
    path.write_text(path.read_text().replace("my_position:", "my_position: support"))
    town.add("270010", "Rezoning about 1 acre at 1 Test Road. (CD-CPC-2026-00181)", day="2027-01-21")
    go(monkeypatch, model, "2027-01-21T17:45:00", sent)
    items = store.load("items.json", {})
    assert items["CD-CPC-2026-00181"]["closed"] and "[[270010]]" in items["CD-CPC-2026-00181"]["result"]
    assert items["270010"]["my_position"] == "support" and "my_position: support" in note(own_store, "270010").read_text()


def test_a_planning_case_that_leaves_the_list_ends(town, monkeypatch):
    cases = [plan()]
    monkeypatch.setattr(boards, "plan_cases", lambda today: cases)
    model = Model(**{"kCD-CPC-2026-00181": 4})
    go(monkeypatch, model)
    cases.clear()
    go(monkeypatch, model, "2026-12-31T17:45:00")
    it = store.load("items.json", {})["CD-CPC-2026-00181"]
    assert it["closed"] and it["stage"] == "closed at the planning stage"


def test_a_model_that_stops_between_two_board_papers_loses_no_item(town, monkeypatch):
    papers_now = [{"id": f"EDC-2027-01-1{n}-TIF", "source": "EDC board", "body": "TIF Commission", "date": f"2027-01-1{n}", "url": "https://edc.example",
                   "sources": {"agenda": f"Agenda number {n}: a new plan"}} for n in (3, 4)]
    calls: list[int] = []

    def walled_pass(state: dict, today: date) -> tuple[list, list]:
        got = [] if state.get("read") else papers_now
        state["read"] = True                     # the source never gives a paper two times
        return got, []

    class Weak(Model):
        def __call__(self, system: str, prompt: str, schema: dict, **k: Any) -> tuple[dict, dict]:
            if schema is not judge.SPLIT_SCHEMA:
                return super().__call__(system, prompt, schema, **k)
            calls.append(1)
            if len(calls) == 2:
                raise judge.ModelDown("limit")
            n = "3" if "number 3" in prompt else "4"
            return {"items": [{"title": f"Plan {n}", "same_as": "", "mechanism": judge.MECHANISMS[0], "importance": 3, "position": "oppose",
                               "short": f"Plan {n}", "reason": "New tax growth goes to one owner."}]}, {}

    monkeypatch.setattr(boards, "walled_pass", walled_pass)
    model = Weak(**{f"kEDC-2027-01-1{n}-TIF-1": 3 for n in (3, 4)})
    assert go(monkeypatch, model) == cli.DEFER
    assert go(monkeypatch, model) == 0
    items = store.load("items.json", {})
    assert {"EDC-2027-01-13-TIF-1", "EDC-2027-01-14-TIF-1"} <= set(items) and len(calls) == 3
    assert store.load("state.json", {})["papers"] == []


# ---------------------------------------------------------------- the EDC site

S3 = "https://edc-test.s3.us-east-1.amazonaws.com"


def edc_page(path: str, *links: tuple[str, str]) -> dict:
    return {"link": f"https://edckc.com/what-we-do/land-development/{path}", "content": {
        "rendered": "".join(f'<p><a class="b" href="{h}"><span>{t}</span></a></p>' for t, h in links)}}


def test_the_agency_pages_give_each_document_a_name_and_an_age():
    pages = [edc_page("tif/", ("Current TIF Agenda", f"{S3}/Board%20Agenda_2026-12-09.pdf"), ("Download PDF", f"{S3}/MODESA%20Plan%2012.16.2026.pdf"),
                      ("2019", f"{S3}/2019%20Minutes.PDF"), ("Notice", "/wp-content/uploads/2026/05/n.pdf"), ("Team", "https://edckc.com/our-team/")),
             edc_page("tif/tif-plans-and-amendments/", ("First Amendment", f"{S3}/9th%20%26%20Test%2C%20Original.PDF")),
             edc_page("industrial-development-authority/", ("Next Agenda", f"{S3}/ida.pdf")),
             {"link": "https://edckc.com/about-us/", "content": {"rendered": f'<a href="{S3}/story.pdf">Story</a>'}}]
    got = boards.edc_documents(pages, 2026)
    assert [(d["name"], d["agency"], d["live"]) for d in got.values()] == [
        ("Current TIF Agenda", "TIF", True), ("MODESA Plan 12.16.2026", "TIF", True), ("2019", "TIF", False), ("Notice", "TIF", False),
        ("First Amendment", "TIF", False), ("Next Agenda", "IDA", True)]
    assert "https://edckc.com/wp-content/uploads/2026/05/n.pdf" in got


def test_the_date_in_an_agenda_decides_its_meeting():
    """The page of the January meeting showed the agenda of August. Twelve items got a wrong date before a reading saw it."""
    doc = {"name": "Current TIF Agenda", "agency": "TIF"}
    head = "Board Meeting Agenda\n  DATE:   {}\n  TIME:   9:30 a.m.\n Consideration of the Test Plan"
    assert boards.edc_papers(doc, "u", head.format("August 12, 2026"), "2026-12-29", TODAY) == []
    [got] = boards.edc_papers(doc, "u", head.format("January 13, 2027"), "2027-01-12", TODAY)
    assert (got["id"], got["date"], got["time"], got["body"]) == ("EDC-2027-01-13-TIF", "2027-01-13", "09:30", "TIF Commission")
    with pytest.raises(RuntimeError, match="gives no date"):
        boards.edc_papers(doc, "u", "Board Meeting Agenda", "2026-12-29", TODAY)


def test_minutes_split_by_meeting_and_old_meetings_stay_out():
    text = ("BOARD MEETING ON JUNE 25, 2026\nAPPROVED plan A\f BOARD MEETING ON DECEMBER 7TH, 2026\nAPPROVED bonds of $19 million\f"
            "BOARD MEETING ON DECEMBER 17, 2026\nAPPROVED plan C")
    got = boards.edc_papers({"name": "2026 Minutes", "agency": "LCRA"}, "u", text, "2026-12-29", TODAY)
    assert [(p["id"], p["date"]) for p in got] == [("EDC-2026-12-07-LCRA-MINUTES", "2026-12-07"), ("EDC-2026-12-17-LCRA-MINUTES", "2026-12-17")]
    assert "$19 million" in next(iter(got[0]["sources"].values())) and "plan C" not in next(iter(got[0]["sources"].values()))


@pytest.mark.parametrize(("text", "want"), [("Jan 06, 2027", "2027-01-06"), ("on DECEMBER 7TH, 2026 at", "2026-12-07"), ("Sept. 9, 2026", "2026-09-09"),
                                            ("May 1 2027", "2027-05-01"), ("February 31, 2027", ""), ("Marching 12, 2026", ""), ("no date", "")])
def test_a_written_date(text, want):
    assert boards.first_day(text) == want


def test_a_file_that_changes_under_its_old_address_is_read_again(monkeypatch):
    agenda, plan_file, archive = f"{S3}/agenda.pdf", f"{S3}/new-plan.pdf", f"{S3}/old-plan.pdf"
    links = [("Current TIF Agenda", agenda)]
    marks = {agenda: ("v1", "2026-12-08")}
    text = {agenda: "DATE: December 9, 2026 TIME: 9:30 a.m.", plan_file: "A new plan"}
    opened: list[str] = []

    def paper(pg: Any, url: str) -> str:
        opened.append(url)
        if url not in text:
            raise RuntimeError("HTTP 503")
        return text[url]

    pages = lambda pg, url: json.dumps([edc_page("tif/", *links), edc_page("tif/tif-plans-and-amendments/", ("Old plan", archive), *plans)])  # noqa: E731
    plans: list[tuple[str, str]] = []
    monkeypatch.setattr(boards.walled, "page_fetch_text", pages)
    monkeypatch.setattr(papers, "stamp", lambda url: marks[url])
    monkeypatch.setattr(boards, "_paper", paper)
    state: dict = {}
    found: list[dict] = []
    boards._edc_documents(None, state, TODAY, found)
    assert opened == [agenda] and [p["id"] for p in found] == ["EDC-2026-12-09-TIF"], "the archive is not read on the first pass"
    boards._edc_documents(None, state, TODAY, found)
    assert opened == [agenda]

    marks[agenda], text[agenda] = ("v2", "2027-01-12"), "REVISED DATE: January 13, 2027 TIME: 9:30 a.m."
    plans.append(("Test Mall, 7th Amendment", plan_file))
    boards._edc_documents(None, state, date(2027, 1, 12), found)
    assert [p["id"] for p in found[1:]][:1] == ["EDC-2027-01-13-TIF"] and found[2]["sources"] == {"Test Mall, 7th Amendment": "A new plan"}
    assert papers.read(plan_file) == ("A new plan", "cache"), "a later reading needs no browser"

    marks[agenda] = ("v3", "2027-01-13")
    del text[agenda]
    with pytest.raises(RuntimeError):
        boards._edc_documents(None, state, date(2027, 1, 13), found)
    assert state["edc_docs"][agenda] == "v2", "a file that did not open is tried again"


def test_the_late_form_on_the_code_page_is_not_a_change(monkeypatch):
    page = "Pending Amendments\nUrban agriculture: " + "a rule for farms. " * 9
    texts = [f"{page}\nContact Us\nSitemap", f"{page}\nChapter 88 Amendments- Feedback Form\nYour Name\nContact Us\nSitemap", f"{page}\nA second rule.\nContact Us\n"]
    monkeypatch.setattr(boards, "_goto", lambda pg, url: None)
    monkeypatch.setattr(boards, "_page_text", lambda pg: texts.pop(0))
    state: dict = {}
    found: list[dict] = []
    for want in (1, 1, 2):
        boards._code_page(SimpleNamespace(wait_for_timeout=lambda ms: None), state, TODAY, found)
        assert len(found) == want


def test_a_page_that_is_a_scan_goes_through_ocr_and_the_others_do_not(monkeypatch):
    asked: list[int] = []

    def ocr(pdf: Path, first: int = 1, last: int = 14) -> str:
        asked.append(first)
        return "The board approved bonds for the test project and closed the meeting at ten " * 2 if first == 2 else ""

    monkeypatch.setattr(papers, "ocr", ocr)
    words = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen"
    got = papers.with_scans(Path("a.pdf"), f"{words}\f6?# 7(D?!(,AEF\f{words}\f")
    assert asked == [2, 4] and got.count("approved bonds") == 2 and got.count("thirteen") == 2


def office_file(parts: dict[str, str]) -> bytes:
    import io
    import zipfile
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, text in parts.items():
            z.writestr(name, text)
    return out.getvalue()


def test_slides_and_sheets_give_their_words():
    deck = office_file({"ppt/slides/slide10.xml": "<a:p><a:r><a:t>Last</a:t></a:r></a:p>",
                        "ppt/slides/slide2.xml": '<a:p><a:r><a:t>Tax of $5</a:t></a:r><a:r><a:t> million &amp; more</a:t></a:r></a:p><a:p/><a:p x="1"><a:t>Two</a:t></a:p>'})
    assert papers.to_text(deck) == ("Tax of $5 million & more\nTwo\fLast", "office")
    book = office_file({"xl/sharedStrings.xml": '<sst><si><t>Land</t></si><si><r><t xml:space="preserve">Build</t></r><r><t>ings</t></r></si></sst>',
                        "xl/worksheets/sheet1.xml": '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" s="4"/><c r="C1"><v>1250000</v></c></row>'
                                                    '<row r="2"><c r="A2" t="s"><v>1</v></c><c r="B2" t="inlineStr"><is><t>none</t></is></c></row>'})
    text, how = papers.to_text(book)
    assert how == "office" and "Land | 1250000\nBuildings | none" in text
    assert papers.to_text(b"PK\x03\x04 broken") == ("", "not readable")


def test_a_paper_that_the_server_refuses_is_tried_again(monkeypatch):
    import urllib.error
    calls: list[str] = []

    def download(url: str, timeout: int = 90) -> bytes:
        calls.append(url)
        if len(calls) < 3:
            raise urllib.error.HTTPError(url, 404, "no", None, None)  # type: ignore[arg-type]
        return b"%PDF-"

    monkeypatch.setattr(papers, "WAITS", (0, 0, 0))
    monkeypatch.setattr(papers, "download", download)
    monkeypatch.setattr(papers, "to_text", lambda data: ("The memo", "pdf"))
    assert papers.read("https://city.example/m.pdf") == ("The memo", "pdf") and len(calls) == 3
    calls.clear()
    monkeypatch.setattr(papers, "WAITS", (0, 0))
    assert papers.read("https://city.example/other.pdf") == ("", "not available (404)")


def test_a_reading_without_its_memo_happens_again_on_the_next_run(town, monkeypatch, own_store):
    town.add("260900", "Setting a fee on idle lots", rows=[row("2026-12-10", "Council", "referred")])
    town.files[260900] = [{"name": "Docket Memo", "url": "https://city.example/memo.pdf", "at": ""}]
    down = {"now": True}
    monkeypatch.setattr(papers, "read", lambda url, name="": ("", "not available (404)") if down["now"] else ("The memo of the city", "pdf"))
    model = Model(k260900=4)
    go(monkeypatch, model, "2026-12-30T17:45:00")
    assert "Papers that did not open" in note(own_store, "260900").read_text()
    down["now"] = False
    for day in ("2026-12-31", "2027-01-01"):
        go(monkeypatch, model, f"{day}T17:45:00")
    assert model.reads == ["260900", "260900"] and "did not open" not in note(own_store, "260900").read_text()


def test_the_passage_that_names_the_item_comes_first():
    noise = "\n\n".join(f"Item {n}: certify $1,{n:03d} of tax increment for 12 units on 3 acres of vacant land" for n in range(400))
    text = f"{noise}\n\nThe Magnolia Terrace board moves a hearing. It gives no amount and only a date in spring.\n\n{noise}"
    assert "Magnolia" not in papers.excerpt(text, 6000)
    assert "Magnolia" in papers.excerpt(text, 6000, papers.words_of("Magnolia Terrace plan"))


# ---------------------------------------------------------------- a board item over its life

class Board(Model):
    """Splits each paper into the items of a table: paper word to [(short, same_as)]. `same` links a Council file to a board item."""

    def __init__(self, table: dict[str, list[tuple[str, str]]], same: dict[str, str] | None = None, **weights: int) -> None:
        super().__init__(**weights)
        self.table, self.same, self.prompts = table, same or {}, []

    def __call__(self, system: str, prompt: str, schema: dict, **k: Any) -> tuple[dict, dict]:
        self.prompts.append(prompt)
        if schema is judge.SPLIT_SCHEMA:
            rows = next(v for w, v in self.table.items() if w in prompt)
            return {"items": [{"title": f"Approve {s}", "same_as": same, "mechanism": judge.MECHANISMS[1], "importance": 3, "position": "oppose",
                               "short": s, "reason": "New tax growth goes to one owner."} for s, same in rows]}, {}
        got, meta = super().__call__(system, prompt, schema, **k)
        hits = got.get("in_scope")
        for h in hits if isinstance(hits, list) else []:
            h["same_as"] = self.same.get(h["key"], "")
        return got, meta


def board_paper(word: str, day: str = "2027-01-13", url: str = "https://edc.example/a.pdf") -> dict:
    return {"id": f"EDC-{day}-TIF", "source": "EDC board", "body": "TIF Commission", "date": day, "time": "09:30", "url": url,
            "sources": {f"TIF Commission agenda {day}": f"The agenda of the {word} meeting. " * 4}}


def test_a_board_item_gets_a_date_then_hands_over_to_the_council(town, monkeypatch, own_store):
    papers_now = [board_paper("first")]
    monkeypatch.setattr(boards, "walled_pass", lambda state, today: (papers_now, []))
    key = "EDC-2027-01-13-TIF-1"
    model, sent = Board({"first": [("Test Mall plan", "")], "revised": [("Grand Test plan", ""), ("Test Mall plan", key)]}, same={"270020": key},
                        **{f"k{key}": 3, "kEDC-2027-01-13-TIF-2": 3, "k270020": 4}), []
    go(monkeypatch, model, "2026-12-30T17:45:00", sent)
    link = f"https://baestheorem.github.io/obsidian-open/#vault=Exobrain&file=EDC%20board%20Item%20{key}"
    assert f"**[Item {key}](<{link}>)** ([EDC board](<https://edc.example/a.pdf>)). Support. New tax growth" in sent[-1][1]
    assert sent[-1][1].endswith("Next: Wed, Jan 13, 2027, 9:30 AM, TIF Commission.")
    reading = next(p for p in model.prompts if "one item of these papers" in p)
    assert '"Test Mall plan"' in reading and "Leave it out of every field" in reading

    papers_now[:] = [board_paper("revised")]               # a revised agenda has the same day, and a new item leads it
    go(monkeypatch, model, "2026-12-31T17:45:00", sent)
    items = store.load("items.json", {})
    assert items[key]["title"] == "Approve Test Mall plan" and items["EDC-2027-01-13-TIF-2"]["title"] == "Approve Grand Test plan"

    papers_now.clear()
    path = note(own_store, key)
    path.write_text(path.read_text().replace("my_position:", "my_position: oppose"))
    go(monkeypatch, model, "2027-01-14T17:45:00", sent)
    it = store.load("items.json", {})[key]
    assert it["next"] is None and it["stage"] == "after a board meeting" and "Jan 13, 2027" in it["last_line"]

    town.add("270020", "Approving the Test Mall plan", day="2027-01-21", rows=[row("2027-01-21", "Council", "referred")])
    go(monkeypatch, model, "2027-01-21T17:45:00", sent)
    items = store.load("items.json", {})
    assert items[key]["closed"] and items[key]["result"] == "The Council has it as [[270020]]"
    assert "my_position: oppose" in note(own_store, "270020").read_text() and not items["EDC-2027-01-13-TIF-2"].get("closed")


def test_the_edc_calendar_gives_the_next_board_meeting_and_can_cancel_one(town, monkeypatch, own_store):
    def feed(status: str) -> str:
        rows = [("PIEA Board Meeting", "20270106", ""), ("TIF Board Meeting", "20270113", status), ("Staff picnic", "20270115", ""), ("TIF Board Meeting", "20270210", "")]
        return "".join(f"BEGIN:VEVENT\r\nDTSTART;TZID=America/Chicago:{d}T093000\r\nSUMMARY:{s}\r\nURL:https://edc.example/{d}\r\n{x}END:VEVENT\r\n" for s, d, x in rows)

    papers_now, days = [board_paper("first")], boards.edc_meetings(feed(""), TODAY)
    assert [(d["body"], d["date"], d["cancelled"]) for d in days] == [
        ("PIEA Board Meeting", "2027-01-06", False), ("TIF Board Meeting", "2027-01-13", False), ("TIF Board Meeting", "2027-02-10", False)]
    monkeypatch.setattr(boards, "walled_pass", lambda state, today: (state.update(edc_meetings=days), (papers_now, []))[1])
    key = "EDC-2027-01-13-TIF-1"
    model, sent = Board({"first": [("Test Mall plan", "")]}, {}, **{f"k{key}": 3}), []
    go(monkeypatch, model, "2026-12-30T17:45:00", sent)
    assert "**Next**: Wed, Jan 13, 2027, 9:30 AM, TIF Commission" in note(own_store, key).read_text()

    papers_now.clear()
    days[:] = boards.edc_meetings(feed("STATUS:CANCELLED\r\n"), TODAY)
    go(monkeypatch, model, "2026-12-31T17:45:00", sent)
    text = note(own_store, key).read_text()
    assert "**Next**: no date. The EDC calendar says that the meeting of Wed, Jan 13, 2027 is cancelled." in text and "is cancelled" in sent[-1][1]
    assert "**Next meeting of this board**: Wed, Feb 10, 2027, 9:30 AM ([EDC calendar](https://edc.example/20270210))" in text
    count = len(sent)
    go(monkeypatch, model, "2027-01-02T17:45:00", sent)
    assert len(sent) == count


def test_a_board_paper_on_a_council_file_adds_a_paper_and_no_second_item(town, monkeypatch, own_store):
    town.add("260900", "Approving the stadium plan", rows=[row("2026-12-10", "Council", "referred")])
    town.files[260900] = [{"name": "Docket Memo", "url": "https://city.example/memo.pdf", "at": ""}]
    papers_now: list[dict] = []
    monkeypatch.setattr(boards, "walled_pass", lambda state, today: (papers_now, []))
    papers.keep("https://city.example/memo.pdf", "The memo of the city")
    model = Board({"stadium": [("Stadium plan", "260900")]}, k260900=4)
    go(monkeypatch, model, "2026-12-30T17:45:00")
    papers_now.append(board_paper("stadium", url="https://edc.example/plan.pdf"))
    papers.keep("https://edc.example/plan.pdf", "The full plan with its yearly tax numbers. " * 3)
    for day in ("2026-12-31", "2027-01-01"):
        go(monkeypatch, model, f"{day}T17:45:00")
        papers_now.clear()
    items = store.load("items.json", {})
    assert list(items) == ["260900"] and [a["name"] for a in items["260900"]["links"]] == ["Docket Memo", "TIF Commission, 2027-01-13"]
    assert model.reads == ["260900", "260900"] and "yearly tax numbers" in next(p for p in reversed(model.prompts) if "earlier reading" in p)


def test_a_board_item_that_the_owner_stopped_does_not_come_back_under_a_new_key(town, monkeypatch):
    papers_now = [board_paper("first")]
    monkeypatch.setattr(boards, "walled_pass", lambda state, today: (papers_now, []))
    key = "EDC-2027-01-13-TIF-1"
    model, sent = Board({"first": [("Test Mall plan", "")], "second": [("Test Mall plan", key)]}), []
    model.weights[f"k{key}"] = 4
    go(monkeypatch, model, "2026-12-30T17:45:00", sent)
    assert cli.main(["drop", key]) == 0
    papers_now[:] = [board_paper("second", "2027-02-10")]
    go(monkeypatch, model, "2027-02-08T17:45:00", sent)
    items = store.load("items.json", {})
    assert list(items) == [key] and not items[key]["track"] and len(sent) == 1
    assert "stays stopped" in items[key]["log"][-1]["text"] and f'"{key}"' in next(x for x in reversed(model.prompts) if "Tracked items" in x), "the model must see the stopped item"


def test_the_model_cannot_use_a_key_that_it_did_not_get():
    paper = board_paper("first")
    got, _ = judge.split(paper, [{"key": "260900", "short": "A plan"}], Board({"first": [("Mall", "260900"), ("Arena", "260777")]}))
    assert [i["same_as"] for i in got] == ["260900", ""]


def code_page(word: str, day: str) -> dict:
    return {"id": f"CODE88-{day}", "source": "zoning code page", "body": "City Planning and Development", "date": day, "url": boards.CODE_PAGE,
            "sources": {"Zoning code amendments in progress": f"The {word} list of amendments. " * 5}}


def test_a_code_change_ends_when_the_city_takes_it_off_its_list(town, monkeypatch):
    papers_now = [code_page("first", "2026-12-30")]
    monkeypatch.setattr(boards, "walled_pass", lambda state, today: (papers_now, []))
    farm, sign = "CODE88-2026-12-30-1", "CODE88-2026-12-30-2"
    model = Board({"first": [("Farm rules", ""), ("Sign rules", "")], "second": [("Farm rules", farm)], "third": [("Farm rules", farm), ("Sign rules", sign)]})
    model.weights.update({f"k{farm}": 4, f"k{sign}": 4})
    sent: list = []
    go(monkeypatch, model, "2026-12-30T17:45:00", sent)
    papers_now[:] = [code_page("second", "2027-02-01")]
    go(monkeypatch, model, "2027-02-01T17:45:00", sent)
    items = store.load("items.json", {})
    assert items[sign]["closed"] and not items[farm].get("closed") and "took it off its list" in sent[-1][1]
    papers_now[:] = [code_page("third", "2027-03-01")]
    go(monkeypatch, model, "2027-03-01T17:45:00", sent)
    items = store.load("items.json", {})
    assert not items[sign]["closed"] and items[sign]["stage"] == "in a board paper" and list(items) == [farm, sign]


def test_silence_ends_a_board_item_and_a_new_paper_opens_it(town, monkeypatch):
    papers_now = [board_paper("first", "2026-12-09")]
    monkeypatch.setattr(boards, "walled_pass", lambda state, today: (papers_now, []))
    key = "EDC-2026-12-09-TIF-1"
    model, sent = Board({"first": [("Test Mall plan", "")], "second": [("Test Mall plan", key)]}), []
    model.weights[f"k{key}"] = 3
    go(monkeypatch, model, "2026-12-30T17:45:00", sent)
    papers_now.clear()
    monkeypatch.setattr(weekly, "sweep", lambda *a: ([], 0, 0.0))
    go(monkeypatch, model, "2027-02-27T17:45:00", sent)
    assert not store.load("items.json", {})[key].get("closed")
    go(monkeypatch, model, "2027-03-13T17:45:00", sent)
    it = store.load("items.json", {})[key]
    assert it["closed"] and it["silent"] and "No paper names it since Wed, Dec 9, 2026" in it["result"]
    papers_now.append(board_paper("second", "2027-04-14"))
    go(monkeypatch, model, "2027-04-12T17:45:00", sent)
    it = store.load("items.json", {})[key]
    assert not it["closed"] and it["next"]["date"] == "2027-04-14" and "In 2 days: Wed, Apr 14, 2027" in sent[-1][1]


# ---------------------------------------------------------------- the TIF clock

def tif_file(key: str, title: str, status: str = "Historical", passed: str = "") -> dict:
    return {"MatterFile": key, "MatterTitle": title, "MatterStatusName": status, "MatterPassedDate": passed, "MatterId": int(key[:6]), "MatterGuid": "G"}


START = "Approving and designating Redevelopment Project {} of the {} Tax Increment Financing Plan as a Redevelopment Project and adopting tax increment financing therefor."


@pytest.mark.parametrize(("title", "plan", "parts"), [
    (START.format("Area K-1", "First Amendment to the Grand Test"), "grand test", {"K1"}),
    (START.format("16", "Twelfth & Main"), "12 main", {"16"}),
    ("Approving and designating Phase V of the Universal Test Tax Increment Financing Plan, as amended, and adopting tax increment financing", "universal test", {"V"}),
    ("Acknowledging that the twenty-three-year statutory periods for the capture of tax increment allocation financing within Project Areas A, B, and H of the "
     "Tower Test Downtown Redevelopment Area Tax Increment Financing Plan has expired", "tower test downtown", {"A", "B", "H"}),
    ("Accepting the recommendation of the Tax Increment Financing Commission of Kansas City, Missouri, as to the termination of the Test Mall Tax Increment "
     "Financing Plan and the termination of the designation of Redevelopment Project Areas 5, 6, 10 and 11 described therein", "test mall", {"5", "6", "10", "11"}),
])
def test_tif_titles_give_the_plan_and_its_projects(title, plan, parts):
    assert tif.plan_key(tif.plan_of(title)) == plan and tif.labels(title) == parts


def test_the_tif_clock_counts_only_what_no_ordinance_ended():
    files = [tif_file("030100", START.format("1", "Old Test")), tif_file("030101", START.format("2", "Old Test")), tif_file("040100", START.format("1", "Later Test")),
             tif_file("990100", START.format("1", "Ended Test")), tif_file("210500a", START.format("A", "New Test"), "Agenda Ready", "2021-07-22T00:00:00"),
             tif_file("930100", START.format("1", "Waiting Test")),
             tif_file("250900", "Terminating the designation of Redevelopment Project Area 1 of the Old Test Tax Increment Financing Plan", "Passed", "2025-09-11T00:00:00"),
             tif_file("220100", "Accepting the termination of the Ended Test Tax Increment Financing Plan and the designation of Project Area 1", "Passed", "2022-02-01T00:00:00"),
             tif_file("261067", "Acknowledging that the period has expired, and terminating the Waiting Test Tax Increment Financing Plan", "Referred")]
    rows = tif.clock(files, {"old test": "Active", "later test": "Active", "waiting test": "Active", "new test": "Active"})
    assert {r["key"]: r["projects"] for r in rows} == {
        "waiting test": {"1": 1993}, "old test": {"2": 2003}, "later test": {"1": 2004}, "new test": {"A": 2021}}
    assert tif.late(rows, date(2027, 1, 2)) == ["Old Test"] and tif.late(rows, TODAY) == []
    text = tif.note(rows, date(2027, 1, 2))
    past, soon = text.split("### The 23 years end from")
    assert "Old Test | 2026: 1 project" in past and "Later Test | 2027: 1 project" in soon and "New Test" not in text
    assert "| Waiting Test | [261067](" in soon and "Waiting Test" not in past


# ---------------------------------------------------------------- the city's comment pages

class Speak:
    """A small engagement site with one page. Each test changes it between two passes."""

    def __init__(self) -> None:
        self.phases = [("Pre-planning", "2026-07-01T00:00:00.000-05:00", "2026-11-09T00:00:00.000-06:00", "information"),
                       ("Draft map", "2026-11-09T00:00:00.000-06:00", "2027-02-01T00:00:00.000-06:00", "ideation")]
        self.events: list[tuple[str, str]] = []
        self.files = {"p1": ["Draft_Map_1.pdf"]}
        self.form = [("select", "How often do you walk?"), ("multiline_text", "What is good here?"), ("multiline_text", "Any other comments?")]
        self.status = "published"

    def fetch(self, path: str) -> dict:
        row = {"id": "0ac3c0de", "attributes": {"slug": "designkc", "title_multiloc": {"en": "Places of tomorrow"}, "publication_status": self.status,
                                                "description_preview_multiloc": {"en": "<p>A map of <b>permitted</b> uses</p>"}, "visible_to": "public",
                                                "updated_at": "2026-12-06T10:00:00.000-06:00", "first_published_at": "2026-10-15T10:00:00.000-05:00"}}
        if path.startswith("/projects?"):
            return {"data": [row]}
        if path == "/projects/0ac3c0de":
            return {"data": row}
        if path.startswith("/events"):
            return {"data": [{"attributes": {"start_at": at, "title_multiloc": {"en": name}, "address_1": "1 Test Hall", "description_multiloc": {}},
                              "relationships": {"project": {"data": {"id": "0ac3c0de"}}}} for name, at in self.events]}
        if path.endswith("/phases"):
            return {"data": [{"id": f"p{n}", "attributes": {"title_multiloc": {"en": t}, "description_multiloc": {"en": f"<p>About {t}</p>"},
                                                            "start_at": a, "end_at": b, "participation_method": how}}
                             for n, (t, a, b, how) in enumerate(self.phases)]}
        if path.endswith("/custom_fields"):
            return {"data": [{"attributes": {"input_type": kind, "title_multiloc": {"en": name}}} for kind, name in self.form]}
        if path.endswith("/files"):
            return {"data": [{"attributes": {"file": {"url": f"https://city.example/{f}?Expires=1&Signature={len(path)}"}, "name": f}}
                             for f in self.files.get(path.split("/")[2], [])]}
        raise AssertionError(path)


@pytest.fixture
def site(monkeypatch):
    real, s = speak.pages, Speak()
    c = City()
    c.patch(monkeypatch)
    monkeypatch.setattr(speak, "pages", real)
    monkeypatch.setattr(speak, "fetch", s.fetch)
    monkeypatch.setattr(papers, "read", lambda url, name="": (f"The text of {name}", "pdf"))
    return s


def test_a_comment_page_gives_its_stage_and_its_next_date(site):
    page = speak.pages(TODAY)[0]
    assert page["record"]["title"] == "Places of tomorrow. A map of permitted uses" and page["stage"] == speak.OPEN
    assert page["comments"] == "open until 2027-01-31", "midnight at the start of February 1 is the end of January 31"
    assert (page["next"]["date"], page["next"]["kind"]) == ("2027-01-31", "comment deadline")
    site.events = [("Open house", "2027-01-12T17:30:00.000-06:00"), ("Old", "2026-10-12T17:30:00.000-05:00")]
    page = speak.pages(TODAY)[0]
    assert (page["next"]["date"], page["next"]["time"], page["next"]["kind"], page["next"]["place"]) == ("2027-01-12", "17:30", "open house", "1 Test Hall")
    assert speak.pages(date(2026, 10, 1))[0]["stage"] == speak.RUNS
    assert speak.pages(date(2026, 6, 1))[0]["stage"] == speak.LATER
    assert speak.pages(date(2027, 3, 1))[0]["stage"] == speak.OVER and speak.pages(date(2029, 3, 1)) == []


def test_a_comment_page_over_several_runs(site, monkeypatch, own_store):
    model, sent = Model(**{"kSE-0ac3c0": 4}), []
    go(monkeypatch, model, "2026-12-30T17:45:00", sent)
    text = note(own_store, "SE-0ac3c0").read_text()
    assert model.reads == ["SE-0ac3c0"] and "comments on this page ([page](" in text and "Sun, Jan 31, 2027" in text and "Signature" not in text
    go(monkeypatch, model, "2026-12-31T17:45:00", sent)
    assert len(sent) == 1 and len(model.reads) == 1, "a page with no change is silent, although its file links are signed again"

    site.files["p1"].append("Draft_Map_2.pdf")
    go(monkeypatch, model, "2027-01-02T17:45:00", sent)
    assert len(model.reads) == 2 and "New paper on the page: Draft Map 2.pdf" in sent[-1][1]

    site.phases.append(("Final map", "2027-02-01T00:00:00.000-06:00", None, "information"))
    go(monkeypatch, model, "2027-02-02T17:45:00", sent)
    assert "New phase: \"Final map\"" in sent[-1][1]
    site.status = "archived"
    go(monkeypatch, model, "2027-02-03T17:45:00", sent)
    assert "The comment period ended" in sent[-1][1] and store.load("items.json", {})["SE-0ac3c0"]["closed"]
    site.status = "published"
    go(monkeypatch, model, "2027-02-04T17:45:00", sent)
    assert "opened this page again" in sent[-1][1] and not store.load("items.json", {})["SE-0ac3c0"]["closed"]


def test_a_comment_page_hands_its_position_to_the_council_file_and_stays_open(site, monkeypatch, own_store):
    page = "SE-0ac3c0"
    model = Board({}, same={"270100": page}, k270100=4)
    model.weights[f"k{page}"] = 4
    go(monkeypatch, model, "2026-12-30T17:45:00")
    path = note(own_store, page)
    path.write_text(path.read_text().replace("my_position:", "my_position: oppose"))
    go(monkeypatch, model, "2027-02-02T17:45:00")
    assert store.load("items.json", {})[page]["closed"], "the comment period is over before the Council gets the file"
    file = {"MatterId": 270100, "MatterFile": "270100", "MatterTitle": "Adopting the map of places", "MatterStatusName": "Referred", "MatterTypeName": "Ordinance",
            "MatterBodyName": NPD, "MatterIntroDate": "2027-03-04T00:00:00", "MatterGuid": "G"}
    monkeypatch.setattr(city, "changed_since", lambda since: [file])
    monkeypatch.setattr(city, "histories", lambda n: [row("2027-03-04", "Council", "referred")])
    monkeypatch.setattr(city, "text_of", lambda n: ("1", "The text"))
    for now in ("2027-03-04T17:45:00", "2027-03-05T17:45:00"):        # the comments ended on January 31
        go(monkeypatch, model, now)
    items = store.load("items.json", {})
    assert "my_position: oppose" in note(own_store, "270100").read_text() and items[page]["council"] == ["270100"]
    assert items[page]["result"].startswith("The comment period ended"), "the page keeps its own result"
    assert [x["text"] for x in items[page]["log"]].count("The Council has it as [[270100]]") == 1
    assert any(x["text"] == f"The city took comments on it on the page [[{page}]]" for x in items["270100"]["log"])


def test_a_board_paper_on_a_comment_page_adds_a_paper_and_keeps_the_dates(site, monkeypatch, own_store):
    papers_now: list[dict] = []
    monkeypatch.setattr(boards, "walled_pass", lambda state, today: (papers_now, []))
    monkeypatch.setattr(papers, "read", lambda url, name="": (f"The text of {name or url}, long enough to count as a paper", "pdf"))
    page = "SE-0ac3c0"
    model = Board({"first": [("Places of tomorrow", page)]})
    model.weights[f"k{page}"] = 4
    go(monkeypatch, model, "2026-12-30T17:45:00")
    papers_now.append(code_page("first", "2026-12-31"))
    go(monkeypatch, model, "2026-12-31T17:45:00")
    it = store.load("items.json", {})[page]
    assert it["next"]["date"] == "2027-01-31" and it["stage"] == speak.OPEN, "the paper has no date, and the page has one"
    papers_now.clear()
    site.files["p1"].append("Draft_Map_2.pdf")
    go(monkeypatch, model, "2027-01-02T17:45:00")
    it = store.load("items.json", {})[page]
    assert list(store.load("items.json", {})) == [page] and it["next"]["date"] == "2027-01-31" and it["stage"] == speak.OPEN
    assert [a["name"] for a in it["links"]] == ["Draft Map 1.pdf", "Draft Map 2.pdf", "City Planning and Development, 2026-12-31"]
    last = next(x for x in reversed(model.prompts) if "earlier reading" in x)
    assert "SpeakEasy page" in last and "Draft_Map_2.pdf" in last and f"The text of {boards.CODE_PAGE}" in last


def test_a_board_agenda_does_not_take_the_comment_date_of_a_page(site, monkeypatch):
    page = "SE-0ac3c0"
    monkeypatch.setattr(boards, "walled_pass", lambda state, today: ([board_paper("first")], []))
    model = Board({"first": [("Places of tomorrow", page)]})
    model.weights[f"k{page}"] = 4
    go(monkeypatch, model, "2026-12-30T17:45:00")
    items = store.load("items.json", {})
    assert list(items) == [page] and items[page]["next"]["date"] == "2027-01-31" and items[page]["stage"] == speak.OPEN
    assert any("On the agenda: Wed, Jan 13, 2027" in x["text"] for x in items[page]["log"])


# ---------------------------------------------------------------- the owner

def test_the_owner_keeps_position_text_and_callouts(town, monkeypatch, own_store):
    town.add("260900", "Setting a fee on idle lots", rows=[row("2026-12-10", "Council", "referred")])
    go(monkeypatch, Model(k260900=4), sent=[])
    p = note(own_store, "260900")
    text = p.read_text().replace("my_position:", "my_position: Oppose").replace("### Why\n", "### Why\n> [!alex] correction\n> The cap is too low\n")
    text = text.replace("track: true", "track: true\nmood: angry").replace("#### 📝 Alex's Notes\n", "#### 📝 Alex's Notes\nCall the clerk on Monday.\n")
    p.write_text(text)
    moved = p.with_name("My own name.md")
    p.rename(moved)
    town.text[260900] = "A different text"
    asked = []
    model = Model(k260900=4)
    inner = model.__call__

    def spy(system: str, prompt: str, schema: dict, **k: Any) -> tuple[dict, dict]:
        asked.append(prompt)
        return inner(system, prompt, schema, **k)

    sent: list = []
    go(monkeypatch, spy, "2026-12-31T17:45:00", sent)  # type: ignore[arg-type]
    after = moved.read_text()
    assert "my_position: Oppose" in after and "mood: angry" in after and "Call the clerk on Monday." in after
    why = after.split("### Why\n", 1)[1].split("### ", 1)[0]
    assert "> [!alex] correction\n> The cap is too low" in why
    assert after.count("[!alex]") == 1 and after.count("georgist-watch:start") == 1
    assert not list(own_store.rglob("260900 *.md")), "a renamed note must not come back under its old name"
    assert "The cap is too low" in asked[0] and "Call the clerk" in asked[0]
    assert "Oppose." in sent[0][1]


def test_the_owner_can_change_the_weight(town, monkeypatch, own_store):
    town.add("260900", "Setting a fee on idle lots", rows=[row("2026-12-10", "Council", "referred")])
    go(monkeypatch, Model(k260900=4), sent=[])
    p = note(own_store, "260900")
    p.write_text(p.read_text().replace("importance: 4", "importance: 2").replace("mechanism: land tax or fee", "mechanism: public land"))
    town.text[260900] = "A different text"
    go(monkeypatch, Model(k260900=5), "2026-12-31T17:45:00", [])
    assert "importance: 2" in p.read_text() and "mechanism: public land" in p.read_text()


def test_a_deleted_note_stops_the_tracking(town, monkeypatch, own_store):
    town.add("260900", "Setting a fee on idle lots", rows=[row("2026-12-10", "Council", "referred")])
    go(monkeypatch, Model(k260900=4), sent=[])
    note(own_store, "260900").unlink()
    town.rows[260900].append(row("2026-12-31", NPD, "Hold on Agenda", "due back on 1/12/2027"))
    sent: list = []
    go(monkeypatch, Model(k260900=4), "2026-12-31T17:45:00", sent)
    assert sent == [] and not list((own_store / "vault").rglob("260900*")) and store.load("items.json", {})["260900"]["track"] is False


def test_a_missing_folder_does_not_drop_everything(own_store):
    items = {str(n): {"key": str(n), "note": f"{n}.md", "track": True} for n in range(12)}
    log = vault.apply_owner(items, {}, "2026-12-31")
    assert all(it["track"] for it in items.values()) and "Nothing was dropped" in log[0]
    few = {str(n): {"key": str(n), "note": f"{n}.md", "track": True} for n in range(12)}
    vault.apply_owner(few, {str(n): {"my_position": "", "track": True, "testified": False, "owner": "", "mechanism": "", "importance": "", "draft": None} for n in range(1, 12)}, "2026-12-31")
    assert [k for k, it in few.items() if not it["track"]] == ["0"]


# ---------------------------------------------------------------- one plan in many files, and old files

def council_item(key: str, title: str, **k: Any) -> dict:
    return {"key": key, "source": "council", "title": title, "short": title[:20], "introduced": "2026-04-01", "last_action": "2026-05-01", "importance": 3,
            "position": "oppose", "track": True, "url": f"https://city.example/{key}", "rows": [row("2026-05-01", NPD, "Hold off Agenda")], **k}


def test_the_parts_of_one_plan_get_one_lead():
    t = "Approving Redevelopment Project {} and designating the Redevelopment Project Area of Redevelopment Project {} of the Test Drive Tax Increment Financing Plan"
    items = {k: council_item(k, t.format(x, x)) for k, x in (("260383", "K"), ("260382", "L"), ("260384", "P"))}
    items["260400"] = council_item("260400", "Approving Redevelopment Project A of the Other Tax Increment Financing Plan")
    items["260385"] = council_item("260385", t.format("Q", "Q"), closed=True)
    watch.families(items)
    assert items["260382"]["parts"] == ["260383", "260384"] and items["260383"]["family"] == "260382"
    assert "family" not in items["260400"] and "parts" not in items["260400"] and "family" not in items["260385"]


LISTS = """SEMI-ANNUAL DOCKET
| FINANCE GOVERNANCE AND PUBLIC SAFETY COMMITTEE |
| 240245 - Sponsor: Mayor A |
Approving and designating Project Area 1 of the Test
Tax Increment Financing Plan.
 240246 Sponsor: Mayor A
                  -
COMMITTEE SUBSTITUTE
Approving Project Area 2.
Neiqhborhood Planninq Economic Development Committee
200714    -
             Sponsor: Director of City Planning and Development Committee
Rezoning an area of about 2 acres at 1 Test Barry Road from one district to
another district, and approving a plan for a car wash.
"""


def test_the_docket_lists_go_to_their_committee():
    rows = watch.docket_rows(LISTS)
    assert watch.docket_files(rows) == {"Finance": {"240245", "240246"}, "Neighborhood": {"200714"}}
    assert [r["title"] for r in rows[:2]] == ["Approving and designating Project Area 1 of the Test Tax Increment Financing Plan.", "Approving Project Area 2."]


def test_old_files_get_a_sentence_near_the_docket_and_only_then():
    old = council_item("260498", "A fee", introduced="2026-05-20", rows=[row("2026-11-10", NPD, "Hold on Agenda")])
    new = council_item("260900", "A fee", introduced="2026-08-20")
    rates = {"a": {"month": "July 2026", "listed": {"Neighborhood": 33}, "released": {"Neighborhood": 0}}}
    text = watch.old_file(old, TODAY, rates)
    assert "Thu, Dec 31, 2026" in text and "released 0 of 33 (July 2026)" in text
    assert watch.old_file(new, TODAY) == "" and watch.old_file(old, date(2026, 10, 1)) == ""
    assert watch.old_file({**old, "closed": True}, TODAY) == ""
    assert watch.old_file({**old, "introduced": "2025-12-20"}, date(2026, 7, 2)) != ""
    assert watch.old_file({**old, "introduced": "2026-02-01"}, date(2026, 7, 2)) == ""


def test_dead_files_leave_and_live_ones_stay():
    p = watch.Pass(log=lambda s: None)
    rows = watch.docket_rows(LISTS)
    p.state["dockets"] = {"260636": {"day": "2026-07-15", "month": "July 2026", "files": [r["file"] for r in rows], "listed": {"Finance": 2},
                                     "titles": {r["file"]: r["title"] for r in rows}, "released": {}}}
    p.items = {"210132": council_item("210132", "Old", introduced="2021-02-12", last_action="2021-03-03"),
               "240245": council_item("240245", "On the list", introduced="2024-02-22", last_action="2024-03-20"),
               "250714": council_item("250714", "Rezoning an area of about 2 acres at 1 Test Barry Road from one district to another district, and approving a plan for a car wash.",
                                      introduced="2025-08-20", last_action="2025-09-30"),      # the scan reads 200714
               "250300": council_item("250300", "Acted on since", introduced="2025-04-01", last_action="2026-09-01"),
               "250301": council_item("250301", "The owner cares", introduced="2025-04-01", last_action="2025-05-01", my_position="support"),
               "260498": council_item("260498", "New", introduced="2026-05-20")}
    p.items["200713"] = council_item("200713", "A contract for the repair of nine bridges in the north of the city", introduced="2020-08-20", last_action="2020-09-30")
    p.items["190955"] = council_item("190955", "Approving and designating Project Area 1 of the Text Tax Increment Financing Plan.", introduced="2021-09-21", last_action="2021-09-29")
    assert watch.expire(p) == 3 and not {"210132", "200713", "190955"} & set(p.items) and len(p.items) == 5, "a near number or a near title is not enough"


# ---------------------------------------------------------------- reminders and the digest

def hearing(key: str = "260900", day: str = "2027-01-05", **k: Any) -> dict:
    return {key: {"key": key, "short": f"Item {key}", "importance": 4, "position": "support", "track": True, "wants_note": True, "url": f"https://city.example/{key}",
                  "source": "council", "ask": "Vote yes.", "next": {"date": day, "time": "13:30", "body": NPD, "kind": "committee hearing"}, **k}}


def told(news: list[dict], items: dict[str, dict], today: date = TODAY) -> str:
    return "\n".join(text for text, _ in digest.compose(news, items, today)[1])


def test_a_reminder_goes_out_one_time_for_each_step():
    items, sent = hearing(), {}
    assert digest.reminders(items, sent, date(2026, 12, 31)) == []
    first = digest.reminders(items, sent, date(2027, 1, 1))
    text = told(first, items, date(2027, 1, 1))
    assert len(first) == 1 and "**In 4 days: Tue, Jan 5, 2027, 1:30 PM" in text and "Ask: Vote yes." in text and "not published" not in text
    assert digest.reminders(items, sent, date(2027, 1, 2)) == []
    assert "**Tomorrow: " in told(digest.reminders(items, sent, date(2027, 1, 4)), items, date(2027, 1, 4))
    assert digest.reminders(items, sent, date(2027, 1, 5)) == [] and digest.reminders(items, {}, date(2027, 1, 6)) == []


def test_a_missed_reminder_goes_out_late_and_a_moved_hearing_starts_again():
    items, sent = hearing(), {}
    late = digest.reminders(items, sent, date(2027, 1, 5))
    assert len(late) == 1 and "**Today: " in told(late, items, date(2027, 1, 5))
    items["260900"]["next"].update(date="2027-01-08", source="history")
    again = digest.reminders(items, sent, date(2027, 1, 5))
    assert len(again) == 1 and "The city has not published this agenda yet." in told(again, items, date(2027, 1, 5))


def test_a_reminder_that_waited_until_the_hearing_was_over_is_not_sent():
    items, sent = hearing(), {}
    late = digest.reminders(items, sent, date(2027, 1, 4))
    assert told(late, items, date(2027, 1, 5)) and digest.compose(late, items, date(2027, 1, 6)) == ("", [])


def test_the_plan_commission_gets_its_reminder_before_the_time_for_letters_ends():
    items = hearing("CD-CPC-2026-00181", source="plan case")
    items["CD-CPC-2026-00181"]["next"]["kind"] = "plan commission"
    sent: dict[str, str] = {}
    assert digest.reminders(items, sent, date(2027, 1, 2)) == []
    first = digest.reminders(items, sent, date(2027, 1, 3))
    assert len(first) == 1 and "speak there" not in first[0]["text"]
    assert "ends 24 hours before the hearing, so speak there" in digest.reminders(items, sent, date(2027, 1, 4))[0]["text"]


def test_a_reminder_needs_a_position_or_a_heavy_item():
    """An item in the base with a position always gets one. With the view "watch" there is no ask, so only a heavy item counts."""
    assert len(digest.reminders(hearing(importance=2), {}, date(2027, 1, 4))) == 1
    assert digest.reminders(hearing(importance=3, position="watch"), {}, date(2027, 1, 4)) == []
    assert len(digest.reminders(hearing(importance=4, position="watch"), {}, date(2027, 1, 4))) == 1
    assert len(digest.reminders(hearing(importance=2, position="watch", my_position="oppose"), {}, date(2027, 1, 4))) == 1
    changes: list[dict[str, Any]] = [{"wants_note": False}, {"track": False}, {"closed": True}, {"family": "260899"}]
    for change in changes:
        assert digest.reminders(hearing(**change), {}, date(2027, 1, 4)) == []


@pytest.mark.parametrize("kind", ["comment deadline", "open house"])
def test_the_city_asks_the_public_so_the_view_watch_gets_a_reminder(kind):
    items = hearing(importance=2, position="watch")
    items["260900"]["next"]["kind"] = kind
    assert len(digest.reminders(items, {}, date(2027, 1, 4))) == 1


def test_the_intro_holds_the_reminders_and_the_next_run_does_not_repeat_them(town, monkeypatch, own_store):
    near, later = hearing("260900", "2026-12-31"), hearing("260901", "2027-01-19")
    store.save("items.json", {**near, **later, **hearing("260902", "2027-03-02")})
    out: list[str] = []
    monkeypatch.setenv("GEORGIST_NOW", "2026-12-30T19:00:00")
    monkeypatch.setattr(digest, "send", lambda banner, parts, today, dry=False: out.append("\n".join(text for text, _ in parts)) or [])
    waiting = [{"key": "260900", "kind": "reminder", "at": "2026-12-30", "on": "2026-12-31", "text": ""},
               {"key": "260902", "kind": "reminder", "at": "2026-12-30", "on": "2027-03-02", "text": ""},
               {"key": "260900", "kind": "new", "at": "2026-12-30", "text": ""}]
    store.save("state.json", {"news": waiting})
    assert cli.main(["intro", "--no-send"]) == 0 and store.load("state.json", {}) == {"news": waiting}
    assert cli.main(["intro"]) == 0
    assert store.load("state.json", {})["news"] == waiting[1:]              # only the reminder that this digest holds goes out of the queue
    assert "3 to support" in out[1] and out[1].index("260900") < out[1].index("260901") and "260902" not in out[1] and out[1].count("260900](") == 1
    assert set(store.load("state.json", {})["reminded"]) == {"260900|2026-12-31|4", "260900|2026-12-31|1"}


# ---------------------------------------------------------------- when to run

@pytest.mark.parametrize(("last", "now", "want"), [
    (None, "2026-12-30T08:15", True),
    ("2026-12-30T17:46", "2026-12-30T20:45", False),
    ("2026-12-30T17:46", "2026-12-31T08:15", False),
    ("2026-12-30T17:46", "2026-12-31T17:45", True),
    ("2026-12-29T17:46", "2026-12-31T08:15", True),
    ("2026-12-30T08:16", "2026-12-30T17:45", True),
])
def test_due(last, now, want):
    at = [None if x is None else datetime.fromisoformat(x).replace(tzinfo=store.TZ) for x in (last, now)]
    assert cli.due(at[0].isoformat() if at[0] else None, at[1]) is want  # type: ignore[arg-type]


def test_the_weekly_part_runs_on_the_weekend_or_when_it_is_late():
    def at(x: str) -> datetime:
        return datetime.fromisoformat(x).replace(tzinfo=store.TZ)
    saturday = at("2027-01-02T17:45").isoformat()
    assert not cli.weekly_due(saturday, at("2027-01-07T17:45")) and cli.weekly_due(saturday, at("2027-01-09T17:45"))
    assert cli.weekly_due(saturday, at("2027-01-11T17:45")) and cli.weekly_due(None, at("2027-01-05T17:45"))


def test_a_web_find_needs_its_quote_on_the_page():
    finds = {"finds": [{"about": "260900", "what": "The board voted.", "url": "https://n.example/a", "quote": "the board voted to approve the land sale", "published": "2026-12-29"},
                       {"about": "", "what": "A thing.", "url": "https://n.example/b", "quote": "words that the page does not have at all", "published": "2026-12-29"},
                       {"about": "", "what": "Known.", "url": "https://n.example/k", "quote": "the board voted to approve the land sale", "published": "2026-12-29"}]}
    prompts = []

    def model(system: str, prompt: str, schema: dict, **k: Any) -> tuple[dict, dict]:
        prompts.append((system + prompt, k))
        return finds, {}

    items = hearing(owner="PRIVATE NOTE", my_position="support")
    good, refused, _ = weekly.sweep(items, ["https://n.example/k"], TODAY, model, lambda url: "<p>On Monday the board voted to approve the land sale.</p>")
    assert [f["url"] for f in good] == ["https://n.example/a"] and refused == 1
    assert "PRIVATE NOTE" not in prompts[0][0] and prompts[0][1]["tools"] == "WebSearch,WebFetch"
