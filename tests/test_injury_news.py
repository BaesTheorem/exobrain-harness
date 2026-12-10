"""injury.news_code / news_practice: practice codes from ESPN news headlines."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "fantasy"))

from ffmodel.injury import news_code, news_practice  # noqa: E402


def test_past_tense_lines_give_codes():
    assert news_code("Watson (ribs) was limited at Wednesday's walkthrough, X reports.") == "LP"
    assert news_code("Gordon (ankle) won't practice Wednesday, X reports.") == "DNP"
    assert news_code("Gordon (ankle) did not practice Thursday.") == "DNP"
    assert news_code("Daniels (ankle) was a full participant in practice Thursday.") == "FP"
    assert news_code("Daniels (ankle) practiced fully Thursday.") == "FP"


def test_predictions_and_game_lines_give_none():
    assert news_code("Blough said that Daniels (ankle) is set to be a full participant in "
                     "Thursday's practice, X reports.") is None
    assert news_code("Quinn said Daniels will be a limited participant Wednesday but is "
                     "expected to practice fully Thursday") is None
    assert news_code("Gordon (ankle) was limited to 17 snaps Sunday.") is None
    assert news_code("Gordon rushed seven times for 32 yards") is None
    assert news_code(None) is None


def test_newest_item_since_the_week_start_wins():
    items = [
        {"published": "2026-12-09T16:00:00Z", "headline": "Gordon (ankle) won't practice Wednesday."},
        {"published": "2026-12-10T21:00:00Z", "headline": "Gordon (ankle) was limited at Thursday's practice."},
        {"published": "2026-12-11T01:00:00Z", "headline": "Gordon is set to be a full participant Friday."},
        {"published": "2026-12-02T16:00:00Z", "headline": "Gordon (ankle) was a full participant in practice."},
    ]
    tuesday_ms = 1796709600000  # 2026-12-08 00:00 CST
    assert news_practice(items, tuesday_ms) == ("LP", "2026-12-10T21:00:00Z")
    assert news_practice(items[3:], tuesday_ms) is None
