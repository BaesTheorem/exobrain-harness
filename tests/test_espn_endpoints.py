"""fantasy/bin/espn-endpoints: the catalog reads ESPN's artifacts and our source
with fixed rules.

Each fixture has the shape of the real input (a Jersey WADL, a minified
script, our own client code), with invented values. The usage cases are the
false matches that the first version of the tool gave on 2026-12-26: a server
of ours with a `/status` route, an HTML pattern with `/players/`, and a route
of a different site with the same last word.
"""

import importlib.machinery
import importlib.util

import pytest
from conftest import REPO

_loader = importlib.machinery.SourceFileLoader("espn_endpoints", str(REPO / "fantasy" / "bin" / "espn-endpoints"))
_spec = importlib.util.spec_from_loader("espn_endpoints", _loader)
assert _spec
ee = importlib.util.module_from_spec(_spec)
_loader.exec_module(ee)

WADL = b"""<?xml version="1.0"?>
<application xmlns="http://wadl.dev.java.net/2009/02">
 <resources base="https://example.invalid/v2/">
  <resource path="/sports/{sport}/leagues/{league}">
   <param name="sport" style="template"/>
   <param name="lang" style="query"/>
   <method name="GET"/>
   <resource path="events/{event}/odds">
    <method name="GET"><request><param name="limit" style="query"/></request></method>
    <method name="DELETE"/>
   </resource>
  </resource>
  <resource path="/graphql"><method name="POST"/></resource>
 </resources>
</application>"""

SCRIPT = (
    'x="games/".concat(e.uri,"/seasons/").concat(t,"/segments/0/leagues/").concat(n,"/communication/topics/").concat(r,"?source=").concat(i);'
    'y="games/".concat(e.uri,"/seasons/").concat(t,"/segments/0/leagues/").concat(n,"/communication/topics");'
    'z="games/".concat(e.uri,"/seasons/").concat(t,"/players/");'
    'q={views:["mTeam","mRoster"],url:"?view=kona_player_info&scoringPeriodId=0"};w=e.mProps+o.mHelper;'
    'f={filterSlotIds:{value:[0]},sortPercOwned:{sortPriority:2,sortAsc:!1},filterType:a.length?{value:a}:null};'
    'g.filterIds={value:[1]};switch(s){case"sortStatId":d[s]={additionalValue:"1"}}'
    'c={typeSort:"sortPercStarted"};const nr=["filterExternalIds","filterProTeamIds","filterPositionIds"];'
    'ui={sortColumn:1,id:"filterStat",filterElem:e,filterStatus:f}'
)

CLIENT = '''
READS = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl"
PUBLIC = "https://site.web.api.espn.com/apis"
ATHLETE = "https://site.web.api.espn.com/apis/common/v3/sports/football/nfl/athletes/{}"

def league_url(self, path: str = "") -> str:
    return (f"{READS}/seasons/{self.season}/segments/0/leagues/"
            f"{self.league_id}{path}")

def season_view(self, view):
    return self._get(f"{READS}/seasons/{self.season}?view={view}")

def feed(api):
    api.league("kona_league_communication", path="/communication/", filt={"topics": {"filterStatus": {"value": 1}}})
    api.public("site/v2/sports/football/nfl/scoreboard", week=1)
    return ATHLETE.format(7)
'''
SERVER = '''
def do_GET(self):
    if self.path.startswith("/status"):
        return self.send(state())
ROW = r'<a href="/players/[^"]*">'
TREND = "https://api.sleeper.app/v1/players/nfl/trending/add"
'''
WORKER = '''
const READS = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl";
const r = await fetch(`${READS}/seasons/${snap.season}/segments/0/leagues/${c.league_id}/communication/topics?view=${V}`);
await espnPost(env, snap, `/communication/topics/${topic}/messages`, { content: chunk });
if (path === "/status") return json({});
'''
WRITER = '''
WRITES = "https://lm-api-writes.fantasy.espn.com/apis/v3/games/ffl"
FALLBACK = "https://fantasy.espn.com/apis/v3/games/ffl"

def _post(self, body, path: str = "/transactions/"):
    for base in (WRITES, FALLBACK):
        url = (f"{base}/seasons/{self.api.season}/segments/0/leagues/"
               f"{self.api.league_id}{path}")
'''
PROPS = '''
CORE = "https://sports.core.api.espn.com/v2/sports/football/leagues/nfl"
odds = get(f"{CORE}/events/{event_id}/competitions/{event_id}/odds?lang=en&region=us")
'''
SRC = {name: ee.resolved(text) for name, text in
       (("client.py", CLIENT), ("server.py", SERVER), ("worker.js", WORKER), ("props.py", PROPS), ("tx.py", WRITER))}
L = "/seasons/{}/segments/0/leagues/{}"
SNAP = {
    "views": ["mTeam", "kona_league_communication", "mStandings"],
    "fantasy": {"filters": ["filterSlotIds"], "filter_words": ["filterStatus", "sortColumn"],
                "paths": {L: [], L + "/communication": [], L + "/communication/topics": ["source"],
                          L + "/communication/topics/{}/messages": [], L + "/status": [], L + "/players": [],
                          L + "/teams": [], L + "/transactions": [], "/seasons/{}": [], "/seasons/{}/players": [],
                          "/": [], "/seasons/{}/segments/0/{}/{}": []}},
    "core": {"v2": [{"method": "GET", "path": "/sports/{sport}/leagues/{league}", "query": []},
                    {"method": "GET", "path": "/sports/{sport}/leagues/{league}/events/{event}/competitions/{competition}/odds", "query": []}],
             "v3": [{"method": "GET", "path": "/sports/{sport}/{league}/events/{event}/competitions/{competition}/odds", "query": []},
                    # v2 and v3 hold some routes with the same path (`/colleges`): the version is part of the match
                    {"method": "GET", "path": "/sports/{sport}/leagues/{league}/events/{event}/competitions/{competition}/odds", "query": []}]},
    "site": [{"route": "{web}/site/v2/sports/football/nfl/scoreboard"}, {"route": "{web}/site/v2/sports/football/nfl/injuries"},
             {"route": "{web}/common/v3/sports/football/nfl/athletes/{athlete}"},
             {"route": "{web}/common/v3/sports/football/nfl/athletes/{athlete}/gamelog"},
             {"route": "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl"},
             {"route": "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}?view=kona_game_state"}],
}


def test_wadl_routes_keep_get_and_post_with_the_query_names_they_take():
    routes = ee.wadl_routes(WADL)
    assert [(r["method"], r["path"]) for r in routes] == [
        ("POST", "/graphql"), ("GET", "/sports/{sport}/leagues/{league}"),
        ("GET", "/sports/{sport}/leagues/{league}/events/{event}/odds")]
    assert routes[1]["query"] == ["lang"]
    assert routes[2]["query"] == ["lang", "limit"]        # the parent's query parameter applies to the child


def test_scripts_give_views_only_from_strings():
    found = ee.read_scripts([SCRIPT])
    assert found["views"] == ["kona_player_info", "mRoster", "mTeam"]     # not mProps, not mHelper


def test_scripts_give_one_path_for_each_route_with_its_query_names():
    paths = ee.read_scripts([SCRIPT])["paths"]
    assert paths == {L + "/communication/topics": [], L + "/communication/topics/{}": ["source"], "/seasons/{}/players": []}


def test_filter_keys_come_from_filter_forms_and_ui_words_stay_out():
    found = ee.read_scripts([SCRIPT])
    assert found["filters"] == ["filterExternalIds", "filterIds", "filterPositionIds", "filterProTeamIds", "filterSlotIds",
                                "filterType", "sortPercOwned", "sortPercStarted", "sortStatId"]
    assert found["filter_words"] == ["filterElem", "filterStat", "filterStatus", "sortColumn"]


def test_a_route_is_used_only_where_our_code_builds_its_url():
    use = ee.usage(SNAP, SRC)
    assert use["paths"] == {
        L: ["client.py"],                                             # league_url, a literal in two parts
        L + "/communication": ["client.py"],                          # league(path="/communication/")
        L + "/communication/topics": ["worker.js"],                   # the full URL in a template string
        L + "/communication/topics/{}/messages": ["worker.js"],       # espnPost(env, snap, `...`)
        L + "/status": [],                                            # our own servers have a /status route
        L + "/players": [],                                           # an HTML pattern and a Sleeper URL
        L + "/teams": [],
        L + "/transactions": ["tx.py"],                               # _post(path="/transactions/")
        "/seasons/{}": ["client.py"],                                 # season_view
        "/seasons/{}/players": [],
        "/": [],                                                      # `for base in (WRITES, FALLBACK)` is not a request
        "/seasons/{}/segments/0/{}/{}": [],                           # the word `leagues` is not an id
    }


def test_core_and_site_routes_match_the_full_url():
    use = ee.usage(SNAP, SRC)
    odds = "v2/sports/{sport}/leagues/{league}/events/{event}/competitions/{competition}/odds"
    assert use["core"] == {odds: ["props.py"]}                  # not the v3 route, not the constant's own URL
    site = {k.split("nfl/")[-1].split("games/")[-1]: v for k, v in use["site"].items()}
    assert site == {"scoreboard": ["client.py"], "injuries": [], "athletes/{athlete}": ["client.py"],
                    "athletes/{athlete}/gamelog": [], "ffl": [], "ffl/seasons/{season}?view=kona_game_state": ["client.py"]}


def test_views_and_filter_keys_are_found_by_name():
    use = ee.usage(SNAP, SRC)
    assert use["views"] == {"mTeam": [], "kona_league_communication": ["client.py"], "mStandings": []}
    # filterStatus is in no filter form in the scripts, but our code sends it, so the catalog holds it.
    assert use["filters"] == {"filterSlotIds": [], "filterStatus": ["client.py"]}


def test_changes_name_what_espn_added_and_removed():
    old = {"views": ["mTeam", "mOld"], "fantasy": {"build": "a-1", "paths": ["/seasons/{}", "/gone"]},
           "usage": {"filters": {"filterIds": []}}, "core": {"v2": [{"path": "/x"}], "v3": []},
           "site": [{"route": "{web}/a", "status": 200}]}
    new = {"views": ["mTeam", "mNew"], "fantasy": {"build": "b-2", "paths": {"/seasons/{}": []}},
           "usage": {"filters": {"filterIds": [], "sortFor": []}}, "core": {"v2": [{"path": "/x"}, {"path": "/y"}], "v3": []},
           "site": [{"route": "{web}/a", "status": 404}]}
    assert ee.changes(old, new) == [
        "fantasy app build a-1 -> b-2", "new views: mNew", "gone views: mOld", "gone fantasy paths: /gone",
        "new filter keys: sortFor", "new core v2 routes: /y", "site route {web}/a: 200 -> 404"]
    assert ee.changes(new, new) == ["no change in views, paths, filter keys, core routes or site statuses"]


class _Api:
    def __init__(self, fresh=False):
        pass

    def _auth(self):
        return {"Cookie": "x"}

    def league_url(self):
        return "https://example.invalid/league"


def test_probe_calls_a_name_real_only_when_the_answer_differs_from_the_base(monkeypatch):
    base = b'{"id": 1, "teams": [{"id": 1}]}'
    later = b'{"id": 12, "teams": [{"id": 1}]}'            # the base document grew while the probe ran
    answers = {"mTeam": b'{"id": 1, "teams": [{"id": 1, "record": {}}]}', "mSettings": b'{"id": 1, "teams": [{"id": 1}], "x": 1}',
               "mDeeper": b'{"id": 1, "teams": [{"id": 1}]}   ', "mBogus": base, "mLate": later}
    calls = []

    def fake_fetch(url, headers=None, timeout=90):
        calls.append(url)
        if "?view=" in url:
            return 200, answers[url.split("=")[1]], 10
        return 200, (base if len(calls) == 1 else later), 10

    monkeypatch.setattr(ee, "Espn", _Api)
    monkeypatch.setattr(ee, "fetch", fake_fetch)
    monkeypatch.setattr(ee.time, "sleep", lambda _s: None)
    out = ee.probe(list(answers))
    assert {v: p["real"] for v, p in out.items()} == {"mTeam": True, "mSettings": True, "mDeeper": True, "mBogus": False, "mLate": False}
    assert out["mTeam"]["team_adds"] == ["record"] and out["mSettings"]["adds"] == ["x"]
    assert all("Cookie" not in str(v) for v in out.values())        # sizes and key names only


def test_route_rx_refuses_a_url_that_is_not_espn():
    with pytest.raises(ValueError):
        ee.route_rx("/seasons/{}")
