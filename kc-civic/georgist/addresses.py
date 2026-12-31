"""Where a testimony goes: the address of each body and its rule for written comments.

INVARIANTS:
- An address comes from a page or a paper of the body itself. The constants were read
  there on 2026-12-30. `state["addresses"]` has what the last runs read, and that wins.
- An address that holds the name of a person is not in this repo. A run reads it from the
  public page of the office and keeps it in state.json.
- A body that publishes no address gets no guess. The note says where the text can go.
"""

from __future__ import annotations

import html
import re
from typing import Any

COUNCIL = "public.testimony@kcmo.org"       # the head of each committee agenda
PLAN_COMMISSION = "publicengagement@kcmo.org"   # the docket of the City Plan Commission, and the page of the Board of Zoning Adjustment
PORT_KC = "commissioners@portkc.com"        # the head of each Port KC agenda
LAND_BANK = "landbank@kcmo.org"             # kcmo.gov, Land Bank and Homesteading Authority
PLANNING = "planning@kcmo.org"              # kcmo.gov, City Planning and Development
HALL = "https://www.kcmo.gov/city-hall/"
MEMBERS = f"{HALL}city-officials/city-council-members"
PROJECTS = {"on the move": f"{HALL}departments/city-planning-development/kc-on-the-move",
            "bikeways": f"{HALL}departments/bikeways-trails-plan"}      # city pages that name the staff of a plan

MAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.(?:org|com|gov|net|us)", re.I)     # a docket prints "kcmo.orgat least 24 hours"
WRITTEN = re.compile(r"(?:written (?:testimony|comments?)|testify in writing)\b", re.I)
ASKED = re.compile(r"comment|feedback|question|your input|testimony", re.I)
SERVICE = re.compile(r"accommodation|interpret|translat|accessib|\b311\b", re.I)
AGENCY = re.compile(r"/land-development/([a-z0-9-]+)/?$")
AGENCIES = {"industrial-development-authority": "IDA", "chapter-353": "353"}
PLANS = re.compile(r"area plan|corridor plan|place type|design guideline|zoning|urban (?:farm|agricultur)", re.I)


def in_agenda(text: str) -> str:
    """The address to which an agenda sends written testimony, or an empty string."""
    for m in WRITTEN.finditer(text):
        mail = MAIL.search(text, m.end(), m.end() + 120)
        if mail:
            return mail.group(0).lower()
    return ""


def on_page(text: str) -> str:
    """The city address to which a comment page sends comments or questions. Most addresses on these pages are for an interpreter or for access."""
    for m in MAIL.finditer(text):
        before = text[max(0, m.start() - 160): m.start()]
        if m[0].lower().endswith("@kcmo.org") and ASKED.search(before) and not SERVICE.search(before):
            return m[0].lower()
    return ""


def words(page: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"(?s)<(script|style)\b.*?</\1>|<[^>]+>", " ", page)))


def edc_staff(pages: list[dict]) -> dict[str, str]:
    """Agency to the address of its staff on its EDC page: the executive director when the page names one, else the first EDC address."""
    out: dict[str, str] = {}
    for p in pages:
        where = AGENCY.search(p["link"])
        if not where:
            continue
        raw = html.unescape(p["content"]["rendered"])
        text = words(raw)
        mails = [m for m in MAIL.findall(" ".join(re.findall(r"mailto:([^\"'?]+)", raw)) + " " + text)
                 if re.search(r"@(?:edckc|pieakc)\.com$", m, re.I) and not m.lower().startswith("eats@")]
        head = text.find("Executive Director")
        chief = MAIL.search(text, head, head + 90) if head >= 0 else None
        mail = chief.group(0) if chief and chief.group(0) in mails else next(iter(mails), "")
        if mail:
            out[AGENCIES.get(where[1], where[1].upper())] = mail.lower()
    return out


def page_links(page: str) -> list[str]:
    return [html.unescape(h).strip() for h in re.findall(r"<a\b[^>]*?href=[\"']([^\"']+)", page, re.I)]


def page_title(page: str) -> str:
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", page)
    return re.sub(r"\s+", " ", html.unescape(m[1])).strip() if m else ""


def member_pages(page: str) -> list[str]:
    """The page of each member, from the page that shows them all."""
    found = (re.search(r"/city-council-members/[\w-]+", h) for h in page_links(page))
    return sorted({f"{MEMBERS.rsplit('/', 1)[0]}{m[0]}" for m in found if m})


def staff_mail(page: str) -> list[str]:
    """The mail links on a page. The link that shares the page has a subject and a text, and no address before them."""
    return list(dict.fromkeys(m[0].lower() for h in page_links(page) if h.lower().startswith("mailto:") and (m := MAIL.search(h.split("?", 1)[0]))))


MEMBER = re.compile(r"(?:Council(?:man|woman|member|person)|Mayor Pro[ -]?Tem) ([^(|]+?) *[(|]", re.I)     # "Fourth District Councilmember First Last | CITY OF"


def member_mail(title: str, mails: list[str]) -> str:
    """The address that the office of a Council member publishes: the member's own, or that of the aide when the page has no other.

    Some pages have the two of them, so the name in the page title decides. A page of a different kind gives an empty string.
    """
    who = MEMBER.search(f"{title} |")
    if not who:
        return ""
    names = re.findall(r"[A-Za-z]+", who[1].lower().replace("'", "").replace("\u2019", ""))

    def is_own(mail: str) -> bool:
        return re.sub(r"\W", "", mail.split("@")[0]).lower() in ("".join(names), "".join(n[0] for n in names))

    return next((m.lower() for m in mails if is_own(m)), mails[0].lower() if mails else "")


def route(it: dict, found: dict[str, Any]) -> dict[str, Any]:
    """{mail, who, rule, page, members}: where the text of one item goes. `mail` is empty when no address is published."""
    n, source = it.get("next") or {}, it.get("source", "")
    council = found.get("council") or COUNCIL
    if source == "council":
        out: dict[str, Any] = {"mail": council, "rule": "The clerk gives it to the committee and puts it in the public record of the file."}
        if n.get("kind") == "council vote":
            out["members"] = found.get("members") or []
            out["rule"] = "The clerk puts it in the public record of the file. The full Council usually takes no testimony, so also write to the members."
        return out
    if source == "plan case":
        if it.get("stage") == "to council":
            return {"mail": council, "rule": "The hearing of this case is over, and the Council has no ordinance number for it yet. When the number comes, "
                    "the program writes a new text with it. Use this one only if you do not want to wait."}
        mail = found.get("cpc") or PLAN_COMMISSION
        if it["key"].startswith("CD-BZA"):
            return {"mail": mail, "rule": "The Board of Zoning Adjustment wants papers by 5:00 PM, five business days before the hearing, with the case number in the subject."}
        return {"mail": mail, "rule": "It must arrive at least 24 hours before the hearing, with the case number in the subject. If you speak, the Commission asks for your name and address first."}
    if source == "city engagement":
        own, text = it.get("page_mail") or "", f"{it.get('short', '')} {it.get('title', '')}"
        plan = next((name for name in PROJECTS if name in text.lower() and found.get("projects", {}).get(name)), "")
        mail, who = ((own, "the address on the page") if own else (LAND_BANK, "the Land Bank and Homesteading Authority office") if re.search(r"land bank|homesteading", text, re.I)
                     else (",".join(found["projects"][plan]), "the project managers on the city's page of this plan") if plan
                     else (PLANNING, "the City Planning and Development Department") if PLANS.search(text) else ("", ""))
        if it.get("box"):
            return {"mail": mail, "who": who, "page": it["url"], "rule": f"Paste the text in the box \"{it['box']}\", because the city counts the comments there. It can ask for an account."}
        short = f"The form on the [page]({it['url']}) has only short questions and no room for a letter. The city counts those answers, so answer them too."
        return {"mail": mail, "who": who, "rule": f"This is {who}. {short}" if mail else f"The city publishes no e-mail address for this page. {short}"}
    if source == "zoning code page":
        return {"mail": PLANNING, "rule": "This is the address of the City Planning and Development Department, which writes the zoning code."}
    late = "" if n else " No agenda lists this item now, so ask first if the board still has it."
    if source == "Port KC":
        return {"mail": found.get("port_kc") or PORT_KC, "rule": f"The Port KC Board reads it when it arrives at least 3 hours before the meeting.{late}"}
    if source in ("EDC board", "EDC paper"):
        staff = found.get("edc") or {}
        agency = re.match(r"EDC-\d{4}-\d\d-\d\d-([A-Z0-9]+)-", it["key"])
        mail = staff.get(agency[1], "") if agency else ""
        rule = "This board publishes no address for testimony. This is the staff address on its EDC page, so ask them to give the text to the board."
        return {"mail": mail, "rule": f"{rule if mail else 'This board publishes no address. Use the contact form on edckc.com.'}{late}"}
    text = f"{n.get('body', '')} {it.get('body', '')} {it.get('last_line', '')}"
    if re.search(r"zoning adjustment|plan commission", text, re.I):
        return {"mail": found.get("cpc") or PLAN_COMMISSION, "rule": "Put the case number in the subject."}
    if re.search(r"land bank|homesteading", text, re.I):
        return {"mail": LAND_BANK, "rule": "This is the address of the Land Bank and Homesteading Authority office. Ask them to give the text to the board."}
    return {"mail": "", "rule": "The city publishes no address for this board. Call 311 and ask for its staff."}
