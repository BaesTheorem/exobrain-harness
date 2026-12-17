"""Tests for eventsync: the engine's rules, the text rendering, and each adapter's wire shapes.

Every platform is a fake here. Nothing touches the network or a browser.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eventsync"))

from evsync import canon, facebook, forummagnum, luma, meetup  # noqa: E402
from evsync.canon import Event, epoch  # noqa: E402
from evsync.ledger import Ledger  # noqa: E402
from evsync.reconcile import BY_HAND, DONE, Adapter, ByHand, LaneError, Remote, Run  # noqa: E402

NOW = epoch("2026-11-29T20:00:00Z")
DAY = 86400
CROWS, PIZZA = "ChIJcrows", "ChIJpizza"
VENUES = {
    CROWS: {"name": "Crows Coffee", "address": "304 E 51st St, Kansas City, MO 64112, USA", "lat": 39.03, "lng": -94.58,
            "meetup_venue_id": "25566301"},
    PIZZA: {"name": "Minsky's Pizza", "address": "427 Main St, Kansas City, MO 64105, USA", "lat": 39.1, "lng": -94.58,
            "meetup_venue_id": "2954661"},
}
CFG = {"skip_slugs": {"homeslug": "private address"}, "max_cancels_per_run": 2}
DOC = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Bring a laptop."}]}]}


def event(n: int = 1, *, title: str = "Coworking", days: float = 8, hours: int = 4, place: str | None = CROWS,
          **over) -> Event:
    start = NOW + int(days * DAY)
    base = dict(api_id=f"evt-{n}", slug=f"slug{n}", title=title, start=start, end=start + hours * 3600,
                timezone="America/Chicago", online=False, public=True, place_id=place, venue_label="Crows Coffee",
                address="304 E 51st St", venue_note="Table sign", address_shown=True, cover_url=None, guests=0)
    base.update(over)
    return Event(**base)


class Source:
    """Stands in for luma.Luma."""

    def __init__(self, events, states=None, error=None):
        self.events, self.states, self.error = list(events), states or {}, error
        self.asked: list[str] = []
        self.no_text: set[str] = set()
        self.docs: dict[str, dict] = {}

    def future(self):
        if self.error:
            raise self.error
        return sorted(self.events, key=lambda e: e.start)

    def state(self, api_id):
        self.asked.append(api_id)
        return self.states.get(api_id, luma.UNKNOWN), {}

    def doc(self, ev):
        if ev.api_id in self.no_text:
            raise luma.FeedError("text not readable")
        return self.docs.get(ev.api_id, DOC)

    def save_cache(self, keep):
        pass


class Fake(Adapter):
    name = "fake"
    label = "Fake"
    loud = ("start", "minutes", "venue")
    quiet = ("title", "description")

    def __init__(self, cfg=None, remotes=(), **over):
        super().__init__(cfg or {}, VENUES)
        self.store = {r.id: r for r in remotes}
        self.calls: list[tuple] = []
        self.n = 0
        self.list_error: LaneError | None = None
        self.lists = 0
        self.skew = 0
        self.budget: dict[str, int] | None = None
        self.by_hand = False
        self.refuse_announce = False
        self.attend_limit: int | None = None
        for key, value in over.items():
            setattr(self, key, value)

    def want(self, ev, doc):
        return {"title": ev.title, "start": ev.start, "minutes": ev.minutes, "venue": ev.place_id,
                "description": canon.body(ev, doc, markdown=False)}

    def pace(self, ledger, now):
        return dict(self.budget) if self.budget is not None else None

    def list_remote(self):
        self.lists += 1
        if self.list_error:
            raise self.list_error
        return [copy.deepcopy(r) for r in self.store.values()]

    def fetch(self, remote_id):
        return copy.deepcopy(self.store.get(remote_id))

    def create(self, ev, want):
        self.n += 1
        fields = dict(want)
        fields["start"] += self.skew
        made = Remote(id=f"r{self.n}", status="draft", fields=fields, url=f"https://fake.test/{self.n}", slug=ev.slug)
        self.store[made.id] = made
        self.calls.append(("create", ev.api_id))
        return copy.deepcopy(made)

    def update(self, remote, changes, want, ev):
        if self.by_hand:
            raise ByHand("change it on the page")
        self.store[remote.id].fields.update(changes)
        self.calls.append(("update", remote.id, dict(changes)))

    def publish(self, remote):
        self.store[remote.id].status = "published"
        self.calls.append(("publish", remote.id))

    def cancel(self, remote, title):
        del self.store[remote.id]
        self.calls.append(("cancel", remote.id))
        return "deleted"

    def public_view(self, remote_id):
        found = self.store.get(remote_id)
        return {"start": found.fields["start"]} if found else None

    def announce(self, remote):
        if self.refuse_announce:
            raise ByHand("too late to announce")
        self.calls.append(("announce", remote.id))

    def attend(self, remote):
        if self.attend_limit is not None and self.attend_limit <= 0:
            return False
        if self.attend_limit is not None:
            self.attend_limit -= 1
        self.calls.append(("attend", remote.id))
        return True


def mirror(ev: Event, rid: str = "m1", *, status: str = "published", marked: bool = True, **fields) -> Remote:
    base = {"title": ev.title, "start": ev.start, "minutes": ev.minutes, "venue": ev.place_id,
            "description": canon.body(ev, DOC, markdown=False) if marked else "Bring a laptop."}
    base.update(fields)
    return Remote(id=rid, status=status, fields=base, url=f"https://fake.test/{rid}", slug=ev.slug if marked else None)


def go(events, adapter, ledger, *, apply=True, now=NOW, states=None, cfg=CFG, **kw) -> Run:
    source = events if isinstance(events, Source) else Source(events, states)
    return Run(cfg=cfg, venues=VENUES, ledger=ledger, adapters=[adapter], source=source, now=now, apply=apply, **kw).go()


def kinds(run: Run) -> list[str]:
    return [a.kind for a in run.actions]


@pytest.fixture
def ledger(tmp_path):
    return Ledger.load(tmp_path / "ledger.json")


# -- the engine ------------------------------------------------------------------------------


def test_new_event_is_drafted_checked_and_published(ledger):
    fake, ev = Fake(), event()
    run = go([ev], fake, ledger)
    assert [c[0] for c in fake.calls] == ["create", "publish"]
    assert [a.outcome for a in run.actions] == [DONE, DONE]
    assert ledger.link(ev.api_id, "fake")["state"] == "published"
    assert go([ev], fake, ledger).actions == []
    assert [c[0] for c in fake.calls] == ["create", "publish"]


def test_plan_calls_no_write_and_saves_nothing(ledger):
    fake, ev = Fake(), event()
    run = go([ev], fake, ledger, apply=False)
    assert kinds(run) == ["create", "publish"]
    assert fake.calls == [] and not ledger.path.exists()
    assert ledger.link(ev.api_id, "fake") is None


def test_existing_mirror_is_adopted_by_its_luma_link_and_its_time_is_corrected(ledger):
    ev = event()
    fake = Fake(remotes=[mirror(ev, start=ev.start - 3600)])
    run = go([ev], fake, ledger)
    assert kinds(run) == ["adopt", "update"]
    assert fake.calls == [("update", "m1", {"start": ev.start})]
    assert go([ev], fake, ledger).actions == []


def test_mirror_without_a_link_is_adopted_by_title_and_start(ledger):
    ev = event()
    fake = Fake(remotes=[mirror(ev, marked=False)])
    assert kinds(go([ev], fake, ledger)) == ["adopt"]
    assert fake.calls == []


def test_a_mirror_that_names_another_luma_event_is_not_adopted(ledger):
    ev, other = event(1), event(2)
    fake = Fake(remotes=[mirror(other, "m2", start=ev.start)])
    go([ev], fake, ledger)
    assert ("create", ev.api_id) in fake.calls


def test_two_matching_mirrors_hold_the_event(ledger):
    ev = event()
    fake = Fake(remotes=[mirror(ev, "a", marked=False), mirror(ev, "b", marked=False)])
    run = go([ev], fake, ledger)
    assert run.actions == [] and fake.calls == []
    assert "more than one event" in run.held_lines()[0]


def test_adopt_only_links_and_then_a_plan_is_empty(ledger):
    a, b = event(1), event(2, title="Life Debugging Over Coffee", days=9, hours=2)
    fake = Fake(remotes=[mirror(a, "ma"), mirror(b, "mb")])
    assert kinds(go([a, b], fake, ledger, adopt_only=True)) == ["adopt", "adopt"]
    assert go([a, b], fake, ledger, apply=False).actions == []
    assert fake.calls == []


def test_adopt_only_creates_nothing(ledger):
    fake = Fake()
    assert go([event()], fake, ledger, adopt_only=True).actions == []
    assert fake.calls == []


def test_a_creating_row_finds_the_mirror_and_makes_no_second_one(ledger):
    ev = event()
    ledger.put(ev, "fake", state="creating")
    fake = Fake(remotes=[mirror(ev, status="draft")])
    run = go([ev], fake, ledger)
    assert kinds(run) == ["adopt", "publish"]
    assert not any(c[0] == "create" for c in fake.calls)


def test_feed_error_stops_the_run_before_any_read(ledger):
    fake = Fake()
    run = go(Source([], error=luma.FeedError("HTTP 500")), fake, ledger)
    assert run.aborted and run.actions == [] and fake.lists == 0



def test_luma_out_of_reach_is_a_deferral_until_the_grace_period_ends(ledger):
    fake = Fake()
    dns = luma.FeedError("GET https://api.luma.com/calendar/get-items: nodename nor servname", offline=True)
    first = go(Source([], error=dns), fake, ledger)
    assert first.aborted and first.offline and first.notes == []
    back = go([event()], fake, ledger, now=NOW + 3600)
    assert not any("works again" in n for n in back.notes)
    go(Source([], error=dns), fake, ledger, now=NOW + 2 * 3600)
    late = go(Source([], error=dns), fake, ledger, now=NOW + 15 * 3600)
    assert any("luma: lane down for 13 h" in n for n in late.notes)
    again = go([event()], fake, ledger, now=NOW + 16 * 3600)
    assert any("luma: lane works again" in n for n in again.notes)

def test_empty_feed_with_live_mirrors_stops_the_run(ledger):
    ev = event()
    fake = Fake()
    go([ev], fake, ledger)
    run = go([], fake, ledger)
    assert run.aborted and "empty" in run.aborted
    assert [c[0] for c in fake.calls] == ["create", "publish"]


def test_absent_event_is_reported_once_and_not_removed(ledger):
    ev = event()
    fake = Fake()
    go([ev, event(2)], fake, ledger)
    for state in (luma.UNKNOWN, luma.MISSING, luma.LIVE):
        ledger.data["reported"].clear()
        run = go([event(2)], fake, ledger, states={ev.api_id: state})
        assert "cancel" not in kinds(run)
        assert any("left alone" in n for n in run.notes)
        assert not go([event(2)], fake, ledger, states={ev.api_id: state}).notes
    assert ledger.link(ev.api_id, "fake")["state"] == "published"


def test_cancelled_events_lose_their_mirrors_two_for_each_run(ledger):
    gone = [event(n, days=5 + n) for n in (1, 2, 3)]
    keep = event(9)
    fake = Fake()
    go([*gone, keep], fake, ledger)
    states = {e.api_id: luma.CANCELLED for e in gone}
    first = go([keep], fake, ledger, states=states)
    assert kinds(first) == ["cancel", "cancel"] and first.waiting == {"fake": 1}
    second = go([keep], fake, ledger, states=states)
    assert kinds(second) == ["cancel"]
    assert len(fake.store) == 1


def test_event_that_took_place_is_marked_past_and_luma_is_not_asked(ledger):
    ev, keep = event(1, days=1), event(9)
    fake = Fake()
    go([ev, keep], fake, ledger)
    source = Source([keep])
    run = go(source, fake, ledger, now=NOW + 2 * DAY)
    assert run.actions == [] and source.asked == []
    assert ledger.link(ev.api_id, "fake")["state"] == "past"


def test_mirror_removed_by_hand_is_marked_gone_and_never_made_again(ledger):
    ev = event()
    fake = Fake()
    go([ev], fake, ledger)
    fake.store.clear()
    run = go([ev], fake, ledger)
    assert run.actions == [] and "no longer there" in run.notes[0]
    assert go([ev], fake, ledger).notes == []
    assert [c[0] for c in fake.calls] == ["create", "publish"]


def test_hand_edited_title_stays_when_luma_is_unchanged_and_when_luma_changes(ledger):
    ev = event()
    fake = Fake()
    go([ev], fake, ledger)
    fake.store["r1"].fields["title"] = "Coworking (bring snacks)"
    assert go([ev], fake, ledger).actions == []
    renamed = event(title="Coworking at Crows")
    run = go([renamed], fake, ledger)
    assert run.actions == [] and "edited by hand" in run.notes[0]
    assert fake.store["r1"].fields["title"] == "Coworking (bring snacks)"
    assert go([renamed], fake, ledger).notes == []


def test_a_new_luma_title_goes_to_a_mirror_that_nobody_edited(ledger):
    fake = Fake()
    go([event()], fake, ledger)
    run = go([event(title="Coworking at Crows")], fake, ledger)
    assert kinds(run) == ["update"]
    assert fake.calls[-1] == ("update", "r1", {"title": "Coworking at Crows"})


def test_luma_wins_on_time_and_venue_even_after_a_hand_edit(ledger):
    ev = event()
    fake = Fake()
    go([ev], fake, ledger)
    fake.store["r1"].fields.update(start=ev.start + 1800, venue=PIZZA)
    go([ev], fake, ledger)
    assert fake.calls[-1] == ("update", "r1", {"start": ev.start, "venue": CROWS})


def test_text_that_luma_did_not_give_is_not_taken_as_an_empty_text(ledger):
    old, new = event(1), event(2)
    fake = Fake()
    go([old], fake, ledger)
    source = Source([old, new])
    source.no_text = {old.api_id, new.api_id}
    run = go(source, fake, ledger)
    assert run.actions == [] and [c[0] for c in fake.calls] == ["create", "publish"]
    assert "did not give the text of 2 event(s)" in run.waiting_lines()[-1]
    assert "Bring a laptop." in fake.store["r1"].fields["description"]
    source.no_text = set()
    source.docs[old.api_id] = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "New text."}]}]}
    run = go(source, fake, ledger)
    assert ("update", "r1") == fake.calls[2][:2] and "New text." in fake.calls[2][2]["description"]
    assert ("create", new.api_id) in fake.calls


def test_unlisted_venue_holds_and_is_reported_one_time(ledger):
    ev = event(place="ChIJunknown")
    fake = Fake()
    run = go([ev], fake, ledger)
    assert fake.calls == [] and "not in venues.json" in run.notes[0]
    again = go([ev], fake, ledger)
    assert again.notes == [] and again.held_lines()


@pytest.mark.parametrize("over", [{"slug": "homeslug"}, {"public": False}])
def test_skipped_and_private_events_are_left_out_with_no_report(ledger, over):
    run = go([event(**over)], Fake(), ledger)
    assert run.actions == [] and run.notes == [] and run.held_lines() == []


@pytest.mark.parametrize("over,reason", [({"online": True}, "online"), ({"address_shown": False}, "hides its address")])
def test_online_and_hidden_address_events_are_held(ledger, over, reason):
    run = go([event(**over)], Fake(), ledger)
    assert run.actions == [] and reason in run.held_lines()[0]


def test_lead_days_keeps_a_far_event_back(ledger):
    fake = Fake(cfg={"lead_days": 14})
    near, far = event(1, days=10), event(2, days=20)
    go([near, far], fake, ledger)
    assert [c for c in fake.calls if c[0] == "create"] == [("create", near.api_id)]


def test_early_list_posts_a_far_event_now(ledger):
    far = event(2, days=40)
    fake = Fake(cfg={"lead_days": 14, "early": [far.slug]})
    go([far], fake, ledger)
    assert [c for c in fake.calls if c[0] == "create"] == [("create", far.api_id)]


def attender(**over):
    fake = Fake(cfg={"attend": True}, **over)
    fake.attends = True
    return fake


def test_attend_rsvps_once_for_each_published_mirror(ledger):
    fake = attender()
    a, b = event(1, days=5), event(2, days=9)
    go([a, b], fake, ledger)
    assert [c[0] for c in fake.calls].count("attend") == 2
    fake.calls.clear()
    go([a, b], fake, ledger)
    assert not [c for c in fake.calls if c[0] == "attend"]


def test_attend_rate_limit_waits_for_the_next_run(ledger):
    fake = attender(attend_limit=1)
    evs = [event(i, days=3 + i) for i in range(1, 4)]
    run = go(evs, fake, ledger)
    assert [c[0] for c in fake.calls].count("attend") == 1
    assert run.waiting.get("fake") == 2
    fake.attend_limit = None
    fake.calls.clear()
    go(evs, fake, ledger)
    assert [c[0] for c in fake.calls].count("attend") == 2


def test_attend_is_off_without_the_config_switch(ledger):
    fake = Fake()
    fake.attends = True
    go([event(1, days=5)], fake, ledger)
    assert not [c for c in fake.calls if c[0] == "attend"]


def announcer(**cfg):
    fake = Fake(cfg={"announce_days": 14, **cfg})
    fake.announces = True
    return fake


def test_announce_goes_out_once_for_an_event_inside_the_window(ledger):
    fake, near, far = announcer(), event(1, days=10), event(2, days=20)
    run = go([near, far], fake, ledger)
    assert [c[0] for c in fake.calls] == ["create", "publish", "announce", "create", "publish"]
    assert kinds(run).count("announce") == 1
    assert ledger.link(near.api_id, "fake")["announced"]
    later = go([near, far], fake, ledger, now=NOW + DAY)
    assert "announce" not in kinds(later)


def test_announce_waits_for_the_gap_between_two_announcements(ledger):
    fake = announcer()
    events = [event(1, days=5), event(2, days=6)]
    first = go(events, fake, ledger)
    assert kinds(first).count("announce") == 1 and first.waiting == {"fake": 1}
    assert kinds(go(events, fake, ledger, now=NOW + 600)).count("announce") == 0
    assert kinds(go(events, fake, ledger, now=NOW + 900)).count("announce") == 1
    assert [c for c in fake.calls if c[0] == "announce"] == [("announce", "r1"), ("announce", "r2")]


def test_announce_plan_writes_nothing_and_a_refusal_is_not_retried(ledger):
    fake, ev = announcer(), event(days=3)
    assert "announce" in kinds(go([ev], fake, ledger, apply=False)) and fake.calls == []
    fake.refuse_announce = True
    run = go([ev], fake, ledger)
    assert [a.outcome for a in run.actions if a.kind == "announce"] == [BY_HAND]
    assert "too late" in ledger.link(ev.api_id, "fake")["announce_refused"]
    assert "announce" not in kinds(go([ev], fake, ledger, now=NOW + 3600))


def test_no_announce_without_announce_days_or_for_a_draft(ledger):
    fake = Fake()
    fake.announces = True
    go([event(days=3)], fake, ledger)
    assert "announce" not in [c[0] for c in fake.calls]


def test_meetup_announce_maps_a_refusal_to_by_hand_and_a_403_to_a_stop():
    ad = meetup.Meetup({"group": "g"}, VENUES, run=Cli((0, {"event": {"id": "5"}}, "")))
    ad.announce(Remote("5", "published", {}))
    assert ad.run.calls[0][0] == ["announce", "5", "--yes", "--json"]
    with pytest.raises(ByHand):
        meetup.Meetup({"group": "g"}, VENUES, run=Cli((1, "", "meetup: announceEvent: too late"))).announce(Remote("5", "published", {}))
    with pytest.raises(LaneError) as err:
        meetup.Meetup({"group": "g"}, VENUES, run=Cli((1, "", "meetup: HTTP 403: non-JSON response:"))).announce(Remote("5", "published", {}))
    assert err.value.stop and not isinstance(err.value, ByHand)


def test_publish_cap_spreads_new_mirrors_over_runs(ledger):
    fake = Fake(cfg={"max_publishes_per_run": 1})
    events = [event(n, days=3 + n) for n in (1, 2, 3)]
    first = go(events, fake, ledger)
    assert kinds(first) == ["create", "publish"] and first.waiting == {"fake": 2}
    assert len(fake.store) == 1
    go(events, fake, ledger)
    go(events, fake, ledger)
    assert sorted(r.status for r in fake.store.values()) == ["published"] * 3


def test_new_mirror_that_shows_another_time_is_held_as_a_draft(ledger):
    ev = event()
    fake = Fake(skew=3600)
    run = go([ev], fake, ledger)
    assert [c[0] for c in fake.calls] == ["create"]
    assert ledger.link(ev.api_id, "fake")["state"] == "held" and "left as it is" in run.notes[0]
    again = go([ev], fake, ledger)
    assert again.actions == [] and "eventsync release" in again.held_lines()[0]


def test_lane_error_is_reported_on_the_change_of_state_only(ledger):
    fake = Fake(list_error=LaneError("HTTP 500"))
    first = go([event()], fake, ledger)
    assert "lane down" in first.notes[0]
    second = go([event()], fake, ledger)
    assert "lane stopped" in second.notes[0]
    third = go([event()], fake, ledger)
    assert third.notes == [] and fake.lists == 2 and "eventsync probe fake" in third.held_lines()[0]


def test_block_stops_the_lane_at_once_and_recovery_is_reported(ledger):
    fake = Fake(list_error=LaneError("HTTP 403", stop=True))
    assert "lane stopped" in go([event()], fake, ledger).notes[0]
    assert ledger.lane("fake")["state"] == "stopped"

    other = Fake(list_error=LaneError("timeout"))
    other.name = "other"
    go([event()], other, ledger)
    other.list_error = None
    assert "other: lane works again" in go([event()], other, ledger).notes


def test_network_failure_never_stops_a_lane(ledger):
    fake = Fake(list_error=LaneError("no DNS", offline=True))
    go([event()], fake, ledger)
    hours = [4, 8, 12, 16]
    notes = [go([event()], fake, ledger, now=NOW + h * 3600).notes for h in hours]
    assert notes[0] == notes[1] == [] and "lane down for 12 h" in notes[2][0] and notes[3] == []
    assert ledger.lane("fake") == {**ledger.lane("fake"), "state": "down", "fails": 0}
    fake.list_error = None
    run = go([event()], fake, ledger, now=NOW + 20 * 3600)
    assert "fake: lane works again" in run.notes and [c[0] for c in fake.calls] == ["create", "publish"]


def test_short_network_outage_sends_no_notification(ledger):
    fake = Fake(list_error=LaneError("The read operation timed out", offline=True))
    assert go([event()], fake, ledger).notes == []
    fake.list_error = None
    run = go([event()], fake, ledger, now=NOW + 4 * 3600)
    assert run.notes == [] and ledger.lane("fake")["state"] == "ok"


def test_write_error_stops_that_target_for_the_run(ledger):
    class Broken(Fake):
        def create(self, ev, want):
            raise LaneError("create refused")

    fake = Broken()
    run = go([event(1), event(2)], fake, ledger)
    assert kinds(run) == ["create"] and run.actions[0].outcome == "failed"
    assert ledger.link("evt-1", "fake")["state"] == "creating"


def test_a_paced_lane_corrects_and_cancels_before_it_creates(ledger):
    old, dead, keep = event(1), event(2), event(9)
    fake = Fake()
    go([old, dead, keep], fake, ledger)
    fake.calls.clear()
    fake.budget = {"create": 1, "urgent": 2}
    moved = event(1, days=8.5)
    go([moved, keep, event(3), event(4)], fake, ledger, states={dead.api_id: luma.CANCELLED})
    assert [c[0] for c in fake.calls] == ["update", "cancel", "create"]

    fake.calls.clear()
    fake.budget = {"create": 0, "urgent": 0}
    run = go([event(1, days=7), keep, event(3), event(4)], fake, ledger)
    assert fake.calls == [] and run.waiting["fake"] >= 1


def test_step_for_a_person_is_reported_once_and_the_lane_keeps_running(ledger):
    ev = event()
    fake = Fake()
    go([ev], fake, ledger)
    fake.by_hand = True
    moved = event(days=8.5)
    run = go([moved], fake, ledger)
    assert run.actions[0].outcome == BY_HAND and "BY HAND" in run.notes[0]
    assert go([moved], fake, ledger).notes == []
    assert ledger.lane("fake")["state"] == "ok"


def test_digest_has_what_was_done_and_what_is_new(ledger):
    fake = Fake(remotes=[mirror(event(2), "m2")])
    run = go([event(1), event(2), event(3, place="ChIJunknown")], fake, ledger)
    text = "\n".join(run.digest())
    assert "fake: create Coworking" in text and "linked 1 existing mirror(s)" in text and "held on fake" in text
    assert go([event(1), event(2), event(3, place="ChIJunknown")], fake, ledger).digest() == []


def test_schedule_only_reports_until_the_trial_ends():
    from evsync import cli

    trial = {"mode": "plan", "apply_after": "2026-11-30T17:00:00-06:00"}
    assert cli.run_mode(trial, epoch("2026-11-30T13:20:00-06:00")) == "plan"
    assert cli.run_mode(trial, epoch("2026-11-30T17:50:00-06:00")) == "apply"
    assert cli.run_mode({"mode": "plan"}, NOW) == "plan"
    assert cli.run_mode({"mode": "apply"}, NOW) == "apply"


# -- text and time ---------------------------------------------------------------------------


def test_instants_and_wall_clock_across_the_start_of_daylight_time():
    before, after = epoch("2027-03-07T17:00:00.000Z"), epoch("2027-03-14T16:00:00.000Z")
    assert canon.wall(before, "America/Chicago") == "2027-03-07T11:00"
    assert canon.wall(after, "America/Chicago") == "2027-03-14T11:00"
    assert epoch("2027-03-07T11:00:00-06:00") == before and epoch("2027-03-14T11:00:00-05:00") == after
    assert canon.iso_z(after) == "2027-03-14T16:00:00.000Z"
    assert canon.pretty(after, "America/Chicago") == "Sun Mar 14, 11:00 AM"


@pytest.mark.parametrize("name,expected", [
    ("Coworking", "Coworking"),
    ("x" * 80, "x" * 80),
    ("The AI Does Not Hate You (a briefing on current events in artificial intelligence, with questions)",
     "The AI Does Not Hate You"),
    ("A very long title that keeps going well past the limit that Meetup puts on the title of an event today",
     "A very long title that keeps going well past the limit that Meetup puts on..."),
])
def test_meetup_title_matches_the_old_mirror_script(name, expected):
    out = canon.meetup_title(name)
    assert out == expected and len(out) <= 80


def test_slug_is_read_from_a_mirror_text():
    assert canon.slug_in("Also on Luma: https://luma.com/lb7av04v\n\nText") == "lb7av04v"
    assert canon.slug_in('<a href="https://lu.ma/abc123x">Luma</a>') == "abc123x"
    assert canon.slug_in("no link here") is None


def test_rich_text_renders_as_markdown_and_as_plain_text():
    doc = {"type": "doc", "content": [
        {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Plan"}]},
        {"type": "paragraph", "content": [
            {"type": "text", "text": "Read "},
            {"type": "text", "text": "the essay", "marks": [{"type": "link", "attrs": {"href": "https://example.org/a_b"}}]},
            {"type": "text", "text": " and bring *notes*.", "marks": [{"type": "bold"}]}]},
        {"type": "bulletList", "content": [
            {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "One"}]}]},
            {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Two"}]}]}]},
        {"type": "paragraph", "content": [{"type": "text", "text": "See https://example.org/x_y for more"}]},
        {"type": "paragraph"},
    ]}
    md = canon.to_markdown(doc)
    assert md == ("## Plan\n\nRead [the essay](https://example.org/a_b) **and bring \\*notes\\*.**\n\n"
                  "- One\n- Two\n\nSee https://example.org/x_y for more")
    assert canon.to_text(doc) == ("Plan\n\nRead the essay (https://example.org/a_b) and bring *notes*.\n\n"
                                  "- One\n- Two\n\nSee https://example.org/x_y for more")
    assert canon.to_markdown(None) == ""


def test_mirror_text_opens_with_the_luma_link():
    ev = event(title="T" * 90)
    text = canon.body(ev, DOC, markdown=False, shown_title=canon.meetup_title(ev.title))
    assert text.split("\n\n") == [f"Also on Luma: https://luma.com/{ev.slug}", "T" * 90, "Bring a laptop."]
    assert canon.body(event(), DOC, markdown=True, venue_note=True).endswith("How to find us: Table sign")
    assert canon.squash("a\n\n b\\*") == "a b*"


# -- the Luma reader -------------------------------------------------------------------------


def entry(n: int, start: str = "2026-12-07T17:00:00.000Z") -> dict:
    return {"guest_count": 2, "event": {
        "api_id": f"evt-{n}", "url": f"slug{n}", "name": " Coworking ", "start_at": start, "end_at": "2026-12-07T21:00:00.000Z",
        "timezone": "America/Chicago", "visibility": "public", "location_type": "offline", "geo_address_visibility": "public",
        "cover_url": None, "geo_address_info": {"place_id": CROWS, "address": "Crows Coffee", "full_address": "304 E 51st St",
                                                "description": "Table sign", "mode": "shown"}}}


def feed(pages: dict):
    calls: list[str] = []

    def fetch(url):
        calls.append(url)
        for key, (status, payload) in pages.items():
            if key in url:
                return status, json.dumps(payload).encode()
        return 404, b"{}"

    return fetch, calls


def test_luma_feed_follows_the_cursor_and_parses_an_entry():
    fetch, calls = feed({"pagination_cursor=c2": (200, {"entries": [entry(2, "2026-12-01T17:00:00.000Z")], "has_more": False}),
                         "get-items": (200, {"entries": [entry(1)], "has_more": True, "next_cursor": "c2"})})
    events = luma.Luma("cal-x", fetch=fetch).future()
    assert [e.api_id for e in events] == ["evt-2", "evt-1"] and len(calls) == 2
    ev = events[1]
    assert (ev.title, ev.slug, ev.minutes, ev.place_id, ev.venue_note, ev.guests) == ("Coworking", "slug1", 240, CROWS, "Table sign", 2)
    assert ev.public and ev.address_shown and not ev.online


@pytest.mark.parametrize("pages", [
    {"get-items": (500, {})},
    {"get-items": (200, {"entries": None})},
    {"get-items": (200, {"entries": [entry(1)], "has_more": True})},
    {"get-items": (200, {"entries": [{"event": {"api_id": "evt-1"}}], "has_more": False})},
])
def test_luma_feed_that_cannot_be_read_in_full_raises(pages):
    fetch, _ = feed(pages)
    with pytest.raises(luma.FeedError):
        luma.Luma("cal-x", fetch=fetch).future()


def test_luma_feed_that_never_ends_raises():
    fetch, calls = feed({"get-items": (200, {"entries": [entry(1)], "has_more": True, "next_cursor": "again"})})
    with pytest.raises(luma.FeedError):
        luma.Luma("cal-x", fetch=fetch, max_pages=3).future()
    assert len(calls) == 3


def test_luma_state_reads_the_cancel_answer_and_nothing_else_as_cancelled():
    answers = {
        "evt-live": (200, {"event": {"api_id": "evt-live"}, "description_mirror": DOC}),
        "evt-gone": (400, {"message": "This event has been deleted.", "code": "event-deleted"}),
        "evt-never": (404, {"message": "Sorry, we could not find what you were looking for.", "code": None}),
        "evt-odd": (400, {"message": "Invalid request.", "code": None}),
        "evt-other": (200, {"event": {"api_id": "evt-someone-else"}}),
    }
    fetch, _ = feed(answers)
    source = luma.Luma("cal-x", fetch=fetch)
    assert [source.state(k)[0] for k in answers] == [luma.LIVE, luma.CANCELLED, luma.MISSING, luma.UNKNOWN, luma.UNKNOWN]


def test_luma_text_that_cannot_be_read_raises_unless_an_older_copy_is_held(tmp_path):
    answers = {"evt-1": (200, {"event": {"api_id": "evt-1"}, "description_mirror": DOC})}
    fetch, _ = feed(answers)
    path = tmp_path / "docs.json"
    source = luma.Luma("cal-x", fetch=fetch, cache_path=path, now=NOW)
    assert source.doc(event()) == DOC
    source.save_cache({"evt-1"})
    answers["evt-1"] = (429, {"message": "rate limit", "code": "api/rate-limit"})
    later = luma.Luma("cal-x", fetch=fetch, cache_path=path, now=NOW + luma.DOC_TTL + 1)
    assert later.doc(event()) == DOC
    with pytest.raises(luma.FeedError):
        luma.Luma("cal-x", fetch=fetch, now=NOW).doc(event())


def test_luma_text_is_read_once_inside_its_cache_time(tmp_path):
    fetch, calls = feed({"evt-1": (200, {"event": {"api_id": "evt-1"}, "description_mirror": DOC})})
    path = tmp_path / "docs.json"
    source = luma.Luma("cal-x", fetch=fetch, cache_path=path, now=NOW)
    assert source.doc(event()) == DOC and source.doc(event()) == DOC and len(calls) == 1
    source.save_cache({"evt-1"})
    later = luma.Luma("cal-x", fetch=fetch, cache_path=path, now=NOW + 3600)
    assert later.doc(event()) == DOC and len(calls) == 1
    stale = luma.Luma("cal-x", fetch=fetch, cache_path=path, now=NOW + luma.DOC_TTL + 1)
    assert stale.doc(event()) == DOC and len(calls) == 2


# -- Meetup ----------------------------------------------------------------------------------


class Cli:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[tuple[list[str], bool]] = []

    def __call__(self, args, anon=False):
        self.calls.append((args, anon))
        code, out, err = self.answers.pop(0)
        return code, out if isinstance(out, str) else json.dumps(out), err


ROW = {"id": "316471813", "title": "Coworking", "start": "2027-03-14T11:00:00-05:00", "end": "2027-03-14T15:00:00-05:00",
       "url": "https://www.meetup.com/g/events/316471813/", "status": "ACTIVE", "going": 3,
       "venue": {"id": "25566301", "name": "Crows Coffee"}}


def test_meetup_list_reads_published_and_drafts_as_remotes():
    draft = dict(ROW, id="9", status="DRAFT", venue={"id": "777"})
    cli = Cli((0, [ROW], ""), (0, [draft], ""))
    remotes = meetup.Meetup({"group": "g"}, VENUES, run=cli).list_remote()
    assert [(r.id, r.status, r.fields["venue"], r.rsvps, r.complete) for r in remotes] == [
        ("316471813", "published", CROWS, 3, False), ("9", "draft", "meetup:777", 3, False)]
    assert remotes[0].fields["start"] == epoch("2027-03-14T16:00:00Z") and remotes[0].fields["minutes"] == 240
    assert cli.calls[1][0] == ["group-events", "g", "--drafts", "--json", "--limit", "500"]


def test_meetup_create_sends_group_wall_clock_duration_and_venue_id():
    ev = event(start=epoch("2027-03-14T16:00:00Z"), end=epoch("2027-03-14T20:00:00Z"))
    made = {"event": {"id": "5", "title": "Coworking", "dateTime": "2027-03-14T11:00:00-05:00", "endTime": "2027-03-14T15:00:00-05:00",
                      "eventUrl": "https://www.meetup.com/g/events/5/", "status": "DRAFT", "venue": {"id": "25566301"}}}
    cli = Cli((0, made, ""))
    ad = meetup.Meetup({"group": "g", "timezone": "America/Chicago"}, VENUES, run=cli)
    want = ad.want(ev, DOC)
    remote = ad.create(ev, want)
    args = cli.calls[0][0]
    assert args[:2] == ["create-event", "g"] and "--publish" not in args
    assert args[args.index("--start") + 1] == "2027-03-14T11:00" and args[args.index("--duration") + 1] == "PT240M"
    assert args[args.index("--venue") + 1] == "25566301" and args[args.index("--how-to-find-us") + 1] == "Table sign"
    assert (remote.status, remote.fields["start"], remote.fields["minutes"], remote.fields["venue"]) == ("draft", ev.start, 240, CROWS)


def test_meetup_update_names_only_the_changed_fields_and_reads_back_without_the_cookie():
    cli = Cli((0, {"event": {}}, ""), (0, [ROW], ""))
    ad = meetup.Meetup({"group": "g"}, VENUES, run=cli)
    remote = Remote("316471813", "published", {})
    ad.update(remote, {"start": epoch("2027-03-14T17:00:00Z"), "venue": PIZZA}, {}, event())
    assert cli.calls[0][0] == ["edit-event", "316471813", "--json", "--start", "2027-03-14T12:00", "--venue", "2954661"]
    assert ad.public_view("316471813") == {"title": "Coworking", "start": epoch("2027-03-14T16:00:00Z")}
    assert cli.calls[1][1] is True


@pytest.mark.parametrize("answer,stop,offline", [
    ((3, "", "meetup: this command needs a Meetup login"), True, False),
    ((1, "", "meetup: HTTP 403: non-JSON response:"), True, False),
    ((1, "", "meetup: HTTP 500: {}"), False, False),
    ((1, "", "meetup: POST https://www.meetup.com/gql2: timed out"), False, True),
    ((1, "", "meetup: POST https://www.meetup.com/gql2: <urlopen error [Errno 8] nodename nor servname provided, or not known>"), False, True),
])
def test_meetup_errors_say_whether_the_lane_must_stop(answer, stop, offline):
    with pytest.raises(LaneError) as err:
        meetup.Meetup({"group": "g"}, VENUES, run=Cli(answer)).list_remote()
    assert (err.value.stop, err.value.offline) == (stop, offline)


def test_meetup_holds_a_venue_with_no_meetup_id():
    venues = {**VENUES, "ChIJcafe": {"name": "Cafe", "address": "1 Main St", "lat": 1, "lng": 2}}
    ad = meetup.Meetup({"group": "g"}, venues)
    assert ad.hold_reason(event()) is None
    assert "meetup_venue_id" in ad.hold_reason(event(place="ChIJcafe"))


def test_meetup_draft_text_cannot_be_read_back_and_is_not_asked_twice():
    cli = Cli((1, [], "meetup: no event with id 9 (deleted, draft, or private)"))
    full = meetup.Meetup({"group": "g"}, VENUES, run=cli).detail(Remote("9", "draft", {"title": "T"}, complete=False))
    assert full.complete and "description" not in full.fields


# -- LessWrong and the EA Forum --------------------------------------------------------------


class Wire:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[tuple[str, dict, dict]] = []

    def __call__(self, url, payload, headers):
        self.calls.append((url, json.loads(payload), headers))
        status, data = self.answers.pop(0) if self.answers else (200, {"data": {}})
        return status, json.dumps(data).encode()


POST = {"_id": "p1", "title": "Coworking", "draft": True, "isEvent": True, "userId": "me", "startTime": "2026-12-07T17:00:00.000Z",
        "endTime": "2026-12-07T21:00:00.000Z", "googleLocation": {"place_id": CROWS, "geometry": {"location": {"lat": 39.03, "lng": -94.58}}},
        "htmlBody": '<p>Also on Luma: <a href="https://luma.com/slug1">https://luma.com/slug1</a></p><p>Bring a laptop.</p>',
        "pageUrl": "https://api.test/events/p1/coworking", "rsvpCounts": {"yes": 2, "maybe": 1, "no": 4}}
ME = (200, {"data": {"currentUser": {"_id": "me", "slug": "me", "displayName": "Me"}}})
LW = {"api": "https://api.test/graphql", "site": "https://site.test", "reads": "selector", "group_id": "g1", "types": ["LW"]}
EAF = {**LW, "reads": "terms", "types": []}


def forum(cfg, *answers, token: str | None = "t" * 30):
    wire = Wire(*answers)
    return forummagnum.Forum("lesswrong", cfg, VENUES, token=token, post=wire), wire


def test_forum_reads_use_each_site_argument_style_and_keep_our_own_events():
    theirs = dict(POST, _id="p2", userId="someone")
    for cfg, mark in ((LW, 'posts(selector: {upcomingEvents: {userId: "me"}}, limit: 200)'),
                      (EAF, 'posts(input: {terms: {view: "upcomingEvents", userId: "me", limit: 200}})')):
        f, wire = forum(cfg, ME, (200, {"data": {"posts": {"results": [POST, theirs]}}}), (200, {"data": {"posts": {"results": []}}}))
        remotes = f.list_remote()
        assert mark in wire.calls[1][1]["query"] and "includeDraftEvents: true" in wire.calls[2][1]["query"]
        assert [(r.id, r.status, r.slug, r.rsvps, r.url) for r in remotes] == [("p1", "draft", "slug1", 3, "https://site.test/events/p1/coworking")]
        assert remotes[0].fields == {"title": "Coworking", "start": epoch(POST["startTime"]), "end": epoch(POST["endTime"]),
                                     "venue": CROWS, "contents": "Also on Luma: https://luma.com/slug1 Bring a laptop."}
        assert all(c[2]["Cookie"] == "loginToken=" + "t" * 30 for c in wire.calls)


def test_forum_create_makes_a_draft_with_a_frozen_map_point_and_no_join_link():
    f, wire = forum(LW, (200, {"data": {"createPost": {"data": {"_id": "p1"}}}}), (200, {"data": {"post": {"result": POST}}}))
    ev = event()
    remote = f.create(ev, f.want(ev, DOC))
    data = wire.calls[0][1]["variables"]["data"]
    assert data["draft"] is True and data["isEvent"] is True and "joinEventLink" not in data
    assert data["googleLocation"]["geometry"]["location"] == {"lat": 39.03, "lng": -94.58}
    assert data["location"] == "Crows Coffee, 304 E 51st St, Kansas City, MO 64112, USA"
    assert (data["website"], data["groupId"], data["types"]) == (ev.url, "g1", ["LW"])
    assert data["contents"]["originalContents"]["type"] == "markdown"
    assert data["contents"]["originalContents"]["data"].startswith(f"Also on Luma: https://luma.com/{ev.slug}\n\nBring a laptop.")
    assert remote.status == "draft"


def test_forum_update_sends_the_changed_keys_only_and_never_an_empty_value():
    f, wire = forum(LW)
    f.update(Remote("p1", "published", {}), {"start": NOW}, {}, event())
    assert wire.calls[0][1]["variables"] == {"selector": {"_id": "p1"}, "data": {"startTime": canon.iso_z(NOW)}}
    f.update(Remote("p1", "published", {}), {"title": "New", "venue": PIZZA}, {}, event())
    assert sorted(wire.calls[1][1]["variables"]["data"]) == ["googleLocation", "location", "title"]
    with pytest.raises(LaneError):
        f.update(Remote("p1", "published", {}), {"title": ""}, {}, event())
    assert len(wire.calls) == 2


def test_forum_publish_and_cancel_never_send_a_published_event_back_to_draft():
    f, wire = forum(LW, (200, {"data": {}}), (200, {"data": {}}),
                    (200, {"data": {"post": {"result": {"title": "Coworking", "htmlBody": "<p>Text</p>"}}}}), (200, {"data": {}}))
    f.publish(Remote("p1", "draft", {}))
    assert wire.calls[0][1]["variables"]["data"] == {"draft": False}
    assert f.cancel(Remote("p1", "draft", {}), "Coworking").startswith("deleted the draft")
    assert wire.calls[1][1]["variables"]["data"] == {"deletedDraft": True}
    assert "marked [Cancelled]" in f.cancel(Remote("p2", "published", {}), "Coworking")
    data = wire.calls[3][1]["variables"]["data"]
    assert data["title"] == "[Cancelled] Coworking" and sorted(data) == ["contents", "title"]
    assert data["contents"]["originalContents"] == {"type": "html", "data": "<p><strong>This event is cancelled.</strong></p><p>Text</p>"}


def test_forum_cancel_twice_changes_nothing_the_second_time():
    f, wire = forum(LW, (200, {"data": {"post": {"result": {"title": "[Cancelled] Coworking", "htmlBody": ""}}}}))
    assert "already" in f.cancel(Remote("p2", "published", {}), "Coworking") and len(wire.calls) == 1


def test_forum_public_view_sends_no_token_and_errors_stop_only_on_a_refusal():
    f, wire = forum(EAF, (200, {"data": {"post": {"result": {"title": "T", "startTime": POST["startTime"], "endTime": None,
                                                             "pageUrl": "https://api.test/events/p1/t"}}}}))
    assert f.public_view("p1") == {"title": "T", "start": epoch(POST["startTime"]), "end": None, "url": "https://site.test/events/p1/t"}
    assert "Cookie" not in wire.calls[0][2] and 'post(input: {selector: {_id: "p1"}})' in wire.calls[0][1]["query"]

    for status, body_, stop in ((403, {"errors": [{"message": "no"}]}, True), (200, {"errors": [{"message": "bad field"}]}, False),
                                (429, {}, False)):
        f, _ = forum(LW, (status, body_))
        with pytest.raises(LaneError) as err:
            f.gql("{ x }")
        assert err.value.stop is stop
    f, _ = forum(LW, (200, {"data": {"currentUser": None}}))
    with pytest.raises(LaneError) as err:
        f.me()
    assert err.value.stop
    with pytest.raises(LaneError):
        forum(LW, token=None)[0].me()


@pytest.mark.parametrize("code", ["app.operation_not_allowed", "app.missing_document"])
def test_forum_read_of_a_draft_by_a_stranger_or_of_a_missing_post_is_nothing_not_an_error(code):
    f, _ = forum(LW, (200, {"errors": [{"message": code}]}), (200, {"errors": [{"message": code}]}))
    assert f.public_view("p1") is None and f.fetch("p1") is None
    f, _ = forum(LW, (200, {"errors": [{"message": "Internal server error"}]}))
    with pytest.raises(LaneError):
        f.fetch("p1")


def test_forum_token_is_read_from_a_cookie_jar_for_the_right_site_only(tmp_path, monkeypatch):
    jar = "\n".join([
        "# Netscape HTTP Cookie File",
        ".lesswrong.com\tTRUE\t/\tTRUE\t0\tclientId\tabc",
        "#HttpOnly_www.lesswrong.com\tFALSE\t/\tTRUE\t0\tloginToken\t" + "L" * 43,
        "forum.effectivealtruism.org\tFALSE\t/\tTRUE\t0\tloginToken\t" + "E" * 43,
    ])
    assert forummagnum.token_from_jar(jar, "www.lesswrong.com") == "L" * 43
    assert forummagnum.token_from_jar(jar, "forum.effectivealtruism.org") == "E" * 43
    assert forummagnum.token_from_jar(jar, "alignmentforum.org") is None
    monkeypatch.setattr(forummagnum, "SECRETS", tmp_path)
    path = forummagnum.save_token("lesswrong", "L" * 43)
    assert oct(path.stat().st_mode & 0o777) == "0o600" and forummagnum.load_token("lesswrong") == "L" * 43
    with pytest.raises(LaneError):
        forummagnum.save_token("lesswrong", "not a token")


def test_graphql_literal_and_html_text():
    assert forummagnum.literal({"view": "drafts", "userId": 'a"b', "on": True, "n": [1, 2]}) == \
        '{view: "drafts", userId: "a\\"b", on: true, n: [1, 2]}'
    assert forummagnum.html_text("<p>A &amp; B</p><ul><li>one</li><li>two</li></ul>") == "A & B one two"


# -- Facebook --------------------------------------------------------------------------------

FB = {"oneoff_lead_days": 60, "writes_per_day": 1, "hours": [10, 19], "timezone": "America/Chicago",
      "page_name": "The Page", "calendar_slug": "thecalendar"}
FBV = {**VENUES, CROWS: {**VENUES[CROWS], "facebook_place": "Crows Coffee - South Plaza"}}


def fb(ledger=None, **over):
    lane = facebook.Facebook({**FB, **over}, FBV)
    lane.ledger = ledger
    lane.clock = lambda: NOW
    return lane


def sundays(n: int, first: str = "2027-02-28T17:00:00Z", skip: tuple[int, ...] = ()) -> list[Event]:
    """n Sundays at 11:00 Kansas City time, across the start of daylight time on 2027-03-14."""
    out = []
    for k in range(n):
        if k in skip:
            continue
        local = canon.wall(epoch(first) + k * 7 * DAY, "America/Chicago")[:10]
        start = epoch(f"{local}T11:00:00-06:00") if local < "2027-03-14" else epoch(f"{local}T11:00:00-05:00")
        out.append(event(100 + k, title="Life Debugging Over Coffee", start=start, end=start + 7200))
    return out


def test_facebook_shows_a_weekly_series_as_one_event_and_a_single_event_as_itself():
    talk, far = event(20, title="A talk", days=30), event(21, title="Solstice", days=90)
    lane = fb()
    shaped = lane.shape([*sundays(5), talk, far, event(22, title="Hidden", public=False)], NOW)
    assert [e.api_id for e in shaped] == ["evt-20", "evt-21", "series:life debugging over coffee"]
    series = shaped[-1]
    assert (series.slug, series.url, series.doc_id, len(series.dates)) == ("thecalendar", "https://luma.com/thecalendar", "evt-100", 5)
    assert lane.due(shaped, NOW) == {"evt-20", "series:life debugging over coffee"}
    assert lane.hold_reason(series) is None and facebook.weekly(list(series.dates), "America/Chicago")
    want = lane.want(series, DOC)
    assert len(want["when"]) == 5 and want["description"].startswith("Also on Luma: https://luma.com/thecalendar\n\n")
    assert lane.show("when", want["when"], series) == "5 dates, Feb 28, 2027 to Mar 28, 2027"
    assert lane.fields(series, want) == {
        "page_name": "The Page", "title": "Life Debugging Over Coffee", "details": want["description"],
        "start_date": "Feb 28, 2027", "start_time": "11:00 AM", "end_time": "1:00 PM",
        "place": "Crows Coffee - South Plaza", "street": "304 E 51st St", "until_date": "Mar 28, 2027"}
    single = lane.fields(talk, lane.want(talk, DOC))
    assert "until_date" not in single and single["end_date"] == single["start_date"]


def test_facebook_holds_what_its_form_cannot_take():
    lane = fb()
    gap = lane.shape(sundays(5, skip=(2,)), NOW)[0]
    assert "not one unbroken weekly chain" in lane.hold_reason(gap)
    mixed = sundays(4)
    mixed[1] = event(101, title="Life Debugging Over Coffee", start=mixed[1].start, end=mixed[1].end, place=PIZZA)
    assert "more than one venue" in facebook.Facebook(FB, FBV).shape(mixed, NOW)[0].venue_label
    assert "facebook_place" in lane.hold_reason(event(place=PIZZA))
    assert "quarter hour" in lane.hold_reason(event(start=NOW + DAY + 420, end=NOW + DAY + 4020))
    assert "time zone" in lane.hold_reason(event(timezone="America/Denver"))
    assert lane.hold_reason(event()) is None


def test_facebook_series_that_only_got_older_is_not_a_change(ledger):
    lane, dates = fb(ledger), sundays(5)
    series = lane.shape(dates, NOW)[0]
    want = lane.want(series, DOC)
    ledger.put(series, "facebook", state="published", remote_id="900", url="https://www.facebook.com/events/900/", sent=dict(want), seen=dict(want))
    later = dates[1].start - 3600  # the first date has passed
    lane.clock = lambda: later
    older = lane.shape(dates[1:], later)[0]
    assert older.api_id == series.api_id and lane.want(older, DOC)["when"] == lane.list_remote()[0].fields["when"]
    last = lane.shape(dates[4:], dates[4].start - 3600)
    assert [e.api_id for e in last] == [series.api_id]  # a known series stays a series down to its last date
    longer = lane.shape([*dates[1:], *sundays(1, first="2027-04-04T16:00:00Z")], later)[0]
    assert lane.want(longer, DOC)["when"] != lane.list_remote()[0].fields["when"]


def test_engine_makes_one_facebook_event_for_a_series_and_reports_a_new_date_as_a_step_for_a_person(ledger, monkeypatch):
    posted = []

    class Lane(facebook.Facebook):
        def ready(self):
            return True

        def post(self, ev, want, *, submit):
            posted.append((ev.api_id, len(want["when"]), submit))
            return Remote(id="900", status="published", fields=dict(want), url="https://www.facebook.com/events/900/")

        def edit(self, remote, changes, want, ev, *, submit):
            raise ByHand("the edit form has no save button")

    noon = epoch("2026-12-01T12:30:00-06:00")
    lane = Lane(FB, FBV)
    lane.clock = lambda: noon
    dates = sundays(4)
    first = go(dates, lane, ledger, now=noon)
    assert posted == [("series:life debugging over coffee", 4, True)] and kinds(first) == ["create"]
    assert ledger.link("series:life debugging over coffee", "facebook")["state"] == "published"
    assert go(dates, lane, ledger, now=noon + 3600).actions == [] and len(posted) == 1
    lane.clock = lambda: noon + DAY
    more = go([*dates, *sundays(1, first="2027-03-28T16:00:00Z")], lane, ledger, now=noon + DAY)
    assert more.actions[0].outcome == BY_HAND and "5 dates" in more.notes[0] and len(posted) == 1
    over = go([event(9)], lane, ledger, now=noon + 2 * DAY)
    assert any("has no date left on Luma" in n for n in over.notes) and "cancel" not in kinds(over)


def test_facebook_waits_on_the_vpn_and_outside_the_hours(tmp_path, monkeypatch):
    lane, ledger = fb(), Ledger.load(tmp_path / "l.json")
    at = lambda hhmm: epoch(f"2026-12-01T{hhmm}:00-06:00")  # noqa: E731
    monkeypatch.setattr(facebook, "vpn_off", lambda: True)
    assert lane.pace(ledger, at("12:30")) == {"create": 1, "urgent": 1}
    assert lane.pace(ledger, at("08:00")) == {"create": 0, "urgent": 0}
    assert lane.pace(ledger, at("21:00")) == {"create": 0, "urgent": 0}
    lane.spent(ledger, at("12:30"), "create")
    assert lane.pace(ledger, at("17:50")) == {"create": 0, "urgent": 1}
    assert lane.pace(ledger, epoch("2026-12-02T12:30:00-06:00")) == {"create": 1, "urgent": 1}
    monkeypatch.setattr(facebook, "vpn_off", lambda: False)
    assert lane.pace(ledger, epoch("2026-12-02T12:30:00-06:00")) == {"create": 0, "urgent": 0}
    with pytest.raises(LaneError) as err:
        lane.post(event(), lane.want(event(), DOC), submit=True)
    assert err.value.offline and not err.value.stop


def test_submit_with_an_unknown_result_holds_the_link_and_stops_the_lane(ledger):
    from evsync.reconcile import Unsure

    class Lost(Fake):
        drafts = False

        def create(self, ev, want):
            self.calls.append(("create", ev.api_id))
            raise Unsure("no event page came up")

    fake, ev = Lost(), event()
    run = go([ev], fake, ledger)
    assert run.actions[0].outcome == "failed" and ledger.link(ev.api_id, "fake")["state"] == "held"
    assert ledger.lane("fake")["state"] == "stopped"
    ledger.lane("fake").update(state="ok", fails=0)
    again = go([ev], fake, ledger)
    assert fake.calls == [("create", ev.api_id)] and "no event page came up" in again.held_lines()[0]


class Page:
    def __init__(self, url="https://www.facebook.com/", text="Home", form=None):
        self.url, self.text, self.form = url, text, form

    def evaluate(self, script, *args):
        return self.form if "dialogs" in script else self.text


def test_filled_form_is_checked_field_by_field_before_any_submit():
    f = {"page_name": "The Page", "title": "Coworking", "details": "Also on Luma: x\n\nText", "start_date": "Dec 6, 2026",
         "start_time": "11:00 AM", "end_time": "1:00 PM", "until_date": "Dec 26, 2027", "place": "Crows Coffee - South Plaza",
         "street": "304 E 51st St"}
    good = {"Event name": "Coworking", "Start date": "Dec 6, 2026", "Start time": "11:00 AM", "End time": "1:00 PM",
            "End date": "Dec 26, 2027", "Add location": "Crows Coffee - South Plaza", "What are the details?": "Also on Luma: x\n\nText",
            "submit_ready": True, "labels": ["Start date, Selected: Dec 6, 2026", "End date, Selected: Dec 26, 2027",
                                             "The Page, Host - Your profile, select event host"]}
    assert facebook.form_problems(Page(form=good), f) == []
    assert facebook.form_problems(Page(form=None), f) == ["the event form is not open"]
    for key, value, word in (("Start time", "11:15 AM", "Start time"), ("End date", "Dec 13, 2026", "End date"),
                             ("Add location", "Crows Coffee - Waldo", "Add location"), ("What are the details?", "other", "details"),
                             ("submit_ready", False, "not active")):
        assert any(word in p for p in facebook.form_problems(Page(form={**good, key: value}), f))
    wrong_host = {**good, "labels": [x for x in good["labels"] if "Host" not in x] + ["Somebody, Host - Your profile, select event host"]}
    assert any("Host" in p for p in facebook.form_problems(Page(form=wrong_host), f))
    assert facebook.clock(epoch("2027-07-04T18:15:00Z"), "America/Chicago") == "1:15 PM"
    assert facebook.day(epoch("2027-07-04T18:15:00Z"), "America/Chicago") == "Jul 4, 2027"


@pytest.mark.parametrize("phrase", facebook.WALL_TEXT)
def test_facebook_stops_on_each_wall_phrase(phrase):
    assert phrase in facebook.trip(Page(text=f"Something. {phrase.upper()}. More."))


@pytest.mark.parametrize("path", facebook.WALL_URL)
def test_facebook_stops_on_each_wall_address(path):
    assert facebook.trip(Page(url=f"https://www.facebook.com{path}/?next=x")) is not None


def test_facebook_ordinary_page_does_not_stop_and_the_ledger_is_its_only_memory(tmp_path):
    assert facebook.trip(Page(text="Kansas City Effective Altruism. Events. Create new event.")) is None
    ledger = Ledger.load(tmp_path / "l.json")
    lane, ev = fb(ledger), event()
    ledger.put(ev, "facebook", state="published", remote_id="123", url="https://www.facebook.com/events/123",
               seen={"when": [[ev.start, ev.end]]})
    ledger.put(event(2), "facebook", state="cancelled", remote_id="456")
    assert [(r.id, r.fields) for r in lane.list_remote()] == [("123", {"when": [[ev.start, ev.end]]})]
    lane.ready = lambda: False  # with the VPN on the browser stays closed: a wait, not a fault
    with pytest.raises(LaneError) as away:
        lane.cancel(lane.list_remote()[0], "Coworking")
    assert away.value.offline and not isinstance(away.value, ByHand)


class Host(facebook.Facebook):
    """The Facebook lane with the browser steps replaced by a record of the calls."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.calls: list[tuple] = []

    def ready(self):
        return True

    def post(self, ev, want, *, submit):
        return Remote(id="900", status="published", fields=dict(want), url="https://www.facebook.com/events/900/")

    def remove(self, remote, title, *, submit):
        self.calls.append(("cancel", remote.id, submit))
        return "cancelled on the Page"

    def edit(self, remote, changes, want, ev, *, submit):
        self.calls.append(("edit", remote.id, sorted(changes), submit))
        for _, _, _, link in self.ledger.links(self.name):
            if str(link.get("remote_id")) == remote.id:
                link.setdefault("seen", {}).update({k: want[k] for k in changes})
        return "saved on the Page"


def _series_on_facebook(ledger, noon):
    lane = Host(FB, FBV)
    lane.clock = lambda: noon
    dates = sundays(4)
    go(dates, lane, ledger, now=noon)
    for ev in dates:  # the dates' own records, as the other lanes leave them in the ledger
        ledger.put(ev, "meetup", state="cancelled", remote_id=f"m-{ev.api_id}")
    return lane, dates


def test_facebook_series_mirror_is_cancelled_when_luma_deleted_every_date_ahead(ledger):
    noon = epoch("2026-12-01T12:30:00-06:00")
    lane, dates = _series_on_facebook(ledger, noon)
    later = noon + DAY
    lane.clock = lambda: later
    run = go([event(9)], lane, ledger, now=later, states={e.api_id: luma.CANCELLED for e in dates})
    assert lane.calls == [("cancel", "900", True)] and "cancel" in kinds(run)
    assert ledger.link("series:life debugging over coffee", "facebook")["state"] == "cancelled"


def test_facebook_series_mirror_stays_when_one_date_has_no_cancel_answer(ledger):
    noon = epoch("2026-12-01T12:30:00-06:00")
    lane, dates = _series_on_facebook(ledger, noon)
    later = noon + DAY
    lane.clock = lambda: later
    states = {e.api_id: luma.CANCELLED for e in dates[:-1]}  # the last date: no answer from Luma
    run = go([event(9)], lane, ledger, now=later, states=states)
    assert lane.calls == [] and any("has no date left on Luma" in n for n in run.notes)
    assert ledger.link("series:life debugging over coffee", "facebook")["state"] == "published"


def test_facebook_time_change_on_luma_goes_to_the_edit_form(ledger):
    noon = epoch("2026-12-01T12:30:00-06:00")
    lane, dates = _series_on_facebook(ledger, noon)
    later = noon + DAY
    lane.clock = lambda: later
    moved = [event(int(e.api_id.split("-")[1]), title=e.title, start=e.start + 3600, end=e.end + 3600) for e in dates]
    run = go(moved, lane, ledger, now=later)
    assert lane.calls == [("edit", "900", ["when"], True)] and kinds(run) == ["update"]
    assert run.actions[0].outcome != BY_HAND


def test_edit_check_looks_only_at_the_changed_parts():
    f = {"page_name": "The Page", "title": "Coworking", "details": "x", "start_date": "Dec 6, 2026",
         "start_time": "12:00 PM", "end_time": "2:00 PM", "until_date": "Dec 26, 2027", "place": "Crows Coffee - South Plaza",
         "street": "304 E 51st St"}
    form = {"Event name": "Old name", "Start date": "Dec 6, 2026", "Start time": "12:00 PM", "End time": "2:00 PM",
            "End date": "Dec 26, 2027", "Add location": "Somewhere else", "What are the details?": "old",
            "submit_ready": True, "labels": ["Start date, Selected: Dec 6, 2026", "End date, Selected: Dec 26, 2027",
                                             "The Page, Host - Your profile, select event host"]}
    assert facebook.form_problems(Page(form=form), f, "Update event", only={"when"}) == []
    assert any("Add location" in p for p in facebook.form_problems(Page(form=form), f, "Update event", only={"when", "venue"}))
    assert any('"Update event" is not active' in p
               for p in facebook.form_problems(Page(form={**form, "submit_ready": False}), f, "Update event", only={"when"}))
