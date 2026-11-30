"""The event as Luma states it, and the text that goes on each mirror.

INVARIANTS:
- An event's identity is its Luma api_id, which does not change when the event moves or gets
  a new name. The slug is what a mirror's first line carries, because a person can follow it.
- Instants are whole epoch seconds everywhere inside the tool. A wall-clock string is made
  only for a platform that wants one, in the timezone that platform reads it in.
- Meetup caps a title at 80 characters (81 is refused; probed live in September 2026). The
  shortened form is what the matching compares, because it is what Meetup stores.
- Every mirror's text opens with the marker line. Adoption finds a mirror by the slug in it,
  so the line must survive a reschedule and a new title.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

MEETUP_TITLE_MAX = 80
MARKER = "Also on Luma: "
SLUG_RE = re.compile(r"(?:luma\.com|lu\.ma)/([A-Za-z0-9][A-Za-z0-9_-]{3,})")
URL_RE = re.compile(r"https?://\S+")


def epoch(iso: str) -> int:
    """Any ISO-8601 instant with an offset or a Z, as epoch seconds."""
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())


def iso_z(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def wall(ts: int, tz: str) -> str:
    """Local wall-clock 'YYYY-MM-DDTHH:MM' in ``tz``."""
    return datetime.fromtimestamp(ts, ZoneInfo(tz)).strftime("%Y-%m-%dT%H:%M")


def pretty(ts: int, tz: str) -> str:
    dt = datetime.fromtimestamp(ts, ZoneInfo(tz))
    hour = dt.hour % 12 or 12
    return f"{dt:%a %b} {dt.day}, {hour}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


@dataclass(frozen=True)
class Event:
    api_id: str
    slug: str
    title: str
    start: int
    end: int
    timezone: str
    online: bool
    public: bool
    place_id: str | None
    venue_label: str | None
    address: str | None
    venue_note: str
    address_shown: bool
    cover_url: str | None
    guests: int
    # A platform that shows a weekly series as ONE event gets one Event for the series: its
    # api_id is "series:<title key>", its slug is the calendar's, start and end are those of the
    # next date, and ``dates`` holds every (start, end) that Luma has. ``doc_id`` names the
    # real event whose text the series uses.
    dates: tuple[tuple[int, int], ...] = ()
    doc_id: str = ""

    @property
    def url(self) -> str:
        return f"https://luma.com/{self.slug}"

    @property
    def minutes(self) -> int:
        return (self.end - self.start) // 60

    @property
    def when(self) -> str:
        return pretty(self.start, self.timezone)


def from_entry(entry: dict[str, Any]) -> Event:
    """One ``entries[]`` item of Luma's calendar feed."""
    ev = entry["event"]
    geo = ev.get("geo_address_info") or {}
    return Event(
        api_id=ev["api_id"],
        slug=ev["url"],
        title=str(ev["name"]).strip(),
        start=epoch(ev["start_at"]),
        end=epoch(ev["end_at"]),
        timezone=ev.get("timezone") or "UTC",
        online=ev.get("location_type") != "offline",
        public=ev.get("visibility") == "public",
        place_id=geo.get("place_id"),
        venue_label=geo.get("address"),
        address=geo.get("full_address"),
        venue_note=str(geo.get("description") or "").strip(),
        address_shown=ev.get("geo_address_visibility") == "public" and geo.get("mode") == "shown",
        cover_url=ev.get("cover_url"),
        guests=int(entry.get("guest_count") or 0),
    )


def meetup_title(name: str) -> str:
    """Fit a Luma event name into Meetup's 80-character title field.

    A trailing parenthetical on these events is a subtitle, so dropping it leaves the name
    that members know. When this shortens a title, the full name goes into the text.
    """
    if len(name) <= MEETUP_TITLE_MAX:
        return name
    without_subtitle = re.sub(r"\s*\([^()]*\)\s*$", "", name).strip()
    if without_subtitle and len(without_subtitle) <= MEETUP_TITLE_MAX:
        return without_subtitle
    kept = (without_subtitle or name)[:MEETUP_TITLE_MAX - 3].rsplit(" ", 1)[0]
    return kept.rstrip(" ,;:-") + "..."


def series_key(title: str) -> str:
    return " ".join(title.casefold().split())


def marker(slug: str) -> str:
    return f"{MARKER}https://luma.com/{slug}"


def slug_in(text: str | None) -> str | None:
    """The Luma slug that a mirror's text points at, if it has one."""
    found = SLUG_RE.search(text or "")
    return found.group(1) if found else None


def squash(value: Any) -> Any:
    """Text compared across platforms: whitespace runs and markup noise do not count."""
    if isinstance(value, str):
        return " ".join(value.replace("\\", "").split())
    return value


# -- Luma's rich text (a ProseMirror document) -------------------------------------------------

_MD_SPECIAL = re.compile(r"([\\*_`\[\]])")


def _escape_md(text: str) -> str:
    """Escape Markdown's inline characters, but leave bare URLs whole so they still link."""
    out, last = [], 0
    for found in URL_RE.finditer(text):
        out.append(_MD_SPECIAL.sub(r"\\\1", text[last:found.start()]))
        out.append(found.group(0))
        last = found.end()
    out.append(_MD_SPECIAL.sub(r"\\\1", text[last:]))
    return "".join(out)


def _inline(nodes: list[dict[str, Any]] | None, md: bool) -> str:
    parts: list[str] = []
    for node in nodes or []:
        kind = node.get("type")
        if kind == "hardBreak":
            parts.append("\n")
            continue
        if kind != "text":
            parts.append(_inline(node.get("content"), md))
            continue
        text = str(node.get("text") or "")
        marks = {m.get("type"): (m.get("attrs") or {}) for m in node.get("marks") or []}
        href = (marks.get("link") or {}).get("href")
        if not md:
            parts.append(f"{text} ({href})" if href and href.strip("/") != text.strip("/") else text)
            continue
        lead = text[:len(text) - len(text.lstrip())]
        tail = text[len(text.rstrip()):] if text.strip() else ""
        core = _escape_md(text.strip()) if "code" not in marks else text.strip()
        if not core:
            parts.append(text)
            continue
        if "code" in marks:
            core = f"`{core}`"
        if "bold" in marks:
            core = f"**{core}**"
        if "italic" in marks:
            core = f"*{core}*"
        if "strike" in marks:
            core = f"~~{core}~~"
        if href:
            core = f"[{core}]({href})"
        parts.append(lead + core + tail)
    return "".join(parts)


def _blocks(nodes: list[dict[str, Any]] | None, md: bool, depth: int = 0) -> list[str]:
    out: list[str] = []
    for node in nodes or []:
        kind = node.get("type")
        content = node.get("content")
        if kind == "paragraph":
            text = _inline(content, md).strip()
            if text:
                out.append(text)
        elif kind == "heading":
            text = _inline(content, md).strip()
            if text:
                level = int((node.get("attrs") or {}).get("level") or 2)
                out.append(f"{'#' * min(level, 6)} {text}" if md else text)
        elif kind in ("bulletList", "orderedList"):
            lines = []
            for n, item in enumerate(content or [], 1):
                inner = _blocks(item.get("content"), md, depth + 1)
                if not inner:
                    continue
                bullet = f"{n}. " if kind == "orderedList" else "- "
                pad = "  " * depth
                first, *rest = "\n".join(inner).split("\n")
                lines.append(pad + bullet + first)
                lines.extend(pad + "  " + line.strip() if line.strip() else "" for line in rest)
            if lines:
                out.append("\n".join(lines))
        elif kind == "blockquote":
            inner = "\n\n".join(_blocks(content, md, depth))
            if inner:
                out.append("\n".join("> " + line if line else ">" for line in inner.split("\n")))
        elif kind == "horizontalRule":
            out.append("---")
        elif kind == "codeBlock":
            text = _inline(content, False)
            out.append(f"```\n{text}\n```" if md else text)
        elif kind == "image":
            src = (node.get("attrs") or {}).get("src")
            if md and src:
                out.append(f"![]({src})")
        elif content:
            out.extend(_blocks(content, md, depth))
    return out


def to_markdown(doc: dict[str, Any] | None) -> str:
    return "\n\n".join(_blocks((doc or {}).get("content"), True))


def to_text(doc: dict[str, Any] | None) -> str:
    """Plain text for the platforms that take no markup. A link keeps its address."""
    return "\n\n".join(_blocks((doc or {}).get("content"), False))


def body(ev: Event, doc: dict[str, Any] | None, *, markdown: bool, shown_title: str | None = None,
         venue_note: bool = False) -> str:
    """The text of a mirror: the marker line, the full title if the platform cut it, the
    description, and (where the platform has no field for it) the note on how to find us."""
    parts = [marker(ev.slug)]
    if shown_title is not None and shown_title != ev.title:
        parts.append(_escape_md(ev.title) if markdown else ev.title)
    text = to_markdown(doc) if markdown else to_text(doc)
    if text:
        parts.append(text)
    if venue_note and ev.venue_note:
        note = _escape_md(ev.venue_note) if markdown else ev.venue_note
        parts.append(f"How to find us: {note}")
    return "\n\n".join(parts)
