"""Tests for news/news_deliver.py: the News block reaches the daily note when the morning briefing could not place it.

Every path is a temporary folder (NEWS_NOTES_DIR, NEWS_DAILY_DIR, NEWS_STATE_DIR, ROUTINE_MARKER_DIR), the banner
is a stub that records its call, and NEWS_OFFLINE=1 stops the real notifier.
"""

from datetime import datetime

import pytest

from conftest import load_script

nd = load_script("news/news_deliver.py")

DAY = "2026-12-11"
DAILY_NAME = "Friday, December 11th, 2026.md"
DAILY = """<< [[Thursday, December 10th, 2026]] | [[Saturday, December 12th, 2026]] >>
**Weather**: 41 F, clear
#### 📝 Alex's Notes
call the dentist
### Morning briefing
#### News
*The news briefing is still in progress. Its block comes at the end of this note when the note passes its checks.*
> [!alex] correction
> the meeting is at 3, not 2
"""
NEWS = f"""---
date: {DAY}
tldr:
  - "One."
  - "Two."
  - "Three."
summary:
  - "**Top:** Portals in 17 states were hit. [AP](https://apnews.com/article/x) [[News Briefings/{DAY}#Top Stories|more]]"
  - "**Washington:** One rule is final. [Federal Register](https://www.federalregister.gov/d/1)"
  - "**Kansas City:** A forum is on Monday. [KCUR](https://www.kcur.org/a)"
  - "**Orbit:** One item. [BBC](https://www.bbc.co.uk/news/articles/c1)"
  - "**Blind spot:** One story. [DW](https://www.dw.com/en/a/a-1)"
verified: "{DAY} 07:41 (pass)"
---

# News Briefing

""" + ("Body text of the note. " * 80)


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWS_OFFLINE", "1")
    monkeypatch.setenv("NEWS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("NEWS_NOTES_DIR", str(tmp_path / "news"))
    monkeypatch.setenv("NEWS_DAILY_DIR", str(tmp_path / "daily"))
    monkeypatch.setenv("ROUTINE_MARKER_DIR", str(tmp_path / "markers"))
    monkeypatch.setattr(nd.ng, "ROUTINE_LOCK", tmp_path / "markers" / "news-briefing.lock")
    for d in ("news", "daily", "markers"):
        (tmp_path / d).mkdir()
    (tmp_path / "news" / f"{DAY}.md").write_text(NEWS)
    (tmp_path / "daily" / DAILY_NAME).write_text(DAILY)
    (tmp_path / "markers" / "morning-briefing.lastrun").write_text(DAY + "\n")
    sent = []

    def notify(message, title, link, context):
        sent.append({"message": message, "title": title, "link": link, "context": context})
        return True
    return tmp_path, sent, notify


def at(h, m=0):
    return datetime(2026, 12, 11, h, m)


def test_the_block_is_appended_once_and_no_earlier_byte_changes(world):
    tmp, sent, notify = world
    daily = tmp / "daily" / DAILY_NAME
    assert nd.deliver(at(8, 20), notify)[0] == "delivered"
    text = daily.read_text()
    assert text.startswith(DAILY), "the note as it was is the start of the note as it is"
    added = text[len(DAILY):].splitlines()
    assert added[0] == "#### News" and added[1] == f"*Full briefing: [[News Briefings/{DAY}|Today's news briefing]]*"
    assert len(added) == 7 and added[2].startswith("- **Top:** Portals in 17 states were hit. [AP](https://apnews.com/article/x)")
    assert len(sent) == 1
    assert sent[0]["message"] == "News briefing ready. Top: Portals in 17 states were hit."
    assert sent[0]["link"] == f"obsidian://open?vault={nd.vault().name}&file=News%20Briefings/{DAY}"

    # a second tick, and a tick after a restart of the Mac: nothing more
    assert nd.deliver(at(8, 35), notify)[0] == "done"
    assert daily.read_text() == text and len(sent) == 1


def test_a_daily_note_that_links_the_news_note_gets_nothing(world):
    tmp, sent, notify = world
    daily = tmp / "daily" / DAILY_NAME
    daily.write_text(DAILY + f"#### News\n*Full briefing: [[News Briefings/{DAY}|Today's news briefing]]*\n- one line\n")
    before = daily.read_text()
    assert nd.deliver(at(8, 20), notify)[0] == "present"
    assert daily.read_text() == before and sent == []
    assert nd.deliver(at(8, 35), notify)[0] == "done"


def test_the_morning_briefing_gets_the_first_chance(world):
    tmp, sent, notify = world
    daily = tmp / "daily" / DAILY_NAME
    (tmp / "markers" / "morning-briefing.lastrun").write_text("2026-12-10\n")
    assert nd.deliver(at(8, 20), notify)[0] == "wait", "the briefing has not run today and can still place the block"
    (tmp / "markers" / "morning-briefing.lock").mkdir()
    assert nd.deliver(at(9, 45), notify)[0] == "wait", "the briefing is at work"
    (tmp / "markers" / "morning-briefing.lock").rmdir()
    assert daily.read_text() == DAILY and sent == []
    assert nd.deliver(at(9, 45), notify)[0] == "delivered", "09:30 is over and no briefing ran: the block comes from here"
    assert len(sent) == 1


def test_no_daily_note_means_no_action(world):
    tmp, sent, notify = world
    (tmp / "daily" / DAILY_NAME).unlink()
    assert nd.deliver(at(10, 0), notify)[0] == "no-daily"
    assert list((tmp / "daily").iterdir()) == [] and sent == []


def test_a_day_with_no_verified_note_gets_one_banner_after_the_last_slot(world):
    tmp, sent, notify = world
    news = tmp / "news" / f"{DAY}.md"
    news.unlink()
    assert nd.deliver(at(15, 0), notify)[0] == "wait" and sent == []
    (tmp / "markers" / "news-briefing.lock").mkdir()
    assert nd.deliver(at(16, 5), notify)[0] == "wait", "a run is in progress: no alarm"
    (tmp / "markers" / "news-briefing.lock").rmdir()
    assert nd.deliver(at(16, 5), notify)[0] == "alerted"
    assert len(sent) == 1 and sent[0]["title"] == "News briefing missing" and "MISSING" in sent[0]["message"]
    assert nd.deliver(at(16, 20), notify)[0] == "wait" and len(sent) == 1, "one banner for the day"

    # a late run writes the note: the block still gets delivered
    news.write_text(NEWS)
    assert nd.deliver(at(17, 0), notify)[0] == "delivered" and len(sent) == 2


def test_an_unverified_note_is_not_delivered(world):
    tmp, sent, notify = world
    (tmp / "news" / f"{DAY}.md").write_text(NEWS.replace(f'verified: "{DAY} 07:41 (pass)"\n', ""))
    assert nd.deliver(at(10, 0), notify) == ("wait", "the news note is UNVERIFIED")
    assert (tmp / "daily" / DAILY_NAME).read_text() == DAILY and sent == []


def test_daily_note_name_and_banner_text():
    names = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th", 11: "11th", 12: "12th", 13: "13th", 21: "21st", 22: "22nd", 23: "23rd", 30: "30th", 31: "31st"}
    assert {n: nd.ordinal(n) for n in names} == names
    assert nd.daily_note_path(datetime(2026, 3, 25)).name == "Wednesday, March 25th, 2026.md"
    assert nd.daily_note_path(datetime(2026, 12, 1)).name == "Tuesday, December 1st, 2026.md"
    line = "- **Top:** A [linked phrase](https://x.example/a) stays out. [Reuters](https://reuters.com/b) [AP](https://apnews.com/a) [[News Briefings/2026-12-11#Top Stories|more]]"
    assert nd.plain(line) == "Top: A linked phrase stays out."


def test_the_real_notifier_never_runs_from_a_test(monkeypatch):
    monkeypatch.setenv("NEWS_OFFLINE", "1")

    def boom(*a, **k):
        raise AssertionError("the notifier was started from a test")
    monkeypatch.setattr(nd.subprocess, "run", boom)
    assert nd.send_banner("m", "t", "console", "c") is False
