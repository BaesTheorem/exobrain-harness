"""Plan and apply: bring each mirror to what Luma says.

INVARIANTS:
- ``plan`` and ``apply`` are one code path. Plan runs it on a copy of the ledger with every
  platform write replaced by its expected result, so what plan prints is what apply does.
- A feed error (luma.FeedError) stops the run before any write. So does an empty feed while
  the ledger holds mirrors of future events. Neither may be read as "all cancelled".
- Time and venue: Luma wins on every mirror. Title and text: a hand edit on the mirror stays.
  The run reports it one time and stops comparing that field until Luma changes it again.
- A mirror that left its platform is marked ``gone`` and is never created again.
- A cancel needs Luma's ``event-deleted`` answer for that api_id, and one run does at most
  ``max_cancels_per_run`` of them. An event that is only absent from the feed is reported.
- A new mirror starts as a draft where the platform has drafts. It is published only after
  the platform shows the same start, length and venue that Luma has.
- A platform error stops that target for the rest of the run. An error two runs in a row, or
  one error that names a block or a checkpoint, stops the lane until ``eventsync probe``.
  A network failure (no DNS, no route, a timeout) is not the platform's answer: the lane is
  "down" for that run and never stops for it, because the next run finds out by itself.
- A group announcement goes out at most one time per mirror, only for a published mirror
  whose event starts within the target's ``announce_days``, and at most once per
  ``announce_gap_minutes`` (default 15) on a lane. The platform does not say whether an event
  was announced, so the ledger's ``announced`` stamp is the only record. A refusal is
  recorded on the link and reported one time, and that mirror is not tried again.
- Order inside a run: first the mirrors that exist (corrections), then the cancels, then the
  new mirrors. A lane with a daily pace thus spends its write on a correction before a create.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from evsync import luma as luma_mod
from evsync.canon import Event, epoch, iso_z, pretty, series_key, squash
from evsync.ledger import LIVE_STATES, Ledger

SKIP = "(skip)"
AMBIGUOUS = "(ambiguous)"
OFFLINE_GRACE = 12 * 3600  # seconds a lane can stay unreachable before a run reports it (approximately 3 runs)
PLANNED, DONE, FAILED, BY_HAND = "planned", "done", "failed", "by hand"


class LaneError(Exception):
    """A platform could not be read or written. ``stop`` means: do not try again unasked.
    ``offline`` means: the request did not reach the platform at all."""

    def __init__(self, message: str, *, stop: bool = False, offline: bool = False):
        super().__init__(message)
        self.stop = stop
        self.offline = offline


class Unsure(LaneError):
    """A submit went out and its result is not known. The link is held, so that no later run
    makes the same mirror a second time, and the lane stops until a person has looked."""

    def __init__(self, message: str):
        super().__init__(message, stop=True)


class ByHand(LaneError):
    """A step that this tool cannot do on that platform yet. A person does it. The lane is
    not at fault, so it keeps running."""


@dataclass
class Remote:
    """One event on a mirror platform, with its fields in the same form as ``Adapter.want``."""

    id: str
    status: str  # "draft" or "published"
    fields: dict[str, Any]
    url: str | None = None
    rsvps: int | None = None
    slug: str | None = None  # the Luma slug in its text, when the listing carries the text
    complete: bool = True  # False when the listing lacks the text fields; see Adapter.detail


@dataclass
class Action:
    kind: str
    target: str
    title: str
    when: str
    detail: str = ""
    outcome: str = PLANNED
    error: str = ""

    def line(self) -> str:
        text = f"{self.target}: {self.kind} {self.title} ({self.when})"
        if self.detail:
            text += f": {self.detail}"
        if self.outcome == FAILED:
            text += f" FAILED: {self.error}"
        if self.outcome == BY_HAND:
            text += f" BY HAND: {self.error}"
        return text


class Adapter:
    """What the engine needs from a platform. ``loud`` fields are the ones where Luma always
    wins (time, venue). ``quiet`` fields are the ones where a hand edit on the mirror stays."""

    name = ""
    label = ""
    loud: tuple[str, ...] = ()
    quiet: tuple[str, ...] = ()
    text: tuple[str, ...] = ("description", "contents")  # the fields made from Luma's rich text
    drafts = True  # False: create makes the event public in one step
    announces = False  # True: the platform can announce a published event to its group
    attends = False  # True: the platform can RSVP the owner as going (config "attend": true turns it on)
    ledger: Ledger | None = None  # set by Run, for a platform whose only memory is the ledger

    def __init__(self, cfg: dict[str, Any], venues: dict[str, dict[str, Any]]):
        self.cfg = cfg
        self.venues = venues

    def hold_reason(self, ev: Event) -> str | None:
        return None

    def shape(self, events: list[Event], now: int) -> list[Event]:
        """The events as this platform holds them. A platform that shows a weekly series as
        one event gives back one Event for the series (see canon.Event.dates)."""
        return events

    def due(self, events: list[Event], now: int) -> set[str]:
        """Events close enough to post. "early" in the target's config (Luma slugs or api ids)
        names events the owner wants posted now, whatever "lead_days" says."""
        lead = self.cfg.get("lead_days")
        early = set(self.cfg.get("early") or ())
        return {e.api_id for e in events
                if lead is None or e.start - now <= lead * 86400 or e.slug in early or e.api_id in early}

    def pace(self, ledger: Ledger, now: int) -> dict[str, int] | None:
        """Writes this run may make, as {"create": n, "urgent": n}. None means no limit.
        "urgent" is a correction or a cancel."""
        return None

    def spent(self, ledger: Ledger, now: int, kind: str = "create") -> None:
        """Called after each write, for a platform that has a daily pace."""

    def show(self, field: str, value: Any, ev: Event) -> str:
        if field in ("start", "end") and isinstance(value, int):
            return pretty(value, ev.timezone)
        if field == "minutes":
            return f"{value} min"
        if field == "venue":
            return str((self.venues.get(value) or {}).get("name") or value)
        return str(value)

    def want(self, ev: Event, doc: dict[str, Any] | None) -> dict[str, Any]:
        raise NotImplementedError

    def list_remote(self) -> list[Remote]:
        raise NotImplementedError

    def detail(self, remote: Remote) -> Remote:
        return remote

    def fetch(self, remote_id: str) -> Remote | None:
        raise NotImplementedError

    def create(self, ev: Event, want: dict[str, Any]) -> Remote:
        raise NotImplementedError

    def update(self, remote: Remote, changes: dict[str, Any], want: dict[str, Any], ev: Event) -> None:
        raise NotImplementedError

    def publish(self, remote: Remote) -> None:
        raise NotImplementedError

    def cancel(self, remote: Remote, title: str) -> str:
        raise NotImplementedError

    def public_view(self, remote_id: str) -> dict[str, Any] | None:
        """What a logged-out visitor sees, read by a path that did not do the write."""
        raise NotImplementedError

    def announce(self, remote: Remote) -> None:
        """Send the group announcement of a published event. ByHand = the platform refused it."""
        raise NotImplementedError

    def attend(self, remote: Remote) -> bool:
        """RSVP the owner as going. False = the platform asks to try later (a rate limit)."""
        raise NotImplementedError


class Run:
    def __init__(self, *, cfg: dict[str, Any], venues: dict[str, dict[str, Any]], ledger: Ledger,
                 adapters: list[Adapter], source: luma_mod.Luma, now: int, apply: bool = False,
                 adopt_only: bool = False):
        self.cfg = cfg
        self.venues = venues
        self.apply = apply
        self.ledger = ledger if apply else ledger.clone()
        self.adapters = adapters
        self.source = source
        self.now = now
        self.adopt_only = adopt_only
        self.actions: list[Action] = []
        self.notes: list[str] = []  # new this run: these go in the digest
        self.held: dict[tuple[str, str, str], list[str]] = {}  # (title, when, reason) -> targets
        self.waiting: dict[str, int] = {}
        self.attend_later: set[str] = set()  # lanes whose RSVPs wait for the next run
        self.index: dict[str, dict[str, Remote]] = {}
        self.shaped: dict[str, list[Event]] = {}
        self.free: dict[str, list[Remote]] = {}
        self.due: dict[str, set[str]] = {}
        self.failed: set[str] = set()
        self.pub_left: dict[str, int | None] = {}
        self.write_left: dict[str, dict[str, int] | None] = {}
        for ad in adapters:
            ad.ledger = self.ledger
        self.cancels_left = int(cfg.get("max_cancels_per_run", 2))
        self.aborted: str | None = None
        self.offline = False  # the abort came from a request that did not reach Luma
        self.unread: set[str] = set()  # events whose text Luma did not give in this run
        self.events: list[Event] = []
        self._new_holds: set[tuple[str, str, str]] = set()

    # -- the run -------------------------------------------------------------------------------

    def go(self) -> Run:
        try:
            self.events = self.source.future()
        except luma_mod.FeedError as e:
            return self._abort(f"Luma could not be read, so nothing was changed: {e}", offline=e.offline)
        horizon = iso_z(self.now)
        mirrored_ahead = any(link.get("state") in LIVE_STATES and rec.get("start", "") > horizon
                             for _, rec, _, link in self.ledger.links())
        if not self.events and mirrored_ahead:
            return self._abort("the Luma feed is empty while mirrors of future events exist, so nothing was changed")
        self._lane_ok("luma")
        known = {e.api_id for e in self.events}
        for ad in self.adapters:
            self.shaped[ad.name] = ad.shape(self.events, self.now)
            known.update(e.api_id for e in self.shaped[ad.name])
            for ev in self.shaped[ad.name]:
                if ev.api_id in self.ledger.data["events"]:
                    self.ledger.record(ev)
        opened = [ad for ad in self.adapters if self._open(ad)]
        for ad in opened:
            self._sweep(ad, new=False)
        if not self.adopt_only:
            self._missing(known)
        for ad in opened:
            self._sweep(ad, new=True)
        self._held_notes()
        if self.apply:
            self.source.save_cache({e.api_id for e in self.events})
        self._save()
        return self

    def _abort(self, why: str, *, offline: bool = False) -> Run:
        self.aborted = why
        self.offline = offline
        self._lane_failed("luma", LaneError(why, offline=offline), may_stop=False)
        self._save()
        return self

    def _open(self, ad: Adapter) -> bool:
        """Read what the platform holds. False when the lane is stopped or cannot be read."""
        lane = self.ledger.lane(ad.name)
        if lane.get("state") == "stopped":
            self.held.setdefault((f"the {ad.label} lane", "all events",
                                  f"stopped after: {lane.get('error')}. Check it, then run `eventsync probe {ad.name}`"),
                                 []).append(ad.name)
            return False
        try:
            remotes = ad.list_remote()
        except LaneError as e:
            self._lane_failed(ad.name, e)
            return False
        self._lane_ok(ad.name)
        self.index[ad.name] = {r.id: r for r in remotes}
        linked = {link.get("remote_id") for _, _, _, link in self.ledger.links(ad.name)}
        self.free[ad.name] = [r for r in remotes if r.id not in linked]
        self.due[ad.name] = ad.due(self.shaped[ad.name], self.now)
        self.pub_left[ad.name] = ad.cfg.get("max_publishes_per_run")
        self.write_left[ad.name] = ad.pace(self.ledger, self.now)
        return True

    def _sweep(self, ad: Adapter, *, new: bool) -> None:
        """One pass over the events: the ones that have a mirror here, or the ones that do not."""
        if ad.name in self.failed:
            return
        for ev in self.shaped[ad.name]:
            link = self.ledger.link(ev.api_id, ad.name)
            if (link is None or link.get("state") == "creating") != new:
                continue
            try:
                self._pair(ev, ad, self.index[ad.name], self.free[ad.name], self.due[ad.name])
            except LaneError as e:
                self._lane_failed(ad.name, e)
                self.failed.add(ad.name)
                return
            finally:
                self._save()

    def _pair(self, ev: Event, ad: Adapter, index: dict[str, Remote], free: list[Remote], due: set[str]) -> None:
        link = self.ledger.link(ev.api_id, ad.name)
        state = (link or {}).get("state")
        if state in ("gone", "cancelled", "past"):
            return
        if link is not None and state == "held":
            where = link.get("url") or link.get("remote_id") or "look on the platform"
            why = link.get("note") or f"its new mirror on {ad.label} did not match Luma"
            self._hold(ev, ad, f"{why} ({where}); correct or delete the mirror, then run "
                               f"`eventsync release {ev.api_id} {ad.name}`, or tie it with `eventsync link`", note=False)
            return
        reason = self._hold_reason(ev, ad)
        if reason:
            if reason != SKIP:
                self._hold(ev, ad, reason + (" (its mirror still shows the old details)" if state in LIVE_STATES else ""))
            return
        if link is None or state == "creating":
            if ev.api_id not in due:
                return
            found = self._match(ev, ad, free)
            if found == AMBIGUOUS:
                self._hold(ev, ad, f"more than one event on {ad.label} matches it; "
                                   f"link one with `eventsync link {ev.slug} {ad.name} ID`")
                return
            want = self._want(ev, ad)
            if isinstance(found, Remote):
                remote = self._adopt(ev, ad, found, want)
                free.remove(found)
            elif self.adopt_only or ev.api_id in self.unread:
                return  # no new mirror without its text; the next run reads Luma again
            else:
                made = self._create(ev, ad, want)
                if made is None:
                    return
                remote = made
                index[remote.id] = remote
            link = self.ledger.link(ev.api_id, ad.name)
        else:
            remote_id = str(link.get("remote_id"))
            known = index.get(remote_id) or ad.fetch(remote_id)
            if known is None:
                link["state"] = "gone"
                if self.ledger.once(f"gone:{ad.name}:{ev.api_id}", self.now):
                    self.notes.append(f"{ad.label}: the mirror of {ev.title} ({ev.when}) is no longer there. "
                                      "It is not created again.")
                return
            remote = known
            want = self._want(ev, ad)
        if link is not None and not self.adopt_only:
            self._converge(ev, ad, link, remote, want)

    def _want(self, ev: Event, ad: Adapter) -> dict[str, Any]:
        """What the mirror must show. When Luma does not give the event's text in this run, the
        text fields are left out, so nothing compares them and no mirror's text is written."""
        try:
            return ad.want(ev, self.source.doc(ev))
        except luma_mod.FeedError:
            self.unread.add(ev.api_id)
            return {k: v for k, v in ad.want(ev, None).items() if k not in ad.text}

    def _hold_reason(self, ev: Event, ad: Adapter) -> str | None:
        if ev.slug in self.cfg.get("skip_slugs", {}) or not ev.public:
            return SKIP
        if ev.online:
            return "online events are not mirrored yet"
        if not ev.address_shown:
            return "Luma hides its address"
        if not ev.place_id or ev.place_id not in self.venues:
            return f"its venue ({ev.venue_label or 'none'}) is not in venues.json"
        return ad.hold_reason(ev)

    def _hold(self, ev: Event, ad: Adapter, reason: str, note: bool = True) -> None:
        self.held.setdefault((ev.title, ev.when, reason), []).append(ad.name)
        if note and not self.adopt_only and self.ledger.once(f"hold:{ev.api_id}:{reason}", self.now):
            self._new_holds.add((ev.title, ev.when, reason))

    def _held_notes(self) -> None:
        for key in sorted(self._new_holds):
            title, when, reason = key
            self.notes.append(f"held on {', '.join(self.held[key])}: {title} ({when}): {reason}")

    def _match(self, ev: Event, ad: Adapter, free: list[Remote]) -> Remote | str | None:
        """The one event already on the platform that is this Luma event, if there is one."""
        title = squash(ad.want(ev, None).get("title") or ev.title).casefold()

        def same_title(r: Remote) -> bool:
            return squash(r.fields.get("title") or "").casefold() == title

        for r in free:
            if not r.complete and r.slug is None and (same_title(r) or r.fields.get("start") == ev.start):
                full = ad.detail(r)
                r.slug, r.complete = full.slug, True
                r.fields.update(full.fields)
        by_slug = [r for r in free if r.slug == ev.slug]
        if by_slug:
            return by_slug[0] if len(by_slug) == 1 else AMBIGUOUS
        twins = [r for r in free if r.slug is None and same_title(r) and r.fields.get("start") == ev.start]
        if twins:
            return twins[0] if len(twins) == 1 else AMBIGUOUS
        return None

    # -- the steps -----------------------------------------------------------------------------

    def _act(self, kind: str, ad: Adapter, title: str, when: str, detail: str = "") -> Action:
        act = Action(kind, ad.name, title, when, detail)
        self.actions.append(act)
        return act

    def _done(self, act: Action, **extra: Any) -> None:
        if self.apply:
            act.outcome = DONE
            self.ledger.log(at=iso_z(self.now), kind=act.kind, target=act.target, title=act.title,
                            when=act.when, detail=act.detail, **extra)

    def _budget(self, ad: Adapter, *, publish: bool = False, urgent: bool = False) -> bool:
        pace, pubs = self.write_left.get(ad.name), self.pub_left.get(ad.name)
        kind = "urgent" if urgent else "create"
        if (pace is not None and pace.get(kind, 0) <= 0) or (publish and pubs is not None and pubs <= 0):
            self.waiting[ad.name] = self.waiting.get(ad.name, 0) + 1
            return False
        return True

    def _spend(self, ad: Adapter, *, urgent: bool = False) -> None:
        pace = self.write_left.get(ad.name)
        kind = "urgent" if urgent else "create"
        if pace is not None:
            pace[kind] = pace.get(kind, 0) - 1
        if self.apply:
            ad.spent(self.ledger, self.now, kind)

    def _adopt(self, ev: Event, ad: Adapter, found: Remote, want: dict[str, Any]) -> Remote:
        full = found if found.complete else ad.detail(found)
        self.ledger.put(ev, ad.name, state=full.status, remote_id=full.id, url=full.url, sent=dict(want),
                        seen=dict(full.fields), rsvps=full.rsvps, adopted=iso_z(self.now))
        act = self._act("adopt", ad, ev.title, ev.when, f"the existing event {full.url or full.id}")
        self._done(act, remote_id=full.id)
        return full

    def _create(self, ev: Event, ad: Adapter, want: dict[str, Any]) -> Remote | None:
        if not self._budget(ad, publish=True):
            return None
        act = self._act("create", ad, ev.title, ev.when, "as a draft" if ad.drafts else "")
        self.ledger.put(ev, ad.name, state="creating")
        self._save()
        if self.apply:
            try:
                remote = ad.create(ev, want)
            except Unsure as e:
                self.ledger.put(ev, ad.name, state="held", note=str(e)[:300])
                act.outcome, act.error = FAILED, str(e)
                raise
            except LaneError as e:
                act.outcome, act.error = FAILED, str(e)
                raise
        else:
            remote = Remote(id="(new)", status="draft" if ad.drafts else "published", fields=dict(want))
        self._spend(ad)
        link = self.ledger.put(ev, ad.name, state=remote.status, remote_id=remote.id, url=remote.url,
                               sent=dict(want), seen=dict(remote.fields), rsvps=remote.rsvps,
                               created=iso_z(self.now))
        self._done(act, remote_id=remote.id, url=remote.url)
        wrong = {f: remote.fields.get(f) for f in ad.loud if remote.fields.get(f) != want.get(f)}
        if wrong:
            link["state"] = "held"
            shown = "; ".join(f"{f} {ad.show(f, v, ev)} where Luma has {ad.show(f, want.get(f), ev)}" for f, v in wrong.items())
            self.notes.append(f"{ad.label}: the new mirror of {ev.title} ({ev.when}) shows {shown}. "
                              f"It is left as it is and not touched again: {remote.url or remote.id}")
            return None
        if not ad.drafts:
            self._pub_spent(ad)
        return remote

    def _pub_spent(self, ad: Adapter) -> None:
        if self.pub_left.get(ad.name) is not None:
            self.pub_left[ad.name] -= 1  # type: ignore[operator]

    def _converge(self, ev: Event, ad: Adapter, link: dict[str, Any], remote: Remote, want: dict[str, Any]) -> None:
        changes = {f: want[f] for f in ad.loud if f in want and want[f] != remote.fields.get(f)}
        sent, seen = link.setdefault("sent", {}), link.setdefault("seen", {})
        pending = [f for f in ad.quiet if f in want and squash(want[f]) != squash(sent.get(f))]
        if pending:
            full = remote if remote.complete else ad.detail(remote)
            for f in pending:
                if f not in full.fields:
                    continue
                there = squash(full.fields[f])
                if there == squash(want[f]):
                    sent[f], seen[f] = want[f], full.fields[f]
                elif there in (squash(seen.get(f)), squash(sent.get(f))):
                    changes[f] = want[f]
                else:
                    sent[f] = want[f]
                    if self.ledger.once(f"edit:{ad.name}:{ev.api_id}:{f}:{len(str(want[f]))}", self.now):
                        self.notes.append(f"{ad.label}: the {f} of {ev.title} ({ev.when}) was edited by hand on the "
                                          "mirror and also changed on Luma. The mirror keeps its own.")
        if changes:
            self._update(ev, ad, link, remote, changes, want)
        if link.get("state") == "draft" and ad.drafts:
            self._publish(ev, ad, link, remote)
        if ad.announces and link.get("state") == "published":
            self._announce(ev, ad, link, remote)
        if ad.attends and link.get("state") == "published":
            self._attend(ev, ad, link, remote)

    def _update(self, ev: Event, ad: Adapter, link: dict[str, Any], remote: Remote,
                changes: dict[str, Any], want: dict[str, Any]) -> None:
        if not self._budget(ad, urgent=True):
            return
        parts = []
        for f, new in changes.items():
            if f in ad.loud:
                parts.append(f"{f} {ad.show(f, remote.fields.get(f), ev)} -> {ad.show(f, new, ev)}")
            else:
                parts.append(f"new {f}")
        act = self._act("update", ad, ev.title, ev.when, "; ".join(parts))
        if self.apply:
            try:
                ad.update(remote, changes, want, ev)
            except ByHand as e:
                self._by_hand(act, e, f"{ad.name}:{ev.api_id}:{','.join(sorted(changes))}:{changes.get('start')}")
                return
            except LaneError as e:
                act.outcome, act.error = FAILED, str(e)
                raise
            after = ad.fetch(remote.id)
            loud_missed = [f for f in changes if f in ad.loud and (after is None or after.fields.get(f) != changes[f])]
            if after is None or loud_missed:
                act.outcome, act.error = FAILED, f"{ad.label} does not show the new {', '.join(loud_missed) or 'event'}"
                self._spend(ad, urgent=True)
                return
            full = after if after.complete else ad.detail(after)
            link["seen"] = dict(full.fields)
            link["rsvps"] = full.rsvps
        remote.fields.update(changes)
        link.setdefault("sent", {}).update(changes)
        self._spend(ad, urgent=True)
        self._done(act, remote_id=remote.id, fields=sorted(changes))

    def _by_hand(self, act: Action, err: ByHand, key: str) -> None:
        """Report a step that a person must do, one time, and leave the lane running."""
        act.outcome, act.error = BY_HAND, str(err)
        if self.ledger.once(f"byhand:{key}", self.now):
            self.notes.append(act.line())

    def _publish(self, ev: Event, ad: Adapter, link: dict[str, Any], remote: Remote) -> None:
        if not self._budget(ad, publish=True):
            return
        act = self._act("publish", ad, ev.title, ev.when)
        if self.apply:
            try:
                ad.publish(remote)
            except LaneError as e:
                act.outcome, act.error = FAILED, str(e)
                raise
            view = ad.public_view(remote.id)
            if view is None or view.get("start") != ev.start:
                seen = "nothing" if view is None else ad.show("start", view.get("start"), ev)
                self.notes.append(f"{ad.label}: published {ev.title} ({ev.when}), but the logged-out read shows {seen}: "
                                  f"{remote.url or remote.id}")
            full = ad.detail(remote)
            link["seen"] = dict(full.fields)
            link["url"] = full.url or link.get("url")
        link["state"] = remote.status = "published"
        link["published"] = iso_z(self.now)
        self._spend(ad)
        self._pub_spent(ad)
        self._done(act, remote_id=remote.id, url=link.get("url"))

    def _announce(self, ev: Event, ad: Adapter, link: dict[str, Any], remote: Remote) -> None:
        days = ad.cfg.get("announce_days")
        if days is None or link.get("announced") or link.get("announce_refused"):
            return
        if not self.now < ev.start <= self.now + int(days) * 86400:
            return
        pace = self.ledger.data["pace"].setdefault(f"{ad.name}:announce", {})
        gap = int(ad.cfg.get("announce_gap_minutes", 15)) * 60
        last = pace.get("last")
        if last and self.now - epoch(str(last)) < gap:
            self.waiting[ad.name] = self.waiting.get(ad.name, 0) + 1
            return
        act = self._act("announce", ad, ev.title, ev.when, "to the whole group")
        if self.apply:
            try:
                ad.announce(remote)
            except ByHand as e:
                link["announce_refused"] = str(e)[:300]
                self._by_hand(act, e, f"announce:{ad.name}:{ev.api_id}")
                return
            except LaneError as e:
                act.outcome, act.error = FAILED, str(e)
                raise
        link["announced"] = pace["last"] = iso_z(self.now)
        self._done(act, remote_id=remote.id, url=link.get("url"))

    def _attend(self, ev: Event, ad: Adapter, link: dict[str, Any], remote: Remote) -> None:
        """RSVP the owner as going, one time for each mirror. A rate limit stops the RSVPs of
        this run only. The next run continues, so a backlog clears over a small number of runs."""
        if not ad.cfg.get("attend") or link.get("attending") or ev.start <= self.now:
            return
        if ad.name in self.attend_later:
            self.waiting[ad.name] = self.waiting.get(ad.name, 0) + 1
            return
        act = self._act("rsvp", ad, ev.title, ev.when, "the owner is going")
        if self.apply:
            try:
                ok = ad.attend(remote)
            except LaneError as e:
                act.outcome, act.error = FAILED, str(e)
                raise
            if not ok:
                self.actions.remove(act)
                self.attend_later.add(ad.name)
                self.waiting[ad.name] = self.waiting.get(ad.name, 0) + 1
                return
        link["attending"] = iso_z(self.now)
        self._done(act, remote_id=remote.id, url=link.get("url"))

    # -- events that left the feed -------------------------------------------------------------

    def _missing(self, feed_ids: set[str]) -> None:
        horizon = iso_z(self.now)
        for api_id, rec in list(self.ledger.data["events"].items()):
            if api_id in feed_ids:
                continue
            live = {t: link for t, link in (rec.get("targets") or {}).items()
                    if link.get("state") in LIVE_STATES or link.get("state") == "creating"}
            if not live:
                continue
            if rec.get("start", "") <= horizon:
                for link in live.values():
                    link["state"] = "past"
                continue
            title, when = str(rec.get("title")), pretty_iso(rec)
            if api_id.startswith("series:"):
                # Not a Luma id. The evidence is the dates: when Luma answers "event-deleted"
                # for every date of the series still ahead, the series is over and its mirror
                # goes. Anything less (a date only absent from the feed) is a call for a person.
                if self._series_cancelled(api_id):
                    self.cancel_links(api_id, rec, live)
                elif self.ledger.once(f"absent:{api_id}", self.now):
                    self.notes.append(f"The series {title} has no date left on Luma. Its one mirror ("
                                      f"{', '.join(live)}) is left alone: cancel it by hand if the series is over.")
                continue
            state, _ = self.source.state(api_id)
            if state != luma_mod.CANCELLED:
                if self.ledger.once(f"absent:{api_id}:{state}", self.now):
                    what = ("is still live on Luma but left the calendar feed" if state == luma_mod.LIVE
                            else f"is absent from the Luma feed, and Luma gives no cancel answer ({state})")
                    self.notes.append(f"{title} ({when}) {what}. Its mirrors are left alone. "
                                      f"To remove them: `eventsync cancel {rec.get('slug')} --apply`")
                continue
            self.cancel_links(api_id, rec, live)

    def _series_cancelled(self, series_id: str) -> bool:
        """True when the ledger knows at least one date of this series ahead of now, and Luma
        answers "event-deleted" for each of them."""
        horizon = iso_z(self.now)
        dates = [k for k, r in self.ledger.data["events"].items()
                 if not k.startswith("series:") and r.get("start", "") > horizon
                 and f"series:{series_key(str(r.get('title')))}" == series_id]
        return bool(dates) and all(self.source.state(k)[0] == luma_mod.CANCELLED for k in dates)

    def cancel_links(self, api_id: str, rec: dict[str, Any], live: dict[str, dict[str, Any]]) -> None:
        title, when = str(rec.get("title")), pretty_iso(rec)
        by_name = {ad.name: ad for ad in self.adapters}
        for target, link in live.items():
            ad = by_name.get(target)
            if ad is None or target not in self.index or target in self.failed:
                continue  # the lane was not read in this run; the next run does it
            if link.get("state") == "creating":
                link["state"] = "cancelled"
                continue
            remote = self.index[target].get(str(link.get("remote_id"))) or ad.fetch(str(link.get("remote_id")))
            if remote is None:
                link["state"] = "gone"
                continue
            if self.cancels_left <= 0 or not self._budget(ad, urgent=True):
                self.waiting[target] = self.waiting.get(target, 0) + (1 if self.cancels_left <= 0 else 0)
                continue
            act = self._act("cancel", ad, title, when, f"{remote.rsvps or 0} RSVP(s) there")
            if self.apply:
                try:
                    done = ad.cancel(remote, title)
                except ByHand as e:
                    self._by_hand(act, e, f"{target}:{api_id}:cancel")
                    continue
                except LaneError as e:
                    act.outcome, act.error = FAILED, str(e)
                    self._lane_failed(target, e)
                    self.failed.add(target)
                    continue
                act.detail = f"{done}; {act.detail}"
            self.cancels_left -= 1
            self._spend(ad, urgent=True)
            link["state"] = "cancelled"
            link["cancelled"] = iso_z(self.now)
            self._done(act, remote_id=remote.id)
            self._save()

    # -- lanes ---------------------------------------------------------------------------------

    def _lane_failed(self, name: str, err: LaneError, may_stop: bool = True) -> None:
        lane = self.ledger.lane(name)
        if not err.offline:
            lane["fails"] = int(lane.get("fails") or 0) + 1
        lane["error"] = str(err)[:300]
        lane["at"] = iso_z(self.now)
        state = "stopped" if may_stop and not err.offline and (err.stop or lane["fails"] >= 2) else "down"
        if lane.get("state") not in ("down", "stopped"):
            lane["since"] = iso_z(self.now)
        if err.offline and state == "down":
            # A request that did not reach the platform is a deferral: a later run tries again.
            # Report it only when the lane stays unreachable for longer than the grace period.
            since = epoch(str(lane.get("since") or iso_z(self.now)))
            if not lane.get("announced") and self.now - since >= OFFLINE_GRACE:
                hours = (self.now - since) // 3600
                self.notes.append(f"{name}: lane down for {hours} h: {err}.")
                lane["announced"] = True
        elif lane.get("state") != state or not lane.get("announced"):
            tail = f" It stays stopped until `eventsync probe {name}`." if state == "stopped" else ""
            self.notes.append(f"{name}: lane {state}: {err}.{tail}")
            lane["announced"] = True
        lane["state"] = state
        self._save()

    def _lane_ok(self, name: str) -> None:
        lane = self.ledger.lane(name)
        if lane.get("state") == "down" and lane.get("announced"):
            self.notes.append(f"{name}: lane works again")
        lane.update(state="ok", fails=0, error="", announced=False)
        lane.pop("since", None)

    def _save(self) -> None:
        self.ledger.save(self.now)

    # -- reports -------------------------------------------------------------------------------

    def held_lines(self) -> list[str]:
        return [f"held on {', '.join(targets)}: {title} ({when}): {reason}"
                for (title, when, reason), targets in sorted(self.held.items())]

    def waiting_lines(self) -> list[str]:
        lines = [f"{name}: {n} more write(s) wait for the pace of this lane" for name, n in sorted(self.waiting.items())]
        if self.unread:
            lines.append(f"Luma did not give the text of {len(self.unread)} event(s) in this run. Their mirrors keep "
                         "their text, and no new mirror was made for them")
        return lines

    def digest(self) -> list[str]:
        """The lines worth a notification: what was done, what failed, what is new to report."""
        lines = [a.line() for a in self.actions if a.outcome in (DONE, FAILED) and a.kind != "adopt"]
        adopted = sum(1 for a in self.actions if a.kind == "adopt" and a.outcome == DONE)
        if adopted:
            lines.append(f"linked {adopted} existing mirror(s)")
        return lines + [n for n in self.notes if n not in lines]


def pretty_iso(rec: dict[str, Any]) -> str:
    try:
        return pretty(epoch(str(rec.get("start"))), str(rec.get("timezone") or "UTC"))
    except ValueError:
        return str(rec.get("start"))
