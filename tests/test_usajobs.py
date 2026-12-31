"""The USAJOBS lane: the grade rule and the comp gate."""

from conftest import load_script

usajobs = load_script("job-search/usajobs.py")


def record(low="12", plan="GS", lo=None, hi=None, title="IT Specialist (INFOSEC)"):
    top = max(usajobs.COMP_FLOOR, usajobs.ONSITE_FLOOR)
    return {"PositionTitle": title, "JobGrade": [{"Code": plan}], "UserArea": {"Details": {"LowGrade": low}},
            "PositionSchedule": [{"Code": "1", "Name": "Full-time"}],
            "PositionRemuneration": [{"MinimumRange": str(lo or top), "MaximumRange": str(hi or top + 20_000),
                                      "RateIntervalCode": "PA"}],
            "OrganizationName": "Agency", "PositionURI": "https://www.usajobs.gov/job/1"}


def test_low_grade_reads_the_general_schedule_grade():
    assert usajobs.low_grade(record(low="13")) == 13
    assert usajobs.low_grade(record(low="09", plan="GG")) == 9


def test_low_grade_is_unknown_for_a_pay_band_and_for_a_record_with_no_grade():
    assert usajobs.low_grade(record(low="04", plan="NH")) is None  # a band 4 is not a GS-4
    assert usajobs.low_grade(record(low="")) is None
    assert usajobs.low_grade({}) is None


def test_the_run_leaves_out_a_posting_that_starts_above_the_grade_limit(monkeypatch, capsys):
    items = [{"MatchedObjectId": "1", "MatchedObjectDescriptor": record(low="12", title="IT Specialist (CUSTSPT)")},
             {"MatchedObjectId": "2", "MatchedObjectDescriptor": record(low="13", title="IT Specialist (POLICY)")},
             {"MatchedObjectId": "3", "MatchedObjectDescriptor": record(low="05", plan="NH", title="IT Specialist (BAND)")}]
    monkeypatch.setattr(usajobs, "env_creds", lambda: ("key", "contact@example.org"))
    monkeypatch.setattr(usajobs, "search", lambda key, email, q, days, local=False: (
        {} if local else {"SearchResult": {"SearchResultItems": items}}))
    monkeypatch.setattr("sys.argv", ["usajobs.py", "IT specialist"])
    usajobs.main()
    out = capsys.readouterr().out
    assert "IT Specialist (CUSTSPT)" in out and "IT Specialist (BAND)" in out
    assert "IT Specialist (POLICY)" not in out
    assert "2 survivor(s) of 3 unique postings" in out
    assert "~ GRADE RULE: 1 in-lane posting(s) left out, lowest grade above GS-12" in out
