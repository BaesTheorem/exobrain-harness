"""The LessWrong and EA Forum mirrors. Both sites run ForumMagnum, so one client serves both.

INVARIANTS (the notification rules were read on 2026-11-29 from the ForumMagnum source,
packages/lesswrong/server/callbacks/postCallbackFunctions.tsx):
- Publishing an event notifies the group's subscribers and every user whose notification
  radius covers the place. A draft notifies nobody. So a mirror is made as a draft, checked,
  and published when the event is ``lead_days`` away or less, ``max_publishes_per_run`` at a
  time.
- A published event never goes back to draft: the next publish would notify everybody again.
- On a published, upcoming event, a change to startTime, endTime, joinEventLink or the map
  point (googleLocation.geometry.location) mails every person who RSVP'd and notifies the
  radius users again. So an update sends the changed keys only and never an empty value, and
  the Luma link goes in the text and in ``website``, never in ``joinEventLink``.
- The map point comes from venues.json, frozen. Luma's own coordinates carry float noise, and
  a different float counts as a move.
- There is no "cancelled" field. A cancelled draft is deleted (``deletedDraft``). A cancelled
  published event gets "[Cancelled]" before its title and one notice line. Its time and place
  stay, so nobody gets an "event updated" mail on top.
- ``public_view`` sends no login token.
- The EA Forum's own host answers a script with HTTP 429 (a bot checkpoint). Its bot host,
  forum-bots.effectivealtruism.org, answers. The two sites take different read arguments
  (``selector`` on LessWrong, ``input: {terms}`` on that host). The writes are the same.
- The login token is the site's ``loginToken`` cookie. It is the whole account: it stays in
  secrets/ with mode 0600 and goes only to the site's own API host.
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from evsync.canon import Event, body, epoch, iso_z, slug_in
from evsync.config import SECRETS, UA
from evsync.reconcile import Adapter, LaneError, Remote

Post = Callable[[str, bytes, "dict[str, str]"], "tuple[int, bytes]"]
LABELS = {"lesswrong": "LessWrong", "eaforum": "the EA Forum"}
CANCELLED = "[Cancelled] "
NOT_VISIBLE = ("app.operation_not_allowed", "app.missing_document")
FIELDS = ("_id slug title draft deletedDraft isEvent userId groupId startTime endTime location "
          "googleLocation onlineEvent website pageUrl htmlBody rsvpCounts")


def http_post(url: str, payload: bytes, headers: dict[str, str], timeout: float = 45.0) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise LaneError(f"POST {url}: {e}", offline=True) from e


def literal(value: Any) -> str:
    """A Python value as a GraphQL input literal (object keys are bare names)."""
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {literal(v)}" for k, v in value.items()) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(literal(v) for v in value) + "]"
    return json.dumps(value)


def html_text(markup: str | None) -> str:
    """The visible text of a post's HTML, for comparing one read with a later one."""
    text = re.sub(r"<(br|/p|/li|/h\d)\b[^>]*>", "\n", markup or "", flags=re.I)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", text)).split())


def google_location(place_id: str, venue: dict[str, Any]) -> dict[str, Any]:
    """The smallest object the site needs: it reads the map point from geometry.location."""
    return {
        "place_id": place_id,
        "name": venue["name"],
        "formatted_address": venue["address"],
        "geometry": {"location": {"lat": venue["lat"], "lng": venue["lng"]}},
    }


def place_text(venue: dict[str, Any]) -> str:
    return f"{venue['name']}, {venue['address']}"


# -- the login token -------------------------------------------------------------------------


def token_path(name: str) -> Path:
    return SECRETS / f"{name}.token"


def load_token(name: str) -> str | None:
    env = os.environ.get(f"EVENTSYNC_{name.upper()}_TOKEN")
    if env:
        return env.strip()
    path = token_path(name)
    return path.read_text(encoding="utf-8").strip() or None if path.exists() else None


def save_token(name: str, token: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_\-]{20,200}", token):
        raise LaneError("that does not look like a loginToken value")
    SECRETS.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=SECRETS, prefix=".token-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(token + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, token_path(name))
    return token_path(name)


def token_from_jar(jar: str, host: str) -> str | None:
    """The loginToken for ``host`` in a Netscape cookies.txt."""
    host = host.removeprefix("www.")
    for raw in jar.splitlines():
        line = raw.removeprefix("#HttpOnly_")
        parts = line.split("\t")
        if len(parts) < 7 or line.startswith("#"):
            continue
        domain = parts[0].lstrip(".").removeprefix("www.")
        if parts[5] == "loginToken" and (domain == host or host.endswith("." + domain)):
            return parts[6].strip()
    return None


def import_token(site: str, browser: str = "chrome") -> str:
    """Read the site's loginToken out of a browser profile with yt-dlp's cookie reader (the
    same route as `meetup auth import`). The full jar goes to a private temp file. Only the
    one token is kept, and the file is overwritten before its directory goes away."""
    if shutil.which("yt-dlp") is None:
        raise LaneError("yt-dlp is not installed; paste the token with `eventsync auth TARGET --paste`")
    host = urllib.parse.urlparse(site).hostname or site
    with tempfile.TemporaryDirectory() as td:
        jar = Path(td) / "jar.txt"
        subprocess.run(["yt-dlp", "--cookies-from-browser", browser, "--cookies", str(jar), "--simulate",
                        "--skip-download", "--no-warnings", f"https://{host}/_cookie_export_/"],
                       capture_output=True, check=False)
        if not jar.exists():
            raise LaneError(f"yt-dlp wrote no cookie jar from {browser}")
        token = token_from_jar(jar.read_text(encoding="utf-8", errors="replace"), host)
        jar.write_bytes(b"\0" * jar.stat().st_size)
    if not token:
        raise LaneError(f"no loginToken for {host} in {browser}: sign in to {host} there first", stop=True)
    return token


# -- the adapter -----------------------------------------------------------------------------


class Forum(Adapter):
    loud = ("start", "end", "venue")
    quiet = ("title", "contents")

    def __init__(self, name: str, cfg: dict[str, Any], venues: dict[str, dict[str, Any]], *,
                 token: str | None = None, post: Post = http_post):
        super().__init__(cfg, venues)
        self.name = name
        self.label = LABELS.get(name, name)
        self.token = token
        self.post = post
        self.terms_style = cfg.get("reads") == "terms"
        self._me: dict[str, Any] | None = None

    # -- wire ----------------------------------------------------------------------------------

    def gql(self, query: str, variables: dict[str, Any] | None = None, *, authed: bool = False) -> dict[str, Any]:
        headers = {"Content-Type": "application/json", "User-Agent": UA}
        if authed:
            if not self.token:
                raise LaneError(f"{self.label} has no login token: run `eventsync auth {self.name}`", stop=True)
            headers["Cookie"] = f"loginToken={self.token}"
        status, raw = self.post(self.cfg["api"], json.dumps({"query": query, "variables": variables or {}}).encode(), headers)
        try:
            payload = json.loads(raw)
        except ValueError:
            raise LaneError(f"{self.label} answered HTTP {status} without JSON", stop=status in (401, 403)) from None
        errors = payload.get("errors") or []
        if errors or status >= 400:
            text = "; ".join(str(e.get("message", e)) for e in errors) or f"HTTP {status}"
            raise LaneError(f"{self.label}: {text[:300]}", stop=status in (401, 403))
        return payload.get("data") or {}

    def me(self) -> dict[str, Any]:
        if self._me is not None:
            return self._me
        user = self.gql("{ currentUser { _id slug displayName } }", authed=True).get("currentUser")
        if not user:
            raise LaneError(f"{self.label} did not accept the login token: run `eventsync auth {self.name}`", stop=True)
        self._me = dict(user)
        return self._me

    def _posts(self, view: str, terms: dict[str, Any], *, authed: bool) -> list[dict[str, Any]]:
        if self.terms_style:
            args = "input: " + literal({"terms": {"view": view, **terms, "limit": 200}})
        else:
            args = "selector: " + literal({view: terms}) + ", limit: 200"
        data = self.gql(f"{{ posts({args}) {{ results {{ {FIELDS} }} }} }}", authed=authed)
        return (data.get("posts") or {}).get("results") or []

    def _post(self, post_id: str, *, authed: bool, fields: str = FIELDS) -> dict[str, Any] | None:
        selector = literal({"_id": post_id})
        args = f"input: {{selector: {selector}}}" if self.terms_style else f"selector: {selector}"
        try:
            data = self.gql(f"{{ post({args}) {{ result {{ {fields} }} }} }}", authed=authed)
        except LaneError as e:
            # The site answers a read of a draft by a stranger, and a read of a post that is
            # not there, with an error and not with null. Both mean: nothing to see.
            if any(code in str(e) for code in NOT_VISIBLE):
                return None
            raise
        return (data.get("post") or {}).get("result")

    def _update(self, post_id: str, data: dict[str, Any]) -> None:
        empty = [k for k, v in data.items() if v is None or v == ""]
        if empty:
            raise LaneError(f"{self.label}: refused to send an empty {', '.join(empty)}")
        self.gql("mutation($selector: SelectorInput!, $data: UpdatePostDataInput!) "
                 "{ updatePost(selector: $selector, data: $data) { data { _id } } }",
                 {"selector": {"_id": post_id}, "data": data}, authed=True)

    def _site_url(self, url: str | None) -> str | None:
        """A page address on the site people use, when the API host is a different one."""
        api = urllib.parse.urlsplit(self.cfg["api"])
        origin = f"{api.scheme}://{api.netloc}"
        site = str(self.cfg.get("site") or origin).rstrip("/")
        return site + url[len(origin):] if url and url.startswith(origin) else url

    def _remote(self, p: dict[str, Any]) -> Remote:
        spot = p.get("googleLocation") or {}
        point = ((spot.get("geometry") or {}).get("location")) or {}
        venue = spot.get("place_id") or (f"at:{point.get('lat')},{point.get('lng')}" if point else None)
        counts = p.get("rsvpCounts") or {}
        return Remote(
            id=str(p["_id"]),
            status="draft" if p.get("draft") else "published",
            fields={
                "title": p.get("title"),
                "start": epoch(p["startTime"]) if p.get("startTime") else None,
                "end": epoch(p["endTime"]) if p.get("endTime") else None,
                "venue": venue,
                "contents": html_text(p.get("htmlBody")),
            },
            url=self._site_url(p.get("pageUrl")),
            rsvps=sum(int(v or 0) for k, v in counts.items() if k in ("yes", "maybe")) if isinstance(counts, dict) else None,
            slug=slug_in(p.get("htmlBody")) or slug_in(p.get("website")),
        )

    # -- what the engine asks ------------------------------------------------------------------

    def want(self, ev: Event, doc: dict[str, Any] | None) -> dict[str, Any]:
        return {
            "title": ev.title,
            "start": ev.start,
            "end": ev.end,
            "venue": ev.place_id,
            "contents": body(ev, doc, markdown=True, venue_note=True),
        }

    def list_remote(self) -> list[Remote]:
        """Our own upcoming events and our own event drafts. Other people's events in the
        group are theirs."""
        mine = self.me()["_id"]
        rows = self._posts("upcomingEvents", {"userId": mine}, authed=True)
        rows += self._posts("drafts", {"userId": mine, "includeDraftEvents": True}, authed=True)
        keep = {p["_id"]: p for p in rows
                if p.get("isEvent") and p.get("userId") == mine and not p.get("deletedDraft")}
        return [self._remote(p) for p in keep.values()]

    def fetch(self, remote_id: str) -> Remote | None:
        p = self._post(remote_id, authed=True)
        return self._remote(p) if p and not p.get("deletedDraft") else None

    def create(self, ev: Event, want: dict[str, Any]) -> Remote:
        venue = self.venues[want["venue"]]
        data: dict[str, Any] = {
            "title": want["title"],
            "isEvent": True,
            "draft": True,
            "startTime": iso_z(want["start"]),
            "endTime": iso_z(want["end"]),
            "onlineEvent": False,
            "location": place_text(venue),
            "googleLocation": google_location(want["venue"], venue),
            "website": ev.url,
            "activateRSVPs": True,
            "contents": {"originalContents": {"type": "markdown", "data": want["contents"]}},
        }
        if self.cfg.get("group_id"):
            data["groupId"] = self.cfg["group_id"]
        if self.cfg.get("types"):
            data["types"] = list(self.cfg["types"])
        made = self.gql("mutation($data: CreatePostDataInput!) { createPost(data: $data) { data { _id } } }",
                        {"data": data}, authed=True)
        post_id = ((made.get("createPost") or {}).get("data") or {}).get("_id")
        if not post_id:
            raise LaneError(f"{self.label}: createPost gave no post id")
        remote = self.fetch(post_id)
        if remote is None:
            raise LaneError(f"{self.label}: the new draft {post_id} cannot be read back")
        return remote

    def update(self, remote: Remote, changes: dict[str, Any], want: dict[str, Any], ev: Event) -> None:
        data: dict[str, Any] = {}
        if "title" in changes:
            data["title"] = changes["title"]
        if "start" in changes:
            data["startTime"] = iso_z(changes["start"])
        if "end" in changes:
            data["endTime"] = iso_z(changes["end"])
        if "venue" in changes:
            venue = self.venues[changes["venue"]]
            data["location"] = place_text(venue)
            data["googleLocation"] = google_location(changes["venue"], venue)
        if "contents" in changes:
            data["contents"] = {"originalContents": {"type": "markdown", "data": changes["contents"]}}
        if data:
            self._update(remote.id, data)

    def publish(self, remote: Remote) -> None:
        self._update(remote.id, {"draft": False})

    def cancel(self, remote: Remote, title: str) -> str:
        if remote.status == "draft":
            self._update(remote.id, {"deletedDraft": True})
            return f"deleted the draft on {self.label}"
        now = self._post(remote.id, authed=True, fields="title htmlBody") or {}
        current = str(now.get("title") or title)
        if current.startswith(CANCELLED):
            return f"already marked cancelled on {self.label}"
        notice = "<p><strong>This event is cancelled.</strong></p>"
        self._update(remote.id, {
            "title": CANCELLED + current,
            "contents": {"originalContents": {"type": "html", "data": notice + str(now.get("htmlBody") or "")}},
        })
        return f"marked [Cancelled] on {self.label}"

    def public_view(self, remote_id: str) -> dict[str, Any] | None:
        p = self._post(remote_id, authed=False, fields="title startTime endTime location pageUrl")
        if not p:
            return None
        return {"title": p.get("title"), "start": epoch(p["startTime"]) if p.get("startTime") else None,
                "end": epoch(p["endTime"]) if p.get("endTime") else None, "url": self._site_url(p.get("pageUrl"))}
