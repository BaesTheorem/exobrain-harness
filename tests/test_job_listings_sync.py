"""The listing watcher stamps dates from a status change and never invents an interview."""

from __future__ import annotations

from conftest import load_script

rec = load_script("job-listings-sync/reconcile.py")

DAY = "2031-03-04"


def listing(tmp_path, **fm) -> object:
    base = {"type": "job-listing", "applied": "false", "status": "candidate"} | fm
    p = tmp_path / "Acme - Analyst.md"
    p.write_text("---\n" + "\n".join(f"{k}: {v}" for k, v in base.items()) + "\n---\n# Acme\n\nstatus: body text\n")
    return p


def fields(p) -> dict[str, str]:
    return rec.parse_frontmatter(p.read_text())[0]


def test_checkbox_moves_a_candidate_to_applied(tmp_path):
    p = listing(tmp_path, applied="true", application_date="")
    assert rec.reconcile_file(p, DAY)
    assert (fields(p)["status"], fields(p)["application_date"]) == ("applied", DAY)
    assert p.read_text().endswith("# Acme\n\nstatus: body text\n")


def test_rejection_gets_a_date_once(tmp_path):
    p = listing(tmp_path, applied="true", status="rejected", rejection_date="")
    rec.reconcile_file(p, DAY)
    assert fields(p)["rejection_date"] == DAY
    assert rec.reconcile_file(p, "2031-04-01") == []


def test_interviewing_gets_an_invite_date_and_no_interview(tmp_path):
    p = listing(tmp_path, applied="true", status="interviewing", interviewed="false")
    rec.reconcile_file(p, DAY)
    assert (fields(p)["invite_date"], fields(p)["interviewed"]) == (DAY, "false")
    assert rec.reconcile_file(p, "2031-04-01") == []


def test_a_recorded_invite_date_stays(tmp_path):
    p = listing(tmp_path, applied="true", status="offer", invite_date="2031-01-15")
    assert rec.reconcile_file(p, DAY) == []
    assert fields(p)["invite_date"] == "2031-01-15"


def test_applied_status_gets_no_invite_date(tmp_path):
    p = listing(tmp_path, applied="true", status="applied", application_date="2031-02-01")
    assert rec.reconcile_file(p, DAY) == []
    assert "invite_date" not in fields(p)


def test_a_file_that_is_not_a_listing_is_left_alone(tmp_path):
    p = listing(tmp_path, type="cover-letter", status="interviewing")
    before = p.read_text()
    assert rec.reconcile_file(p, DAY) == []
    assert p.read_text() == before
