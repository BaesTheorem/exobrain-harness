"""Business that starts before the Council sees it: planning cases, the City Plan
Commission docket, Port KC, the EDC boards and the zoning code amendment list.

INVARIANTS:
- Each source fails alone. A source that does not answer goes into `faults`, keeps
  its old cursor, and does not stop the others.
- The pages behind a Cloudflare challenge (edckc.com, kcmo.gov) are read in one
  browser pass, at most one time in WALLED_HOURS. After a few fast requests the EDC
  site refuses all of them, so one request gives the text of all its pages.
- The date in an agenda decides its meeting. The EDC calendar page of the TIF meeting
  of 2027-01-13 showed the agenda of 2026-08-12, so no meeting page is used.
- The GIS hearing table (CPD/DevCaseHearings) is not used: it stopped at the
  hearing of 2026-01-07. The case layer is current.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from typing import Any

from kccivic import edc, walled
from kccivic.model import TZ

from . import addresses, papers
from .store import squeeze

GIS = "https://mapd.kcmo.org/kcgis/rest/services"
CASES = f"{GIS}/CPD/DevelopmentCases/MapServer/0"
CASE_YEARS = 3
PORT_KC = "https://portkc.com/resources-and-documents/"
EDC_HOME = "https://edckc.com/"
EDC_ICS = "https://edckc.com/?post_type=tribe_events&ical=1&eventDisplay=list"
EDC_MEDIA = "https://edckc.com/wp-json/wp/v2/media?per_page=40&orderby=date"
EDC_PAGES = "https://edckc.com/wp-json/wp/v2/pages?per_page=100&orderby=modified&_fields=link,content"
CPC_PAGE = "https://www.kcmo.gov/cpc"
CODE_PAGE = ("https://www.kcmo.gov/city-hall/departments/city-planning-development/"
             "development-management/chapter-88-code-amendments")
EDC_BOARDS = re.compile(r"\b(TIF|Tax Increment|PIEA|Planned Industrial|LCRA|Land Clearance|MODESA|CCED|Central City|EEZ|"
                        r"Enhanced Enterprise|Industrial Development Authority|IDA)\b", re.I)
BODIES = {"TIF": "TIF Commission", "LCRA": "LCRA board", "PIEA": "PIEA board", "MODESA": "Downtown Economic Stimulus Authority",
          "CCED": "Central City Economic Development board", "IDA": "Industrial Development Authority"}
WALLED_HOURS = 20
FRESH_DAYS = 45      # a paper older than this is history, and the Council files tell it better
EDC_READS = 6        # papers in one pass. The next pass takes the rest
OFFICE_DAYS = 30     # the addresses of the Council members and of the staff of a plan are read again after so many days


def layer(url: str, where: str = "1=1", fields: str = "*") -> list[dict]:
    """Every row of a GIS layer, as attribute objects."""
    out: list[dict] = []
    while True:
        q = urllib.parse.urlencode({"where": where, "outFields": fields, "returnGeometry": "false", "f": "json",
                                    "resultOffset": len(out), "resultRecordCount": 1000, "orderByFields": "OBJECTID"})
        got = json.loads(papers.download(f"{url}/query?{q}", 60))
        if got.get("error"):
            raise RuntimeError(f"GIS {url}: {got['error']}")
        rows = [f["attributes"] for f in got.get("features", [])]
        out += rows
        if not rows or not got.get("exceededTransferLimit"):
            return out


def _day(ms: Any) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).astimezone(TZ).date().isoformat() if ms else ""


def plan_cases(today: date) -> list[dict]:
    """The planning cases that are open now. The layer keeps some cases from 2006, so old ones are left out."""
    oldest = (today - timedelta(days=365 * CASE_YEARS)).isoformat()
    out = []
    for r in layer(CASES):
        applied = _day(r.get("APPLICATIONDATE"))
        if not r.get("PLANNUMBER") or applied < oldest:
            continue
        kind = squeeze(r.get("WORKCLASS")) or squeeze(r.get("PLANTYPE"))
        out.append({
            "key": r["PLANNUMBER"].strip(), "source": "plan case", "kind": kind, "sponsor": "",
            "body": squeeze((r.get("PLANTYPE") or "").replace("CPDM - ", "").replace("CPLD - ", "")),
            "title": squeeze(f"{r.get('PROJECTNAME') or ''}. {r.get('DESCRIPTION') or ''}"),
            "status": squeeze(r.get("STATUS")), "date": applied, "text": "",
            "url": f"https://compasskc.kcmo.org/EnerGov_Prod/SelfService#/plan/{(r.get('PLPLANID') or '').lower()}",
        })
    return out


# ---------------------------------------------------------------- Port KC

PORT_DOC = re.compile(r'href="([^"]+?/(\d{4})[-_](\d{2})[-_](\d{2})[^"/]*?(agenda|presentation)[^"/]*\.pdf)"', re.I)


def port_kc_links(page: str) -> dict[str, dict[str, str]]:
    """Meeting date to {agenda: url, presentation: url}. The newest upload of a kind comes last on the page."""
    out: dict[str, dict[str, str]] = {}
    for m in PORT_DOC.finditer(page):
        day = f"{m.group(2)}-{m.group(3)}-{m.group(4)}"
        out.setdefault(day, {})[m.group(5).lower()] = m.group(1).replace("&amp;", "&")
    return out


def port_kc(seen: dict, today: date, back: int = 60) -> tuple[list[dict], dict]:
    """New Port KC board papers. `seen` is the date to the links that a run read before."""
    links = port_kc_links(papers.download(PORT_KC).decode("utf-8", "replace"))
    if not links:
        raise RuntimeError("Port KC: the page lists no agenda, so its format changed")
    out = []
    for day, docs in sorted(links.items()):
        if day < (today - timedelta(days=back)).isoformat() or seen.get(day) == docs:
            continue
        sources = {}
        for name, url in docs.items():
            text, how = papers.read(url)
            if text.strip():
                sources[f"Port KC {name} {day}"] = text
            elif how.startswith("not available"):
                raise RuntimeError(f"Port KC {name} {day}: {how}")
        if sources:
            out.append({"id": f"PORTKC-{day}", "source": "Port KC", "body": "Port KC Board of Commissioners", "date": day,
                        "url": docs.get("agenda") or docs.get("presentation") or PORT_KC, "sources": sources})
    return out, links


# ---------------------------------------------------------------- pages behind the challenge

WRITTEN = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
           r"\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}\b")
DAY = re.compile(rf"\b{WRITTEN}", re.I)
CLOCK = re.compile(r"\b(\d{1,2}):(\d\d)\s*([ap])\.?\s?m\b", re.I)
SESSION = re.compile(rf"\bMEETING\s+ON\s+({WRITTEN})", re.I)
MONTH = re.compile(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?=\.? \d)")
LATER = re.compile(r"^Continu\w+.*? to ([A-Z][a-z]+\.? \d{1,2},? \d{4})")
CASE = re.compile(r"Case\s+No\.?\s+([A-Z]{2,4}-[A-Za-z]+-\d{4}-\d{3,6})\s*-\s*(.*?)(?=Case\s+No\.?\s+[A-Z]{2,4}-|\Z)", re.S)


def parse_docket(text: str) -> tuple[str, dict[str, dict]]:
    """(hearing date, case number to {name, request, staff, until}) from the City Plan Commission docket.

    `until` is the date to which the staff wants to move the case, when the docket gives one.
    """
    day = first_day(text)
    cases = {}
    for m in CASE.finditer(text):
        body = squeeze(m.group(2))
        name, _, rest = body.partition(" - ")
        staff = re.search(r"Staff Recommendation:\s*(.+?)(?=\s*(?:Applicant|Required Quorum):|$)", body)
        view = MONTH.sub(lambda w: w.group(0).capitalize(), staff.group(1)[:90].strip().capitalize()) if staff else ""
        until = LATER.search(view)
        cases[m.group(1)] = {"name": name, "request": re.split(r"\s*Staff Recommendation:", rest)[0], "staff": view,
                             "until": _written_day(until.group(1)) if until else ""}
    return day, cases


def _written_day(text: str) -> str:
    """The ISO date in "Jan 06, 2027", "January 6, 2027" or "DECEMBER 7TH, 2026"."""
    m = re.match(r"([a-z]{3})[a-z]*\.?\s+(\d{1,2})[a-z]*,?\s+(\d{4})", text, re.I)
    try:
        return datetime.strptime(" ".join(m.groups()), "%b %d %Y").date().isoformat() if m else ""
    except ValueError:
        return ""


def first_day(text: str) -> str:
    """The first written date in a text, as an ISO date."""
    m = DAY.search(text)
    return _written_day(m.group(0)) if m else ""


def edc_meetings(ics: str, today: date, ahead: int = 60) -> list[dict]:
    out = []
    for ev in edc.parse_ics(ics):
        start, name = ev.get("DTSTART"), squeeze(ev.get("SUMMARY"))
        if not isinstance(start, datetime) or not EDC_BOARDS.search(name):
            continue
        if today <= start.date() <= today + timedelta(days=ahead):
            out.append({"date": start.date().isoformat(), "time": f"{start:%H:%M}", "body": name,
                        "place": squeeze(ev.get("LOCATION")), "url": squeeze(ev.get("URL")),
                        "cancelled": "cancel" in f"{name} {ev.get('DESCRIPTION', '')} {ev.get('STATUS', '')}".lower()})
    return sorted(out, key=lambda e: (e["date"], e["time"]))


def meetings_of(key: str, calendar: list[dict]) -> list[dict]:
    """The meetings on the EDC calendar of the board whose paper gave this item. The calendar writes "TIF Board Meeting"."""
    m = re.match(r"EDC-\d{4}-\d\d-\d\d-([A-Z0-9]+)-", key)
    return [e for e in calendar if m and e["body"].startswith(f"{m[1]} Board")]


def _goto(pg: Any, url: str) -> None:
    pg.goto(url, timeout=45_000, wait_until="domcontentloaded")
    for _ in range(16):
        if "Just a moment" not in pg.title():
            break
        pg.wait_for_timeout(1000)
    else:
        raise RuntimeError(f"{url}: the site did not pass the browser check")


def _page_text(pg: Any) -> str:
    """The body text of a kcmo.gov page, without the menu (the menu ends at the Print link)."""
    text = pg.evaluate("() => document.body.innerText")
    return text.rsplit("\nPrint\n", 1)[-1]


JS_LINKS = "() => [...document.querySelectorAll('a[href]')].map(a => [a.innerText.trim(), a.href])"


def walled_pass(state: dict, today: date) -> tuple[list[dict], list[str]]:
    """One browser pass over the EDC and kcmo.gov. Returns (new papers, faults) and updates `state`."""
    found: list[dict] = []
    faults: list[str] = []
    with walled.browser_page(EDC_HOME) as pg:
        for step in (_edc_feed, _edc_documents, _edc_uploads, _cpc_docket, _code_page, _offices):
            try:
                # Each step adds a paper to `found` as soon as it has the text. A later
                # fault in the same step then cannot drop a paper that is marked as seen.
                step(pg, state, today, found)
            except Exception as e:  # noqa: BLE001 - one page must not stop the others; the fault is reported
                faults.append(f"{step.__name__.strip('_')}: {squeeze(str(e))[:160]}")
    return found, faults


def _edc_feed(pg: Any, state: dict, today: date, found: list[dict]) -> None:
    meetings = edc_meetings(walled.page_fetch_text(pg, EDC_ICS), today)
    if not meetings:
        raise RuntimeError("the calendar feed has no board meeting in the next 60 days")
    state["edc_meetings"] = meetings


ANCHOR = re.compile(r"<a\b[^>]*?href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", re.I | re.S)
DOCUMENT = re.compile(r"\.(?:pdf|docx)\b|drive\.google\.com/file|dropbox\.com/scl", re.I)
AGENCY = re.compile(r"/land-development/([a-z0-9-]+)/(.*)$")
BUTTON = re.compile(r"(?:read|download|view|click|see|open)\b.{0,20}$", re.I)


def edc_documents(pages: list[dict], year: int) -> dict[str, dict[str, Any]]:
    """Each document on the agency pages: address to {name, agency, live}.

    A live file can change under the same address ("Mins for 2026.pdf"). The plans and the
    minutes of old years do not, so for them only a new address counts.
    """
    out: dict[str, dict[str, Any]] = {}
    for p in pages:
        where = AGENCY.search(p["link"])
        if not where:
            continue
        agency = {"industrial-development-authority": "IDA", "chapter-353": "353"}.get(where[1], where[1].upper())
        for href, words in ANCHOR.findall(p["content"]["rendered"]):
            url = urllib.parse.urljoin(EDC_HOME, html.unescape(href).strip())
            if not DOCUMENT.search(url):
                continue
            file = urllib.parse.unquote(url.split("?")[0].rsplit("/", 1)[-1])
            name = squeeze(html.unescape(re.sub(r"<[^>]+>", " ", words)))
            years = [int(y) for y in re.findall(r"(?<!\d)((?:19|20)\d\d)(?!\d)", f"{name} {file}")]
            out.setdefault(url, {
                "name": file.rsplit(".", 1)[0] if not name or BUTTON.match(name) else name, "agency": agency,
                "live": not where[2] and "amazonaws.com" in url and not (years and max(years) < year - 1)})
    return out


def edc_papers(doc: dict[str, Any], url: str, text: str, posted: str, today: date) -> list[dict]:
    """The board papers in one document. An agenda and the minutes carry their own dates, and an old one gives nothing."""
    agency, body = doc["agency"], BODIES.get(doc["agency"], f"{doc['agency']} board")
    oldest = (today - timedelta(days=FRESH_DAYS)).isoformat()
    if re.search(r"\bmin(?:ute)?s\b", doc["name"], re.I):
        heads = list(SESSION.finditer(text))
        ends = [h.start() for h in heads[1:]] + [len(text)]
        parts = [(_written_day(h.group(1)), text[h.start():end]) for h, end in zip(heads, ends, strict=True)]
        return [{"id": f"EDC-{day}-{agency}-MINUTES", "source": "EDC board", "body": body, "date": day, "url": url,
                 "sources": {f"{body} minutes {day}": part}} for day, part in parts if day >= oldest]
    if re.search(r"agenda", f"{doc['name']} {url}", re.I):
        day, clock = first_day(text[:2500]), CLOCK.search(text[:2500])
        if not day:
            raise RuntimeError(f"the agenda \"{doc['name']}\" gives no date")
        hour = (int(clock[1]) % 12 + (12 if clock[3].lower() == "p" else 0)) if clock else 0
        return [{"id": f"EDC-{day}-{agency}", "source": "EDC board", "body": body, "date": day, "time": f"{hour:02d}:{clock[2]}" if clock else "",
                 "url": url, "sources": {f"{body} agenda {day}": text}}] if day >= oldest else []
    return [{"id": f"EDC-DOC-{hashlib.sha256(url.encode()).hexdigest()[:8]}", "source": "EDC paper", "body": body, "date": posted,
             "url": url, "sources": {doc["name"]: text}}]


def _edc_documents(pg: Any, state: dict, today: date, found: list[dict]) -> None:
    """The papers on the agency pages that are new, or that changed under the same address."""
    pages = json.loads(walled.page_fetch_text(pg, EDC_PAGES))
    docs = edc_documents(pages, today.year)
    if not docs:
        raise RuntimeError("the agency pages have no document, so their format changed")
    offices = state.setdefault("addresses", {})
    offices["edc"] = addresses.edc_staff(pages) or offices.get("edc", {})
    seen = state.setdefault("edc_docs", {})
    first = not seen
    live = [u for u, d in docs.items() if d["live"]]
    with ThreadPoolExecutor(6) as ex:
        stamps = dict(zip(live, ex.map(papers.stamp, live), strict=True))
    oldest = (today - timedelta(days=FRESH_DAYS)).isoformat()
    reads = 0
    for url, doc in docs.items():
        tag, posted = stamps.get(url, ("", ""))
        if url in seen and (not tag or tag == seen[url]) or url in state.get("edc_uploads", []):
            continue
        if first and posted < oldest:                  # the archive, on the first pass
            seen[url] = tag
            continue
        reads += 1
        if reads > EDC_READS:
            continue
        text = _paper(pg, url)
        if text.strip():
            papers.keep(url, text)
            found += edc_papers(doc, url, text, posted or today.isoformat(), today)
        seen[url] = tag


def _paper(pg: Any, url: str) -> str:
    drive = walled.DRIVE_RE.search(url)
    if drive:
        data = papers.download(f"https://drive.google.com/uc?export=download&id={drive.group(1)}")
    elif "edckc.com" in url or "kcmo.gov" in url:
        data = walled.page_fetch_bytes(pg, url)
    else:
        data = papers.download(url)
    return papers.to_text(data)[0]


def _edc_uploads(pg: Any, state: dict, today: date, found: list[dict]) -> None:
    """PDFs that the EDC put on its site since the last pass."""
    rows = json.loads(walled.page_fetch_text(pg, EDC_MEDIA))
    seen = state.setdefault("edc_uploads", [])
    first = not seen
    for r in rows:
        url = re.sub(r"^t+ps://", "https://", r.get("source_url") or "")
        if r.get("mime_type") != "application/pdf" or not url or url in seen or url in state.get("edc_docs", {}):
            continue
        name = squeeze((r.get("title") or {}).get("rendered"))
        age = (today - date.fromisoformat((r.get("date") or today.isoformat())[:10])).days
        if not first or age <= 45:
            text = _paper(pg, url)
            if text.strip():
                papers.keep(url, text)
                found.append({"id": f"EDC-DOC-{hashlib.sha256(url.encode()).hexdigest()[:8]}", "source": "EDC paper",
                            "body": "Economic Development Corporation", "date": (r.get("date") or "")[:10], "url": url,
                            "sources": {name or url.rsplit("/", 1)[-1]: text}})
        seen.append(url)
    del seen[:-400]


def _cpc_docket(pg: Any, state: dict, today: date, found: list[dict]) -> None:
    """The docket gives a hearing date and a staff view to a planning case. It adds no item of its own."""
    _goto(pg, CPC_PAGE)
    pg.wait_for_timeout(1500)
    links = [h for t, h in pg.evaluate(JS_LINKS) if "docket" in t.lower() and walled.DRIVE_RE.search(h)]
    if not links:
        raise RuntimeError("the City Plan Commission page has no docket link")
    if state.get("cpc", {}).get("url") == links[0]:
        return
    text = _paper(pg, links[0])
    day, cases = parse_docket(text)
    if not day or not cases:
        raise RuntimeError("the docket has no date or no case, so its format changed")
    state["cpc"] = {"url": links[0], "date": day, "cases": cases, "mail": addresses.in_agenda(text)}


def _code_page(pg: Any, state: dict, today: date, found: list[dict]) -> None:
    _goto(pg, CODE_PAGE)
    pg.wait_for_timeout(1500)
    # The feedback form loads late or not at all, so it must not be a part of the mark.
    text = re.split(r"\n[^\n]*Feedback Form|\nContact Us\n", _page_text(pg))[0].strip()
    if len(text) < 100:
        raise RuntimeError("the code amendment page is empty")
    mark = hashlib.sha256(squeeze(text).encode()).hexdigest()[:16]
    if state.get("code_page") == mark:
        return
    papers.keep(CODE_PAGE, text)
    state["code_page"] = mark
    found.append({"id": f"CODE88-{today.isoformat()}", "source": "zoning code page", "body": "City Planning and Development",
                  "date": today.isoformat(), "url": CODE_PAGE, "sources": {"Zoning code amendments in progress": text}})


def _offices(pg: Any, state: dict, today: date, found: list[dict]) -> None:
    """The addresses that hold a name: the Council members, and the staff of a plan. Only state.json gets them."""
    offices = state.setdefault("addresses", {})
    if offices.get("at", "") > (today - timedelta(days=OFFICE_DAYS)).isoformat():
        return

    _goto(pg, addresses.MEMBERS)

    def get(url: str) -> str:
        try:
            return walled.page_fetch_text(pg, url)
        except RuntimeError:                     # the city keeps links to pages that it removed
            return ""

    pages = [get(url) for url in addresses.member_pages(pg.content())]
    members = {addresses.member_mail(addresses.page_title(p), addresses.staff_mail(p)) for p in pages} - {""}
    if len(members) < 8:
        raise RuntimeError(f"only {len(members)} pages of the Council members give an address, so their format changed")
    projects = {name: addresses.staff_mail(get(url)) for name, url in addresses.PROJECTS.items()}
    offices.update(members=sorted(members), projects=projects, at=today.isoformat())
