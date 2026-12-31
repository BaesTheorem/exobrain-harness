"""Comment pages, draft plans and open houses on SpeakEasy KCMO, the city's engagement site.

A draft plan or a code change is open for comment here months before the Council
gets an ordinance, and no other source of this tool shows it. The site is a Go
Vocal platform with a public JSON interface.

INVARIANTS:
- Only the words of the city are read. The comments, the ideas and the names of
  residents are never requested.
- The link to a file is signed and expires. A file is thus known by its path, and
  a note links the page.
"""

from __future__ import annotations

import html
import json
import re
import urllib.error
from datetime import date, datetime, timedelta
from typing import Any

from . import addresses, papers
from .city import many
from .store import TZ, squeeze

API = "https://speakeasy.kcmo.gov/web_api/v1"
PAGE = "https://speakeasy.kcmo.gov/en/projects/"
TAKES = {"native_survey", "survey", "ideation", "voting", "poll", "proposals", "document_annotation", "budgeting", "common_ground"}
OPEN, RUNS, LATER, OVER = "open for comments", "in progress", "starts later", "comment period over"
WINDOW = 400          # days. A page that ended before that is history


def fetch(path: str) -> Any:
    return json.loads(papers.download(API + path, 30))


def every(path: str) -> list[dict]:
    out: list[dict] = []
    for n in range(1, 30):
        page = fetch(f"{path}?page%5Bsize%5D=100&page%5Bnumber%5D={n}")["data"]
        out += page
        if len(page) < 100:
            break
    return out


def words(value: Any) -> str:
    """The English text of a field, without the tags."""
    raw = value.get("en") if isinstance(value, dict) else value
    raw = re.sub(r"(?i)</(?:p|li|h\d|div)>|<br\s*/?>", "\n", str(raw or ""))
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return "\n".join(x for x in (squeeze(ln) for ln in text.split("\n")) if x)


def when(stamp: str | None) -> datetime | None:
    return datetime.fromisoformat(stamp).astimezone(TZ) if stamp else None


def phase(row: dict) -> dict:
    a = row["attributes"]
    start, end = when(a.get("start_at")), when(a.get("end_at"))
    if end and (end.hour, end.minute) == (0, 0):
        end -= timedelta(minutes=1)          # "until February 28, 12:00 AM" ends on February 27
    return {"id": row["id"], "title": words(a.get("title_multiloc")), "text": words(a.get("description_multiloc")),
            "start": start.date().isoformat() if start else "", "end": end.date().isoformat() if end else "",
            "takes": a.get("participation_method") in TAKES}


def letter_box(phase_id: str) -> str:
    """The question on the form of a phase that has room for a letter, or an empty string. Some forms have only short questions."""
    try:
        rows = fetch(f"/phases/{phase_id}/custom_fields")["data"]
    except urllib.error.HTTPError as e:
        if e.code >= 500:
            raise
        return ""                            # this kind of phase has no form, and that must not stop the other pages
    boxes = [squeeze(words(r["attributes"].get("title_multiloc"))) for r in rows if r["attributes"].get("input_type") in ("multiline_text", "html_multiloc")]
    return next((b for b in reversed(boxes) if re.search(r"comment|anything else|recommend|feedback|description", b, re.I)), "")


def stage(phases: list[dict], archived: bool, today: date) -> tuple[str, dict]:
    """(stage, the phase of today or an empty object)."""
    day = today.isoformat()
    now = next((p for p in reversed(phases) if p["start"] <= day and (not p["end"] or p["end"] >= day)), {})
    if archived:
        return OVER, {}
    if now:
        return (OPEN if now["takes"] else RUNS), now
    return (LATER if any(p["start"] > day for p in phases) else OVER), {}


def project(row: dict, meetings: list[dict], today: date) -> dict:
    """One page: its record for the sort, its stage, its next date and its phases."""
    a = row["attributes"]
    phases = sorted((phase(p) for p in fetch(f"/projects/{row['id']}/phases")["data"]), key=lambda p: p["start"])
    where, now = stage(phases, a.get("publication_status") == "archived", today)
    url = PAGE + a["slug"]
    lines = [f"{p['title']} ({p['start']} to {p['end'] or 'no end date'}{', takes comments' if p['takes'] else ''})\n{p['text']}".strip() for p in phases]
    lines += [f"Meeting on {m['date']}: {m['name']}, {m['place']}\n{m['text']}".strip() for m in meetings]
    dates = [{"date": m["date"], "time": m["time"], "body": m["name"], "place": m["place"], "kind": "open house", "url": url, "source": "agenda"}
             for m in meetings if m["date"] >= today.isoformat()]
    houses = list(dates)
    comments = ""
    if where == OPEN:
        comments = f"open until {now['end']}" if now["end"] else "open, with no end date"
        if now["end"]:
            dates.append({"date": now["end"], "time": "", "body": "the city stops the comments on this page", "place": "",
                          "kind": "comment deadline", "url": url, "source": "agenda"})
    title = words(a.get("title_multiloc"))
    return {
        "id": row["id"], "stage": where, "phase": now.get("title", ""), "comments": comments, "phases": phases,
        "next": min(dates, key=lambda d: (d["date"], d["time"])) if dates else None, "meetings": houses, "mail": addresses.on_page("\n".join(lines)),
        "box": letter_box(now["id"]) if where == OPEN else "",
        "ended": max((p["end"] for p in phases if p["end"]), default=(a.get("updated_at") or "")[:10]), "text": "\n\n".join(lines),
        "record": {"key": f"SE-{row['id'][:6]}", "source": "city engagement", "kind": "Comment page", "sponsor": "", "body": "SpeakEasy KCMO",
                   "title": squeeze(f"{title}. {words(a.get('description_preview_multiloc'))}"), "text": "\n\n".join(lines)[:4000],
                   "status": where, "date": (a.get("first_published_at") or a.get("created_at") or "")[:10], "url": url},
    }


def meetings() -> dict[str, list[dict]]:
    """Project id to its open houses and office hours, in order."""
    out: dict[str, list[dict]] = {}
    for e in every("/events"):
        a, owner = e["attributes"], (e["relationships"].get("project") or {}).get("data") or {}
        at = when(a.get("start_at"))
        if at and owner:
            out.setdefault(owner["id"], []).append({
                "date": at.date().isoformat(), "time": f"{at:%H:%M}", "name": words(a.get("title_multiloc")),
                "place": squeeze(a.get("address_1") or ("online" if a.get("online_link") else "")), "text": words(a.get("description_multiloc"))[:1500]})
    return {k: sorted(v, key=lambda m: (m["date"], m["time"])) for k, v in out.items()}


def pages(today: date) -> list[dict]:
    """Each page that the city published and that was active in the last WINDOW days."""
    rows = [r for r in every("/projects") if r["attributes"].get("visible_to") == "public" and r["attributes"].get("publication_status") != "draft"]
    if not rows:
        raise RuntimeError("SpeakEasy lists no project, so its interface changed")
    when_held = meetings()
    got = many(lambda r: project(r, when_held.get(r["id"], []), today), rows, 4)
    oldest = (today - timedelta(days=WINDOW)).isoformat()
    return [p for p in got if p["stage"] != OVER or p["ended"] >= oldest]


def page(project_id: str, today: date) -> dict:
    return project(fetch(f"/projects/{project_id}")["data"], meetings().get(project_id, []), today)


def files(page: dict) -> list[dict]:
    """{name, path, url} of each file that the city put on the page."""
    out = []
    for p in page["phases"]:
        for f in fetch(f"/phases/{p['id']}/files")["data"]:
            url = (f["attributes"].get("file") or {}).get("url") or ""
            path = url.split("?", 1)[0]
            if path:
                name = f["attributes"].get("name") or path.rsplit("/", 1)[-1]
                out.append({"name": squeeze(re.sub(r"_+", " ", name)), "path": path, "url": url})
    return out


def sources(page: dict) -> dict[str, str]:
    """The city's words on the page and in its files, the newest file first."""
    out = {"SpeakEasy page": f"{page['record']['title']}\n\n{page['text']}"}
    for f in reversed(files(page)):
        try:
            text, _ = papers.read(f["url"], f["path"])
        except (urllib.error.URLError, OSError):
            continue
        if text.strip():
            out[f["name"]] = text
    return out
