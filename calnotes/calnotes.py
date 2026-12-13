"""Give every Google Calendar event a note in the vault, linked both ways.

Each run reads the primary calendar for a window (yesterday to +30 days) and,
for each real event:
  1. writes Calendar/<year>/<Title> (<date>).md, with the daily note in its
     frontmatter (`daily`) and in a `**Day**:` line in the body;
  2. puts a link to that note (https page that opens `obsidian://`) at the end of the event description;
  3. puts a line for the event in a `### Calendar` section of that day's daily note,
     when the daily note exists (Templater makes daily notes, this script never does).

There is no sync token. Each run compares the whole window with the vault, so a
missed run catches up on the next one and a second run changes nothing.

INVARIANTS:
- extendedProperties.private.obsidianNote = the note path. It is the dedup key, and
  it stops a loop: our own description patch does not make a second note.
- The script edits only what it wrote: frontmatter keys in FM_KEYS, the `**Day**:`
  line, the link block in the description (between DESC_MARK and the end), and
  daily-note lines that link into Calendar/. Alex's text and `> [!alex]` callouts stay.
- A note is never deleted. A cancelled event gets `status: cancelled` and a struck line.
- Daily notes and event notes are written to a temp file, then renamed into place.
- Offline (URLError, timeout): log one line, exit 0, change nothing.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
HARNESS_ENV = HERE.parent / ".env"
TOKEN_PATH = HERE / "secrets" / "gcal-token.json"
VAULT = Path(os.environ.get("CALNOTES_VAULT", "/Users/alexhedtke/Exobrain"))
DAILY_DIR = VAULT / "Daily notes"
NOTE_ROOT = "Calendar"
API = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
TZ = ZoneInfo("America/Chicago")
PROP = "obsidianNote"
DESC_MARK = "📓 Obsidian note"
SECTION = "### Calendar"
WINDOW_BACK, WINDOW_AHEAD = 1, 30
FM_KEYS = ("type", "gcal_id", "title", "date", "start", "end", "all_day", "location",
           "attendees", "status", "daily", "gcal_link")

ROUTINE = {"sleep", "bootup routine", "walk", "wind down", "extra sleep cycle", "exercise"}
IGNORED = {"guild consulate mtg", "council mtg"}
SKIP_TYPES = {"birthday", "workingLocation", "focusTime"}


# ---------- pure logic (tested) ----------

def wanted(e: dict) -> bool:
    """A real event: not routine, not a birthday, not declined, not a Guild meeting."""
    if e.get("eventType", "default") in SKIP_TYPES:
        return False
    s = (e.get("summary") or "").strip().lower()
    if not s or s in ROUTINE or s in IGNORED:
        return False
    if re.search(r"\b(birthday|bday)\b", s):
        return False
    return not any(a.get("self") and a.get("responseStatus") == "declined" for a in e.get("attendees", []))


def start_of(e: dict) -> tuple[datetime | date, bool]:
    s = e["start"]
    if "dateTime" in s:
        return datetime.fromisoformat(s["dateTime"]).astimezone(TZ), False
    return date.fromisoformat(s["date"]), True


def logical_day(e: dict) -> date:
    """Start date in Chicago time. Before 2:00 AM counts as the previous day (vault rule)."""
    st, all_day = start_of(e)
    if all_day:
        assert isinstance(st, date)
        return st if not isinstance(st, datetime) else st.date()
    assert isinstance(st, datetime)
    return (st - timedelta(days=1)).date() if st.hour < 2 else st.date()


def ordinal(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def daily_name(d: date) -> str:
    return f"{d.strftime('%A, %B')} {ordinal(d.day)}, {d.year}"


def safe_title(s: str) -> str:
    s = re.sub(r'[\\/:*?"<>|#^\[\]]', "-", s).strip(" .-")
    return re.sub(r"\s+", " ", s)[:80] or "Untitled"


def note_rel(e: dict) -> str:
    d = logical_day(e)
    return f"{NOTE_ROOT}/{d.year}/{safe_title(e.get('summary', ''))} ({d.isoformat()}).md"


# Google Calendar renders only http(s) links as clickable, so the description link
# goes through a static page that turns its #fragment into obsidian://open?<fragment>.
# The fragment never reaches the server. Source: github.com/BaesTheorem/obsidian-open
OPEN_PAGE = "https://baestheorem.github.io/obsidian-open/#"


def obsidian_url(rel: str) -> str:
    return "obsidian://open?" + obsidian_query(rel)


def desc_url(rel: str) -> str:
    return OPEN_PAGE + obsidian_query(rel)


def obsidian_query(rel: str) -> str:
    return urllib.parse.urlencode(
        {"vault": "Exobrain", "file": rel.removesuffix(".md")}, quote_via=urllib.parse.quote)


def time_label(e: dict) -> str:
    st, all_day = start_of(e)
    if all_day:
        return "All day"
    assert isinstance(st, datetime)
    return st.strftime("%-I:%M %p")


def frontmatter(e: dict) -> dict:
    d = logical_day(e)
    attendees = [a.get("displayName") or a.get("email", "") for a in e.get("attendees", []) if not a.get("self")]
    return {
        "type": "calendar-event",
        "gcal_id": e["id"],
        "title": e.get("summary", ""),
        "date": d.isoformat(),
        "start": e["start"].get("dateTime") or e["start"].get("date"),
        "end": e.get("end", {}).get("dateTime") or e.get("end", {}).get("date"),
        "all_day": "date" in e["start"],
        "location": e.get("location", ""),
        "attendees": attendees,
        "status": e.get("status", "confirmed"),
        "daily": f"[[{daily_name(d)}]]",
        "gcal_link": e.get("htmlLink", ""),
    }


def _yaml_value(v: object) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, list):
        return "[" + ", ".join(json.dumps(x, ensure_ascii=False) for x in v) + "]"
    return json.dumps(v, ensure_ascii=False) if v != "" else '""'


def split_note(text: str) -> tuple[list[str], str]:
    """(frontmatter lines, body). Missing frontmatter gives ([], text)."""
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            return text[4:end].split("\n"), text[end + 5:]
    return [], text


def render_note(e: dict, existing: str | None) -> str:
    """New note, or the existing one with only our frontmatter keys and Day line changed."""
    fm = frontmatter(e)
    day_line = f"**Day**: {fm['daily']}"
    if existing is None:
        lines, body = [], (
            f"{day_line}\n**When**: {time_label(e)}"
            + (f" · {fm['location']}" if fm["location"] else "")
            + f"\n**Calendar**: [open in Google Calendar]({fm['gcal_link']})\n"
            + "#### Notes\n\n")
    else:
        lines, body = split_note(existing)
        body = re.sub(r"(?m)^\*\*Day\*\*: .*$", day_line, body, count=1)
    kept, seen, out = [], set(), []
    skip_list = False
    for ln in lines:
        key = ln.split(":", 1)[0] if re.match(r"^[A-Za-z_]+:", ln) else None
        if key in FM_KEYS:
            seen.add(key)
            out.append(f"{key}: {_yaml_value(fm[key])}")
            skip_list = True
            continue
        if skip_list and ln.startswith(("  ", "- ")):
            continue  # a block list under a key we own
        skip_list = False
        out.append(ln)
    kept = out + [f"{k}: {_yaml_value(fm[k])}" for k in FM_KEYS if k not in seen]
    return "---\n" + "\n".join(kept) + "\n---\n" + body


# Matches the current https link and the older obsidian:// link, so old events get rewritten.
LINK_RE = re.compile(r'(?:<br>|\s)*<a href="(?:obsidian://|' + re.escape(OPEN_PAGE) + r')[^"]*">' + re.escape(DESC_MARK) + r"</a>")


def with_desc_link(desc: str, rel: str) -> str:
    base = LINK_RE.sub("", desc)
    base = re.sub(r"(<br>|\s)+$", "", base)
    href = desc_url(rel).replace("&", "&amp;")
    link = f'<a href="{href}">{DESC_MARK}</a>'
    return f"{base}<br><br>{link}" if base else link


def desc_has_link(desc: str, rel: str) -> bool:
    found = LINK_RE.findall(desc)
    href = desc_url(rel).replace("&", "&amp;")
    return len(found) == 1 and f'href="{href}"' in found[0]


def daily_line(e: dict, rel: str) -> str:
    target = rel.removesuffix(".md")
    text = f"{time_label(e)}: [[{target}|{e.get('summary', '').strip()}]]"
    return f"- ~~{text}~~ (cancelled)" if e.get("status") == "cancelled" else f"- {text}"


OWN_LINE = re.compile(r"^- (~~)?.*\[\[" + re.escape(NOTE_ROOT) + r"/[^\]]*\]\]")


def _sort_key(line: str) -> tuple[int, int]:
    m = re.search(r"(\d{1,2}):(\d{2}) (AM|PM)", line)
    if not m:
        return (-1, 0)  # all-day first
    h = int(m.group(1)) % 12 + (12 if m.group(3) == "PM" else 0)
    return (h, int(m.group(2)))


def update_daily(text: str, add: dict[str, str], remove: set[str]) -> str:
    """add: note target -> line. remove: note targets to drop. Only our own lines change.

    The section is appended at the end when missing. Lines that do not link into
    Calendar/ (Alex's text, callouts) stay where they are.
    """
    def target_of(line: str) -> str | None:
        m = re.search(r"\[\[(" + re.escape(NOTE_ROOT) + r"/[^\]|]+)", line)
        return m.group(1) if m else None

    lines = text.split("\n")
    try:
        start = next(i for i, ln in enumerate(lines) if ln.strip() == SECTION)
    except StopIteration:
        if not add:
            return text
        body = sorted(add.values(), key=_sort_key)
        return text.rstrip("\n") + "\n" + SECTION + "\n" + "\n".join(body) + "\n"
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"^#{1,4} ", lines[i])), len(lines))
    section = lines[start + 1:end]
    own = {target_of(ln): ln for ln in section if OWN_LINE.match(ln) and target_of(ln)}
    for t in remove:
        own.pop(t, None)
    own.update(add)
    first_own = next((i for i, ln in enumerate(section) if OWN_LINE.match(ln)), len(section))
    others = [ln for ln in section if not OWN_LINE.match(ln)]
    ins = min(first_own, len(others))
    while ins > 0 and others[ins - 1] == "" and ins == len(others):
        ins -= 1
    new_section = others[:ins] + sorted(own.values(), key=_sort_key) + others[ins:]
    return "\n".join(lines[:start + 1] + new_section + lines[end:])


# ---------- I/O ----------

def log(msg: str) -> None:
    print(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".calnotes-")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def env_value(key: str) -> str | None:
    if os.environ.get(key):
        return os.environ[key]
    if HARNESS_ENV.exists():
        for line in HARNESS_ENV.read_text().splitlines():
            if line.startswith(key + "="):
                return line.split("=", 1)[1].strip().strip("'\"") or None
    return None


def access_token() -> str:
    tok = json.loads(TOKEN_PATH.read_text())
    if tok.get("access_token") and float(tok.get("expires_at", 0)) - time.time() > 300:
        return str(tok["access_token"])
    body = urllib.parse.urlencode({
        "client_id": env_value("GOOGLE_OAUTH_CLIENT_ID"), "client_secret": env_value("GOOGLE_OAUTH_CLIENT_SECRET"),
        "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"}).encode()
    with urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/token", data=body), timeout=30) as r:
        data = json.loads(r.read())
    tok |= {"access_token": data["access_token"], "expires_at": time.time() + float(data.get("expires_in", 0))}
    fd, tmp = tempfile.mkstemp(dir=TOKEN_PATH.parent)
    with os.fdopen(fd, "w") as f:
        json.dump(tok, f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, TOKEN_PATH)
    return str(tok["access_token"])


def api(method: str, path: str = "", params: dict | None = None, body: dict | None = None) -> dict:
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Authorization": f"Bearer {access_token()}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def list_window() -> list[dict]:
    now = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    params = {"timeMin": (now - timedelta(days=WINDOW_BACK)).isoformat(),
              "timeMax": (now + timedelta(days=WINDOW_AHEAD + 1)).isoformat(),
              "singleEvents": "true", "showDeleted": "true", "maxResults": "2500"}
    items, token = [], None
    while True:
        res = api("GET", params=params | ({"pageToken": token} if token else {}))
        items += res.get("items", [])
        token = res.get("nextPageToken")
        if not token:
            return items


def vault_notes() -> dict[str, Path]:
    """gcal_id -> note path, from the frontmatter of every note under Calendar/."""
    out = {}
    for p in (VAULT / NOTE_ROOT).rglob("*.md"):
        m = re.search(r'(?m)^gcal_id: "?([^"\n]+)"?$', p.read_text(errors="replace")[:2000])
        if m:
            out[m.group(1)] = p
    return out


def note_day(path: Path) -> date | None:
    return _fm_date(path.read_text(errors="replace"))


def sync(dry: bool = False) -> dict[str, int]:
    events = list_window()
    known = vault_notes()
    seen_ids = {e["id"] for e in events}
    # A note in the window whose event left the window (moved far, or deleted): fetch it.
    for gid, path in known.items():
        if gid in seen_ids:
            continue
        d = note_day(path)
        today = datetime.now(TZ).date()
        if d and today - timedelta(days=WINDOW_BACK) <= d <= today + timedelta(days=WINDOW_AHEAD):
            try:
                events.append(api("GET", "/" + urllib.parse.quote(gid)))
            except urllib.error.HTTPError as err:
                if err.code not in (404, 410):
                    raise
                events.append({"id": gid, "status": "cancelled", "summary": "", "start": {}, "_gone": True})

    counts = {"created": 0, "updated": 0, "desc": 0, "daily": 0, "pending_daily": 0}
    daily_add: dict[date, dict[str, str]] = {}
    daily_remove: dict[date, set[str]] = {}

    for e in events:
        old_path = known.get(e["id"])
        if e.get("_gone") or not e.get("start"):
            continue  # deleted outright: keep the note, nothing to update from
        if old_path is None and (e.get("status") == "cancelled" or not wanted(e)):
            continue
        # A note that exists keeps updating even if the event stops passing wanted()
        # (for example, Alex declines it later), so its daily line and status stay right.
        rel = str(old_path.relative_to(VAULT)) if old_path else note_rel(e)
        path = VAULT / rel
        existing = path.read_text() if path.exists() else None
        new_text = render_note(e, existing)
        if new_text != existing:
            counts["created" if existing is None else "updated"] += 1
            if not dry:
                atomic_write(path, new_text)
        # Description link (skip cancelled; patch only when it changes).
        props = e.get("extendedProperties", {}).get("private", {})
        desc = e.get("description") or ""
        want_desc = with_desc_link(desc, rel)
        # Gmail-made events take the PATCH but Google drops a description change (seen
        # 2026-12-12), so for those only the property is set.
        locked = e.get("eventType") == "fromGmail"
        if e.get("status") != "cancelled" and (props.get(PROP) != rel or (not locked and not desc_has_link(desc, rel))):
            counts["desc"] += 1
            if not dry:
                try:
                    api("PATCH", "/" + urllib.parse.quote(e["id"]), params={"sendUpdates": "none"},
                        body=({} if locked else {"description": want_desc})
                        | {"extendedProperties": {"private": {PROP: rel}}})
                except urllib.error.HTTPError as err:
                    log(f"description patch refused ({err.code}) for {e.get('summary')!r}; note still made")
        # Daily-note line on the current day, removed from the old day after a move.
        target = rel.removesuffix(".md")
        day = logical_day(e)
        daily_add.setdefault(day, {})[target] = daily_line(e, rel)
        if old_path is not None:
            prev = _fm_date(existing) if existing else None
            if prev and prev != day:
                daily_remove.setdefault(prev, set()).add(target)

    for day in set(daily_add) | set(daily_remove):
        p = DAILY_DIR / f"{daily_name(day)}.md"
        if not p.exists():
            counts["pending_daily"] += 1
            continue  # Templater has not made it yet; a later run adds the line
        text = p.read_text()
        new = update_daily(text, daily_add.get(day, {}), daily_remove.get(day, set()))
        if new != text:
            counts["daily"] += 1
            if not dry:
                atomic_write(p, new)
    return counts


def _fm_date(text: str) -> date | None:
    m = re.search(r'(?m)^date: "?(\d{4}-\d{2}-\d{2})', text[:2000])
    return date.fromisoformat(m.group(1)) if m else None


def main(argv: list[str]) -> int:
    dry = "--dry-run" in argv
    try:
        c = sync(dry=dry)
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        if isinstance(err, urllib.error.HTTPError) and err.code not in (429, 500, 502, 503, 504):
            raise
        log(f"offline or API unavailable ({err}); next run retries")
        return 0
    log(("DRY " if dry else "") + " ".join(f"{k}={v}" for k, v in c.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
