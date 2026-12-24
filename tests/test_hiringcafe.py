"""Characterization tests for the four hard gates in job-search/hiringcafe.py.

These encode the job-filter rules (remote-only, full-time, comp floor with
unlisted-comp DQ, no hard degree/clearance bars). If a gate's behavior
changes, that should be a deliberate /job-search decision, not a side effect.
"""

from datetime import datetime, timedelta, timezone

import pytest
from conftest import SYNTHETIC_ENV, load_script

hc = load_script("job-search/hiringcafe.py")


def make_hit(**overrides):
    v = {
        "workplace_type": "Remote",
        "workplace_countries": ["US"],
        "commitment": ["Full Time"],
        "is_compensation_transparent": True,
        "yearly_max_compensation": 95_000,
        "bachelors_degree_requirement": "Preferred",
        "min_industry_and_role_yoe": 4,
        "security_clearance": None,
        "estimated_publish_date_millis": None,
    }
    v.update(overrides)
    return {"v5_processed_job_data": v}


def test_clean_hit_passes():
    passed, reason = hc.gate(make_hit(), max_age_days=7)
    assert passed, reason


def test_gate1_onsite_dq():
    passed, reason = hc.gate(make_hit(workplace_type="Hybrid"), 7)
    assert not passed and "gate1" in reason


def test_gate1_non_us_dq():
    passed, reason = hc.gate(make_hit(workplace_countries=["DE"]), 7)
    assert not passed and "gate1" in reason


def test_gate2_part_time_dq():
    passed, reason = hc.gate(make_hit(commitment=["Part Time"]), 7)
    assert not passed and "gate2" in reason


def test_gate3_unlisted_comp_is_dq_by_default():
    passed, reason = hc.gate(make_hit(is_compensation_transparent=False), 7)
    assert not passed and "gate3" in reason
    passed, reason = hc.gate(make_hit(yearly_max_compensation=None), 7)
    assert not passed and "gate3" in reason


def test_gate3_comp_floor_boundary():
    # A band topping out exactly at the floor passes; one dollar under fails.
    assert hc.COMP_FLOOR == int(SYNTHETIC_ENV["JOB_COMP_FLOOR"])
    passed, _ = hc.gate(make_hit(yearly_max_compensation=hc.COMP_FLOOR), 7)
    assert passed
    passed, reason = hc.gate(make_hit(yearly_max_compensation=hc.COMP_FLOOR - 1), 7)
    assert not passed and "gate3" in reason


def test_gate4_hard_degree_requirement_dq():
    passed, reason = hc.gate(make_hit(bachelors_degree_requirement="Required"), 7)
    assert not passed and "gate4" in reason


def test_gate4_clearance_dq():
    passed, reason = hc.gate(make_hit(security_clearance="Secret"), 7)
    assert not passed and "gate4" in reason


def test_gate4_yoe_over_8_dq():
    passed, reason = hc.gate(make_hit(min_industry_and_role_yoe=10), 7)
    assert not passed and "gate4" in reason


def test_missing_processed_data_never_crashes():
    passed, _ = hc.gate({}, 7)
    assert not passed
    passed, _ = hc.gate({"v5_processed_job_data": None}, 7)
    assert not passed


# A refusal or a moved route must never read as a day with zero hits.

def test_search_response_returns_hits():
    assert hc.parse_hits(200, '{"pageProps": {"ssrHits": [{"id": "a"}]}}') == [{"id": "a"}]
    assert hc.parse_hits(200, '{"pageProps": {"ssrHits": []}}') == []


@pytest.mark.parametrize(("status", "body", "reason"), [
    (403, "<title>Just a moment...</title>", "Cloudflare challenge"),
    (403, "{}", "refused"),
    (200, "<html>", "did not return JSON"),
    (200, '{"pageProps": {"__N_REDIRECT": "/"}}', "no ssrHits"),
])
def test_bad_search_response_raises(status, body, reason):
    with pytest.raises(hc.LaneError, match=reason):
        hc.parse_hits(status, body)


def run_main(monkeypatch, results, failed):
    monkeypatch.setattr(hc, "_ensure_patchright", lambda: None)
    monkeypatch.setattr(hc, "fetch_all", lambda queries: (results, failed))
    monkeypatch.setattr("sys.argv", ["hiringcafe.py", "a", "b"])
    hc.main()


def test_total_failure_exits_not_run(monkeypatch):
    with pytest.raises(SystemExit, match="NOT RUN"):
        run_main(monkeypatch, [], [("a", "HTTP 403"), ("b", "HTTP 403")])


def test_partial_failure_keeps_survivors_and_exits_nonzero(monkeypatch, capsys):
    hit = make_hit(core_job_title="IAM Analyst", company_name="Example Co")
    with pytest.raises(SystemExit, match="PARTIAL: 1 of 2"):
        run_main(monkeypatch, [("a", [hit])], [("b", "HTTP 403")])
    assert "IAM Analyst @ Example Co" in capsys.readouterr().out


# 2026-12-24: the site dropped the millis field and the age gate passed
# everything. Old, fresh and undated records each need a known answer.

def iso_days_ago(days):
    when = datetime.now(timezone.utc) - timedelta(days=days)
    return when.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def test_age_gate_reads_the_date_string():
    passed, reason = hc.gate(make_hit(estimated_publish_date=iso_days_ago(40)), 7)
    assert not passed and reason == "stale (40 days old)"
    passed, reason = hc.gate(make_hit(estimated_publish_date=iso_days_ago(2)), 7)
    assert passed, reason


def test_age_gate_still_reads_millis():
    old = (datetime.now(timezone.utc) - timedelta(days=40)).timestamp() * 1000
    passed, reason = hc.gate(make_hit(estimated_publish_date_millis=old), 7)
    assert not passed and "stale" in reason


def test_undated_survivor_is_marked(monkeypatch, capsys):
    run_main(monkeypatch, [("a", [make_hit()])], [])
    assert "DATE UNKNOWN" in capsys.readouterr().out


@pytest.mark.parametrize(("hit", "link"), [
    ({"strict_dedup_cluster_id": "ashby___acme___12-ab"}, "https://jobs.ashbyhq.com/acme/12-ab"),
    ({"strict_dedup_cluster_id": "workday___acme-wd5___r-1"}, "ATS workday | board acme-wd5 | job r-1"),
    ({"source": "adp", "strict_dedup_cluster_id": "abc", "apply_url": "/applyclick/0/x"},
     "ATS adp | https://hiringcafe.com/applyclick/0/x"),
    ({}, "ATS unknown | https://hiringcafe.com/"),
])
def test_posting_link(hit, link):
    assert hc.posting_link(hit) == link
