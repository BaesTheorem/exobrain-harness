"""Tests for wifi-scout: the forecast of a venue's Wi-Fi from remote evidence.

No test reaches the network. An autouse fixture sets WIFI_SCOUT_OFFLINE and points the state directory at a
temporary folder, and the first test is a tripwire for both. Wire formats (the Apple protobuf answers, the
Overpass and Overture rows, the networkQuality report) are built by hand in the shape that the live services
gave on 2026-12-11.
"""

import json
import struct
import sys

import pytest

from conftest import load_script

# load_script gives each file a private module copy, and a registry set on a private copy does not reach the code.
# So only the command-line module goes through load_script. It imports the other modules under their own names,
# and the tests take those same module objects from sys.modules.
cli = load_script("wifi-scout/wscout_cli.py")
paths, net, geo, oui, apple, rf, fcc, erate, venues, reviews, model, measure, whois, evidence, places, wigle, auto = (
    sys.modules["wscout_" + name] for name in (
        "paths", "net", "geo", "oui", "apple", "rf", "fcc", "erate", "venues", "reviews", "model", "measure", "whois", "evidence",
        "places", "wigle", "auto"))

REGISTRY = {"a8469d": "Cisco Meraki", "802aa8": "Ubiquiti Inc", "f4f26d": "TP-LINK TECHNOLOGIES CO.,LTD.",
            "001122": "Sagemcom Broadband SAS", "3c5a37": "Samsung Electronics Co.,Ltd", "24a43c": "Ubiquiti Inc",
            "aabb00": "Arcadyan Corporation"}
WORDS = frozenset(("monarch", "messenger", "oddly", "correct", "take", "care", "drop", "crow", "riverside", "linda", "hall", "made", "in",
                   "arrowhead", "prospect", "vest", "neighborhood"))


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("WIFI_SCOUT_OFFLINE", "1")
    monkeypatch.setenv("WIFI_SCOUT_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("WIFI_SCOUT_HOME", "39.1000,-94.5800")
    monkeypatch.delenv("WIGLE_API_NAME", raising=False)
    monkeypatch.delenv("WIGLE_API_TOKEN", raising=False)
    monkeypatch.setattr(wigle, "HARNESS", tmp_path)              # no account from the real .env file
    oui.load_registry(REGISTRY)
    reviews.set_common_words(WORDS)
    yield
    reviews.set_common_words(None)


# ---------------------------------------------------------------- sandbox

def test_tripwire_state_is_temporary_and_network_is_off(tmp_path):
    assert str(paths.state_dir()).startswith(str(tmp_path))
    assert paths.offline()
    r = net.http("https://example.com/")
    assert r.status == 0 and not r.ok


def test_cache_keeps_an_old_answer_and_never_stores_none(monkeypatch):
    monkeypatch.delenv("WIFI_SCOUT_OFFLINE")
    assert paths.cached("k", 1, lambda: None).data is None
    assert not list(paths.cache_dir().glob("k.json"))
    assert paths.cached("k", 1, lambda: {"v": 1}).data == {"v": 1}
    again = paths.cached("k", 1, lambda: {"v": 2})
    assert again.data == {"v": 1} and not again.stale            # fresh: fetch is not called
    kept = paths.cached("k", 1, lambda: None, refresh=True)
    assert kept.data == {"v": 1} and kept.stale                  # a failed fetch keeps the old answer


# ---------------------------------------------------------------- geometry

def test_quadkey_matches_the_published_example():
    assert geo.quadkey_xy(3, 5, 3) == "213"        # the example in the Bing Maps tile system document
    assert len(geo.quadkey(39.0849, -94.5857)) == 16
    assert geo.quadkey(39.0849, -94.5857).startswith(geo.quadkey(39.0849, -94.5857, 11))


def test_apple_tile_key_interleaves_x_and_y():
    assert geo.apple_tile_key(0, 0, 1) == 4
    assert geo.apple_tile_key(1, 0, 1) == 5
    assert geo.apple_tile_key(0, 1, 1) == 6


def test_haversine_one_degree_of_latitude():
    assert geo.haversine_m(39.0, -94.5, 40.0, -94.5) == pytest.approx(111_195, rel=0.002)


# ---------------------------------------------------------------- Apple wire format

def _varint(n):
    n &= (1 << 64) - 1
    out = b""
    while True:
        b, n = n & 0x7F, n >> 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def _field(num, wire, payload):
    head = _varint((num << 3) | wire)
    return head + (_varint(len(payload)) + payload if wire == 2 else payload)


def test_decode_wloc_reads_position_channel_and_pads_the_address():
    loc = _field(1, 0, _varint(3909900000)) + _field(2, 0, _varint(-9458000000)) + _field(3, 0, _varint(24))
    known = _field(1, 2, b"a8:46:9d:1:2:3") + _field(2, 2, loc) + _field(21, 0, _varint(149))
    unknown = _field(1, 2, b"0:0:0:0:0:1") + _field(2, 2, _field(1, 0, _varint(-18000000000)) + _field(2, 0, _varint(-18000000000)))
    got = apple.decode_wloc(b"\x00" * 10 + _field(2, 2, known) + _field(2, 2, unknown))
    assert list(got) == ["a8:46:9d:01:02:03"]
    rec = got["a8:46:9d:01:02:03"]
    assert rec["lat"] == pytest.approx(39.099) and rec["lon"] == pytest.approx(-94.58)
    assert rec["channel"] == 149 and rec["hacc_m"] == 24


def test_decode_tile_reads_fixed_point_positions():
    entry = _field(1, 5, struct.pack("<i", 390990000)) + _field(2, 5, struct.pack("<i", -945800000))
    device = _field(5, 0, _varint(0xA8469D010203)) + _field(6, 2, entry)
    assert apple.decode_tile(_field(3, 2, _field(2, 2, device))) == [["a8:46:9d:01:02:03", 39.099, -94.58]]
    assert apple.decode_tile(b"") == []


def test_encode_wloc_carries_the_header_and_the_addresses():
    body = apple.encode_wloc(["a8:46:9d:1:2:3"], 0)
    assert body[:2] == b"\x00\x01" and b"com.apple.locationd" in body and b"a8:46:9d:1:2:3" in body
    size = struct.unpack(">I", body[body.index(b"\x00\x00\x00\x01", 40) + 4:][:4])[0]
    assert size == len(body) - (body.index(b"\x00\x00\x00\x01", 40) + 8)


# ---------------------------------------------------------------- hardware vendors

def test_vendor_lookup_and_the_two_virtual_address_rules():
    assert oui.vendor("a8:46:9d:11:22:33") == oui.Vendor("Cisco Meraki", "enterprise", "", False)
    meraki = oui.vendor("aa:46:8d:11:22:33")        # one bit of the third octet changed, local bit set
    assert meraki.name == "Cisco Meraki" and meraki.inferred
    ubnt = oui.vendor("86:2a:a8:11:22:33")          # first octet higher by 6
    assert ubnt.name == "Ubiquiti Inc" and ubnt.cls == "managed" and ubnt.inferred
    assert oui.vendor("12:34:56:11:22:33").cls == "unknown"
    assert oui.vendor("00:11:22:aa:bb:cc").cls == "isp_gateway"
    assert oui.normalize("A8-46-9D-1-2-3") == "a8:46:9d:01:02:03"


def test_radio_key_groups_the_addresses_of_one_access_point():
    assert rf.radio_key("a8:46:9d:12:34:50") == rf.radio_key("aa:46:8d:12:34:51")
    assert rf.radio_key("a8:46:9d:12:34:50") != rf.radio_key("a8:46:9d:12:35:50")
    assert rf.band(6) == "2.4" and rf.band(149) == "5"


def test_analyze_counts_access_points_not_addresses_and_skips_client_devices():
    aps = [{"bssid": "a8:46:9d:12:34:50", "dist_m": 8.0, "channel": 6}, {"bssid": "aa:46:8d:12:34:51", "dist_m": 8.0, "channel": 149},
           {"bssid": "f4:f2:6d:00:00:01", "dist_m": 20.0, "channel": 11}, {"bssid": "3c:5a:37:00:00:01", "dist_m": 5.0},
           {"bssid": "00:11:22:00:00:01", "dist_m": 55.0, "channel": 1}]
    got = rf.analyze(aps, "cafe")
    assert got["boxes_at"] == 2 and got["boxes_near"] == 3 and got["devices_ignored"] == 1
    assert got["classes_at"] == {"enterprise": 1, "consumer": 1}
    assert got["nearest"][0]["vendor"] == "Cisco Meraki" and got["nearest"][0]["bands"] == ["2.4", "5"]
    assert got["isp_hints_at"] == {}                 # the gateway is at 55 m, outside the cafe radius


# ---------------------------------------------------------------- FCC

def test_fcc_summarize_shares_and_providers():
    rows = [{"ProviderName": "Google Fiber", "Technology": 50, "TotalBSLs": 10, "ServedBSLs": 10},
            {"ProviderName": "Spectrum", "Technology": 40, "TotalBSLs": 10, "ServedBSLs": 10},
            {"ProviderName": "AT&T", "Technology": 50, "TotalBSLs": 4, "ServedBSLs": 4},
            {"ProviderName": "Starlink", "Technology": 61, "TotalBSLs": 10, "ServedBSLs": 0}]
    got = fcc.summarize(rows)
    assert got["fiber_share"] == 1.0 and got["cable_share"] == 1.0 and got["wired_any"]
    assert got["fiber_providers"] == ["AT&T", "Google Fiber"] and "satellite-leo" not in got["providers"]
    assert fcc.summarize([])["fiber_share"] == 0.0


def test_a_contract_goes_only_to_the_library_that_filed_it():
    branch = {"entity_name": "Central Branch Library"}
    assert erate.same_library("Kansas City Public Library Central Library", branch, 140.0)        # shared word
    assert erate.same_library("Some Reading Room", branch, 30.0)                                  # the same building
    assert erate.same_library("Kansas City Public Library", branch, 140.0)                        # a public library, near
    assert not erate.same_library("US Department of Labor, Regional Library", branch, 190.0)      # an office one street away
    assert not erate.same_library("Kansas City Public Library", branch, 240.0)
    assert erate.lookup(39.1, -94.58, name="Central Library") is None                             # offline: no entity list


# ---------------------------------------------------------------- venues

OVERPASS = {"elements": [
    {"type": "node", "id": 1, "lat": 39.1226, "lon": -94.5105,
     "tags": {"name": "Bluebird Coffee", "amenity": "cafe", "addr:housenumber": "1200", "addr:street": "Example Boulevard",
              "internet_access": "wlan", "internet_access:fee": "no", "cuisine": "coffee_shop"}},
    {"type": "way", "id": 2, "center": {"lat": 39.1030, "lon": -94.5830},
     "tags": {"name": "Central Public Library", "amenity": "library", "website": "https://library.example"}},
    {"type": "node", "id": 3, "lat": 39.1, "lon": -94.58, "tags": {"amenity": "cafe"}},
    {"type": "node", "id": 4, "lat": 39.1, "lon": -94.58, "tags": {"name": "Staff Room", "amenity": "cafe", "access": "private"}},
]}


def test_parse_overpass_keeps_named_public_places_and_the_internet_tags():
    got = venues.parse_overpass(OVERPASS)
    assert [v["name"] for v in got] == ["Bluebird Coffee", "Central Public Library"]
    cafe = got[0]
    assert cafe["kind"] == "cafe" and cafe["address"] == "1200 Example Boulevard" and cafe["osm"] == "node/1"
    assert cafe["tags"] == {"internet_access": "wlan", "internet_access:fee": "no"}
    assert got[1]["kind"] == "library" and got[1]["lat"] == 39.103


def test_overture_rows_drop_closed_doubtful_and_far_places():
    rows = [("o1", "Bluebird Coffee", "coffee_shop", "coffee_shop", "open", None, 0.95, "bluebird.example", "1200 Example Blvd",
             "Kansas City", -94.5106, 39.1227),
            ("o2", "Gone Cafe", "cafe", "cafe", "permanently_closed", None, 0.9, None, "1 Main St", "Kansas City", -94.58, 39.09),
            ("o3", "Maybe Cafe", "cafe", "cafe", None, None, 0.3, None, "2 Main St", "Kansas City", -94.58, 39.09),
            ("o4", "Far Cafe", "cafe", "cafe", "open", None, 0.9, None, "3 Main St", "Topeka", -95.68, 39.05),
            ("o5", "A Law Firm", "attorney_or_law_firm", "attorney", "open", None, 0.9, None, "", "", -94.58, 39.09)]
    got = venues.parse_overture(rows, 39.0849, -94.5857, 9000)
    assert [v["name"] for v in got] == ["Bluebird Coffee"]
    assert got[0]["website"] == "https://bluebird.example" and got[0]["source"] == "overture"


def test_merge_makes_one_venue_from_two_sources_and_keeps_the_first_id():
    osm = venues.parse_overpass(OVERPASS)
    merged, new = venues.merge({}, osm)
    assert new == 2
    first_id = next(k for k, v in merged.items() if v["name"] == "Bluebird Coffee")
    over = venues.parse_overture([("o1", "Bluebird Coffee Co.", "coffee_shop", "coffee_shop", "open", "Bluebird", 0.95,
                                   "bluebird.example", "1200 Example Blvd", "Kansas City", -94.5106, 39.1227),
                                  ("o9", "Other Cafe", "cafe", "cafe", "open", None, 0.9, None, "1202 Example Blvd", "Kansas City",
                                   -94.5106, 39.1227)], 39.0849, -94.5857, 9000)
    merged, new = venues.merge(merged, over)
    assert new == 1 and len(merged) == 3                        # the other cafe next door stays a venue of its own
    both = merged[first_id]
    assert both["osm"] == "node/1" and both["overture"] == "o1" and both["website"] == "https://bluebird.example"
    assert both["tags"]["internet_access"] == "wlan"
    again, new = venues.merge(merged, over)
    assert new == 0 and len(again) == 3


def test_same_place_needs_a_shared_name_word_or_two_libraries():
    a = {"name": "Bluebird Coffee", "kind": "cafe", "lat": 39.1226, "lon": -94.5105, "address": "1200 Example Blvd"}
    assert venues.same_place(a, {**a, "name": "Bluebird Cafe"})
    assert not venues.same_place(a, {**a, "name": "Redwing Coffee"})
    assert venues.same_place(a, {**a, "name": "Bluebird", "lat": 39.1238, "address": "1200 Example Boulevard"})     # 133 m, same address
    assert not venues.same_place(a, {**a, "name": "Bluebird", "lat": 39.1238, "address": "1300 Example"})
    lib = {"name": "Central Library", "kind": "library", "lat": 39.1, "lon": -94.58}
    assert venues.same_place(lib, {**lib, "name": "Kansas City Public Library"})


def test_one_name_in_two_spellings_is_one_place_and_a_district_word_joins_nothing():
    a = {"name": "Hi Hat Coffee", "kind": "cafe", "lat": 39.1226, "lon": -94.5105, "address": "5012 State Line Rd"}
    assert venues.same_place(a, {**a, "name": "Hihat Coffee"})
    assert venues.same_place({**a, "name": "Café Corazón"}, {**a, "name": "Cafe Corazon"})
    hotel = {"name": "Aiden Hotel Kansas City Downtown", "kind": "hotel", "lat": 39.1, "lon": -94.58, "address": "405 East 13th Street"}
    assert not venues.same_place(hotel, {**hotel, "name": "Holiday Inn Express Kansas City Downtown", "address": "417 E 13th St"})
    assert venues.same_place({**a, "name": "Broadway Cafe"}, {**a, "name": "Broadway Café"})        # the whole name is equal
    listed = {"x": a, "y": {**a, "name": "Hihat Coffee", "osm": "node/1", "website": "https://hihat.example"}}
    assert list(venues.dedupe(listed)) == ["x"] and listed["x"]["osm"] == "node/1" and listed["x"]["website"]


def _listed(name, **more):
    return {"id": name, "name": name, "kind": "cafe", "lat": 39.1, "lon": -94.58, "address": "412 Delaware St", **more}


def test_a_second_name_at_one_address_puts_the_venue_in_doubt():
    old = _listed("Quay Coffee", overture="o1", address="412 Delaware St Ste B")
    new = _listed("Thou Mayest", osm="node/2", overture="o2")
    got = venues.doubts({"a": old, "b": new})
    assert got == {"Quay Coffee": {"level": "replaced", "other": "Thou Mayest", "other_id": "Thou Mayest"}}
    one_each = venues.doubts({"a": old, "b": _listed("Thou Mayest", osm="node/2")})
    assert {k: d["level"] for k, d in one_each.items()} == {"Quay Coffee": "shared", "Thou Mayest": "shared"}
    assert venues.doubts({"a": old, "b": _listed("Thou Mayest", osm="node/2", overture="o2", address="500 Delaware St")}) == {}
    assert venues.doubts({"a": old, "b": {**new, "kind": "bookstore"}}) == {}                        # a cafe in a bookstore
    assert venues.doubts({"a": {**old, "source": "manual"}, "b": {**new, "source": "manual"}}) == {}
    # The user recorded the first tenant as closed: the name that is there now has no doubt from it.
    assert venues.doubts({"a": {**old, "closed": {"at": "2026-12-11T10:00:00", "how": "a news page"}},
                          "b": _listed("Thou Mayest", osm="node/2")}) == {}
    assert venues.doubts({"a": _listed("Quay Coffee", overture="o1", address="419 E 18th St"),
                          "b": _listed("Thou Mayest", osm="n", overture="o2", address="419 East 18th Street")}) != {}


def test_the_list_drops_book_boxes_and_schools_but_keeps_a_manual_entry():
    box = {"name": "Oak Street Little Free Library", "kind": "library", "lat": 39.1, "lon": -94.58, "source": "overture"}
    school = {"name": "Turner Elementary", "kind": "library", "lat": 39.1, "lon": -94.58, "source": "overture"}
    venues.save({"a": box, "b": school, "c": {**school, "source": "manual"}, "d": {**box, "name": "Central Library"}})
    assert sorted(venues.load()) == ["c", "d"]


def test_find_and_home_point():
    merged, _ = venues.merge({}, venues.parse_overpass(OVERPASS))
    assert [v["name"] for v in venues.find("bluebird", merged)] == ["Bluebird Coffee"]
    assert [v["name"] for v in venues.find("library", merged)] == ["Central Public Library"]
    assert venues.find("no such place at all", merged) == []
    assert venues.home() == (39.1, -94.58)
    assert venues.venue_id("Bluebird Coffee", 39.1226, -94.5105) == venues.venue_id("Bluebird Coffee", 39.12261, -94.51049)



def _branch(vid, name, address, lat, lon):
    return {"id": vid, "name": name, "kind": "cafe", "lat": lat, "lon": lon, "address": address}


def test_find_folds_accents_and_keeps_every_branch_of_a_chain():
    vs = {v["id"]: v for v in (_branch("a", "Café Corazón", "110 Southwest Boulevard", 39.0904, -94.5852),
                                _branch("b", "Café Corazón", "1721 Westport Rd", 39.0500, -94.6064),
                                _branch("c", "Café Corazón", "5911 Main Street", 39.0201, -94.5875))}
    assert {v["id"] for v in venues.find("Cafe Corazon", vs)} == {"a", "b", "c"}
    assert {v["id"] for v in venues.find("Cafe Corazn", vs)} == {"a", "b", "c"}   # the near-name path keeps all three


def test_add_returns_the_known_venue_at_the_same_address(monkeypatch):
    known = _branch("caf-coraz-n-553b", "Café Corazón", "110 Southwest Boulevard", 39.090396, -94.585236)
    venues.save({known["id"]: known})
    monkeypatch.setattr(venues, "geocode", lambda _a: (39.090404, -94.585029, "110 SOUTHWEST BLVD, KANSAS CITY, MO, 64108"))
    v = venues.add_manual("Café Corazón Crossroads", "110 Southwest Blvd, Kansas City, MO")
    assert v is not None and v["id"] == "caf-coraz-n-553b" and v["existing"]
    assert list(venues.load()) == ["caf-coraz-n-553b"]


def test_rank_uses_measured_throughput_in_place_of_the_forecast():
    need = {"down": 25.0, "up": 5.0}
    fc = {"p_good": 0.48, "p_open": 0.6, "p_trouble": 0.1}
    assert cli.rank_score(fc, [], need, closed=False) == {"p_good": 0.48, "basis": "forecast"}
    fast = {"down_mbps": 445.4, "up_mbps": 282.3}
    slow = {"down_mbps": 5.4, "up_mbps": 50.9}
    one = cli.rank_score(fc, [fast], need, closed=False)
    assert one["basis"] == "measured" and one["p_good"] == 0.9            # a visit settles open; the dropout chance stays
    assert cli.rank_score(fc, [slow], need, closed=False)["p_good"] == 0.0
    assert cli.rank_score(fc, [fast, slow], need, closed=False)["p_good"] == 0.45
    assert cli.rank_score(fc, [fast], need, closed=True)["p_good"] == 0.54   # a later closed record still counts


def test_export_keeps_every_run_in_date_order_and_leaves_out_home():
    recs = [{"at": "2026-12-15T19:18:58Z", "venue": "c", "down_mbps": 5.4, "up_mbps": 50.9, "link": {"rssi_dbm": -73}},
            {"at": "2026-12-11T20:25:12Z", "venue": "", "skipped": "a login page is in the way"},
            {"at": "2026-12-12T07:17:27Z", "venue": auto.HOME, "down_mbps": 133.7}]
    vs = {"c": {"id": "c", "name": "Café Corazón", "address": "110 Southwest Boulevard"}}
    rows = cli.export_rows(recs, vs)
    assert [r["date_utc"] for r in rows] == ["2026-12-11T20:25:12Z", "2026-12-15T19:18:58Z"]
    assert rows[0]["venue"] == "(no venue)" and rows[0]["result"] == "a login page is in the way"
    assert rows[1]["venue"] == "Café Corazón" and rows[1]["result"] == "ok" and rows[1]["rssi_dbm"] == -73
    assert set(rows[1]) == set(cli.EXPORT_COLUMNS)
    assert len(cli.export_rows(recs, vs, home=True)) == 3

# ---------------------------------------------------------------- testimony

@pytest.mark.parametrize("text,tags", [
    ("the wifi at this place is fast and reliable", ["wifi_pos"]),
    ("wifi is not great there", ["wifi_neg"]),
    ("wifi isn't the best", ["wifi_neg"]),
    ("the wifi kept dropping", ["wifi_neg"]),
    ("spotty internet", ["wifi_neg"]),
    ("they turned off the wifi on weekends", ["no_wifi"]),
    ("no wifi but great coffee", ["no_wifi"]),
    ("free wifi and plenty of outlets", ["has_wifi", "work_pos"]),
    ("good place to work, 2 hour limit though", ["limit", "work_pos"]),
    ("the espresso is excellent", []),
])
def test_classify_sentences(text, tags):
    assert reviews.classify(reviews.norm(text)) == tags


def test_thread_flags_separate_places_from_home_internet():
    assert reviews.thread_flags("Best coffee shops to work from?") == (True, True)
    assert reviews.thread_flags("Best coffee shops?") == (True, False)
    assert reviews.thread_flags("Best WiFi provider for an apartment?") == (False, False)


def _doc(text, title="Best coffee shops to work from?", post=False, date="2026-06-01", score=9):
    return reviews.make_doc(text, title, date, score, "https://reddit.example/t", post)


def test_a_dictionary_word_name_needs_capitals_and_a_place_thread():
    monarch = {"name": "Monarch Coffee", "kind": "cafe"}
    good = reviews.reddit_testimony(monarch, [_doc("Monarch and Oddly Correct are great. Wifi is fast at both.")])
    assert good["mentions"] == 1 and good["weights"]["wifi_pos"] > 0 and good["weights"]["work_rec"] > 0
    assert reviews.reddit_testimony(monarch, [_doc("we saw a monarch butterfly near the wifi tower, slow day")])["mentions"] == 0
    assert reviews.reddit_testimony(monarch, [_doc("Monarch is fine", title="Best WiFi provider for an apartment?")])["mentions"] == 0
    assert reviews.reddit_testimony(monarch, [_doc("monarch coffee has terrible wifi", title="Rant")])["weights"] == {
        "wifi_neg": pytest.approx(reviews.reddit_testimony(monarch, [_doc("monarch coffee has terrible wifi", title="Rant")])
                                  ["weights"]["wifi_neg"])}


def test_a_small_word_in_a_name_needs_no_capital_letter():
    made = {"name": "Made in KC", "kind": "cafe"}
    assert reviews.reddit_testimony(made, [_doc("Made in KC on Baltimore is nice, good wifi.")])["mentions"] == 1
    assert reviews.reddit_testimony(made, [_doc("All pastries are made in house, good wifi.")])["mentions"] == 0


def test_common_phrases_and_street_names_do_not_match():
    docs = [_doc("Take care! The wifi drops a lot on Broadway."), _doc("I walked down Broadway to Westport.")]
    assert reviews.reddit_testimony({"name": "Take Care by OLEO", "kind": "cafe"}, docs)["mentions"] == 0
    assert reviews.reddit_testimony({"name": "Tea Drops", "kind": "cafe"}, docs)["mentions"] == 0
    assert reviews.reddit_testimony({"name": "Broadway Cafe", "kind": "cafe"}, docs)["mentions"] == 0
    assert reviews.reddit_testimony({"name": "Broadway Cafe", "kind": "cafe"}, [_doc("broadway cafe has no wifi")])["weights"]["no_wifi"] > 0


def test_a_name_that_is_not_a_word_matches_alone_and_a_library_needs_its_word():
    kaldis = {"name": "Kaldi's Coffee", "kind": "cafe"}
    assert reviews.reddit_testimony(kaldis, [_doc("kaldis is my spot, solid wifi", title="Rant")])["weights"]["wifi_pos"] > 0
    library = {"name": "Kansas City Public Library - Central Library", "kind": "library"}
    assert reviews.reddit_testimony(library, [_doc("The downtown library has great wifi.")])["weights"]["wifi_pos"] > 0
    assert reviews.reddit_testimony(library, [_doc("Central air is nice.")])["mentions"] == 0


def test_where_a_venue_is_and_what_it_sells_are_not_its_name():
    at_museum = {"name": "Thou Mayest - Nelson Atkins", "kind": "cafe"}
    assert reviews.reddit_testimony(at_museum, [_doc("Any place to study at the Nelson Atkins?")])["mentions"] == 0
    assert reviews.reddit_testimony(at_museum, [_doc("Thou Mayest has good wifi.")])["mentions"] == 1
    juice = {"name": "Grand Coffee + Smoothies - Crown Center", "kind": "cafe"}
    assert reviews.reddit_testimony(juice, [_doc("Smoothies are great. Crown Center has free wifi.")])["mentions"] == 0
    bar = {"name": "The Matcha Bar", "kind": "cafe"}
    assert reviews.reddit_testimony(bar, [_doc("Where can I study and get an iced matcha latte?")])["mentions"] == 0
    assert reviews.reddit_testimony(bar, [_doc("The matcha bar on the boulevard has good wifi.")])["mentions"] == 1


def _said(name, text, kind="cafe"):
    return reviews.reddit_testimony({"name": name, "kind": kind}, [_doc(text)])["mentions"]


def test_a_district_an_institution_or_a_longer_name_is_not_the_venue():
    assert _said("River Market Roasting Company", "River Market is the best area for coffee.") == 0
    assert _said("River Market Roasting Company", "River Market Roasting has good wifi.") == 1
    assert _said("KU Med Bookstore", "I study at KU Med all day.", "bookstore") == 0
    assert _said("KU Med Bookstore", "The KU Med bookstore has tables.", "bookstore") == 1
    assert _said("Arrowhead Inn", "We parked at Arrowhead for the game.", "hotel") == 0
    assert _said("Arrowhead Inn", "The Arrowhead Inn has free wifi.", "hotel") == 1
    assert _said("Urban Cafe", "I studied at Urban Prairie in Mission.") == 0
    assert _said("Urban Cafe", "Urban Cafe is quiet.") == 1
    assert _said("The Prospect", "It is on Prospect near 39th.") == 0
    assert _said("The Prospect", "We like The Prospect for lunch.") == 1


def test_plain_english_that_looks_like_a_name_does_not_match():
    assert _said("Black Coffee Shop", "grab a black coffee and go to a library") == 0
    assert _said("Black Coffee Shop", "Black Coffee Shop has good wifi.") == 1
    assert _said("Black Coffee Shop", "Black coffee and cold brew.") == 0
    assert _said("Vested Coffee", "they have a vested interest in the area") == 0
    assert _said("Vested Coffee", "Vested has good wifi.") == 1
    assert _said("Neighborhood Cafe", "Whole neighborhoods were bulldozed for highways.") == 0


def test_a_former_name_is_not_a_mention_of_the_venue_that_has_the_name_now():
    now = {"name": "Thou Mayest", "kind": "cafe"}
    old = "I wrote my thesis at Take Care, back when it was Thou Mayest. Great spot for studying."
    assert reviews.reddit_testimony(now, [_doc(old)])["mentions"] == 0
    assert reviews.reddit_testimony({"name": "Take Care by OLEO", "kind": "cafe"}, [_doc(old)])["mentions"] == 1
    assert reviews.reddit_testimony(now, [_doc("Thou Mayest is a great spot for studying.")])["mentions"] == 1


def _named(name, text):
    return reviews.reddit_testimony({"name": name, "kind": "library"}, [_doc(text)])["mentions"]


def test_a_library_branch_that_only_a_direction_names_matches_nothing():
    south = "Springfield Public Library - South Branch Library"
    assert reviews.name_rules({"name": south, "kind": "library"}) == []
    assert _named(south, "They renovated the Shelbyville South Mid-Continent library, good seats to work from.") == 0
    assert _named(south, "The Springfield library is fine.") == 0                     # the system is not the branch
    assert reviews.name_rules({"name": "Health Sciences Library", "kind": "library"}) == []


def test_a_library_key_stands_next_to_its_word_and_another_system_does_not_count():
    central = "Springfield Public Library Central Library"
    assert _named(central, "The Central Library downtown has study rooms.") == 1
    assert _named(central, "I like the library downtown.") == 1
    assert _named(central, "The Central Resource Library is nice.") == 0
    assert _named(central, "Shelby County's central library has study rooms.") == 0
    assert _named("Springfield Public Library: Plaza Branch", "The library on the Plaza is my spot.") == 1
    assert _named("I H Ruiz Branch Springfield Public Library", "The Ruiz branch is quiet.") == 1
    assert _named("Clendening History of Medicine Library at KUMC", "The KUMC library is for students.") == 0


def test_a_library_with_a_two_word_name_and_a_system_with_a_long_name():
    assert _named("Linda Hall Library", "Linda Hall is the quietest place in town.") == 1
    assert _named("Linda Hall Library", "linda hall was my teacher") == 0             # two common words need capitals
    assert _named("Linda Hall Library", "City hall library hours are short.") == 0
    assert _named("North Kansas City Public Library", "The North Kansas City library is new.") == 1
    assert _named("North Kansas City Public Library", "The north branch is closed.") == 0
    assert _named("Olathe Public Library", "The Olathe library has rooms.") == 1


def test_old_reports_and_chain_text_weigh_less():
    v = {"name": "Kaldi's Coffee", "kind": "cafe"}
    new = reviews.reddit_testimony(v, [_doc("Kaldis has fast wifi", date=paths.iso()[:10])])["weights"]["wifi_pos"]
    old = reviews.reddit_testimony(v, [_doc("Kaldis has fast wifi", date="2020-01-01")])["weights"]["wifi_pos"]
    chain = reviews.reddit_testimony(v, [_doc("Kaldis has fast wifi", date=paths.iso()[:10])], chain=True)["weights"]["wifi_pos"]
    assert old < 0.2 * new and chain == pytest.approx(reviews.CHAIN_WEIGHT * new, rel=0.01)


LF_PAGE = """<a id="bluebird-coffee" class="place" data-wifi="high" data-sockets="medium" data-skype="low" data-quiet="unknown"
 data-long-stay="high" data-score="95" href="/kansas-city/bluebird-coffee"><div class="card-body">
<h3 class="card-title">Bluebird Coffee &amp; Bakery</h3><p class="card-text">
<i class="fa fa-location-arrow"></i>
1200 Example Blvd
</p></div></a>"""


def test_parse_the_work_spot_directory_and_match_by_name_and_place():
    places = reviews.parse_laptopfriendly(LF_PAGE, "https://laptopfriendly.co/kansas-city")
    assert places == [{"name": "Bluebird Coffee & Bakery", "address": "1200 Example Blvd", "wifi": "high", "sockets": "medium",
                       "quiet": "unknown", "calls": "low", "long_stay": "high", "score": 95,
                       "url": "https://laptopfriendly.co/kansas-city/bluebird-coffee"}]
    places[0].update(lat=39.1227, lon=-94.5106)
    here = {"name": "Bluebird Coffee", "lat": 39.1226, "lon": -94.5105}
    assert reviews.laptopfriendly_match(here, places)["wifi"] == "high"
    assert reviews.laptopfriendly_match({**here, "lat": 39.2}, places) is None           # a branch in another district
    assert reviews.laptopfriendly_match({**here, "name": "Redwing Coffee"}, places) is None
    no_position = [{k: v for k, v in places[0].items() if k not in ("lat", "lon")}]
    assert reviews.laptopfriendly_match(here, no_position) is None                       # it cannot say which branch


def test_one_directory_entry_goes_to_the_nearest_venue_only(monkeypatch):
    place = {"name": "Bluebird Coffee", "address": "1200 Example Blvd", "wifi": "high", "sockets": "high", "quiet": "unknown",
             "calls": "unknown", "long_stay": "unknown", "score": 95, "url": "https://laptopfriendly.co/x/bluebird",
             "lat": 39.1227, "lon": -94.5106}
    monkeypatch.setattr(reviews, "laptopfriendly", lambda *a, **k: [place])
    near = {"id": "near", "name": "Bluebird Coffee", "kind": "cafe", "lat": 39.1226, "lon": -94.5105, "tags": {}}
    far = {**near, "id": "far", "lat": 39.1240}                                           # 150 m away, the same chain
    got = evidence.testimony_all({"near": near, "far": far}, "x", "MO")
    assert got["near"]["laptopfriendly"]["wifi"] == "high" and got["far"]["laptopfriendly"] is None
    assert evidence.testimony_all({"near": near, "far": far}, "x", "MO") == got            # the kept file gives the same answer


# ---------------------------------------------------------------- model

def _ev(kind="cafe", **parts):
    return {"venue": {"id": f"test-{kind}", "name": "Test", "kind": kind, "tags": parts.pop("tags", {})}, **parts}


FIBER_BLOCK = {"fiber_share": 1.0, "cable_share": 1.0, "providers": {"fiber": [{}], "cable": [{}]}, "fiber_providers": ["A"],
               "cable_providers": ["B"], "block": "1", "vintage": "December 2025"}


def _rf(cls, dist=5.0, boxes=1, near=5, hints=None):
    return {"radius_m": 25.0, "boxes_at": boxes, "boxes_near": near, "boxes_surveyed": 40, "classes_at": {cls: boxes},
            "vendors_at": {"V": boxes}, "top_vendor": "V", "top_vendor_boxes": boxes, "isp_hints_at": hints or {}, "cellular_at": 0,
            "nearest": [{"dist_m": dist, "cls": cls, "vendor": "V", "inferred": False, "bands": ["5"], "names": 1}]}


def test_a_venue_in_doubt_ranks_lower_and_the_evidence_says_why():
    ev = _ev("cafe", fcc=FIBER_BLOCK, rf=_rf("managed"))
    sure = model.forecast(ev, n=1500)
    doubt = model.forecast({**ev, "listing": {"level": "replaced", "other": "Thou Mayest"}}, n=1500)
    assert sure["p_open"] == 1.0 and doubt["p_open"] == model.PRIORS["open"]["replaced"]
    assert doubt["p_good"] == pytest.approx(sure["p_good"] * doubt["p_open"], abs=0.002)
    assert doubt["down"] == sure["down"]                                          # the speed forecast is the same
    lines = evidence.describe({**ev, "listing": {"level": "replaced", "other": "Thou Mayest"}})
    assert lines[0][0] == "list" and "Thou Mayest" in lines[0][1]
    assert all(lane != "list" for lane, _ in evidence.describe(ev))


def test_plain_recommendations_have_a_cap():
    ev = _ev("cafe", fcc=FIBER_BLOCK, rf=_rf("managed"))
    at_cap = model.testimony_counts({**ev, "testimony": {"weights": {"work_rec": model.PRIORS["rec_cap"]}}}, {"testimony"})
    many = model.testimony_counts({**ev, "testimony": {"weights": {"work_rec": 20.0}}}, {"testimony"})
    assert many == at_cap and at_cap[0] > 0


def test_fiber_share_from_the_upload_ratio():
    assert model.fiber_share_from_ratio(0.07) == pytest.approx(0.0, abs=0.01)
    assert model.fiber_share_from_ratio(0.83) > 0.97
    values = [model.fiber_share_from_ratio(r / 100) for r in range(5, 100, 5)]
    assert values == sorted(values)


def test_forecast_is_deterministic_and_ignores_measurements():
    ev = _ev(fcc=FIBER_BLOCK, rf=_rf("managed"))
    one = model.forecast(ev, drivers=True, n=600)
    two = model.forecast({**ev, "measurements": [{"down_mbps": 1.0}], "measured": {"down": 1.0}}, drivers=True, n=600)
    assert one == two
    assert 0.0 < one["p_good"] < 1.0 and one["down"]["p10"] <= one["down"]["p50"] <= one["down"]["p90"]


def test_better_hardware_and_a_contract_raise_the_forecast():
    weak = model.forecast(_ev(fcc=FIBER_BLOCK, rf=_rf("consumer")), n=1500)
    strong = model.forecast(_ev(fcc=FIBER_BLOCK, rf=_rf("enterprise", boxes=4)), n=1500)
    assert strong["down"]["p50"] > weak["down"]["p50"] and strong["p_good"] > weak["p_good"]
    library = _ev("library", rf=_rf("enterprise", boxes=6))
    contract = {"best": {"down_mbps": 10000.0, "up_mbps": 10000.0, "year": 2026, "product": "Fiber"}, "entity": "Branch"}
    with_line = model.forecast({**library, "erate": contract}, n=1500)
    assert with_line["tech"]["fiber"] == 1.0 and "erate" in with_line["lanes"]
    assert with_line["up"]["p50"] >= model.forecast(library, n=1500)["up"]["p50"]


def test_no_fiber_in_the_block_moves_the_line_guess():
    no_fiber = {**FIBER_BLOCK, "fiber_share": 0.0, "providers": {"cable": [{}]}}
    assert model.tech_weights(_ev(fcc=no_fiber), {"fcc"})["fiber"] < 0.1
    assert model.tech_weights(_ev(fcc=FIBER_BLOCK), {"fcc"})["fiber"] > 0.4
    tile = {"fixed": {"tile": {"tests": 300, "up_down_ratio": 0.08, "down_mbps": 300.0, "up_mbps": 24.0}}}
    mostly_cable = model.tech_weights(_ev(fcc=FIBER_BLOCK, ookla=tile), {"fcc", "ookla"})
    assert mostly_cable["cable"] > 3 * mostly_cable["fiber"]
    one_gateway = model.tech_weights(_ev(fcc=FIBER_BLOCK, rf=_rf("isp_gateway", boxes=1, hints={"fwa": 1})), {"fcc", "rf"})
    among_many = model.tech_weights(_ev(fcc=FIBER_BLOCK, rf=_rf("isp_gateway", boxes=8, hints={"fwa": 1})), {"fcc", "rf"})
    assert one_gateway["fwa"] > among_many["fwa"] > model.tech_weights(_ev(fcc=FIBER_BLOCK), {"fcc"})["fwa"]


def test_testimony_moves_trouble_and_existence():
    base = _ev(fcc=FIBER_BLOCK, rf=_rf("mesh"))
    plain = model.forecast(base, n=1500)
    praised = model.forecast({**base, "testimony": {"weights": {"wifi_pos": 3.0}}}, n=1500)
    blamed = model.forecast({**base, "testimony": {"weights": {"wifi_neg": 3.0}}}, n=1500)
    assert praised["p_trouble"] < plain["p_trouble"] < blamed["p_trouble"]
    assert praised["p_good"] > plain["p_good"] > blamed["p_good"]
    none = model.forecast({**base, "testimony": {"weights": {"no_wifi": 2.0}}}, n=600)
    assert none["p_wifi"] < 0.15 and none["p_good"] < 0.15
    tagged_no = model.forecast(_ev(tags={"internet_access": "no"}), n=600)
    tagged_yes = model.forecast(_ev("bookstore", tags={"internet_access": "wlan"}), n=600)
    assert tagged_no["p_wifi"] <= 0.03 and tagged_yes["p_wifi"] >= 0.97
    rated = model.forecast({**base, "testimony": {"weights": {}, "laptopfriendly": {"wifi": "low"}}}, n=1500)
    assert rated["p_trouble"] > plain["p_trouble"]


def test_a_library_that_is_not_public_can_have_no_wifi_for_a_visitor():
    office = {"venue": {"id": "x", "name": "District Office Library", "kind": "library", "tags": {}}}
    public = {"venue": {"id": "y", "name": "Springfield Public Library", "kind": "library", "tags": {}}}
    filed = {**office, "erate": {"entity": "District Branch", "lines": []}}
    assert model.p_wifi_exists(office, set()) == pytest.approx(0.65)
    assert model.p_wifi_exists(public, set()) == pytest.approx(0.99) == model.p_wifi_exists(filed, set())
    assert model.tech_weights(public, set())["fiber"] > model.tech_weights(_ev("cafe"), set())["fiber"]


def test_drivers_name_each_source_and_confidence_grows_with_evidence():
    ev = _ev(fcc=FIBER_BLOCK, rf=_rf("enterprise", boxes=3), testimony={"weights": {"wifi_pos": 2.0}})
    fc = model.forecast(ev, drivers=True, n=800)
    assert {d["lane"] for d in fc["drivers"]} == {"fcc", "rf", "testimony"} == set(fc["lanes"])
    assert model.confidence(_ev()) == 0.0
    assert model.confidence(ev) > model.confidence(_ev(fcc=FIBER_BLOCK)) > 0.0
    assert [model.confidence_word(c) for c in (0.1, 0.5, 0.9)] == ["low", "medium", "high"]


def test_atlas_scale_needs_three_measured_probes():
    atlas = {"asns": {"1": {"name": "GOOGLE-FIBER - Google Fiber Inc.", "loss_pct": 2.0, "measured": 5},
                      "2": {"name": "COMCAST-7922", "loss_pct": 9.0, "measured": 1}}}
    assert model.trouble_scale_from_atlas(atlas) == {"fiber": 2.0}
    assert model.trouble_scale_from_atlas(None) == {}


def test_spearman_and_quantile():
    assert model.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0
    assert model.spearman([1, 2, 3, 4], [40, 30, 20, 10]) == -1.0
    assert model.spearman([1, 2], [1, 2]) is None and model.spearman([1, 1, 1], [1, 2, 3]) is None
    assert model.quantile([0.0, 10.0], 0.5) == 5.0 and model.quantile([], 0.5) == 0.0


# ---------------------------------------------------------------- measurement, records, evidence text

def test_parse_the_speed_report_with_the_live_key_names():
    report = {"base_rtt": 63.3, "ul_throughput": 227296416, "dl_throughput": 512000000, "ul_responsiveness": 779.5,
              "dl_responsiveness": 1200.0, "ul_bytes_transferred": 148504574, "interface_name": "en0"}
    assert measure.parse_speed(report) == {"down_mbps": 512.0, "up_mbps": 227.3, "rtt_ms": 63.3, "rpm": 780, "data_mb": 149}
    assert measure.parse_speed({}) == {}


def test_parse_the_wifi_link_without_the_network_name():
    profile = {"SPAirPortDataType": [{"spairport_airport_interfaces": [
        {"_name": "awdl0", "spairport_current_network_information": {"spairport_network_type": "station"}},
        {"_name": "en0", "spairport_current_network_information": {
            "_name": "<redacted>", "spairport_network_channel": "149 (5GHz, 80MHz)", "spairport_network_phymode": "802.11ax",
            "spairport_network_rate": 229, "spairport_network_mcs": 8, "spairport_signal_noise": "-49 dBm / -87 dBm"}}]}]}
    assert measure.parse_link(profile) == {"phy": "802.11ax", "rate_mbps": 229, "mcs": 8, "channel": 149, "band_ghz": 5.0,
                                           "width_mhz": 80, "rssi_dbm": -49, "noise_dbm": -87}
    assert measure.parse_link({}) == {}


def test_measurement_log_and_summary():
    assert measure.load() == [] and measure.summary([]) == {}
    paths.state_dir().mkdir(parents=True, exist_ok=True)
    for down in (40.0, 80.0, 60.0):
        measure.append({"at": "2026-12-11T10:00:00", "venue": "v1", "down_mbps": down, "up_mbps": 10.0})
    measure.append({"at": "2026-12-11T11:00:00", "venue": "v2", "skipped": "hotspot"})
    got = measure.summary(measure.load())
    assert got == {"v1": {"n": 3, "down": 60.0, "up": 10.0, "worst_down": 40.0, "last": "2026-12-11T10:00:00"}}


def test_an_offline_measurement_runs_no_tool():
    assert measure.measure("v1") == {"at": measure.measure("v1")["at"], "venue": "v1", "skipped": "offline"}


def test_domain_and_hosting_rules():
    assert whois.domain_of("https://www.Example-Cafe.com/menu") == "example-cafe.com"
    assert whois.domain_of("example.org") == "example.org" and whois.domain_of("") is None
    assert whois.is_hosting("SQUARESPACE - Squarespace, Inc.") and not whois.is_hosting("MORENET - University of Missouri")
    assert whois.leak("example.org") is None                     # offline: no answer, and no cache file
    assert model.provider_tech("GOOGLE-FIBER - Google Fiber Inc.") == "fiber" and model.provider_tech("Nobody") is None


def test_describe_gives_one_line_for_each_source_with_its_date():
    ev = _ev("library", fcc=FIBER_BLOCK, rf=_rf("enterprise", boxes=6),
             erate={"best": {"down_mbps": 10000.0, "up_mbps": 10000.0, "year": 2026, "product": "Fiber"}, "entity": "Central"},
             leak=[{"via": "SPF record", "holder": "MORENET", "asn": 2572, "ip": "192.0.2.1"}],
             ookla={"covered": True, "fixed": {"tile": {"down_mbps": 457.3, "up_mbps": 325.2, "latency_ms": 7.8, "tests": 337,
                                                        "up_down_ratio": 0.71}, "quarters": ["2026 Q3"]}},
             testimony={"mentions": 2, "weights": {"wifi_pos": 1.5}, "laptopfriendly": None}, tags={"internet_access": "wlan"})
    lines = dict(evidence.describe(ev))
    assert set(lines) == {"erate", "leak", "rf", "fcc", "ookla", "testimony", "osm"}
    assert "10 Gbps" in lines["erate"] and "2026" in lines["erate"] and "December 2025" in lines["fcc"]
    assert "192.0.2.1" not in json.dumps(lines)                  # the report names the network, not the address


# ---------------------------------------------------------------- open status (the place search)

HERE = {"id": "quay", "name": "Quay Coffee", "kind": "cafe", "lat": 39.1, "lon": -94.58, "address": "412 Delaware St Ste B"}


def _place(name, lat=39.1, lon=-94.58, number="412", street="Delaware St"):
    return {"name": name, "number": number, "street": street, "city": "Kansas City", "lat": lat, "lon": lon, "cat": "Cafe"}


def test_the_place_search_answer_gives_one_of_four_statuses():
    assert places.classify(HERE, [_place("Quay Coffee")])["status"] == "open"
    assert places.classify(HERE, [_place("Quay Coffee Roasters", lat=39.1009, number="500")])["status"] == "open"   # 100 m away
    renamed = places.classify(HERE, [_place("Thou Mayest")])
    assert renamed["status"] == "renamed" and renamed["other"] == "Thou Mayest"
    moved = places.classify(HERE, [_place("Quay Coffee", lat=39.14, number="1201", street="Main St")])
    assert moved["status"] == "moved" and moved["address"] == "1201 Main St" and moved["dist_m"] > 4000
    assert places.classify(HERE, [])["status"] == "absent"
    # A different cafe 80 m away at a different street number is a neighbor. It is not the next tenant.
    assert places.classify(HERE, [_place("Redwing Cafe", lat=39.1007, number="420")])["status"] == "absent"
    # The venue's own name near the address counts before a different name in the same answer.
    assert places.classify(HERE, [_place("Thou Mayest"), _place("Quay Coffee", lat=39.1002)])["status"] == "open"
    # A second name for one venue: the two names share a word that is not generic.
    assert places.classify({**HERE, "name": "Take Care by OLEO"}, [_place("Oleo Coffee")])["status"] == "open"
    assert places.status_of(HERE, None) is None and places.status_of(HERE, {"at": "x"}) is None


def test_the_second_question_uses_the_words_of_the_name_that_are_not_generic():
    assert places.short_name("Thou Mayest - Nelson Atkins") == "Thou Mayest"
    assert places.short_name("Messenger Coffee Co. + Ibis Bakery") == "Messenger Coffee Co."
    assert places.core_name("Messenger Coffee Co. + Ibis Bakery") == "Messenger"
    assert places.core_name("Blip Coffee Roasters") == "Blip" and places.core_name("PT's Coffee Roasting Company") == "PT's"
    assert places.core_name("Kansas City Public Library: Plaza Branch") == ""        # only generic words: no second question


def test_two_records_at_one_position_can_have_one_name_in_different_words():
    assert venues.name_within("Grand Coffee + Smoothies - Crown Center", "Grand Coffee Company")
    assert venues.name_within("Chez Elle", "Chezelle Creperie")
    assert venues.name_within("Hotel Kansas City", "Hotel Kansas City - The Unbound Collection by Hyatt")
    assert venues.name_within("I H Ruiz Branch Kansas City Public Library", "Kansas City Public Library")
    assert not venues.name_within("21c Museum Hotel Kansas City", "Hotel Savoy Kansas City, Tapestry Collection by Hilton")
    assert not venues.name_within("Quay Coffee", "Thou Mayest")
    library = {**HERE, "name": "Kansas City Public Library: Plaza Branch", "kind": "library"}
    assert places.classify(library, [_place("The Kansas City Public Library")])["status"] == "open"
    # With no help from the position, one shared word is not one name, and a place in a different state is not this venue.
    assert venues.name_elsewhere("Kaldi's Coffee", "Kaldis Coffee Roasting Co") and not venues.name_elsewhere("Black Coffee Shop", "Black Dog Coffeehouse")
    assert places.classify(HERE, [_place("Black Quay Coffeehouse", lat=39.14, number="9")])["status"] == "absent"
    assert places.classify(HERE, [_place("Quay Coffee", lat=49.1, number="9")])["status"] == "absent"
    # The venue's name and street address 1 km away: one venue, and one source has its position wrong.
    assert places.classify(HERE, [_place("Quay Coffee", lat=39.109)])["status"] == "open"


def test_an_offline_place_search_builds_and_runs_nothing(monkeypatch):
    def no_process(*a, **k):
        raise AssertionError("no process when the network is off")
    monkeypatch.setattr(places.subprocess, "run", no_process)
    assert places.run_helper([{"id": "x", "q": "y", "lat": 1.0, "lon": 2.0}]) is None
    assert places.check([HERE]) is None and places.load() == {}
    assert places.check([]) == {}                                # nothing is due: the store, with no request


def test_check_asks_for_venues_that_are_due_and_keeps_the_places(monkeypatch):
    asked = []

    def answers(queries):
        asked.append([(q["q"], q["inside"]) for q in queries])
        return {q["id"]: ([_place("Thou Mayest")] if q["q"] == "Quay Coffee" else []) for q in queries}

    long_name = {**HERE, "id": "long", "name": "Bluebird Coffee - River Market"}
    monkeypatch.delenv("WIFI_SCOUT_OFFLINE")
    monkeypatch.setattr(places, "helper", lambda: "not a real program")
    monkeypatch.setattr(places, "run_helper", answers)
    store = places.check([HERE, long_name])
    assert asked == [[("Quay Coffee", True), ("Bluebird Coffee - River Market", True)],           # near the venue only
                     [("Quay", True), ("Bluebird", True)],                                        # not open: the other words
                     [("Bluebird", False)]]                                                       # absent: the full region
    assert places.status_of(HERE, store["quay"])["status"] == "renamed"
    assert places.status_of(long_name, store["long"])["status"] == "absent"
    assert places.check([HERE, long_name]) == store and len(asked) == 3                           # new answers: no request
    places.check([HERE], refresh=True)
    assert len(asked) == 5
    assert places.counts([HERE, long_name, {**HERE, "id": "new"}], store) == {
        "open": 0, "renamed": 1, "moved": 0, "absent": 1, "none": 1}
    monkeypatch.setattr(places, "run_helper", lambda queries: None)                               # the program fails
    assert places.check([{**HERE, "id": "new"}]) is None and "new" not in places.load()


def test_the_place_search_moves_the_open_factor():
    ev = _ev("cafe", fcc=FIBER_BLOCK, rf=_rf("managed"))
    doubt = {"level": "replaced", "other": "Thou Mayest"}
    prior = model.PRIORS["maps_open"]
    one, two = ({**ev, "venue": {**ev["venue"], **srcs}} for srcs in ({"osm": "node/1"}, {"osm": "node/1", "overture": "o1"}))
    assert model.p_open({**one, "maps": {"status": "open"}}) == prior["open"][0]
    # The two list sources and the search have the venue: three sources agree. A venue that the user added counts so too.
    assert model.p_open({**two, "maps": {"status": "open"}}) == model.PRIORS["maps_agree"] > prior["open"][0]
    assert model.p_open({**ev, "venue": {**ev["venue"], "osm": "", "overture": ""}, "maps": {"status": "open"}}) == model.PRIORS["maps_agree"]
    assert model.p_open({**two, "maps": {"status": "absent"}}) == prior["absent"][0]
    assert model.p_open({**ev, "maps": {"status": "open"}, "listing": doubt}) == prior["open"][1]
    assert model.p_open({**ev, "maps": {"status": "renamed"}, "listing": doubt}) == prior["renamed"][1]
    assert model.p_open({**ev, "maps": {"status": "moved"}}) == prior["moved"][0]
    assert model.p_open({**ev, "maps": {"status": "absent"}}) == prior["absent"][0]
    # The search has the two names at the address. It cannot say which one is open, so the venue list decides.
    both = {**ev, "maps": {"status": "open"}, "listing": {**doubt, "other_status": "open"}}
    assert model.p_open(both) == model.PRIORS["open"]["replaced"]
    assert model.p_open({**ev, "maps": None}) == 1.0
    order = [model.forecast({**ev, "maps": {"status": s}}, n=800)["p_good"] for s in ("open", "absent", "moved", "renamed")]
    assert order == sorted(order, reverse=True) and order[0] > 2 * order[1] * 0.9


def test_open_evidence_joins_the_list_doubt_with_the_answer_for_the_other_name():
    old = _listed("Quay Coffee", overture="o1", address="412 Delaware St Ste B")
    new = _listed("Thou Mayest", osm="node/2", overture="o2")
    paths.write_json(places.store_path(), {"Quay Coffee": {"at": "2026-12-11T10:00:00Z", "items": [_place("Quay Coffee")]},
                                           "Thou Mayest": {"at": "2026-12-11T10:00:00Z", "items": [_place("Thou Mayest")]}})
    doubts, store = evidence.open_evidence({"Quay Coffee": old, "Thou Mayest": new})
    assert doubts["Quay Coffee"]["other_status"] == "open"
    ev = evidence.bundle(old, None, doubts, store)
    assert ev["maps"]["status"] == "open" and model.p_open(ev) == model.PRIORS["open"]["replaced"]
    lines = [text for lane, text in evidence.describe(ev) if lane == "maps"]
    assert len(lines) == 2 and "2026-12-11" in lines[0] and "cannot say" in lines[1]
    assert evidence.bundle(new, None, doubts, store)["maps"]["name"] == "Thou Mayest"
    assert evidence.bundle(new)["maps"] is None


# ---------------------------------------------------------------- command line

def test_commands_on_an_empty_state(capsys):
    assert cli.main(["config"]) == 0
    assert json.loads(capsys.readouterr().out.split("State directory")[0])["need"] == {"down": 25, "up": 5}
    assert cli.main(["rank"]) == 1 and "No scanned venues" in capsys.readouterr().out
    assert cli.main(["show", "nothing"]) == 1 and "No venue matches" in capsys.readouterr().out
    assert cli.main(["validate"]) == 0 and "No measurement yet" in capsys.readouterr().out
    assert cli.main(["sources"]) == 0 and "NOT PULLED" in capsys.readouterr().out


def test_rank_and_show_from_stored_evidence(capsys):
    merged, _ = venues.merge({}, venues.parse_overpass(OVERPASS))
    venues.save(merged)
    for v in merged.values():
        paths.write_json(evidence.path(v["id"]), {"venue_id": v["id"], "at": "2026-12-11T10:00:00", "fcc": FIBER_BLOCK,
                                                  "rf": _rf("enterprise" if v["kind"] == "library" else "consumer", boxes=3)})
    assert cli.main(["rank", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [r["kind"] for r in rows] == ["library", "cafe"] and rows[0]["p_good"] > rows[1]["p_good"]
    assert rows[1]["km"] == pytest.approx(6.5, abs=0.2)           # from the home point of the fixture, on this computer only
    assert cli.main(["show", "bluebird"]) == 0
    out = capsys.readouterr().out
    assert "Chance of a good session" in out and "[osm] OpenStreetMap: internet_access=wlan" in out
    assert cli.main(["measure", "bluebird"]) == 0 and "offline" in capsys.readouterr().out


def test_status_command_reads_the_store_and_the_ranking_marks_a_closed_venue(capsys):
    merged, _ = venues.merge({}, venues.parse_overpass(OVERPASS))
    venues.save(merged)
    cafe = next(v for v in merged.values() if v["kind"] == "cafe")
    library = next(v for v in merged.values() if v["kind"] == "library")
    for v in merged.values():
        paths.write_json(evidence.path(v["id"]), {"venue_id": v["id"], "at": "2026-12-11T10:00:00", "fcc": FIBER_BLOCK,
                                                  "rf": _rf("enterprise" if v["kind"] == "library" else "consumer", boxes=3)})
    assert cli.main(["status"]) == 0                             # offline, no store: the command says so
    out = capsys.readouterr().out
    assert "not available now" in out and "not checked 2" in out
    paths.write_json(places.store_path(), {
        cafe["id"]: {"at": paths.iso(), "items": [_place("Redwing Cafe", lat=cafe["lat"], lon=cafe["lon"])]},
        library["id"]: {"at": paths.iso(), "items": [_place(library["name"], lat=library["lat"], lon=library["lon"])]}})
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "open 1, renamed 1, moved 0, absent 0, not checked 0" in out and "at this address now: Redwing Cafe" in out
    assert library["name"] not in out                            # an open venue is shown only with --all
    assert cli.main(["status", "--all"]) == 0 and library["name"] in capsys.readouterr().out
    assert cli.main(["rank"]) == 0
    out = capsys.readouterr().out
    assert out.count("(closed?)") == 2 and "Bluebird Coffee" in out.split("(closed?)")[0].splitlines()[-1]
    assert cli.main(["show", "bluebird"]) == 0
    out = capsys.readouterr().out
    assert "Open under this name: 8% (from the venue list, the place search of Apple Maps and WiGLE)" in out and "[maps] Apple Maps answers this name with a different place" in out
    assert cli.main(["validate"]) == 0 and "2 venues: open 1, renamed 1, moved 0, absent 0" in capsys.readouterr().out
    assert cli.main(["sources"]) == 0 and "open 1, renamed 1, moved 0, absent 0, not checked 0" in capsys.readouterr().out


def test_a_closed_record_from_the_user_goes_before_the_place_sources(capsys):
    merged, _ = venues.merge({}, venues.parse_overpass(OVERPASS))
    venues.save(merged)
    library = next(v for v in merged.values() if v["kind"] == "library")
    for v in merged.values():
        paths.write_json(evidence.path(v["id"]), {"venue_id": v["id"], "at": "2026-12-11T10:00:00", "fcc": FIBER_BLOCK,
                                                  "rf": _rf("enterprise", boxes=3)})
    # The place search has the library under its name: without a record, it is open.
    paths.write_json(places.store_path(), {
        library["id"]: {"at": paths.iso(), "items": [_place(library["name"], lat=library["lat"], lon=library["lon"])]}})
    before = evidence.bundle(library, None, *evidence.open_evidence(venues.load()))
    assert model.p_open(before) == model.PRIORS["maps_open"]["open"][0]
    assert cli.main(["status", "--closed", "a news page"]) == 1                      # the record needs one venue
    assert cli.main(["status", library["id"], "--closed", "a news page, February 2024"]) == 0
    assert "recorded as closed (a news page, February 2024)" in capsys.readouterr().out
    stored = venues.load()[library["id"]]
    assert stored["closed"]["how"] == "a news page, February 2024"
    ev = evidence.bundle(stored, None, *evidence.open_evidence(venues.load()))
    assert model.p_open(ev) == model.PRIORS["closed_record"] < 0.05
    assert evidence.describe(ev)[0] == ("you", f"Recorded as closed on {paths.iso()[:10]}: a news page, February 2024")
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "Recorded as closed by you: 1." in out and "a news page, February 2024" in out
    assert cli.main(["rank"]) == 0
    out = capsys.readouterr().out
    assert out.count("(closed)") == 1 and library["name"] in out.strip().splitlines()[-1]   # last in the ranking
    assert "(closed?)" not in out
    assert cli.main(["show", library["id"]]) == 0 and "you recorded it as closed" in capsys.readouterr().out
    assert cli.main(["validate"]) == 0                           # the search still has the venue: an old answer
    assert "recorded as closed, with an answer from the search: 1. The search says: open 1, renamed 0" in capsys.readouterr().out
    # A later `discover` finds the place again and keeps the record.
    again, new = venues.merge(venues.load(), venues.parse_overpass(OVERPASS))
    assert new == 0 and again[library["id"]]["closed"]["how"] == "a news page, February 2024"
    assert cli.main(["status", library["id"], "--not-closed"]) == 0
    assert "closed" not in venues.load()[library["id"]]
    assert venues.set_closed("no-such-venue", "x") is None


# ---------------------------------------------------------------- WiGLE (network names)

CAFE = {"id": "msgr", "name": "Messenger Coffee Co. + Ibis Bakery", "kind": "cafe", "lat": 39.1, "lon": -94.58}


def _net(ssid, netid="80:2a:a8:00:00:10", channel=36, last="2026-11-21T01:00:00.000Z", enc="wpa2", lat=39.1, lon=-94.58):
    return {"netid": netid, "ssid": ssid, "channel": channel, "encryption": enc, "lastupdt": last, "trilat": lat, "trilong": lon}


def test_a_network_name_matches_the_venue_by_word_short_form_or_initials():
    assert wigle.ssid_matches(CAFE["name"], "mssngr-ibis-coffee") and wigle.ssid_matches(CAFE["name"], "Messenger Coffee Guest")
    assert not wigle.ssid_matches(CAFE["name"], "PoS_Network") and not wigle.ssid_matches(CAFE["name"], None)
    assert wigle.ssid_matches("Kansas City Public Library - Westport Branch", "KCPL-Public")
    assert wigle.ssid_matches("Kansas City Public Library - Westport Branch", "Library WiFi")
    assert wigle.ssid_matches("Broadway Cafe", "BroadwayCafe-Guest")
    assert not wigle.ssid_matches("Broadway Cafe", "Broadway Dental")           # a street name alone names no venue
    assert not wigle.ssid_matches("Plaza Coffee", "PlazaDental")
    assert wigle.ssid_matches("Hi Hat Coffee", "HiHat_5G")


def test_wigle_answer_counts_the_venues_own_access_points():
    data = {"totalResults": 493, "results": [
        _net("mssngr-ibis-coffee"), _net("mssngr-ibis-coffee", netid="82:2a:a8:00:00:10", channel=6),     # one box, two names
        _net("Messenger Coffee Guest", netid="80:2a:a8:00:00:40", channel=149, enc="none", last="2026-12-10T01:00:00.000Z"),
        _net("PoS_Network", netid="80:2a:a8:00:00:90"), _net("Messenger Coffee Guest", netid="3c:5a:37:00:00:01"),  # a phone
        _net("messenger-other-town", netid="80:2a:a8:00:00:70", lat=39.2)]}
    got = wigle.parse(data, CAFE)
    assert got["boxes"] == 2 and got["classes"] == {"managed": 2} and got["vendors"] == {"Ubiquiti Inc": 2}
    assert got["bands"] == ["2.4", "5"] and got["last_seen"] == "2026-12-10" and got["open_network"] is True
    assert got["ssids"] == ["Messenger Coffee Guest", "mssngr-ibis-coffee"] and got["total"] == 493 and got["seen"] == 6
    assert wigle.parse({"results": [_net("PoS_Network")]}, CAFE)["boxes"] == 0


def test_wigle_asks_one_time_stops_at_the_quota_and_makes_no_query_offline(monkeypatch):
    monkeypatch.setenv("WIGLE_API_NAME", "name")
    monkeypatch.setenv("WIGLE_API_TOKEN", "token")
    assert wigle.credentials() == ("name", "token")
    assert wigle.fetch(CAFE) == (None, "offline")
    asked = []

    def fake(v):
        asked.append(v["id"])
        return (None, "quota") if len(asked) == 3 else (wigle.parse({"results": [_net("mssngr-ibis-coffee")]}, v), "")
    monkeypatch.setattr(wigle, "fetch", fake)
    many = [{**CAFE, "id": f"v{i}"} for i in range(5)]
    assert wigle.refresh(many, limit=5) == (2, "quota") and asked == ["v0", "v1", "v2"]
    assert sorted(wigle.load()) == ["v0", "v1"]
    assert wigle.refresh(many, limit=1) == (1, "") and asked[-1] == "v2"          # the answers on file are not asked again
    assert wigle.recent(wigle.load()["v0"]) and not wigle.recent({"boxes": 1, "last_seen": "2023-01-01"})
    # A change to the name rules: the rows on file make the answer again, with no query.
    paths.write_json(wigle.raw_path("v4"), {"at": "2026-12-11T10:00:00Z", "results": [_net("Messenger Coffee Guest")]})
    assert wigle.rebuild({v["id"]: v for v in many}) == 1 and wigle.load()["v4"]["boxes"] == 1


def test_named_access_points_go_before_the_guess_from_position():
    ev = _ev("cafe", fcc=FIBER_BLOCK, rf=_rf("consumer"))
    named = {"boxes": 3, "classes": {"enterprise": 3}, "vendors": {"Ruckus Wireless": 3}, "bands": ["5"], "ssids": ["x"],
             "last_seen": "2026-11-21", "recent": True}
    with_names = {**ev, "wigle": named}
    assert "wigle" in model.lanes_present(with_names) and "wigle" not in model.lanes_present({**ev, "wigle": {"boxes": 0}})
    use = model.lanes_present(with_names)
    assert model.class_weights(with_names, use)["enterprise"] > 0.85 > model.class_weights(ev, model.lanes_present(ev))["enterprise"]
    assert model.class_weights(with_names, use - {"wigle"}) == model.class_weights(ev, model.lanes_present(ev))
    assert model.access_points(with_names, use) >= 3 and model.p_wifi_exists(with_names, use) >= 0.97
    assert model.confidence(with_names) > model.confidence(ev)
    assert model.forecast(with_names, n=800)["p_good"] > model.forecast(ev, n=800)["p_good"]
    # The venue's network was on the air this year: the venue operates, whatever the place search says.
    assert model.p_open({**with_names, "maps": {"status": "absent"}}) == model.PRIORS["wigle_recent"]
    assert model.p_open({**with_names, "wigle": {**named, "recent": False}, "maps": {"status": "absent"}}) < 0.5
    assert model.p_open({**with_names, "venue": {**ev["venue"], "closed": {"at": "2026-12-11", "how": "x"}}}) < 0.05
    lines = dict(evidence.describe(with_names))
    assert "3 access points carry the venue's network name" in lines["wigle"] and "Ruckus Wireless x3" in lines["wigle"]


# ---------------------------------------------------------------- the automatic measurement

GW = {"ip": "10.0.0.1", "mac": "aa:bb:cc:1:2:3", "interface": "en0", "hotspot": False, "tunnel": False}


def _measured(down=120.0, **more):
    def run(venue_id, spare_cellular=False):
        rec = {"at": paths.iso(), "venue": venue_id, "link": {"channel": 36}, "captive": False,
               "router": {"vendor": "Ubiquiti Inc"}, "line": {"provider": "Google Fiber"}, "spare": spare_cellular, **more}
        if down is not None and "skipped" not in more:
            rec.update(down_mbps=down, up_mbps=30.0)
        return rec
    return run


def test_the_job_measures_a_new_network_one_time_and_asks_for_its_venue_one_time():
    st, asked = auto.load(), []
    key = auto.net_key(GW["mac"])
    assert key == auto.net_key("AA:BB:CC:01:02:03") and len(key) == 10
    note = lambda k, rec, net: asked.append(k)     # noqa: E731
    quiet = lambda text: None                        # noqa: E731
    assert auto.step(st, {}, _measured(), note, quiet) == "no-network"
    assert auto.step(st, {**GW, "hotspot": True}, _measured(), note, quiet) == "hotspot"
    assert auto.step(st, {**GW, "tunnel": True}, _measured(), note, quiet) == "tunnel"
    assert auto.step(st, GW, _measured(captive=True), note, quiet) == "login-page"
    assert auto.step(st, GW, _measured(link={}), note, quiet) == "not-wifi"
    assert st["nets"] == {} and measure.load() == [] and asked == []                 # no state from a run that cannot measure
    assert auto.step(st, GW, _measured(), note, quiet) == "measured"
    rec = measure.load()[0]
    assert rec["net"] == key and rec["venue"] == "" and rec["spare"] is True and asked == [key]
    assert st["nets"][key]["speed_at"] and st["nets"][key]["asked"]
    assert auto.step(st, GW, _measured(), note, quiet) == "fresh" and len(measure.load()) == 1
    st["nets"][key]["speed_at"] = "2026-01-01T00:00:00Z"                              # more than a week: measure again
    assert auto.step(st, GW, _measured(), note, quiet) == "measured" and asked == [key]   # and do not ask again
    st["home"].append(key)
    # The home network: one measurement as the baseline, with no question, then none for 30 days.
    assert auto.step(st, GW, _measured(down=300.0), note, quiet) == "measured" and asked == [key]
    assert measure.load()[-1]["venue"] == "home" and measure.summary(measure.load())["home"]["down"] == 300.0
    assert auto.step(st, GW, _measured(), note, quiet) == "home" and len(measure.load()) == 3
    assert "Which venue is this?" in auto.message(key, rec) and key in auto.message(key, rec)


def test_a_mobile_carrier_line_gets_no_speed_test_before_the_network_has_a_venue(capsys):
    assert measure.cellular_line({"provider": "CELLCO - Verizon Wireless"}) and not measure.cellular_line({"provider": "Google Fiber"})
    merged, _ = venues.merge({}, venues.parse_overpass(OVERPASS))
    venues.save(merged)
    cafe = next(v for v in merged.values() if v["kind"] == "cafe")
    st, key = auto.load(), auto.net_key(GW["mac"])
    spared = _measured(skipped="the line is a mobile carrier, so the data can be a phone plan")
    assert auto.step(st, GW, spared, lambda *a: None, lambda t: None) == "measured"
    auto.save(st)
    assert "light_at" in st["nets"][key] and "speed_at" not in st["nets"][key]
    assert cli.main(["auto", "--assign", key, "bluebird"]) == 0 and "1 measurement got the venue" in capsys.readouterr().out
    assert measure.load()[0]["venue"] == cafe["id"]
    st = auto.load()
    assert st["nets"][key]["venue"] == cafe["id"] and "light_at" not in st["nets"][key]
    assert auto.step(st, GW, _measured(), lambda *a: 1 / 0, lambda t: None) == "measured"      # a venue: no question
    assert measure.load()[1]["venue"] == cafe["id"] and measure.load()[1]["spare"] is False
    assert cli.main(["auto", "--list"]) == 0 and "Bluebird Coffee" in capsys.readouterr().out
    assert cli.main(["auto", "--ignore", "abc"]) == 0 and auto.load()["nets"]["abc"]["ignore"] is True
    assert auto.step(auto.load(), {**GW, "mac": "1:1:1:1:1:1"}, _measured(), lambda *a: None, lambda t: None) == "measured"
    assert cli.main(["auto", "--home-mac", "AA:BB:CC:01:02:03"]) == 0 and key in auto.load()["home"]
    assert cli.main(["auto", "--home-mac", "not-a-mac"]) == 1
    assert cli.main(["auto", "--quiet"]) == 0 and auto.run() == "offline"            # the tests are offline: no measurement, no banner
    assert cli.main(["wigle"]) == 1                                                   # no account in the test environment
