#!/usr/bin/env python3
"""Place, class and write the postings that nearby.py collected (its `report` stage).

Placement. A posting is only as precise as its location fields, so each row gets a tier:

    A  street address, measured. The Census geocoder gives the point. Indeed's own point
       and the polygon of the posting's ZIP must agree with it.
    B  no usable street, but the ZIP or the city lies wholly inside the circle, or a
       Craigslist map pin that only that post uses
    C  a city or a straddling ZIP only, and every known site of that employer there is inside
    D  the employer has sites inside and outside            -> maybe file
    E  no site is known for the employer                    -> maybe file
    F  measured, but on the edge or with two points that disagree -> maybe file

A row in D or E gets `chance_inside`: the share of measured postings in the same ZIP (or
the same city) that lie inside the circle. It is a prior: the row itself has no measured
point. When that
share is LIKELY or more for a straddling ZIP, its ZIP-only rows move to tier C.

A ZIP that holds more ZIP-only rows than street rows is a city default (an employer feed
that writes the same ZIP for each job in the city). Such a ZIP says nothing, so its rows
are placed as city-only rows.

City polygons come from Census TIGERweb (incorporated places). They put a city-only row
in or out when the whole city is in or out, and they decide if a "City, ST" in a title
is another place.

Known sites of an employer come from four places: the street rows of that employer in the
harvest, its street rows in the rest of the swept cities (far.jsonl: the far stores of a
chain), the head-office address on its Indeed company page, and the hand-kept
state/nearby/sites.json (its shape is in nearby-sites.example.json).

Sources. Indeed rows are the base. Rows from the open applicant-system dataset (ats.jsonl)
and from the Workday boards of state/nearby/boards.json (boards.jsonl) join as "Employer
board" rows, and a row that Indeed also holds (same employer, same title) is dropped.
Craigslist rows carry a map pin. A pin that three or more posters share is the default pin
of a district, so such a row is placed as a city-only row.

Classes. Food and drink work is removed on three signals (Indeed's occupation tree, its
workplace labels, and name patterns). Remote work is removed on the work-model labels and
the title. A posting whose title names another city is removed. Each removed row goes to
the excluded file with its reason, so a wrong rule is visible there.

Facts measured 2026-12-02 that shape the rules:

  * 921 street values: Census matched 709. Median offset from Indeed's point 0.034 mi,
    95th percentile 0.21 mi. 20 differed by more than 1 mi: Indeed centroids behind real
    street text, and Census false matches on short street names. Thus the ZIP polygon check.
  * `streetAddress` holds junk ("Remote", "TBD", "PO Box", a city name) and packed values
    ("Hospital name | 5830 NW Barry Rd | Kansas City | MO").
  * The attribute label "Bar" is the legal bar on 58 of 123 rows. It is not a food signal.
    "Grocery store" alone marks general stores too, so it is a flag and not a removal.
  * Indeed's occupation tree has 22 top groups, and 96% of rows carry exactly one.
  * `compensation.estimated` was empty on all 7,909 rows. Every pay figure is the employer's.
  * Two sweeps 20 minutes apart shared 7,731 of 7,909 keys. The report reads every
    indeed*.jsonl in the run folder and merges them.
  * Indeed had no row for a hospital inside the circle that had 310 openings on its own
    Workday board. Of 1,831 dataset rows that name a swept city, Indeed held 435.
  * A feed writes one ZIP for each job in a city: one ZIP had 143 ZIP-only rows and 20
    street rows, and a national retailer had 15 rows there and no store. Thus the
    city-default rule above.
  * With far.jsonl, 45 rows of chains left the kept file for the maybe file (one known
    store inside, seven outside).
"""

from __future__ import annotations

import collections
import csv
import datetime as dt
import io
import json
import re
import statistics
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import comp_floors
import nearby as nb

EDGE = 0.25          # miles outside the circle that still go to the maybe file
LIKELY = 0.90        # a straddling ZIP with this share of measured postings inside puts its ZIP-only rows in tier C
LIKELY_N = 50        # and with at least this number of measured postings
AGREE = 0.35         # miles: two geocoders this close agree
ZIP_SLACK = 0.25     # miles outside a ZIP polygon that still count as inside it (2010 polygons)
CENSUS = "https://geocoding.geo.census.gov/geocoder/locations/addressbatch"
PER_YEAR = {"HOUR": 2080, "DAY": 260, "WEEK": 52, "MONTH": 12, "YEAR": 1}
BULK = 100           # postings by one out-of-state employer at one address that count as a bulk listing
TIGER = ("https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Places_CouSub_ConCity_SubMCD/"
         "MapServer/4/query?")
FIPS = dict(zip("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM "
                "NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split(),
                "01 02 04 05 06 08 09 10 11 12 13 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32 33 34 35 "
                "36 37 38 39 40 41 42 44 45 46 47 48 49 50 51 53 54 55 56".split(), strict=True))

# ---------------------------------------------------------------- vocabularies

FOOD_TOP = "Food & Beverage Occupations"
FOOD_SETTING = {
    "Food & beverage industry", "Food industry", "Restaurant", "Quick service & fast food restaurant",
    "Fast casual restaurant", "Casual dining restaurant", "Fine dining restaurant",
    "Food & beverage production", "Food Processing Plant", "Food delivery", "Bakery", "Coffee shop",
}
FOOD_SETTING_RE = re.compile(
    r"restaurant$|^(brewery|winery|distillery|liquor store|caf[eé]|cafeteria|pizzeria|supermarket|"
    r"food truck|catering company|sports bar|nightclub|bar & grill)$", re.I)
FOOD_EMPLOYER = re.compile(r"""\b(
    mcdonald's|chipotle|starbucks|panera|taco\ bell|wendy'?s|chick-fil-a|jimmy\ john|sonic\ drive|popeyes|
    burger\ king|kfc|subway|domino'?s|papa\ john|dunkin|whataburger|raising\ cane|five\ guys|ihop|applebee|
    chili'?s|olive\ garden|red\ lobster|cheesecake\ factory|buffalo\ wild\ wings|wingstop|arby'?s|dairy\ queen|
    culver'?s|freddy'?s|panda\ express|qdoba|first\ watch|cracker\ barrel|texas\ roadhouse|longhorn\ steakhouse|
    red\ robin|waffle\ house|denny'?s|hooters|twin\ peaks|fogo\ de\ chao|mccormick\ &\ schmick|capital\ grille|
    ruth'?s\ chris|shake\ shack|smashburger|slim\ chickens|zaxby|jersey\ mike|firehouse\ subs|potbelly|
    einstein\ bros|tropical\ smoothie|smoothie\ king|crumbl|insomnia\ cookies|krispy\ kreme|scooter'?s|
    dutch\ bros|7\ brew|roasterie|boulevard\ brewing|j\.?\ rieger|hy-vee|price\ chopper|cosentino|sun\ fresh|
    whole\ foods|trader\ joe|aldi|natural\ grocers|sprouts\ farmers|save\ a\ lot|hen\ house|sysco|
    ben\ e\.?\ keith|gordon\ food|aramark|sodexo|compass\ group|chartwells|morrison\ healthcare|levy|eurest|
    flik|bon\ app[eé]tit|doordash|uber\ eats|grubhub|instacart|gopuff|bimbo|hershey|russell\ stover|hostess|
    frito|pepsi|coca-cola|keurig\ dr\ pepper|anheuser|molson|glazer|hiland|dairy\ farmers|cargill|tyson|
    smithfield|farmland|seaboard\ foods|conagra|kraft|general\ mills|nestl[eé]|mars\ wrigley|red\ bull|
    misfits\ market|hellofresh|royal\ cup|fortrex|total\ wine|
    restaurants?|grill|grille|pizza|pizzeria|brewing|brewery|distillery|distilling|winery|coffee|caf[eé]|
    bakery|bbq|barbecue|barbeque|steakhouse|taqueria|tacos?|burgers?|sushi|ramen|donuts?|doughnuts?|
    catering|foods|bottling|spirits|tavern|pub|diner|bistro|cantina|chophouse|creamery|smokehouse|eatery|
    deli|bagels?|pretzels?|frozen\ custard|ice\ cream|smoothie|taproom|supper\ club|wines?|liquors?|beverages?
)\b""", re.I | re.X)
# A board that names the employer by its web slug ("quirchfoods") has no word boundaries.
FOOD_SLUG = re.compile(
    r"foods?$|beverage|brew(ing|ery)|distill|pizza|coffee|restaurant|grill|burger|donut|bakery|hyvee|doordash|"
    r"shakeshack|inspirebrands|cecentertainment|niagarawater|breakthru|chipotle|starbucks|mcdonalds|sysco|"
    r"aramark|sodexo|pepsi|cocacola|totalwine|dominos|papajohns|tacobell|wendys|chickfila|dunkin|panera|kroger|"
    r"wholefoods|traderjoes|^aldi|^mars$|nestle|kraftheinz|generalmills|smithfield|cargill|conagra|dairyqueen|"
    r"sonicdrivein|arbys|buffalowildwings|olivegarden|darden|brinker|yumbrands|tyson")
FOOD_TITLE = re.compile(r"""\b(
    cook|chef|dishwasher|barista|bartender|barback|waiter|waitress|busser|food\ ?runner|hostess|
    kitchen\ (?:manager|staff|team|supervisor|lead|steward|porter|helper|assistant|worker|crew)|
    baker|pastry|cater(?:ing|er)|banquet|food\ ?service|food\ prep|food\ (?:and|&)\ beverage|f&b|
    dietary\ (?:aide|cook|assistant|manager|supervisor)|dining\ (?:services?|room|attendant|aide)|
    cafeteria|restaurant|pizza|sandwich\ (?:artist|maker)|deli\ (?:clerk|associate|worker)|
    meat\ (?:cutter|clerk|wrapper)|butcher|produce\ (?:clerk|associate|manager)|
    grocery\ (?:clerk|associate|stocker|manager|team|lead|bagger)|brewer|brewery|
    sommelier|taproom|concessions?|carhop|drive[- ]thru|
    nutrition\ services?\ (?:aide|assistant|worker|associate)|bar\ (?:manager|lead|staff|supervisor)|server
)\b""", re.I | re.X)
NOT_FOOD_TITLE = re.compile(r"sql|windows|linux|cloud|process server|server (admin|engineer|support|tech)|"
                            r"kitchen (design|remodel|cabinet)|food ?service equipment|instructor|faculty", re.I)
LONG_HAUL = re.compile(r"\b(cdl|otr|cpm|owner[ -]?op\w*|dry van|flatbed|reefer|team drivers?|lease purchase)\b", re.I)
CL_GROUP = {
    "web": "Technology", "sof": "Technology", "sad": "Technology", "tch": "Technology",
    "bus": "Administrative & Business Operations", "ofc": "Administrative & Business Operations",
    "hum": "Human Resources", "mar": "Marketing, Advertising & Public Relations", "wri": "Media, Arts & Design",
    "med": "Media, Arts & Design", "tfr": "Media, Arts & Design", "acc": "Finance & Accounting", "hea": "Healthcare",
    "ret": "Sales, Retail & Customer Support", "sls": "Sales, Retail & Customer Support",
    "csr": "Sales, Retail & Customer Support", "rej": "Sales, Retail & Customer Support",
    "npo": "Community & Human Services", "lgl": "Legal", "egr": "Architecture & Engineering",
    "edu": "Education & Instruction", "trd": "Repair, Maintenance & Installation", "sci": "Science & Research",
    "trp": "Transportation", "spa": "Personal Service", "mnu": "Manufacturing & Utilities",
    "fbh": "Food & Beverage", "lab": "General labor", "sec": "Protective & Security",
}

SLUG_TAIL = re.compile(r"(\d+|usa?|inc|llc|corp|company|group|careers?|career(page|portal|site)|jobs?)*")
STAFFING = re.compile(
    r"staffing|recruit|talent|personnel|employment|workforce|robert half|aerotek|kelly services|adecco|"
    r"manpower|randstad|insight global|teksystems|aya healthcare|medical solutions|prolink|actalent|"
    r"apex systems|kforce|travel nurs|locum|soliant|aureus|cross country|amn healthcare|american traveler|"
    r"trustaff|host healthcare|fusion medical", re.I)

JOB_TYPES = ["Full-time", "Part-time", "Contract", "PRN", "Per diem", "Seasonal", "Temporary", "Internship",
             "Travel nursing", "Freelance", "Temp-to-hire", "Apprenticeship", "Volunteer"]
LEVELS = ["No experience needed", "Entry level", "Mid-level", "Senior level"]
LICENSE = re.compile(
    r"^(RN License|Licensed Practical Nurse|CNA|CPA|CDL( [AB])?|Medical License|APRN|Certified Nurse Practitioner|"
    r"Licensed Pharmacist|Pharmacy Technician License|Registered Pharmacy Technician|"
    r"Physician Assistant (License|Certification)|Physical Therapy License|Occupational Therapy License|"
    r"Speech-Language Pathology License|Licensed Clinical Social Worker|Licensed Psychologist Credentials|"
    r"Dental License|Veterinary License|Cosmetology License|Barbering License|Architecture License|"
    r"Electrical License|Teaching Certification|Board Certified Behavior Analyst|Registered Dietitian|"
    r"Life & Health Insurance License|Property & Casualty License|MLO License|ARRT \(R\) Certification|"
    r"RCP License|EMT Certification|Bar|Professional Engineer|Real Estate License)$")

TITLE_GROUP = [          # for a row with no occupation labels: the first pattern that matches the title
    ("Healthcare", r"\b(rn|lpn|cna|nurse|nursing|physician|psychiatr|therap|medical|clinic\w*|patient|pharmac\w*|"
                   r"surg\w*|radiolog\w*|phlebot\w*|dental|sonograph\w*|respiratory|paramedic|health)\b"),
    ("Technology", r"\b(software|developer|devops|data (engineer|scientist|analyst)|cyber\w*|security (analyst|"
                   r"engineer|architect)|information (security|technology)|it|help ?desk|service desk|"
                   r"systems? (admin\w*|analyst|engineer)|network|cloud|database|technical support)\b"),
    ("Architecture & Engineering", r"\b(engineer|architect|drafter|designer|surveyor|estimator)\b"),
    ("Finance & Accounting", r"\b(account\w*|audit\w*|tax|financ\w*|payroll|bookkeep\w*|banker|teller|loan|credit)\b"),
    ("Protective & Security", r"\b(security|officer|guard|public safety)\b"),
    ("Cleaning & Grounds Maintenance", r"\b(housekeep\w*|custodi\w*|janitor\w*|environmental services|evs|groundskeeper)\b"),
    ("Education & Instruction", r"\b(teacher|instructor|professor|faculty|tutor|paraprofessional|principal)\b"),
    ("Sales, Retail & Customer Support", r"\b(sales|retail|cashier|customer (service|support|success)|store)\b"),
    ("Administrative & Business Operations", r"\b(admin\w*|assistant|coordinator|clerk|receptionist|secretary|"
                                             r"specialist|manager|director|analyst|representative|scheduler)\b"),
]
US_STATES = set("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KY LA ME MD MA MI MN MS MT NE NV NH NJ NM NY NC "
                "ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY MO KS".split())
STATE_NAMES = re.compile(
    r"\b(Alabama|Arizona|Arkansas|California|Colorado|Florida|Idaho|Illinois|Iowa|Kentucky|Louisiana|Michigan|"
    r"Minnesota|Mississippi|Montana|Nebraska|Nevada|Ohio|Oklahoma|Oregon|Pennsylvania|Tennessee|Texas|Utah|"
    r"Wisconsin|Wyoming)\b")
CITY_ST = re.compile(r"\b([A-Z][A-Za-z.']+(?: [A-Z][A-Za-z.']+){0,2}),\s*([A-Z]{2})\b")
LOCAL_WORDS = re.compile(r"kansas city|\bkc\b|kcmo|\bkck\b", re.I)
JOB_WORDS = re.compile(r"patient|tech|nurse|manager|director|specialist|assistant|supervisor|coordinator|surgery|"
                       r"radiology|imaging|float|clinic|hospital|unit|services|care|lead|senior|staff|therap|"
                       r"physician|counties|county|region|territory", re.I)

# ---------------------------------------------------------------- addresses

HOUSE = re.compile(r"^\d{1,6}[A-Za-z]?\s+\S")
UNIT = re.compile(r"[,;]?\s+(?:ste|suite|unit|apt|floor|fl|flr|rm|room|bldg|building|#)\b.*$", re.I)
NOT_STREET = re.compile(r"p\.?\s*o\.?\s*box|\bremote\b|\bvirtual\b|telework|\btbd\b|confidential|\bvarious\b", re.I)


def clean_street(raw: str | None) -> tuple[str, str]:
    """(street, ZIP found in the text). The street is empty when the value is not an address."""
    if not raw:
        return "", ""
    text = " ".join(raw.split())
    found = re.search(r"\b(\d{5})(?:-\d{4})?\s*(?:,?\s*(?:US|USA))?$", text)
    hint = found.group(1) if found else ""
    for part in re.split(r"\s*[|;,]\s*", text):
        piece = re.sub(r"^(\d+)\s+\1\b", r"\1", part)          # "107 107 W 9th St"
        if HOUSE.match(piece) and not NOT_STREET.search(piece):
            return UNIT.sub("", piece).strip(" ,."), hint
    return "", hint


def parse_address(text: str) -> tuple[str, str, str, str] | None:
    """(street, city, state, zip) from a free-text address in Missouri or Kansas, or None."""
    parts = [p.strip() for p in re.split(r"[\r\n]+|,", text) if p.strip()]
    for i, part in enumerate(parts):
        if HOUSE.match(part) and not NOT_STREET.search(part):
            tail = ", ".join(parts[i + 1:])
            m = re.search(r"^([A-Za-z .'-]+?),?\s+(MO|KS)\b[ ,]*(\d{5})?", tail)
            if m:
                return UNIT.sub("", part).strip(" ,."), m.group(1).strip(), m.group(2), m.group(3) or ""
    return None


def norm_employer(name: str) -> str:
    s = re.sub(r"[’'`.]", "", name.lower())
    s = re.sub(r"[^a-z0-9&]+", " ", s)
    s = re.sub(r"\b(the|inc|incorporated|llc|llp|lp|pc|pllc|corp|corporation|company|co|ltd)\b", " ", s)
    return " ".join(s.split())


class Census:
    """The Census batch geocoder with a file cache. The requests carry job addresses only."""

    def __init__(self) -> None:
        self.path = nb.GEO / "census-cache.json"
        self.cache: dict[str, list | None] = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.note = ""

    def locate(self, addresses: list[tuple[str, str, str, str]]) -> None:
        todo = [a for a in dict.fromkeys(addresses) if "|".join(a) not in self.cache]
        for i in range(0, len(todo), 1000):
            chunk = todo[i:i + 1000]
            buf = io.StringIO()
            csv.writer(buf).writerows([n, *a] for n, a in enumerate(chunk))
            mark = uuid.uuid4().hex
            body = (f'--{mark}\r\nContent-Disposition: form-data; name="benchmark"\r\n\r\nPublic_AR_Current\r\n'
                    f'--{mark}\r\nContent-Disposition: form-data; name="addressFile"; filename="a.csv"\r\n'
                    f"Content-Type: text/csv\r\n\r\n{buf.getvalue()}\r\n--{mark}--\r\n").encode()
            req = urllib.request.Request(CENSUS, data=body, headers={
                "Content-Type": f"multipart/form-data; boundary={mark}", "User-Agent": "exobrain-harness/1.0"})
            try:
                reply = urllib.request.urlopen(req, timeout=300).read().decode("utf-8", "replace")
            except OSError as e:
                self.note = f"Census geocoder not reached ({str(e)[:60]}): {len(todo) - i} addresses use Indeed's point"
                break
            got: dict[int, list | None] = {}
            for rec in csv.reader(io.StringIO(reply)):
                if len(rec) >= 6 and rec[2] == "Match":
                    lon, lat = rec[5].split(",")
                    got[int(rec[0])] = [float(lat), float(lon), rec[3]]
            for n, a in enumerate(chunk):
                self.cache["|".join(a)] = got.get(n)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.cache))
            tmp.replace(self.path)

    def get(self, a: tuple[str, str, str, str]) -> tuple[float, float, bool] | None:
        hit = self.cache.get("|".join(a))
        return (hit[0], hit[1], hit[2] == "Exact") if hit else None


def load_polygons(wanted: set[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for path in sorted(nb.GEO.glob("*_*.json")):               # <abbr>_<state>.json
        for feat in json.loads(path.read_text()).get("features", []):
            z = feat["properties"]["ZCTA5CE10"]
            if z in wanted:
                out[z] = feat["geometry"]
    return out


class Places:
    """City polygons from Census TIGERweb, kept as (nearest, farthest) miles from the home point."""

    def __init__(self, home: tuple[float, float]) -> None:
        self.home = home
        self.path = nb.GEO / "place-reach.json"
        self.cache: dict[str, list | None] = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.note = ""

    def reach(self, city: str, state: str) -> tuple[float, float] | None:
        k = f"{city.strip().lower()}|{state}"
        if k not in self.cache:
            if state not in FIPS or not city.strip():
                return None
            name = city.strip().upper().replace("'", "''")
            q = {"where": f"STATE='{FIPS[state]}' AND UPPER(BASENAME)='{name}'", "outFields": "NAME",
                 "outSR": "4326", "f": "geojson", "geometryPrecision": "5"}
            try:
                feats = json.loads(nb.fetch(TIGER + urllib.parse.urlencode(q), 40))["features"]
            except (OSError, ValueError, KeyError) as e:
                self.note = f"Census place polygons not reached ({str(e)[:50]}): some cities are not classed"
                return None
            spans = [nb.polygon_reach(f["geometry"], self.home[0], self.home[1]) for f in feats if f.get("geometry")]
            self.cache[k] = [min(a for a, _ in spans), max(b for _, b in spans)] if spans else None
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.cache, indent=1, sort_keys=True))
            tmp.replace(self.path)
        hit = self.cache[k]
        return (hit[0], hit[1]) if hit else None

    def side(self, city: str, state: str, radius: float) -> str:
        """"in", "out" or "partial" for a city, "" when the Census has no such place."""
        span = self.reach(city, state)
        if not span:
            return ""
        return "in" if span[1] <= radius else "out" if span[0] > radius else "partial"


# ---------------------------------------------------------------- rows

def load_rows(run: Path) -> tuple[list[dict], dict[str, int]]:
    """One row per posting from every source file in the run folder."""
    raw: dict[str, dict] = {}
    counts: dict[str, int] = {}
    for path in sorted(run.glob("indeed*.jsonl")):
        n = 0
        with path.open(encoding="utf-8") as f:
            for line in f:
                j = json.loads(line)
                raw[j["key"]] = j
                n += 1
        counts[path.name] = n
    rows = []
    for j in raw.values():
        loc = j.get("location") or {}
        street, hint = clean_street(loc.get("streetAddress"))
        employer = (j.get("sourceEmployerName") or (j.get("employer") or {}).get("name") or "").strip()
        details = (((j.get("employer") or {}).get("dossier") or {}).get("employerDetails") or {})
        rows.append({
            "key": j["key"], "source": "Indeed", "feed": (j.get("source") or {}).get("name") or "",
            "title": " ".join((j.get("title") or "").split()), "employer": employer, "emp": norm_employer(employer),
            "street": street, "street_raw": loc.get("streetAddress") or "", "city": loc.get("city") or "",
            "state": loc.get("admin1Code") or "", "zip": loc.get("postalCode") or hint,
            "ilat": loc.get("latitude"), "ilon": loc.get("longitude"),
            "labels": {a["label"] for a in j.get("attributes") or []},
            "occs": {o["label"] for o in j.get("occupations") or []},
            "text": (j.get("description") or {}).get("text") or "",
            "posted": dt.date.fromtimestamp(j["dateOnIndeed"] / 1000) if j.get("dateOnIndeed") else None,
            "comp": (j.get("compensation") or {}).get("baseSalary") or {},
            "url": f"https://www.indeed.com/viewjob?jk={j['key']}",
            "apply_url": (j.get("recruit") or {}).get("viewJobUrl") or "",
            "hq": details.get("addresses") or [], "pin": None,
        })
    counts["Indeed postings, merged"] = len(rows)
    for name in ("ats.jsonl", "boards.jsonl"):
        path = run / name
        if not path.exists():
            continue
        n = 0
        with path.open(encoding="utf-8") as f:
            for line in f:
                b = json.loads(line)
                if b.get("recruiter"):
                    continue
                site = b.get("place") or {}
                where = b.get("location") or ""
                street, hint = clean_street(site.get("street") or where)
                labels = {{"entry": "Entry level", "mid": "Mid-level", "senior": "Senior level",
                           "intern": "Internship"}.get(b.get("level") or "", "")} - {""}
                labels |= {"Remote"} if b.get("remote") or re.search(r"work from home|\bremote\b", where, re.I) else set()
                labels |= {"Hybrid work"} if re.search(r"hybrid", where, re.I) else set()
                labels |= {"In-person"} if re.search(r"on-?site", where, re.I) else set()
                rows.append({
                    "key": f"board:{b['id']}", "source": "Employer board", "feed": b.get("ats") or "Workday",
                    "title": " ".join(b["title"].split()), "employer": b["company"], "emp": norm_employer(b["company"]),
                    "street": street, "street_raw": where, "city": site.get("city") or b.get("city") or "",
                    "state": site.get("state") or b.get("state") or "", "zip": site.get("zip") or hint,
                    "ilat": None, "ilon": None, "labels": labels, "occs": set(), "text": "",
                    "posted": dt.date.fromisoformat(b["posted"]) if b.get("posted") else None, "comp": {},
                    "url": b["url"], "apply_url": "", "hq": [], "pin": None,
                    "named": where if site else "", "site_src": site.get("source", ""),
                    "fix": (site["lat"], site["lon"]) if site.get("lat") is not None else None,
                    "several": ";" in where or bool(re.fullmatch(r"\d+ Locations", b.get("all_locations") or "")),
                })
                n += 1
        counts[name] = n
    cl = run / "craigslist.jsonl"
    if cl.exists():
        n = 0
        with cl.open(encoding="utf-8") as f:
            for line in f:
                c = json.loads(line)
                rows.append({
                    "key": f"cl{c['id']}", "source": "Craigslist", "feed": c.get("category") or "",
                    "title": " ".join(c["title"].split()), "employer": c.get("company") or "",
                    "emp": norm_employer(c.get("company") or ""), "street": "", "street_raw": "",
                    "city": c.get("place") or "", "state": "", "zip": "", "ilat": None, "ilon": None,
                    "labels": set(), "occs": set(), "text": c.get("pay") or "",
                    "posted": dt.date.fromtimestamp(c["posted"]) if c.get("posted") else None,
                    "comp": {}, "url": c["url"], "apply_url": "", "hq": [], "pin": (c["lat"], c["lon"]),
                    "pay_text": c.get("pay") or "",
                })
                n += 1
        counts["craigslist.jsonl"] = n
    return rows, counts


# ---------------------------------------------------------------- placement

class Placer:
    def __init__(self, rows: list[dict], radius: float) -> None:
        self.radius = radius
        self.home = nb.home()
        self.zips: dict[str, dict] = nb.zip_classes()["zips"]
        self.polys = load_polygons({r["zip"] for r in rows if r["zip"]} | set(self.zips))
        self.census = Census()
        self.places = Places(self.home)
        self.priors: dict[str, tuple[float, int]] = {}
        self.default_zips: dict[str, tuple[int, int]] = {}
        self._near: dict[tuple, bool | None] = {}
        self.sites: dict[str, list[dict]] = collections.defaultdict(list)
        self.alias: dict[str, tuple[str, str]] = {}
        self.stats: collections.Counter = collections.Counter()

    def dist(self, lat: float, lon: float) -> float:
        return nb.miles(self.home[0], self.home[1], lat, lon)

    def in_zip(self, lat: float, lon: float, z: str) -> bool | None:
        """Is the point inside the ZIP's polygon (with slack)? None when the ZIP has no polygon."""
        if z not in self.polys:
            return None
        k = (round(lat, 4), round(lon, 4), z)
        if k not in self._near:
            self._near[k] = nb.polygon_reach(self.polys[z], lat, lon)[0] <= ZIP_SLACK
        return self._near[k]

    def locate(self, rows: list[dict]) -> None:
        """Set precision, lat, lon and a note on each row."""
        centroid = {(round(r["ilat"], 4), round(r["ilon"], 4)) for r in rows
                    if not r["street"] and r["ilat"] is not None}
        numbers: dict[tuple, set] = collections.defaultdict(set)
        for r in rows:
            if r["street"] and r["ilat"] is not None:
                numbers[(round(r["ilat"], 4), round(r["ilon"], 4))].add(r["street"].split()[0])
        centroid |= {pt for pt, seen in numbers.items() if len(seen) >= 3}
        self.census.locate([(r["street"], r["city"], r["state"], r["zip"]) for r in rows if r["street"]])
        shared: dict[tuple, set] = collections.defaultdict(set)
        for r in rows:
            if r["pin"]:
                shared[(round(r["pin"][0], 4), round(r["pin"][1], 4))].add(r["emp"] or r["title"].lower())
        for r in rows:
            r["alt"], r["chance"] = None, None
            if r["pin"]:
                users = len(shared[(round(r["pin"][0], 4), round(r["pin"][1], 4))])
                if users >= 3:      # the default pin of a neighborhood or of the city, not a work site
                    r["precision"], r["lat"], r["lon"] = "city", None, None
                    r["place_note"] = f"Craigslist pin shared by {users} posters"
                    self.stats["Craigslist post on a shared default pin"] += 1
                else:
                    r["precision"], (r["lat"], r["lon"]), r["place_note"] = "pin", r["pin"], "Craigslist map pin"
                continue
            r["precision"], r["lat"], r["lon"], r["place_note"] = "zip" if r["zip"] else "city", None, None, ""
            if r.get("fix"):            # the employer's own point for a named board location
                r["precision"], (r["lat"], r["lon"]) = "address", r["fix"]
                r["place_note"] = f"board location {r['named']} = {r['street']} ({r['site_src']})"
                continue
            if not r["street"]:
                if r["street_raw"] and r["source"] == "Indeed":
                    self.stats["street value is not an address"] += 1
                continue
            got = self.census.get((r["street"], r["city"], r["state"], r["zip"]))
            cen = (got[0], got[1]) if got else None
            ind = (r["ilat"], r["ilon"]) if r["ilat"] is not None else None
            if ind and (round(ind[0], 4), round(ind[1], 4)) in centroid:
                ind = None
                self.stats["street row on a centroid point"] += 1
            cen_in = self.in_zip(cen[0], cen[1], r["zip"]) if cen else None
            cen_ok = bool(cen) and (cen_in if cen_in is not None else bool(got and got[2]))
            ind_ok = bool(ind) and self.in_zip(ind[0], ind[1], r["zip"]) is not False if ind else False
            if cen and not cen_ok:
                self.stats["Census match outside the posting's ZIP"] += 1
            if cen and cen_ok and ind and ind_ok:
                gap = nb.miles(cen[0], cen[1], ind[0], ind[1])
                if gap <= AGREE:
                    pick, note = cen, "Census and Indeed agree"
                else:
                    pick, r["alt"] = (cen, ind) if got and got[2] else (ind, cen)
                    note = f"two geocoders differ by {gap:.1f} mi"
                    self.stats["geocoders differ"] += 1
            elif cen and cen_ok:
                pick, note = cen, "Census" if got and got[2] else "Census, near match"
                if r.get("named"):
                    note = f"board location {r['named']} = {r['street']} ({r['site_src']})"
            elif ind and ind_ok:
                pick, note = ind, "Indeed's point"
            else:
                self.stats["street not placed"] += 1
                continue
            r["precision"], (r["lat"], r["lon"]), r["place_note"] = "address", pick, note

    def link(self, rows: list[dict]) -> int:
        """Give a board row the employer key and the name that Indeed uses for that employer.

        Four of the six applicant systems name the employer by its web slug ("commercebank").
        A slug links to an Indeed employer when the two are equal with spaces and punctuation
        removed, or when exactly one Indeed employer starts with it. An abbreviation ("kumc")
        needs the hand table: `aliases` on an entry of sites.json. Read the links after a change
        to this rule: on 2026-12-02 a guess by eye took a roofing contractor for a distillery.
        """
        names: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        for r in rows:
            if r["source"] == "Indeed" and r["emp"]:
                names[r["emp"]][r["employer"]] += 1
        flat = {squash(emp): emp for emp in names}
        alias = self.alias
        table = nb.STATE / "sites.json"
        for s in json.loads(table.read_text()) if table.exists() else []:
            for a in s.get("aliases", []):
                alias[squash(a)] = (norm_employer(s["employer"]), s["employer"])
        n = 0
        for r in rows:
            e = squash(r["emp"])
            hit, shown = alias.get(e, ("", ""))
            if hit and r["source"] != "Employer board":
                r["emp"] = hit              # an Indeed name variant: keep the name the posting shows
                continue
            if r["source"] != "Employer board" or not e:
                continue
            if r["emp"] in names and not hit:       # the same key already: take the name that Indeed shows
                r["employer"] = names[r["emp"]].most_common(1)[0][0]
                continue
            hit = hit or flat.get(e, "")
            if not hit and len(e) >= 6:
                # "googlefiber" is not Google and "target" is not "Final Target": a slug that is
                # longer than the name must end in board boilerplate, and a tail match must be long.
                near = {emp for f, emp in flat.items() if len(f) >= 6 and (
                    f.startswith(e) or (len(e) >= 12 and f.endswith(e))
                    or (e.startswith(f) and SLUG_TAIL.fullmatch(e[len(f):])))}
                hit = near.pop() if len(near) == 1 else ""
            if hit:
                r["emp"] = hit
                r["employer"] = names[hit].most_common(1)[0][0] if hit in names else shown
                n += 1
        return n

    def learn_sites(self, rows: list[dict], run: Path) -> None:
        """Known sites of each employer: its street rows, its head office, the hand-kept table.

        The harvest holds the ZIPs that touch the circle, so the street rows of a chain show
        its near stores only. The city cells of the sweep hold each posting of the city. Their
        street rows in other ZIPs give the far sites, with Indeed's own point.
        """
        seen: dict[tuple, dict] = {}
        for r in rows:
            if r["precision"] != "address" or not r["emp"]:
                continue
            k = (r["emp"], round(r["lat"], 4), round(r["lon"], 4))
            if k not in seen:
                seen[k] = {"lat": r["lat"], "lon": r["lon"], "d": self.dist(r["lat"], r["lon"]), "street": r["street"],
                           "city": r["city"].lower(), "state": r["state"], "zip": r["zip"], "rows": 0,
                           "src": "street rows of this employer"}
                self.sites[r["emp"]].append(seen[k])
            seen[k]["rows"] += 1
        have = {r["key"] for r in rows if r["source"] == "Indeed"}
        far: dict[str, str] = {}
        if (run / "far.jsonl").exists():
            with (run / "far.jsonl").open(encoding="utf-8") as f:
                for line in f:
                    j = json.loads(line)
                    far[j["key"]] = (j.get("sourceEmployerName") or (j.get("employer") or {}).get("name") or "").strip()
        for path in sorted((run / "cells").glob("*.json")) if far and (run / "cells").exists() else []:
            if re.fullmatch(r"\d{5}", path.stem):
                continue
            cell = [(key, j.get("location") or {}) for key, j in json.loads(path.read_text()).items()]
            centroid = {(round(x["latitude"], 4), round(x["longitude"], 4)) for _, x in cell
                        if x.get("latitude") is not None and not clean_street(x.get("streetAddress"))[0]}
            for key, x in cell:
                street = clean_street(x.get("streetAddress"))[0]
                if key in have or key not in far or not street or x.get("latitude") is None:
                    continue
                if (round(x["latitude"], 4), round(x["longitude"], 4)) in centroid:
                    continue
                emp = norm_employer(far[key])
                emp = self.alias.get(squash(emp), (emp, ""))[0]
                k = (emp, round(x["latitude"], 4), round(x["longitude"], 4))
                if emp and k not in seen:
                    seen[k] = {"lat": x["latitude"], "lon": x["longitude"], "d": self.dist(x["latitude"], x["longitude"]),
                               "street": street, "city": (x.get("city") or "").lower(), "state": x.get("admin1Code") or "",
                               "zip": x.get("postalCode") or "", "rows": 0,
                               "src": "Indeed's point for a street row outside the swept ZIPs"}
                    self.sites[emp].append(seen[k])
                if emp:
                    seen[k]["rows"] += 1
        extra: list[tuple[str, tuple[str, str, str, str], str]] = []
        for r in rows:
            for text in r["hq"]:
                parsed = parse_address(text)
                if parsed and r["emp"]:
                    extra.append((r["emp"], parsed, "head office on its Indeed company page"))
        table = nb.STATE / "sites.json"
        for s in json.loads(table.read_text()) if table.exists() else []:
            emp = norm_employer(s["employer"])
            if s.get("lat") is None and not s.get("street"):
                continue                            # an entry that only carries aliases
            if s.get("lat") is None:
                extra.append((emp, (s["street"], s["city"], s["state"], s.get("zip", "")), "sites.json"))
            else:                                   # a point from a map source, no geocoder needed
                self.sites[emp].append({"lat": s["lat"], "lon": s["lon"], "d": self.dist(s["lat"], s["lon"]),
                                        "street": s.get("street", ""), "city": s["city"].lower(), "state": s["state"],
                                        "zip": s.get("zip", ""), "rows": 0,
                                        "src": f"sites.json, {s.get('source', 'no source')}"})
        extra = list(dict.fromkeys(extra))
        self.census.locate([a for _, a, _ in extra])
        for emp, a, src in extra:
            got = self.census.get(a)
            if not got:
                continue
            inside = self.in_zip(got[0], got[1], a[3]) if a[3] else None
            if inside is False or (inside is None and not got[2]):
                continue
            if any(nb.miles(got[0], got[1], s["lat"], s["lon"]) < 0.1 for s in self.sites[emp]):
                continue
            self.sites[emp].append({"lat": got[0], "lon": got[1], "d": self.dist(got[0], got[1]), "street": a[0],
                                    "city": a[1].lower(), "state": a[2], "zip": a[3], "rows": 0, "src": src})

    def learn_priors(self, rows: list[dict], run: Path) -> None:
        """Share of measured postings inside the circle, for each straddling ZIP and each swept city."""
        tally: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
        bare: collections.Counter = collections.Counter()
        for r in rows:
            if r["precision"] == "address" and r["zip"]:
                tally[r["zip"]][0] += self.dist(r["lat"], r["lon"]) <= self.radius
                tally[r["zip"]][1] += 1
            elif r["precision"] == "zip" and not r["street"]:
                bare[r["zip"]] += 1
        self.default_zips = {z: (n, tally[z][1]) for z, n in bare.items() if n > tally[z][1] and n >= 10}
        # A city cell of the sweep holds every posting of that city, each with Indeed's own point.
        for path in sorted((run / "cells").glob("*.json")) if (run / "cells").exists() else []:
            cell = list(json.loads(path.read_text()).values())
            if not cell or re.fullmatch(r"\d{5}", path.stem):
                continue
            loc = [j.get("location") or {} for j in cell]
            centroid = {(round(x["latitude"], 4), round(x["longitude"], 4)) for x in loc
                        if x.get("latitude") is not None and not clean_street(x.get("streetAddress"))[0]}
            name = f"{(loc[0].get('city') or '').lower()}|{loc[0].get('admin1Code') or ''}"
            for x in loc:
                if x.get("latitude") is None or not clean_street(x.get("streetAddress"))[0]:
                    continue
                if (round(x["latitude"], 4), round(x["longitude"], 4)) in centroid:
                    continue
                tally[name][0] += self.dist(x["latitude"], x["longitude"]) <= self.radius
                tally[name][1] += 1
        self.priors = {k: (a / n, n) for k, (a, n) in tally.items() if n >= 20}

    def zip_of(self, r: dict) -> str:
        """The row's ZIP, or "" when that ZIP is a city default."""
        return "" if r["zip"] in self.default_zips else r["zip"]

    def prior(self, r: dict) -> tuple[float | None, int, str]:
        z = self.zip_of(r)
        for k, what in ((z, f"ZIP {z}"), (f"{r['city'].lower()}|{r['state']}", r["city"])):
            if k and k in self.priors:
                share, n = self.priors[k]
                return share, n if k == z else 0, f" {share:.0%} of the {n:,} measured postings in {what} are inside."
        return None, 0, ""

    def by_site(self, r: dict) -> tuple[str, float | None, str, str, float | None]:
        """Tier for a row that names only a city or a ZIP that the circle cuts."""
        z = self.zip_of(r)
        cut = r["place_note"] or (f"ZIP {z} straddles the circle" if z in self.polys else
                                  (f"ZIP {z} has no polygon" if z else "city only"))
        if r["zip"] and not z:
            cut = f"ZIP {r['zip']} is a city default"
        chance, zip_n, odds = self.prior(r)
        if STAFFING.search(r["employer"]):
            return "E", None, "", f"{cut}. Staffing firm: the work site is a client's.{odds}", chance
        cands = self.sites.get(r["emp"], []) if r["emp"] else []
        # Two cities share the name Kansas City, and a feed can name the wrong state for a
        # campus on the state line. Thus the same city name in the other state is second best.
        city = ([s for s in cands if s["city"] == r["city"].lower() and s["state"] == r["state"]]
                or [s for s in cands if s["city"] == r["city"].lower()])
        if z in self.polys:
            local = [s for s in cands if s["zip"] == z or self.in_zip(s["lat"], s["lon"], z)]
        elif z:
            local = [s for s in cands if s["zip"] == z] or city
        else:
            local = city
        if not local and chance is not None and chance >= LIKELY and zip_n >= LIKELY_N:
            c = self.zips[z]["centroid"]
            return "C", min(self.dist(c[0], c[1]), self.radius), "ZIP centroid", f"{cut}.{odds}", chance
        if not local:
            return "E", None, "", f"{cut}. No site known for this employer there.{odds}", chance
        inside = [s for s in local if s["d"] <= self.radius]
        best = max(inside or local, key=lambda s: (s["rows"], -s["d"]))
        if len(inside) == len(local):
            return "C", best["d"], "employer site", f"{cut}. Site: {best['street']} ({best['src']})", None
        if not inside:
            near = min(local, key=lambda s: s["d"])
            if near["d"] <= self.radius + EDGE:
                return ("F", near["d"], "employer site", f"{cut}. Nearest known site {near['street']} is "
                        f"{near['d'] - self.radius:.2f} mi outside the circle ({near['src']})", None)
            return "out", best["d"], "employer site", f"{cut}. Known sites are outside: {best['street']}", None
        weight = sum(s["rows"] or 1 for s in inside) / sum(s["rows"] or 1 for s in local)
        return ("D", best["d"], "employer site",
                f"{cut}. {len(inside)} of {len(local)} known sites inside ({weight:.0%} of its placed postings), "
                f"nearest {min(inside, key=lambda s: s['d'])['street']}", weight)

    def tier(self, r: dict) -> None:
        if r["precision"] in ("address", "pin"):
            d = self.dist(r["lat"], r["lon"])
            alt = self.dist(r["alt"][0], r["alt"][1]) if r["alt"] else None
            basis = "address" if r["precision"] == "address" else "map pin"
            if alt is not None and (d <= self.radius) != (alt <= self.radius):
                out = ("F", d, basis, f"{r['place_note']}: {d:.1f} mi or {alt:.1f} mi")
            elif d <= self.radius:
                out = ("A" if r["precision"] == "address" else "B", d, basis, r["place_note"])
            elif d <= self.radius + EDGE:
                out = ("F", d, basis, f"{r['place_note']}. {d - self.radius:.2f} mi outside the circle")
            else:
                out = ("out", d, basis, r["place_note"])
        elif r["precision"] == "zip" and self.zips.get(self.zip_of(r), {}).get("class") == "in":
            z = self.zips[r["zip"]]
            out = ("B", self.dist(z["centroid"][0], z["centroid"][1]), "ZIP centroid",
                   f"ZIP {r['zip']} is wholly inside ({z['near']:.1f} to {z['far']:.1f} mi)")
        elif r["precision"] == "zip" and self.zips.get(self.zip_of(r), {}).get("class") == "out":
            out = ("out", None, "", f"ZIP {r['zip']} is outside")
        elif r["precision"] != "pin" and r["source"] != "Craigslist" and (
                side := self.places.side(r["city"], r["state"], self.radius)) in ("in", "out"):
            near, far = self.places.reach(r["city"], r["state"]) or (0.0, 0.0)
            span = f"{r['city']} is wholly {'inside' if side == 'in' else 'outside'} ({near:.1f} to {far:.1f} mi)"
            out = ("B", (near + far) / 2, "city polygon", span) if side == "in" else ("out", None, "", span)
        else:
            *out, r["chance"] = self.by_site(r)
        r["tier"], r["dist"], r["basis"], r["place_note"] = out


# ---------------------------------------------------------------- classes

def top_groups(rows: list[dict]) -> dict[str, set]:
    """Top labels of the occupation tree, each with the labels below it, from co-occurrence."""
    members: dict[str, set] = collections.defaultdict(set)
    for i, r in enumerate(rows):
        for label in r["occs"]:
            members[label].add(i)
    labels = sorted(members, key=lambda x: -len(members[x]))
    tops = [a for a in labels
            if not any(b != a and len(members[b]) >= len(members[a]) and members[a] <= members[b] for b in labels)]
    return {t: {a for a in labels if members[a] <= members[t]} for t in tops}


def group_of(r: dict, tree: dict[str, set]) -> str:
    mine = [t for t in tree if t in r["occs"]]
    if not mine:
        return "Not classed"
    best = max(mine, key=lambda t: (len(r["occs"] & tree[t]), -len(tree[t])))
    return best.removesuffix(" Occupations")


def food(r: dict) -> tuple[str, str]:
    """("yes" | "adjacent" | "", reason)."""
    if FOOD_TOP in r["occs"]:
        sub = sorted(x for x in r["occs"] if x != FOOD_TOP and re.search(r"food|cook|chef|bar|dish|diet|bak", x, re.I))
        return "yes", "occupation: " + (sub[0] if sub else FOOD_TOP)
    core = sorted(r["labels"] & FOOD_SETTING) or sorted(x for x in r["labels"] if FOOD_SETTING_RE.search(x))
    if core:
        return "yes", f"workplace label: {core[0]}"
    m = FOOD_EMPLOYER.search(r["employer"].replace("’", "'"))
    if not m and re.fullmatch(r"[a-z0-9]+", r["employer"]):
        m = FOOD_SLUG.search(r["employer"])
    if m:
        return "yes", f"employer name: {m.group(0).lower()}"
    m = FOOD_TITLE.search(r["title"]) or re.match(r"host\b", r["title"], re.I)
    if m and not NOT_FOOD_TITLE.search(r["title"]):
        return "yes", f"title: {m.group(0).lower()}"
    if r["source"] == "Craigslist" and r["feed"] == "fbh":
        return "yes", "Craigslist category: food/beverage/hospitality"
    if "Grocery store" in r["labels"]:
        return "adjacent", "workplace label: Grocery store"
    return "", ""


def work_model(r: dict) -> str:
    title, labels = r["title"], r["labels"]
    remote_title = (re.search(r"\b(remote(ly)?|work from home|wfh|telecommute)\b", title, re.I)
                    and not re.search(r"remote (sensing|pilot|monitor|access|site|patient)|remote\s*/\s*on-?site|"
                                      r"hybrid|on-?site", title, re.I))
    hybrid = "Hybrid work" in labels or bool(re.search(r"\bhybrid\b(?! (pt|bcba))", title, re.I))
    in_person = "In-person" in labels
    home_listed = bool(labels & {"Work from home", "Remote"})
    home_street = bool(re.search(r"remote|telework|virtual|\bhome\b", r["street_raw"], re.I))
    if remote_title and not in_person:
        return "remote"
    if home_listed and not hybrid and not in_person and (not r["street"] or home_street):
        return "remote"
    if hybrid:
        return "hybrid"
    if home_listed:
        return "hybrid (work from home listed)"
    return "on-site" if in_person else "on-site (not stated)"


def elsewhere(r: dict, places: Places, radius: float) -> str:
    """The other place when the title puts the job in another city or state, else ""."""
    title = r["title"]
    if LOCAL_WORDS.search(title):
        return ""
    for city, st in CITY_ST.findall(title):
        if st not in FIPS or len(city) < 3 or JOB_WORDS.search(city):
            continue
        side = places.side(city, st, radius)
        if side == "out" or (not side and st != r["state"]):
            return f"{city}, {st}"
    m = STATE_NAMES.search(title)
    if m and re.search(r"relo", title, re.I):
        return m.group(1)
    return ""


def education(labels: set) -> tuple[str, str]:
    """(lowest level that the posting records, "yes" when experience can replace the degree)."""
    found = []
    for x in labels:
        if re.match(r"Doctor of|Doctoral degree", x):
            found.append((5, "Doctorate"))
        elif x.startswith("Master's degree"):
            found.append((4, "Master's"))
        elif x.startswith("Bachelor's degree"):
            found.append((3, "Bachelor's"))
        elif re.match(r"Associate('s)? degree", x, re.I):
            found.append((2, "Associate"))
        elif x == "High school diploma or GED":
            found.append((1, "High school"))
        elif x == "No high school diploma":
            found.append((0, "None"))
    low = min(found)[1] if found else ""
    return low, "yes" if "Experience equivalent to degree accepted" in labels else ""


def pay(r: dict) -> tuple[str, float | None, float | None]:
    """(text, low per year, high per year). The yearly figures assume full-time hours."""
    comp = r["comp"]
    rng = comp.get("range") or {}
    unit = comp.get("unitOfWork")
    if not rng or unit not in PER_YEAR:
        return r.get("pay_text", ""), None, None
    low = rng.get("min", rng.get("value"))
    high = rng.get("max", rng.get("value"))
    word = unit.lower()

    def money(v: float) -> str:
        return f"${v:,.2f}" if unit == "HOUR" and v != int(v) else f"${v:,.0f}"
    if low is not None and high is not None:
        text = f"{money(low)}/{word}" if low == high else f"{money(low)} to {money(high)}/{word}"
    elif low is not None:
        text = f"from {money(low)}/{word}"
    elif high is not None:
        text = f"up to {money(high)}/{word}"
    else:
        return r.get("pay_text", ""), None, None
    k = PER_YEAR[unit]
    return text, (low * k if low is not None else None), (high * k if high is not None else None)


def classify(rows: list[dict], today: dt.date, places: Places, radius: float) -> None:
    tree = top_groups(rows)
    try:
        floor = comp_floors.onsite_floor()      # the annotation only: no row is removed on pay
    except comp_floors.FloorConfigError:
        floor = 0
    for r in rows:
        if r["source"] == "Indeed":
            r["group"] = group_of(r, tree)
        elif r["source"] == "Craigslist":
            r["group"] = CL_GROUP.get(r["feed"], "Not classed")
        else:
            r["group"] = next((g for g, pat in TITLE_GROUP if re.search(pat, r["title"], re.I)), "Not classed")
        r["food"], r["food_why"] = food(r)
        r["model"] = work_model(r)
        r["elsewhere"] = elsewhere(r, places, radius) if r["tier"] != "out" else ""
        r["edu"], r["flex"] = education(r["labels"])
        r["type"] = ", ".join(t for t in JOB_TYPES if t in r["labels"])
        r["level"] = ", ".join(x for x in LEVELS if x in r["labels"])
        r["licenses"] = "; ".join(sorted(x for x in r["labels"] if LICENSE.match(x))[:4])
        r["pay"], r["pay_low"], r["pay_high"] = pay(r)
        top = r["pay_high"] if r["pay_high"] is not None else r["pay_low"]
        r["floor"] = "" if not floor or top is None else ("yes" if top >= floor else "no")
        r["age"] = (today - r["posted"]).days if r["posted"] else None
        flags = []
        if r["food"] == "adjacent":
            flags.append("grocery setting")
        if r["model"].startswith("on-site") and re.search(
                r"\b(fully|100%|completely) remote\b|\bthis is a (fully )?remote\b|\bremote (position|role)\b",
                r["text"][:6000], re.I):
            flags.append("text mentions remote")
        if r["age"] is not None and r["age"] > 90:
            flags.append("posted more than 90 days ago")
        if r.get("several"):
            flags.append("posting names several places")
        r["flags"] = flags
        if r["model"] == "remote":
            r["drop"] = "remote"
        elif r["source"] == "Craigslist" and LONG_HAUL.search(r["title"]):
            r["drop"] = "long-haul driving ad, no work site"
        elif r["elsewhere"]:
            r["drop"] = f"title names {r['elsewhere']}"
        elif r["food"] == "yes":
            r["drop"] = f"food or drink ({r['food_why']})"
        else:
            r["drop"] = ""


def squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def also_on_indeed(rows: list[dict]) -> int:
    """Mark a board row "dup" when Indeed holds the same title for an employer of that name."""
    held: dict[str, set] = collections.defaultdict(set)
    keys: dict[str, set] = collections.defaultdict(set)
    for r in rows:
        if r["source"] == "Indeed":
            held[squash(r["title"])].add(squash(r["employer"]))
            keys[squash(r["title"])].add(r["emp"])
    n = 0
    for r in rows:
        if r["source"] != "Employer board":
            continue
        e, t = squash(r["employer"]), squash(r["title"])
        if r["emp"] in keys.get(t, ()) or any(
                e and other and (other.startswith(e) or e.startswith(other) or (len(e) >= 5 and e in other)
                                 or (len(other) >= 5 and other in e)) for other in held.get(t, ())):
            r["tier"] = "dup"
            n += 1
    return n


def dedupe(rows: list[dict]) -> list[dict]:
    """One row per (employer, title, place, text). A row with no street merges across ZIPs.

    The text is part of the key: one employer posts the same title for many units, and those
    are different openings. Only a copy with the same first lines is a duplicate.
    """
    order = {"A": 0, "B": 1, "C": 2, "F": 3, "D": 4, "E": 5}
    groups: dict[tuple, list[dict]] = collections.defaultdict(list)
    for r in rows:
        place = r["street"].lower() if r["precision"] == "address" else ""
        text = re.sub(r"[^a-z0-9]+", "", r["text"].lower())[:300]
        groups[(r["emp"] or r["key"], r["title"].lower(), place, text)].append(r)
    out = []
    for same in groups.values():
        same.sort(key=lambda r: (order[r["tier"]], r["dist"] if r["dist"] is not None else 99,
                                 -(r["posted"] or dt.date.min).toordinal()))
        keep = same[0]
        keep["copies"] = len(same)
        places = {r["zip"] or r["city"] for r in same}
        if len(places) > 1:
            keep["flags"] = [*keep["flags"], f"posted in {len(places)} ZIPs or cities"]
        out.append(keep)
    # One employer from another state with a very large block at one address: national
    # openings that the employer attaches to each of its offices.
    block = collections.Counter((r["emp"], r["street"].lower()) for r in out if r["street"] and r["tier"] == "A")
    for r in out:
        away = [m.group(1) for m in (re.search(r",\s*([A-Z]{2})\b", t) for t in r["hq"]) if m]
        if block[(r["emp"], r["street"].lower())] >= BULK and away and r["state"] not in away and r["tier"] == "A":
            r["flags"] = [*r["flags"], "bulk listing"]
    return out


# ---------------------------------------------------------------- output

COLUMNS = ["tier", "distance_mi", "distance_basis", "title", "employer", "group", "work_model", "job_type", "pay",
           "pay_low_year", "pay_high_year", "clears_onsite_floor", "education", "experience_for_degree", "level",
           "licenses", "posted", "age_days", "street", "city", "state", "zip", "placement", "chance_inside", "flags",
           "copies",
           "employer_rows", "source", "url", "apply_url", "key"]


def as_record(r: dict, employer_rows: dict[str, int]) -> dict:
    return {
        "tier": r["tier"], "distance_mi": "" if r["dist"] is None else f"{r['dist']:.2f}",
        "distance_basis": r["basis"], "title": r["title"], "employer": r["employer"] or "(not named)",
        "group": r["group"],
        "work_model": r["model"], "job_type": r["type"], "pay": r["pay"],
        "pay_low_year": "" if r["pay_low"] is None else round(r["pay_low"]),
        "pay_high_year": "" if r["pay_high"] is None else round(r["pay_high"]),
        "clears_onsite_floor": r["floor"], "education": r["edu"], "experience_for_degree": r["flex"],
        "level": r["level"], "licenses": r["licenses"], "posted": r["posted"].isoformat() if r["posted"] else "",
        "age_days": "" if r["age"] is None else r["age"], "street": r["street"], "city": r["city"],
        "state": r["state"], "zip": r["zip"], "placement": r["place_note"],
        "chance_inside": "" if r["chance"] is None else f"{r['chance']:.2f}", "flags": "; ".join(r["flags"]),
        "copies": r.get("copies", 1), "employer_rows": employer_rows.get(r["emp"], 1), "source": r["source"],
        "url": r["url"], "apply_url": r["apply_url"], "key": r["key"],
    }


def write_csv(path: Path, rows: list[dict], employer_rows: dict[str, int], extra: str = "") -> None:
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=([extra] if extra else []) + COLUMNS)
        w.writeheader()
        for r in rows:
            rec = as_record(r, employer_rows)
            if extra:
                rec[extra] = r["drop"]
            w.writerow(rec)
    tmp.replace(path)


def table(head: list[str], body: list[list]) -> str:
    lines = ["| " + " | ".join(head) + " |", "| " + " | ".join("---" for _ in head) + " |"]
    lines += ["| " + " | ".join(str(c).replace("|", "/") for c in row) + " |" for row in body]
    return "\n".join(lines)


def mid(r: dict) -> float | None:
    vals = [v for v in (r["pay_low"], r["pay_high"]) if v is not None]
    return sum(vals) / len(vals) if vals else None


def listing(radius: float, kept: list[dict], run_name: str) -> str:
    """The kept postings as Markdown: one table for each occupation group, nearest first."""
    def line(r: dict) -> list:
        text = r["title"].replace("[", "(").replace("]", ")")
        url = r["url"].replace("|", "%7C")
        url = f"<{url}>" if re.search(r"[\s()]", url) else url
        return ["" if r["dist"] is None else f"{r['dist']:.2f}", f"[{text}]({url})", r["employer"] or "(not named)",
                r["pay"], r["posted"].isoformat() if r["posted"] else "", r["tier"], r["model"]]

    head = ["mi", "posting", "employer", "pay", "posted", "tier", "work model"]
    groups: dict[str, list[dict]] = collections.defaultdict(list)
    for r in kept:
        groups[f"Bulk listing: {r['employer']}" if "bulk listing" in r["flags"] else r["group"]].append(r)
    out = [f"# On-site postings within {radius:g} miles of home, run {run_name}", "",
           f"{len(kept):,} postings. Tier A is a measured street address. Tier B is a ZIP or a city that is fully "
           "in the circle. Tier C is likely (by the known sites of the employer). The pay is the figure that the "
           "employer gave. A bulk listing is one out-of-state employer that posts the same openings at each office.", ""]
    for g, rs in sorted(groups.items(), key=lambda kv: (kv[0].startswith("Bulk listing"), -len(kv[1]))):
        out += [f"## {g} ({len(rs):,})", "", table(head, [line(r) for r in rs]), ""]
    return "\n".join(out)


def summary(run: Path, radius: float, counts: dict[str, int], placer: Placer, placed: list[dict],
            kept: list[dict], maybe: list[dict], dropped: list[dict], all_rows: list[dict]) -> str:
    tiers = collections.Counter(r["tier"] for r in kept)
    out = [f"# Postings within {radius:g} miles of home, run {run.name}", ""]
    out += ["## Funnel", ""]
    body = [[k, f"{v:,}"] for k, v in counts.items()]
    tally = collections.Counter(r["tier"] for r in all_rows)
    body += [["outside the circle (measured, or by ZIP, or by employer site)", f"{tally['out']:,}"],
             ["placed inside (tiers A, B, C), before the exclusions", f"{len(placed):,}"],
             ["removed: " + ", ".join(f"{n:,} {k}" for k, n in collections.Counter(
                 r["drop"].split(" (")[0] if r["drop"].startswith("food") else
                 ("title names another place" if r["drop"].startswith("title") else r["drop"])
                 for r in dropped if r["tier"] in "ABC").most_common()), ""],
             ["duplicate postings merged", f"{sum(r.get('copies', 1) - 1 for r in kept):,}"],
             ["**kept: on-site or hybrid, inside, not food or drink**", f"**{len(kept):,}**"]]
    out += [table(["step", "postings"], body), ""]
    out += ["## Kept postings by tier", "",
            table(["tier", "postings", "what the tier says"], [
                ["A", f"{tiers['A']:,}", "street address, distance measured"],
                ["B", f"{tiers['B']:,}", "ZIP or city wholly inside the circle, or a Craigslist map pin of its own"],
                ["C", f"{tiers['C']:,}", "likely: each known site of the employer there is inside, or the ZIP "
                                         f"straddles the circle and {LIKELY:.0%} or more of its measured postings are inside"]]), ""]
    bulk = collections.Counter(r["employer"] for r in kept if "bulk listing" in r["flags"])
    if bulk:
        out += ["Bulk listings (one out-of-state employer, one address, the same openings at each of its offices): "
                + ", ".join(f"{e} ({n:,})" for e, n in bulk.most_common()) + ". The next table leaves them out.", ""]
    by_group: dict[str, list[dict]] = collections.defaultdict(list)
    for r in kept:
        if "bulk listing" not in r["flags"]:
            by_group[r["group"]].append(r)
    body = []
    for g, rs in sorted(by_group.items(), key=lambda kv: -len(kv[1])):
        mids = [m for m in (mid(r) for r in rs) if m]
        body.append([g, f"{len(rs):,}", len({r["emp"] for r in rs}), f"{len(mids) / len(rs):.0%}",
                     f"${statistics.median(mids):,.0f}" if mids else "",
                     sum(1 for r in rs if r["edu"] in ("", "None", "High school", "Associate") or r["flex"])])
    out += ["## Kept postings by occupation group", "",
            table(["group", "postings", "employers", "pay listed", "median pay, full-time year",
                   "no bachelor's degree named"], body), ""]
    emp = collections.Counter(r["employer"] for r in kept)
    out += ["## Employers with the most kept postings", "",
            table(["employer", "postings", "nearest, mi"],
                  [[e or "(not named)", n,
                    f"{min(r['dist'] for r in kept if r['employer'] == e and r['dist'] is not None):.1f}"]
                   for e, n in emp.most_common(40)]), ""]
    ages = [r["age"] for r in kept if r["age"] is not None]
    if ages:
        out += ["## Age of the kept postings", "",
                table(["posted", "postings"], [
                    ["0 to 7 days ago", sum(a <= 7 for a in ages)], ["8 to 30", sum(7 < a <= 30 for a in ages)],
                    ["31 to 90", sum(30 < a <= 90 for a in ages)], ["more than 90", sum(a > 90 for a in ages)]]), ""]
    mt = collections.Counter(r["tier"] for r in maybe)
    out += ["## Maybe file", "",
            table(["tier", "postings", "what the tier says"], [
                ["D", f"{mt['D']:,}", "the employer has sites inside and outside the circle"],
                ["E", f"{mt['E']:,}", "city or straddling ZIP only, and no site is known for the employer"],
                ["F", f"{mt['F']:,}", f"measured, up to {EDGE} mi outside, or two geocoders disagree"]]), "",
            "Expected number inside, from the priors: "
            + f"{sum(r['chance'] for r in maybe if r['chance'] is not None):,.0f} of the "
            + f"{sum(r['chance'] is not None for r in maybe):,} rows that have a prior.", "",
            "Priors: " + ", ".join(f"{k.replace('|', ' ').title() if '|' in k else k} {v[0]:.0%} (n={v[1]:,})"
                                   for k, v in sorted(placer.priors.items())
                                   if any(r["zip"] == k or f"{r['city'].lower()}|{r['state']}" == k for r in maybe)), "",
            "Employers with the most tier E postings: " + ", ".join(
                f"{e} ({n})" for e, n in collections.Counter(r["employer"] for r in maybe if r["tier"] == "E").most_common(25)), ""]
    why = collections.Counter(r["drop"] for r in dropped if r["tier"] in "ABC")
    out += ["## Removed postings that were inside the circle", "",
            table(["reason", "postings"], [[k, n] for k, n in why.most_common(40)]), ""]
    out += ["## Placement checks", ""]
    out += [f"- {k}: {v:,}" for k, v in sorted(placer.stats.items())]
    out += [f"- {n}" for n in (placer.census.note, placer.places.note) if n]
    if placer.default_zips:
        out.append("- ZIPs read as city defaults (ZIP-only postings, postings with a street): " + ", ".join(
            f"{z} ({a}, {b})" for z, (a, b) in sorted(placer.default_zips.items())))
    log = run / "indeed-log.json"
    if log.exists():
        out += [f"- {n}" for n in json.loads(log.read_text()).get("notes", []) if "control" in n or "TRUNCATED" in n]
    return "\n".join(out) + "\n"


def stage_report(run: Path, radius: float) -> None:
    rows, counts = load_rows(run)
    placer = Placer(rows, radius)
    placer.locate(rows)
    counts["employer-board rows linked to an Indeed employer name"] = placer.link(rows)
    placer.learn_sites(rows, run)
    placer.learn_priors(rows, run)
    for r in rows:
        placer.tier(r)
    counts["employer-board rows that Indeed also holds (dropped)"] = also_on_indeed(rows)
    classify(rows, dt.date.today(), placer.places, radius)
    inside = [r for r in rows if r["tier"] in ("A", "B", "C")]
    live = dedupe([r for r in rows if r["tier"] not in ("out", "dup") and not r["drop"]])
    kept = sorted((r for r in live if r["tier"] in ("A", "B", "C")),
                  key=lambda r: (r["dist"] if r["dist"] is not None else 99, r["employer"], r["title"]))
    maybe = sorted((r for r in live if r["tier"] in ("D", "E", "F")),
                   key=lambda r: (r["tier"], r["dist"] if r["dist"] is not None else 99, r["employer"]))
    dropped = sorted((r for r in rows if r["tier"] not in ("out", "dup") and r["drop"]),
                     key=lambda r: (r["drop"], r["employer"]))
    employer_rows = collections.Counter(r["emp"] for r in kept)
    write_csv(run / "nearby.csv", kept, employer_rows)
    write_csv(run / "maybe.csv", maybe, collections.Counter(r["emp"] for r in maybe))
    write_csv(run / "excluded.csv", dropped, {}, extra="reason")
    text = summary(run, radius, counts, placer, inside, kept, maybe, dropped, rows)
    (run / "summary.md").write_text(text, encoding="utf-8")
    (run / "nearby.md").write_text(listing(radius, kept, run.name), encoding="utf-8")
    print(text)
    print(f"wrote nearby.csv and nearby.md ({len(kept):,}), maybe.csv ({len(maybe):,}), "
          f"excluded.csv ({len(dropped):,}) in {run}")
