"""GraphQL client for meetup.com, via the web app's own endpoint (www.meetup.com/gql2).

Meetup's documented API (api.meetup.com/gql-ext) is OAuth-only, and the OAuth consumer keys
behind it are handed out on paid plans. The website itself talks to a second, much richer
GraphQL endpoint that answers anonymous requests for search, events, groups, and locations,
and reads the browser's session cookie for anything personal. This client speaks to that
endpoint. It is unofficial and Meetup can change it whenever it likes. Field names come from
the endpoint's own introspection (September 2026); every read below was verified live.

INVARIANTS:
- ``eventSearch`` with an empty ``query`` returns nothing. Keyword-less browsing goes through
  ``recommendedEvents``, which is what the site's own "find events" page uses.
- ``eventSearch.totalCount`` is offset + rows returned so far and says nothing about the
  result-set size. The only end-of-results signal is ``pageInfo.hasNextPage``. ``first`` is approximate (the server pads
  a few extra rows), so ``_pages`` truncates to the caller's limit.
- ``radius`` is in miles. Date filters are ISO-8601 with an explicit UTC offset, and
  ``Event.dateTime`` comes back in the event's own local offset, so it prints correctly with
  no timezone lookup.
- A rejected cookie does not raise: ``self`` is simply ``null``. Treat that as auth failure.
- ``self.memberEvents`` is the calendar of upcoming events across the member's groups (every
  edge comes back ``isAttending: false``). What the member RSVP'd to lives under
  ``self.rsvps`` behind an ``RsvpFilter``.
- ``createEvent`` defaults here to ``publishStatus: DRAFT``. A draft is absent from the
  group's ``status: ACTIVE`` listing (what the group page and members see) and notifies
  nobody, but it is *not* access-controlled: an anonymous caller that asks for
  ``status: DRAFT`` by name gets the id and title back, with ``venue`` nulled. Treat a draft
  as unannounced, not as secret.
- ``suggestVenues`` ranks by fuzzy name, not distance, so a chain's first hit is often the
  wrong branch (``Minskys Pizza`` returns Lenexa and Overland Park before the KC one), and
  its records are member-entered and go stale (its ``Pawn and Pint`` still carries the old
  Southwest Blvd address). Check the address on the hit you pick, and ``createVenue`` a fresh
  one when it disagrees with the real address.
- ``announceEvent`` sends the group's announcement (on-site, and email or push as each
  member's settings allow). Meetup's help page "Announcing your events" says the Announce
  button leaves the event page seven days before the event, and asks for at least fifteen
  minutes between two announcements. No Event field says whether an event was announced, so
  the caller keeps that record.
- Every request carries an ``apollographql-client-name`` header. Without it the edge answers
  403 with an empty body. A dead cookie gives ``self: null`` with HTTP 200, so an empty 403 on
  every call is a sign that this edge rule changed again.
- ``anon=True`` keeps the login cookie off every call that is not marked ``authed``. Public
  reads then show what a logged-out visitor sees, which is the independent read side for
  checking an organizer write.
- ``editEvent`` with a new time or venue on a published event notifies the members who
  RSVP'd (Meetup's help page "What notifications Meetup can send"). The caller decides, as
  with ``publish``. Without ``publishStatus`` in the input a draft stays a draft (checked
  live), although the schema text says that the field defaults to PUBLISHED.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable

Json = dict[str, Any]
Transport = Callable[[str, str, bytes | None, dict[str, str]], tuple[int, bytes]]

GQL_URL = "https://www.meetup.com/gql2"
SITE = "https://www.meetup.com"
# gql2 accepts any User-Agent (checked: python-urllib's default gets a 200), so say who we are.
UA = "meetup-cli/1.0 (+https://github.com/BaesTheorem/exobrain-harness)"
# The edge refuses a POST to gql2 that has no ``apollographql-client-name`` header: HTTP 403
# with an empty body, whatever the User-Agent, cookie or query (found 2026-11-29). The web
# app sends "nextjs-web". This client's own name passes too, so that is what it sends.
CLIENT_NAME = "meetup-cli"
PAGE_SIZE = 50
MAX_RESULTS = 500  # what ``limit=0`` (everything) actually means, so a bad query cannot run away

# -- fragments -------------------------------------------------------------------------------

EVENT_CORE = """
fragment EventCore on Event {
  id title dateTime endTime duration eventType eventUrl status rsvpState maxTickets isOnline
  isFeatured isAttending isSaved
  feeSettings { amount currency required accepts }
  venue { id name address city state postalCode country lat lon venueType }
  group { id name urlname city state timezone }
  going: rsvps(filter: { rsvpStatus: [YES] }) { totalCount }
}
"""

EVENT_DETAIL = """
fragment EventDetail on Event {
  ...EventCore
  description howToFindUs createdTime guestsAllowed numberOfAllowedGuests waitlistMode shortUrl
  eventHosts { name memberId }
  waitlist: rsvps(filter: { rsvpStatus: [WAITLIST] }) { totalCount }
  series {
    id description
    weeklyRecurrence { weeklyDaysOfWeek weeklyInterval }
    monthlyRecurrence { monthlyDayOfWeek monthlyWeekOfMonth }
  }
  topics { edges { node { name urlkey } } }
}
""" + EVENT_CORE

GROUP_CORE = """
fragment GroupCore on Group {
  id name urlname city state country timezone link isPrivate privacy joinMode status foundedDate
  isMember
  memberships { totalCount }
  stats { eventRatings { average totalRatings } }
  topicCategory { name }
}
"""

GROUP_DETAIL = """
fragment GroupDetail on Group {
  ...GroupCore
  description lat lon zip
  activeTopics { name urlkey }
  organizer { name }
}
""" + GROUP_CORE

# -- operations ------------------------------------------------------------------------------

Q_EVENT_SEARCH = EVENT_CORE + """
query EventSearch($filter: EventSearchFilter!, $sort: KeywordSort, $first: Int, $after: String) {
  eventSearch(filter: $filter, sort: $sort, first: $first, after: $after) {
    pageInfo { hasNextPage endCursor }
    edges { node { ...EventCore } }
  }
}
"""

Q_RECOMMENDED = EVENT_CORE + """
query Recommended($filter: RecommendedEventsFilter!, $sort: RecommendedEventsSort, $first: Int, $after: String) {
  recommendedEvents(filter: $filter, sort: $sort, first: $first, after: $after) {
    pageInfo { hasNextPage endCursor }
    edges { node { ...EventCore } }
  }
}
"""

Q_EVENTS = EVENT_DETAIL + """
query Events($ids: [ID]) { events(where: { ids: $ids }) { ...EventDetail } }
"""

Q_GROUP = GROUP_DETAIL + EVENT_CORE + """
query Group($urlname: String!, $first: Int) {
  groupByUrlname(urlname: $urlname) {
    ...GroupDetail
    upcoming: events(status: ACTIVE, first: $first, sort: ASC) {
      totalCount
      edges { node { ...EventCore } }
    }
    past: events(status: PAST, first: 1, sort: DESC) {
      totalCount
      edges { node { id title dateTime } }
    }
  }
}
"""

Q_GROUP_EVENTS = EVENT_CORE + """
query GroupEvents($urlname: String!, $status: EventStatus, $sort: SortOrder, $first: Int, $after: String) {
  groupByUrlname(urlname: $urlname) {
    events(status: $status, sort: $sort, first: $first, after: $after) {
      pageInfo { hasNextPage endCursor }
      edges { node { ...EventCore } }
    }
  }
}
"""

Q_GROUP_SEARCH = GROUP_CORE + """
query GroupSearch($filter: GroupSearchFilter!, $first: Int, $after: String) {
  groupSearch(filter: $filter, first: $first, after: $after) {
    pageInfo { hasNextPage endCursor }
    edges { node { ...GroupCore } }
  }
}
"""

Q_SIMILAR = EVENT_CORE + """
query Similar($eventId: ID!, $first: Int) {
  similarEvents(eventId: $eventId, first: $first) { edges { node { ...EventCore } } }
}
"""

Q_LOCATIONS = """
query Locations($query: String!) {
  locationSearch(query: $query) { name city state country zip lat lon timeZone }
}
"""

Q_SELF = """
query Self {
  self { id name email city state memberUrl isOrganizer isProOrganizer organizedGroupCount }
}
"""

Q_MY_RSVPS = EVENT_CORE + """
query MyRsvps($first: Int, $after: String, $filter: RsvpFilter, $sort: RsvpSort) {
  self {
    rsvps(first: $first, after: $after, filter: $filter, sort: $sort) {
      pageInfo { hasNextPage endCursor }
      edges { node { status guestsCount event { ...EventCore } } }
    }
  }
}
"""

Q_MY_CALENDAR = EVENT_CORE + """
query MyCalendar($first: Int!, $after: String) {
  self {
    memberEvents(first: $first, after: $after, eventStatus: [ACTIVE],
                 sort: { sortField: LOCAL_TIME, sortOrder: ASC }) {
      pageInfo { hasNextPage endCursor }
      edges { node { ...EventCore } }
    }
  }
}
"""

Q_MY_GROUPS = GROUP_CORE + """
query MyGroups($first: Int, $after: String, $filter: MembershipsFilter) {
  self {
    memberships(first: $first, after: $after, filter: $filter) {
      pageInfo { hasNextPage endCursor }
      edges { metadata { role status } node { ...GroupCore } }
    }
  }
}
"""

Q_PAYMENTS = """
query Payments($first: Int, $after: String, $filter: PaymentHistoryFilter) {
  self {
    paymentsHistory(first: $first, after: $after, filter: $filter) {
      pageInfo { hasNextPage endCursor }
      edges { node { id creationDate amount currency invoiceNumber status url } }
    }
  }
}
"""

M_RSVP = """
mutation Rsvp($input: RsvpInput!) {
  rsvp(input: $input) { errors { code field message } rsvp { id status guestsCount } }
}
"""

M_SAVE = """
mutation Save($input: SaveEventInput!) {
  saveEvent(input: $input) { errors { code field message } event { id isSaved } }
}
"""

M_UNSAVE = """
mutation Unsave($input: UnsaveEventInput!) {
  unsaveEvent(input: $input) { errors { code field message } event { id isSaved } }
}
"""

# -- organizer writes ------------------------------------------------------------------------

Q_SUGGEST_VENUES = """
query SuggestVenues($query: String!, $lat: Float!, $lon: Float!, $radius: Float, $first: Int) {
  suggestVenues(query: $query, lat: $lat, lon: $lon, radius: $radius, first: $first) {
    edges { node { id name address city state postalCode lat lon } }
  }
}
"""

M_CREATE_VENUE = """
mutation CreateVenue($input: CreateVenueInput!) {
  createVenue(input: $input) {
    errors { code field message }
    didYouMean { id name address city state postalCode }
    venue { id name address city state postalCode lat lon }
  }
}
"""

EVENT_WRITE_RESULT = """
fragment EventWriteResult on Event {
  id title dateTime endTime duration eventUrl status
  venue { id name address city state postalCode }
  group { urlname }
}
"""

M_CREATE_EVENT = EVENT_WRITE_RESULT + """
mutation CreateEvent($input: CreateEventInput!) {
  createEvent(input: $input) { errors { code field message } event { ...EventWriteResult } }
}
"""

M_PUBLISH_DRAFT = EVENT_WRITE_RESULT + """
mutation PublishEventDraft($input: PublishEventDraftInput!) {
  publishEventDraft(input: $input) { errors { code field message } event { ...EventWriteResult } }
}
"""

M_EDIT_EVENT = EVENT_WRITE_RESULT + """
mutation EditEvent($input: EditEventInput!) {
  editEvent(input: $input) { errors { code field message } event { ...EventWriteResult } }
}
"""

M_ANNOUNCE_EVENT = EVENT_WRITE_RESULT + """
mutation AnnounceEvent($input: AnnounceEventInput!) {
  announceEvent(input: $input) { errors { code field message } event { ...EventWriteResult } }
}
"""

M_DELETE_EVENT = """
mutation DeleteEvent($input: DeleteEventInput!) {
  deleteEvent(input: $input) { errors { code field message } success }
}
"""


def _clean(params: Json) -> Json:
    return {k: v for k, v in params.items() if v is not None}


class MeetupError(Exception):
    """A GraphQL error, a transport failure, or a missing login."""

    def __init__(
        self,
        message: str,
        *,
        errors: list[Json] | None = None,
        http_status: int | None = None,
        auth: bool = False,
    ):
        self.message = message
        self.errors = errors or []
        self.http_status = http_status
        self.auth = auth
        super().__init__(message)

    def __str__(self) -> str:
        return self.message


class MeetupClient:
    def __init__(
        self,
        cookie: str | None = None,
        timeout: float = 30.0,
        transport: Transport | None = None,
        page_size: int = PAGE_SIZE,
        anon: bool = False,
    ):
        self.cookie = cookie
        self.anon = anon
        self.timeout = timeout
        self.page_size = page_size
        self._transport: Transport = transport or self._urllib_transport
        self.last_errors: list[Json] = []

    # -- transport ---------------------------------------------------------------------------

    def _urllib_transport(self, method: str, url: str, body: bytes | None, headers: dict[str, str]) -> tuple[int, bytes]:
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise MeetupError(f"{method} {url}: {e}") from e

    def gql(self, query: str, variables: Json | None = None, *, authed: bool = False) -> Json:
        """Run one operation and return its ``data``. Raises MeetupError on any error."""
        if authed and not self.cookie:
            raise MeetupError(
                "this command needs a Meetup login: run `meetup auth set` with your browser's "
                "cookie header (see meetup/secrets/README.md)",
                auth=True,
            )
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": UA,
            "Origin": SITE,
            "Referer": SITE + "/",
            "apollographql-client-name": CLIENT_NAME,
        }
        if self.cookie and (authed or not self.anon):
            headers["Cookie"] = self.cookie
        body = json.dumps({"query": query, "variables": variables or {}}).encode()
        status, raw = self._transport("POST", GQL_URL, body, headers)
        try:
            payload = json.loads(raw)
        except ValueError:
            snippet = raw[:200].decode("utf-8", "replace").strip()
            raise MeetupError(f"HTTP {status}: non-JSON response: {snippet}", http_status=status) from None
        if status >= 400:
            raise MeetupError(f"HTTP {status}: {json.dumps(payload)[:300]}", http_status=status)
        errors = payload.get("errors") or []
        data = payload.get("data")
        if errors and not data:
            raise MeetupError("; ".join(str(e.get("message", e)) for e in errors), errors=errors)
        # Partial data with errors is normal on private fields (a private group's member list,
        # say); keep the data and let the caller inspect last_errors if it cares.
        self.last_errors = errors
        data = data or {}
        if authed and "self" in data and data["self"] is None:
            raise MeetupError(
                "Meetup did not accept the login cookie (`self` came back null); "
                "re-copy it from the browser with `meetup auth set`",
                auth=True,
            )
        return data

    def _pages(self, query: str, variables: Json, path: tuple[str, ...], limit: int, *, authed: bool = False) -> list[Json]:
        """Walk a Relay-style connection at ``path`` until ``limit`` edges or the last page."""
        cap = limit if limit > 0 else MAX_RESULTS
        edges_out: list[Json] = []
        after: str | None = None
        while len(edges_out) < cap:
            want = min(self.page_size, cap - len(edges_out))
            data = self.gql(query, {**variables, "first": want, "after": after}, authed=authed)
            conn: Any = data
            for key in path:
                conn = (conn or {}).get(key)
            if not conn:
                break
            edges = conn.get("edges") or []
            edges_out.extend(edges)
            info = conn.get("pageInfo") or {}
            if not edges or not info.get("hasNextPage") or not info.get("endCursor"):
                break
            after = info["endCursor"]
        return edges_out[:cap]

    @staticmethod
    def _nodes(edges: list[Json]) -> list[Json]:
        return [e["node"] for e in edges if e.get("node")]

    # -- reads (no login needed) -------------------------------------------------------------

    def location_search(self, query: str) -> list[Json]:
        return [loc for loc in self.gql(Q_LOCATIONS, {"query": query}).get("locationSearch") or [] if loc]

    def event_search(
        self,
        query: str,
        lat: float,
        lon: float,
        *,
        radius: float | None = None,
        start: str | None = None,
        end: str | None = None,
        event_type: str | None = None,
        sort: str = "RELEVANCE",
        limit: int = 20,
    ) -> list[Json]:
        if not query.strip():
            raise MeetupError("eventSearch needs a keyword; use recommended_events() to browse")
        flt = _clean({
            "query": query,
            "lat": lat,
            "lon": lon,
            "radius": radius,
            "startDateRange": start,
            "endDateRange": end,
            "eventType": event_type,
        })
        variables = {"filter": flt, "sort": {"sortField": sort}}
        return self._nodes(self._pages(Q_EVENT_SEARCH, variables, ("eventSearch",), limit))

    def recommended_events(
        self,
        lat: float,
        lon: float,
        *,
        radius: float | None = None,
        start: str | None = None,
        end: str | None = None,
        event_type: str | None = None,
        sort: str = "DATETIME",
        limit: int = 20,
    ) -> list[Json]:
        flt = _clean({
            "lat": lat,
            "lon": lon,
            "radius": radius,
            "startDateRange": start,
            "endDateRange": end,
            "eventType": event_type,
        })
        variables = {"filter": flt, "sort": {"sortField": sort}}
        return self._nodes(self._pages(Q_RECOMMENDED, variables, ("recommendedEvents",), limit))

    def events(self, ids: list[str]) -> list[Json]:
        if not ids:
            return []
        return [e for e in self.gql(Q_EVENTS, {"ids": ids}).get("events") or [] if e]

    def event(self, event_id: str) -> Json | None:
        found = self.events([event_id])
        return found[0] if found else None

    def group(self, urlname: str, upcoming: int = 5) -> Json | None:
        return self.gql(Q_GROUP, {"urlname": urlname, "first": upcoming}).get("groupByUrlname")

    def group_events(self, urlname: str, *, past: bool = False, status: str | None = None,
                     limit: int = 20) -> list[Json]:
        variables = {"urlname": urlname, "status": status or ("PAST" if past else "ACTIVE"),
                     "sort": "DESC" if past else "ASC"}
        return self._nodes(self._pages(Q_GROUP_EVENTS, variables, ("groupByUrlname", "events"), limit))

    def group_search(self, query: str, lat: float, lon: float, *, radius: float | None = None, limit: int = 20) -> list[Json]:
        flt = _clean({"query": query, "lat": lat, "lon": lon, "radius": radius})
        return self._nodes(self._pages(Q_GROUP_SEARCH, {"filter": flt}, ("groupSearch",), limit))

    def similar_events(self, event_id: str, limit: int = 10) -> list[Json]:
        conn = self.gql(Q_SIMILAR, {"eventId": event_id, "first": limit}).get("similarEvents") or {}
        return self._nodes(conn.get("edges") or [])[:limit]

    # -- personal (cookie required) ----------------------------------------------------------

    def self_member(self) -> Json:
        """The logged-in member. Raises MeetupError(auth=True) when the cookie is rejected."""
        return self.gql(Q_SELF, authed=True).get("self") or {}

    UPCOMING_RSVPS = ["YES", "WAITLIST", "YES_PENDING_PAYMENT"]
    PAST_RSVPS = ["YES", "ATTENDED", "NO_SHOW"]

    def my_events(self, *, past: bool = False, limit: int = 20) -> list[Json]:
        """Events the member RSVP'd to, soonest first; with ``past``, attended ones newest first."""
        variables = {
            "filter": {
                "eventStatus": ["PAST" if past else "UPCOMING"],
                "rsvpStatus": self.PAST_RSVPS if past else self.UPCOMING_RSVPS,
            },
            "sort": {"sortField": "DATETIME", "sortOrder": "DESC" if past else "ASC"},
        }
        out = []
        for edge in self._pages(Q_MY_RSVPS, variables, ("self", "rsvps"), limit, authed=True):
            rsvp = edge.get("node") or {}
            event = rsvp.get("event")
            if event:
                event["myRsvp"] = rsvp.get("status")
                event["myGuests"] = rsvp.get("guestsCount")
                out.append(event)
        return out

    def my_calendar(self, *, limit: int = 30) -> list[Json]:
        """Upcoming events across the member's groups, RSVP'd or not."""
        return self._nodes(self._pages(Q_MY_CALENDAR, {}, ("self", "memberEvents"), limit, authed=True))

    def my_groups(self, *, limit: int = 50, include_inactive: bool = False) -> list[Json]:
        """Active memberships (and the group the member organizes); ``include_inactive`` adds
        the dead and blocked groups Meetup keeps on the account."""
        variables: Json = {} if include_inactive else {"filter": {"status": ["ACTIVE", "LEADER"]}}
        out = []
        for edge in self._pages(Q_MY_GROUPS, variables, ("self", "memberships"), limit, authed=True):
            node = edge.get("node")
            if node:
                meta = edge.get("metadata") or {}
                node["myRole"] = meta.get("role")
                node["myStatus"] = meta.get("status")
                out.append(node)
        return out

    PAYMENT_LANES = ["MEMBER", "ORGANIZER"]

    def payments(self, *, limit: int = 200, lane: str | None = None) -> list[Json]:
        """Paid invoices on the account, oldest first.

        The unfiltered connection has answered with the organizer lane only, so both lanes are
        swept and merged by id unless ``lane`` pins one.
        """
        lanes = [lane] if lane else self.PAYMENT_LANES
        by_id: dict[str, Json] = {}
        for one in lanes:
            variables = {"filter": {"subscriptionType": one}}
            for node in self._nodes(
                self._pages(Q_PAYMENTS, variables, ("self", "paymentsHistory"), limit, authed=True)
            ):
                by_id.setdefault(str(node.get("id")), node)
        return sorted(by_id.values(), key=lambda n: str(n.get("creationDate") or ""))

    def invoice_page(self, url: str) -> str:
        """The hosted invoice page for a payment, as HTML. Public capability URL, no cookie."""
        status, body = self._transport("GET", url, None, {"User-Agent": UA})
        if status != 200:
            raise MeetupError(f"invoice fetch failed with HTTP {status}")
        return body.decode("utf-8", "replace")

    def _mutate(self, mutation: str, key: str, variables: Json) -> Json:
        result = self.gql(mutation, variables, authed=True).get(key) or {}
        errs = result.get("errors") or []
        if errs:
            raise MeetupError("; ".join(f"{e.get('field') or key}: {e.get('message')}" for e in errs), errors=errs)
        return result

    def rsvp(self, event_id: str, going: bool, guests: int = 0) -> Json:
        payload = _clean({"eventId": event_id, "response": "YES" if going else "NO", "guestsCount": guests or None})
        return self._mutate(M_RSVP, "rsvp", {"input": payload})

    def save_event(self, event_id: str, save: bool = True) -> Json:
        if save:
            return self._mutate(M_SAVE, "saveEvent", {"input": {"eventId": event_id}})
        return self._mutate(M_UNSAVE, "unsaveEvent", {"input": {"eventId": event_id}})

    # -- organizer writes ------------------------------------------------------------------

    def suggest_venues(self, query: str, lat: float, lon: float, *, radius: float = 25.0, limit: int = 10) -> list[Json]:
        """Meetup's own venue autocomplete. Read-only, but needs the cookie."""
        data = self.gql(
            Q_SUGGEST_VENUES,
            {"query": query, "lat": lat, "lon": lon, "radius": radius, "first": limit},
            authed=True,
        )
        return self._nodes(((data.get("suggestVenues") or {}).get("edges")) or [])

    def create_venue(self, name: str, address: str, city: str, state: str, *,
                     country: str = "us", group_id: str | None = None) -> Json:
        """Register a venue. Use when suggest_venues has no hit, or its hit is stale."""
        payload = _clean({
            "name": name, "address": address, "city": city, "state": state,
            "country": country, "groupId": group_id,
        })
        return self._mutate(M_CREATE_VENUE, "createVenue", {"input": payload})

    def create_event(self, group_urlname: str, title: str, description: str, start: str, *,
                     duration: str | None = None, venue_id: str | None = None,
                     how_to_find_us: str | None = None, publish: bool = False,
                     self_rsvp: bool = False) -> Json:
        """Create one event. Defaults to a DRAFT, which members cannot see and which sends
        no notification; pass publish=True only on the user's explicit say-so."""
        payload = _clean({
            "groupUrlname": group_urlname,
            "title": title,
            "description": description,
            "startDateTime": start,
            "duration": duration,
            "venueId": venue_id,
            "howToFindUs": how_to_find_us,
            "publishStatus": "PUBLISHED" if publish else "DRAFT",
            "selfRsvp": self_rsvp,
        })
        return self._mutate(M_CREATE_EVENT, "createEvent", {"input": payload})

    def publish_draft(self, event_id: str) -> Json:
        """Flip a DRAFT to PUBLISHED. This makes it member-visible; gate it on the user."""
        return self._mutate(M_PUBLISH_DRAFT, "publishEventDraft", {"input": {"eventId": event_id}})

    def announce_event(self, event_id: str) -> Json:
        """Send the group announcement of a published event. It notifies the whole group and
        cannot be unsent."""
        return self._mutate(M_ANNOUNCE_EVENT, "announceEvent", {"input": {"eventId": event_id}})

    def edit_event(self, event_id: str, *, title: str | None = None, description: str | None = None,
                   start: str | None = None, duration: str | None = None,
                   venue_id: str | None = None, how_to_find_us: str | None = None) -> Json:
        """Change the named fields of one event and leave every other field alone.

        Only the fields passed go on the wire, so a hand edit to a field this call does not
        name survives."""
        changes = _clean({
            "title": title,
            "description": description,
            "startDateTime": start,
            "duration": duration,
            "venueId": venue_id,
            "howToFindUs": how_to_find_us,
        })
        if not changes:
            raise MeetupError("edit_event needs at least one field to change")
        return self._mutate(M_EDIT_EVENT, "editEvent", {"input": {"eventId": event_id, **changes}})

    def delete_event(self, event_id: str, *, series: bool = False) -> Json:
        payload = _clean({"eventId": event_id, "updateSeries": series or None})
        return self._mutate(M_DELETE_EVENT, "deleteEvent", {"input": payload})

