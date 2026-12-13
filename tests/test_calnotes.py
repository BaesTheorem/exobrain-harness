"""calnotes: event filter, logical day, note render, description link, daily-note section."""

from datetime import date

from conftest import load_script

cn = load_script("calnotes/calnotes.py")


def ev(summary="Mtg w/ mentor", start="2026-12-12T10:00:00-06:00", **kw):
    e = {"id": "abc123", "summary": summary, "status": "confirmed",
         "start": {"dateTime": start}, "end": {"dateTime": start}, "htmlLink": "https://cal/x"}
    e.update(kw)
    return e


def test_filter_skips_routine_birthdays_guild_declined():
    assert cn.wanted(ev())
    assert not cn.wanted(ev("Sleep"))
    assert not cn.wanted(ev("Friend’s birthday"))
    assert not cn.wanted(ev("Council Mtg"))
    assert not cn.wanted(ev(eventType="birthday"))
    assert not cn.wanted(ev(attendees=[{"self": True, "responseStatus": "declined"}]))
    assert cn.wanted(ev(eventType="fromGmail"))


def test_logical_day_before_2am_is_previous_day():
    assert cn.logical_day(ev(start="2026-12-13T01:30:00-06:00")) == date(2026, 12, 12)
    assert cn.logical_day(ev(start="2026-12-13T02:00:00-06:00")) == date(2026, 12, 13)
    assert cn.logical_day({"start": {"date": "2026-12-21"}}) == date(2026, 12, 21)


def test_daily_name_matches_vault_format():
    assert cn.daily_name(date(2026, 12, 12)) == "Saturday, December 12th, 2026"
    assert cn.daily_name(date(2026, 12, 1)) == "Tuesday, December 1st, 2026"
    assert cn.daily_name(date(2026, 12, 11)) == "Friday, December 11th, 2026"


def test_note_path_and_url():
    rel = cn.note_rel(ev("Coffee: mentor / plan"))
    assert rel == "Calendar/2026/Coffee- mentor - plan (2026-12-12).md"
    assert cn.obsidian_url("Calendar/2026/A B.md") == "obsidian://open?vault=Exobrain&file=Calendar%2F2026%2FA%20B"


def test_render_new_note_has_daily_backlink():
    text = cn.render_note(ev(), None)
    assert 'daily: "[[Saturday, December 12th, 2026]]"' in text
    assert "**Day**: [[Saturday, December 12th, 2026]]" in text
    assert "#### Notes" in text


def test_rerender_after_move_keeps_alex_text_and_extra_keys():
    first = cn.render_note(ev(), None)
    first = first.replace("---\n", "---\ntags: [work]\n", 1) + "Alex wrote this.\n"
    moved = cn.render_note(ev(start="2026-12-14T09:00:00-06:00"), first)
    assert "Alex wrote this." in moved
    assert "tags: [work]" in moved
    assert 'date: "2026-12-14"' in moved
    assert "**Day**: [[Monday, December 14th, 2026]]" in moved
    assert moved.count("date: ") == 1
    assert cn.render_note(ev(start="2026-12-14T09:00:00-06:00"), moved) == moved  # idempotent


def test_desc_link_replaces_not_stacks():
    d1 = cn.with_desc_link("Bring notes.", "Calendar/2026/A.md")
    d2 = cn.with_desc_link(d1, "Calendar/2026/B.md")
    assert d2.count(cn.DESC_MARK) == 1 and "B" in d2 and d2.startswith("Bring notes.")
    assert "A\"" not in d2 and "%2FA" not in d2
    assert cn.with_desc_link(d2, "Calendar/2026/B.md") == d2
    assert cn.desc_has_link(d2, "Calendar/2026/B.md") and not cn.desc_has_link(d2, "Calendar/2026/A.md")
    assert cn.with_desc_link("", "Calendar/2026/B.md").startswith("<a href")


DAILY = "<< nav >>\n\n#### 📝 Alex's Notes\nmine\n### Morning briefing\n- stuff\n"


def test_daily_section_appended_then_updated_in_order():
    a = "Calendar/2026/Lunch (2026-12-12)"
    b = "Calendar/2026/Film (2026-12-12)"
    t1 = cn.update_daily(DAILY, {b: f"- 2:00 PM: [[{b}|Film]]"}, set())
    assert t1.startswith(DAILY.rstrip("\n")) and t1.endswith(f"### Calendar\n- 2:00 PM: [[{b}|Film]]\n")
    t2 = cn.update_daily(t1, {a: f"- 12:00 PM: [[{a}|Lunch]]"}, set())
    sec = t2.split("### Calendar\n")[1]
    assert sec.index("Lunch") < sec.index("Film")
    assert cn.update_daily(t2, {a: f"- 12:00 PM: [[{a}|Lunch]]"}, set()) == t2  # idempotent


def test_daily_section_keeps_alex_lines_and_removes_moved():
    a = "Calendar/2026/Lunch (2026-12-12)"
    text = DAILY + "### Calendar\n- 12:00 PM: [[" + a + "|Lunch]]\n> [!alex] ran late\n### Evening Wind-Down\nx\n"
    out = cn.update_daily(text, {}, {a})
    assert "Lunch" not in out
    assert "> [!alex] ran late" in out and "### Evening Wind-Down\nx" in out
    assert "mine" in out


def test_cancelled_line_is_struck():
    rel = "Calendar/2026/X (2026-12-12).md"
    assert cn.daily_line(ev(status="cancelled"), rel).startswith("- ~~10:00 AM")


def test_desc_link_is_https_and_replaces_old_obsidian_link():
    rel = "Calendar/2026/A B (2026-12-15).md"
    old = 'Hi<br><br><a href="obsidian://open?vault=Exobrain&amp;file=Calendar%2F2026%2FA%20B%20%282026-12-15%29">📓 Obsidian note</a>'
    assert not cn.desc_has_link(old, rel)
    new = cn.with_desc_link(old, rel)
    assert new.startswith("Hi<br><br>") and new.count("📓 Obsidian note") == 1
    assert 'href="https://baestheorem.github.io/obsidian-open/#vault=Exobrain&amp;file=Calendar%2F2026' in new
    assert cn.desc_has_link(new, rel)
    assert cn.with_desc_link(new, rel) == new


def test_recording_matches_overlapping_event_and_embeds_daily_section():
    from datetime import datetime
    tz = cn.TZ
    start = cn.recording_start("2026-12-11_1258_Interview-X.txt")
    assert start == datetime(2026, 12, 11, 12, 58, tzinfo=tz)
    assert cn.transcript_minutes("Speaker 1 00:01:02\nHi\nSpeaker 1 00:19:59\nBye") == 20
    events = [
        ("Calendar/2026/Room (2026-12-11).md", datetime(2026, 12, 11, 12, 30, tzinfo=tz), datetime(2026, 12, 11, 14, 30, tzinfo=tz)),
        ("Calendar/2026/Interview (2026-12-11).md", datetime(2026, 12, 11, 13, 0, tzinfo=tz), datetime(2026, 12, 11, 14, 0, tzinfo=tz)),
        ("Calendar/2026/Breakfast (2026-12-11).md", datetime(2026, 12, 11, 9, 30, tzinfo=tz), datetime(2026, 12, 11, 10, 30, tzinfo=tz)),
    ]
    assert start is not None
    assert cn.best_event(start, 20, events) == "Calendar/2026/Interview (2026-12-11).md"
    assert cn.best_event(datetime(2026, 12, 11, 16, 0, tzinfo=tz), 20, events) is None

    daily = ("### Calendar\n- x\n### 📼 Transcript: Wachter interview, round 1\n"
             '**Source**: Plaud, "12-11 Interview: X", 12:58 PM\n**Summary** -- y\n### Other\n')
    heading = cn.find_section(cn.transcript_sections(daily), "12-11 Interview: X", "f.txt")
    assert heading == "📼 Transcript: Wachter interview, round 1"
    assert cn.find_section(cn.transcript_sections(daily), "12-11 Something else", "g.txt") is None
    assert cn.heading_link(heading) == "📼 Transcript Wachter interview, round 1"

    note = "---\ntitle: x\n---\n**Day**: d\n#### Notes\nmine\n"
    embed = "![[Friday, December 11th, 2026#📼 Transcript Wachter interview, round 1]]"
    once = cn.with_recordings(note, [embed])
    assert once.index("#### 📼 Recording") < once.index("#### Notes") and once.endswith("mine\n")
    assert cn.with_recordings(once, [embed]) == once
    assert cn.with_recordings(once, []) == note
