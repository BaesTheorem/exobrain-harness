"""Rules of the nearby-jobs lane (job-search/nearby.py and nearby_report.py).

Each case is a value in the form that a job board writes it. Most are values that a rule
got wrong before a fix (2026-12-02), and the others are values that a rule must keep.
"""

import re

import pytest
from conftest import load_script

nb = load_script("job-search/nearby.py")
nr = load_script("job-search/nearby_report.py")

# One metro with a city name in two states and three short names that are also streets,
# districts and cities in other states. The longest name comes first, as the stage sorts it.
CITIES = [("Kansas City", "MO"), ("Kansas City", "KS"), ("Westwood", "KS"), ("Fairway", "KS"), ("Mission", "KS")]
PLACE = re.compile("(?<![A-Za-z])(" + "|".join(re.escape(c) for c in dict.fromkeys(c for c, _ in CITIES))
                   + ")(?![A-Za-z])", re.I)
STATES = {c.lower(): [s for c2, s in CITIES if c2 == c] for c, _ in CITIES}


@pytest.mark.parametrize("text,want", [
    ("Kansas City, MO", ("Kansas City", "MO")),
    ("Kansas City, Kansas", ("Kansas City", "KS")),
    ("MO-Kansas City", ("Kansas City", "MO")),
    ("CT-KANSAS CITY, KS", ("Kansas City", "KS")),
    ("Kansas City Metro Area", ("Kansas City", "MO")),      # no state: the larger city
    ("Kansas City HQ", ("Kansas City", "MO")),              # "HQ" is not a state code
    ("100 Sample Ave, Kansas City, MO 64100", ("Kansas City", "MO")),
    ("Mission, KS", ("Mission", "KS")),
    ("KS-Fairway", ("Fairway", "KS")),
    ("Mission Viejo, CA", None),
    ("Mission, British Columbia", None),
    ("TX-Mission", None),
    ("2212 S Mission, Mount Pleasant, Michigan", None),
    ("9601 Fairway Drive St 100, Roseville, CA", None),
    ("North Kansas City, MO", None),
    ("Westwood, MA", None),
    ("Westwood", None),                                     # a short name needs its state
])
def test_board_location_names_a_swept_city(text, want):
    assert nb.ats_place(text, PLACE, STATES) == want


def test_distance_and_polygon_reach():
    assert nb.miles(39.0, -94.5, 39.0, -94.5) == 0
    assert 68.5 < nb.miles(39.0, -94.5, 40.0, -94.5) < 69.5         # one degree of latitude
    square = {"type": "Polygon", "coordinates": [[[-94.6, 39.0], [-94.5, 39.0], [-94.5, 39.1], [-94.6, 39.1],
                                                  [-94.6, 39.0]]]}
    near, far = nb.polygon_reach(square, 39.05, -94.55)             # a point inside the square
    assert near == 0 and 4 < far < 6
    near, far = nb.polygon_reach(square, 39.05, -94.40)             # a point east of it
    assert 5 < near < 6 and far > near


@pytest.mark.parametrize("raw,street", [
    ("500 Example Blvd, Suite 400", "500 Example Blvd"),
    ("Hospital name | 900 NW Sample Rd | Kansas City | MO", "900 NW Sample Rd"),
    ("107 107 W Sample St", "107 W Sample St"),
    ("Remote", ""),
    ("PO Box 419226", ""),
    ("Kansas City", ""),
    (None, ""),
])
def test_street_field_cleanup(raw, street):
    assert nr.clean_street(raw)[0] == street


def test_employer_key_ignores_legal_forms():
    assert nr.norm_employer("The Example Company, Inc.") == nr.norm_employer("Example")
    assert nr.norm_employer("McDonald’s") == nr.norm_employer("McDonald's")


def row(**over):
    r = {"title": "Clerk", "employer": "Acme", "labels": set(), "occs": set(), "source": "Indeed", "feed": "",
         "street": "1 Main St", "street_raw": "1 Main St"}
    r.update(over)
    return r


@pytest.mark.parametrize("over,is_food", [
    ({"employer": "Black & McDonald Limited"}, False),                 # not the restaurant
    ({"employer": "McDonald's"}, True),
    ({"employer": "Total Wine & More"}, True),
    ({"employer": "quirchfoods", "source": "Employer board"}, True),   # a board slug has no word boundary
    ({"employer": "jrandco", "source": "Employer board"}, False),      # a roofing contractor, by its own titles
    ({"title": "Line Cook"}, True),
    ({"title": "Electrical Engineer (Grocery & Distribution)"}, False),
    ({"title": "Food Service Equipment Technician"}, False),
    ({"title": "Culinary Arts Instructor"}, False),
    ({"title": "Guest Experience Host"}, False),
    ({"title": "Host"}, True),
    ({"title": "SQL Server Administrator"}, False),
    ({"labels": {"Bar"}}, False),                                      # the legal bar, on most rows
    ({"labels": {"Fast casual restaurant"}}, True),
    ({"occs": {"Food & Beverage Occupations", "Cooks"}}, True),
])
def test_food_and_drink_rule(over, is_food):
    assert (nr.food(row(**over))[0] == "yes") is is_food


def test_grocery_label_alone_is_a_flag_not_a_removal():
    assert nr.food(row(labels={"Grocery store"}))[0] == "adjacent"


@pytest.mark.parametrize("over,model", [
    ({"title": "Analyst (Remote)"}, "remote"),
    ({"title": "Remote Sensing Analyst"}, "on-site (not stated)"),
    ({"title": "Analyst", "labels": {"Hybrid work"}}, "hybrid"),
    ({"title": "Analyst", "labels": {"In-person"}}, "on-site"),
    ({"title": "Analyst", "labels": {"Remote"}, "street": "", "street_raw": ""}, "remote"),
    ({"title": "Analyst", "labels": {"Work from home"}}, "hybrid (work from home listed)"),
])
def test_work_model(over, model):
    assert nr.work_model(row(**over)) == model


def test_slug_tail_is_board_boilerplate_only():
    # "digitalocean98" is DigitalOcean. "googlefiber" is not Google.
    assert nr.SLUG_TAIL.fullmatch("98") and nr.SLUG_TAIL.fullmatch("usa") and nr.SLUG_TAIL.fullmatch("careers")
    assert not nr.SLUG_TAIL.fullmatch("fiber") and not nr.SLUG_TAIL.fullmatch("collision")


def test_pay_is_annualized_from_the_posted_unit():
    text, low, high = nr.pay({"comp": {"unitOfWork": "HOUR", "range": {"min": 20, "max": 25}}})
    assert text == "$20 to $25/hour" and (low, high) == (41600, 52000)
    assert nr.pay({"comp": {}})[1:] == (None, None)


def test_listing_keeps_each_link_valid():
    base = {"dist": 0.5, "employer": "Acme", "pay": "", "posted": None, "tier": "A", "model": "on-site",
            "flags": [], "group": "Technology"}
    rows = [dict(base, title="Analyst [Night] | Tier 2", url="https://example.org/jobs/1_(a)"),
            dict(base, title="Clerk", url="https://example.org/jobs/2", flags=["bulk listing"])]
    text = nr.listing(3, rows, "run")
    assert "[Analyst (Night) / Tier 2](<https://example.org/jobs/1_(a)>)" in text
    assert text.index("## Technology (1)") < text.index("## Bulk listing: Acme (1)")
