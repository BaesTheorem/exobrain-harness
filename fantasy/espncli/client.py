"""Read-only ESPN access shared by the `espn` CLI.

The fantasy league API is the same one `bin/ff` reads, reached with the
session cookies in the gitignored fantasy/espn-credentials.json. The public
NFL API needs no cookies and never gets them.

INVARIANTS:
- Read-only. Every request is a GET. No lineup, claim, trade, or draft pick
  is ever sent from here; writes belong in a separately named tool with its
  own confirmation gate (the draftbot is the only one that exists).
- Credentials come only from the gitignored JSON. Never printed, never
  logged, never sent anywhere but lm-api-reads.fantasy.espn.com.
- Host choice is deliberate: site.api.espn.com answers 403 to non-browser
  clients through Akamai (checked 2026-09-07); site.web.api.espn.com serves
  the same routes and does not.
- Player lookups by id use the kona_playercard view. kona_player_info ignores
  filterIds and returns 400 for it (checked 2026-09-07), and the /players
  path ignores the filter and returns the whole pool.
- Every request asks for gzip and `_decode` reads both forms. ESPN compresses
  only on request: the five-view league read is 12.2 MB plain and 1.6 MB
  gzipped, and the injury report is 8.8 MB plain and 0.36 MB gzipped
  (measured 2026-12-26). A body cut short inside the gzip stream is retried
  the same way as a cut plain body.
"""
from __future__ import annotations

import gzip
import http.client
import json
import os
import re
import socket
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

FANTASY_DIR = Path(__file__).resolve().parent.parent
CREDS = FANTASY_DIR / "espn-credentials.json"
CACHE_DIR = FANTASY_DIR / ".cache"
CACHE_TTL = 24 * 3600

READS = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl"
PUBLIC = "https://site.web.api.espn.com/apis"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")
TZ = ZoneInfo("America/Chicago")

POS = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "D/ST"}
SLOT = {0: "QB", 2: "RB", 4: "WR", 6: "TE", 16: "D/ST", 17: "K",
        20: "BE", 21: "IR", 23: "FLEX"}
SLOT_BY_NAME = {"QB": 0, "RB": 2, "WR": 4, "TE": 6, "K": 17, "DST": 16,
                "D/ST": 16, "FLEX": 23}
BENCH, IR = 20, 21
STARTER_SLOTS = [0, 2, 4, 6, 23, 16, 17]  # display order
INACTIVE = {"OUT", "INJURY_RESERVE", "SUSPENSION", "DOUBTFUL"}
STAT_SEASON, STAT_WEEK = 0, 1
SRC_ACTUAL, SRC_PROJ = 0, 1
MAX_CORRECTIONS = 2000   # a week has tens of corrected lines; the unfiltered pool has more than 11,000 players


class EspnError(SystemExit):
    """A user-facing failure: exit nonzero with the message, no traceback."""


def load_creds() -> dict[str, Any]:
    if not CREDS.exists():
        raise EspnError(
            "No credentials at fantasy/espn-credentials.json. Run `ff refresh` "
            "to pull them from Chrome, or see fantasy/README.md.")
    c = json.loads(CREDS.read_text())
    for k in ("league_id", "season", "espn_s2", "SWID"):
        if not c.get(k):
            raise EspnError(f"Credential file is missing '{k}'. See fantasy/README.md.")
    return c


def web_urls() -> dict[str, str]:
    """Browser links to the team and league pages, built from the credential file.

    The league and team ids are account-specific, so they live in the gitignored
    credential file, not in code. Never raises: a missing or partial file falls
    back to the generic fantasy home, since callers use these as notification
    click targets.
    """
    home = "https://fantasy.espn.com/football/"
    try:
        c = json.loads(CREDS.read_text())
    except (OSError, ValueError):
        return {"team": home, "league": home}
    league, team = c.get("league_id"), c.get("team_id")
    league_url = f"{home}league?leagueId={league}" if league else home
    team_url = f"{home}team?leagueId={league}&teamId={team}" if league and team else league_url
    return {"team": team_url, "league": league_url}


def norm(name: str) -> str:
    """Fold a player name for matching: no accents, punctuation, suffixes, case."""
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9 ]", " ", s.lower())
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", " ", s)
    return " ".join(s.split())


def stat_value(player: dict, season: int, period: int, source: int, split: int) -> float | None:
    """One entry from a player's stats list, matched on all four keys.

    seasonId matters: a D/ST carries a (0, proj, season) row for both 2025
    and 2026, and only the seasonId tells them apart.
    """
    for s in player.get("stats") or []:
        if (s.get("seasonId") == season and s.get("scoringPeriodId") == period
                and s.get("statSourceId") == source and s.get("statSplitTypeId") == split):
            return s.get("appliedTotal")
    return None


def week_stats(player: dict, season: int, week: int) -> dict | None:
    """The stat ids of ESPN's actual entry for one week on a player record:
    {} for an entry with none, which is ESPN's mark for a player who was not
    in the game, and None when the record carries no entry for that week."""
    for s in player.get("stats") or []:
        if (s.get("seasonId") == season and s.get("scoringPeriodId") == week
                and s.get("statSourceId") == SRC_ACTUAL and s.get("statSplitTypeId") == STAT_WEEK):
            return s.get("stats") or {}
    return None


def week_proj(player: dict, season: int, week: int) -> float | None:
    return stat_value(player, season, week, SRC_PROJ, STAT_WEEK)


def week_actual(player: dict, season: int, week: int) -> float | None:
    return stat_value(player, season, week, SRC_ACTUAL, STAT_WEEK)


def season_proj(player: dict, season: int) -> float | None:
    return stat_value(player, season, 0, SRC_PROJ, STAT_SEASON)


def season_actual(player: dict, season: int) -> float | None:
    return stat_value(player, season, 0, SRC_ACTUAL, STAT_SEASON)


def local(ms: int | float | None) -> datetime | None:
    if not ms:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone(TZ)


def team_name(t: dict) -> str:
    n = (t.get("name") or "").strip()
    if n:
        return n
    return f"{t.get('location', '')} {t.get('nickname', '')}".strip() or f"Team {t['id']}"


def initials(member: dict | None) -> str:
    """Owner shown as initials only. League members are other people; their
    names stay out of terminal output, logs, and anything that might be pasted."""
    if not member:
        return "?"
    parts = [member.get("firstName") or "", member.get("lastName") or ""]
    out = "".join(p[0].upper() + "." for p in parts if p)
    return out or (member.get("displayName") or "?")[:1].upper() + "."


def _gunzip(raw: bytes, headers: Any) -> bytes:
    """The body as sent, or unpacked when the response says it is gzip. A
    response with no header object (a test double) is taken as plain."""
    if headers is not None and (headers.get("Content-Encoding") or "").lower() == "gzip":
        return gzip.decompress(raw)
    return raw


def _decode(r: Any) -> Any:
    """The JSON of one response. ESPN compresses only when the request asks,
    so `_get` asks every time and this reads both forms."""
    return json.loads(_gunzip(r.read(), getattr(r, "headers", None)))


class Espn:
    """One league, one season, read-only."""

    def __init__(self, creds: dict[str, Any] | None = None, fresh: bool = False):
        self.creds = creds or load_creds()
        self.season = int(self.creds["season"])
        self.league_id = int(self.creds["league_id"])
        self.fresh = fresh
        self._pro: dict[int, dict] | None = None
        self._index: list[dict] | None = None

    # ---- transport -------------------------------------------------------

    def _get(self, url: str, headers: dict[str, str] | None = None, timeout: int = 60,
             retries: int = 1, net_waits: int = 4) -> Any:
        h = {"User-Agent": UA, "Accept": "application/json", "Accept-Encoding": "gzip"}
        if headers:
            h.update(headers)
        req = urllib.request.Request(url, headers=h, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return _decode(r)
        except (http.client.IncompleteRead, ConnectionResetError, TimeoutError, socket.timeout,
                EOFError, zlib.error, gzip.BadGzipFile) as e:
            # The public injury report is ~9 MB and ESPN's edge sometimes cuts
            # it off mid-body; one retry recovers it (2026-09-07). A gzip
            # stream that stops early raises EOFError or zlib.error instead.
            if retries > 0:
                return self._get(url, headers, timeout, retries - 1, net_waits)
            raise EspnError(f"ESPN cut the response short for {url.split('?')[0]}: {e}") from None
        except urllib.error.HTTPError as e:
            try:
                body = _gunzip(e.read(), e.headers)[:300].decode(errors="replace")
            except (OSError, EOFError, zlib.error):
                body = ""
            if e.code in (401, 403) and "fantasy.espn.com" in url and "lm-api" in url:
                # Rule inventory R163 (2026-10-15): the routines' "run ff refresh
                # once and retry" now happens here, once per process, so a
                # rotated cookie costs one retry instead of a failed run.
                if not Espn._refreshed and self._refresh_cookies():
                    h2 = dict(headers or {})
                    if "Cookie" in h2:
                        h2["Cookie"] = self._auth()["Cookie"]
                    return self._get(url, h2, timeout, retries, net_waits)
                raise EspnError(
                    "ESPN rejected the cookies (auth expired), and one `ff refresh` did not fix it. "
                    "Log into espn.com in Chrome, then run `ff refresh`.") from None
            raise EspnError(f"ESPN HTTP {e.code} for {url.split('?')[0]}: {body}") from None
        except urllib.error.URLError as e:
            # launchd fires a missed interval the instant the Mac wakes, before
            # Wi-Fi has reassociated, so DNS answers "nodename nor servname
            # provided" and the run dies. Observed on roster-watch twice on
            # 2026-09-13 (10:2x and 11:00), which silently skipped two game-day
            # roster checks. A resolve failure is a wake artifact, not an
            # answer, so wait it out; 2+4+8+16 = 30s of backoff, then give up
            # so a genuinely offline machine still exits instead of hanging.
            if net_waits > 0 and isinstance(e.reason, socket.gaierror):
                time.sleep(2 ** (5 - net_waits))
                return self._get(url, headers, timeout, retries, net_waits - 1)
            raise EspnError(f"Network error reaching ESPN: {e.reason}") from None

    _refreshed = False

    def _refresh_cookies(self) -> bool:
        """Run `ff refresh` once (it re-reads the ESPN cookies from Chrome) and
        reload the credential file. True when the cookies changed."""
        Espn._refreshed = True
        before = (self.creds.get("espn_s2"), self.creds.get("SWID"))
        try:
            import subprocess  # noqa: PLC0415

            subprocess.run([sys.executable, str(FANTASY_DIR / "bin" / "ff"), "refresh"], capture_output=True, timeout=120, check=False)
            self.creds = load_creds()
        except Exception:  # noqa: BLE001 - the caller raises the auth error instead
            return False
        return (self.creds.get("espn_s2"), self.creds.get("SWID")) != before

    def _auth(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {"Cookie": f"espn_s2={self.creds['espn_s2']}; SWID={self.creds['SWID']}"}
        if extra:
            h.update(extra)
        return h

    def league_url(self, path: str = "") -> str:
        return (f"{READS}/seasons/{self.season}/segments/0/leagues/"
                f"{self.league_id}{path}")

    def league(self, *views: str, period: int | None = None,
               filt: dict | None = None, path: str = "") -> Any:
        """GET the league with the given views (and X-Fantasy-Filter, if any)."""
        q = [("view", v) for v in views]
        if period is not None:
            q.append(("scoringPeriodId", str(period)))
        url = self.league_url(path) + ("?" + urllib.parse.urlencode(q) if q else "")
        extra = {"X-Fantasy-Filter": json.dumps(filt)} if filt else None
        return self._get(url, self._auth(extra))

    def season_view(self, view: str) -> Any:
        return self._get(f"{READS}/seasons/{self.season}?view={view}", self._auth())

    def public(self, path: str, timeout: int | None = None, **params: Any) -> Any:
        """GET the cookie-free public API (scoreboard, injuries, news). With
        `timeout` (seconds) the read is short and is not retried, for a
        caller that has a fallback and a clock (the lineup check's news
        reads)."""
        url = f"{PUBLIC}/{path.lstrip('/')}"
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        if timeout is not None:
            return self._get(url, timeout=timeout, retries=0, net_waits=0)
        return self._get(url)

    def injuries(self) -> Any:
        """The league-wide injury report, ~9 MB, so it is cached for 30 minutes."""
        url = f"{PUBLIC}/site/v2/sports/football/nfl/injuries"
        return self._cached("injuries", lambda: self._get(url, timeout=120, retries=4), ttl=1800)

    # ---- caches ----------------------------------------------------------

    def _cached(self, name: str, build, ttl: int = CACHE_TTL) -> Any:
        CACHE_DIR.mkdir(exist_ok=True)
        f = CACHE_DIR / f"{name}-{self.season}.json"
        if not self.fresh and f.exists() and time.time() - f.stat().st_mtime < ttl:
            try:
                return json.loads(f.read_text())
            except json.JSONDecodeError:
                pass
        data = build()
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        os.replace(tmp, f)
        return data

    def pro_teams(self) -> dict[int, dict]:
        """NFL teams keyed by ESPN pro team id: abbrev, name, bye, games by week."""
        if self._pro is None:
            def build():
                d = self.season_view("proTeamSchedules_wl")
                out = {}
                for t in d.get("settings", {}).get("proTeams", []):
                    out[str(t["id"])] = {
                        "id": t["id"], "abbrev": (t.get("abbrev") or "").upper(),
                        "name": f"{t.get('location', '')} {t.get('name', '')}".strip(),
                        "bye": t.get("byeWeek") or 0,
                        "games": t.get("proGamesByScoringPeriod") or {},
                    }
                return out
            raw = self._cached("proteams", build)
            self._pro = {int(k): v for k, v in raw.items()}
        return self._pro

    def pro(self, team_id: int | None) -> dict:
        return self.pro_teams().get(team_id or 0, {"abbrev": "FA", "name": "Free agent", "bye": 0, "games": {}})

    def game(self, team_id: int | None, week: int) -> dict | None:
        """The NFL game a pro team plays in a scoring period, or None on a bye."""
        games = self.pro(team_id).get("games", {}).get(str(week)) or []
        return games[0] if games else None

    def opponent(self, team_id: int | None, week: int) -> str:
        """'KC', '@KC', or 'BYE' for the given week."""
        g = self.game(team_id, week)
        if not g:
            return "BYE"
        if g.get("homeProTeamId") == team_id:
            return self.pro(g.get("awayProTeamId")).get("abbrev", "?")
        return "@" + self.pro(g.get("homeProTeamId")).get("abbrev", "?")

    def kickoff(self, team_id: int | None, week: int) -> datetime | None:
        g = self.game(team_id, week)
        return local(g.get("date")) if g else None

    def players_index(self) -> list[dict]:
        """Every active player: id, name, pos, pro team. Public data, cached a day."""
        if self._index is None:
            def build():
                raw = self._get(
                    f"{READS}/seasons/{self.season}/players?scoringPeriodId=0&view=players_wl",
                    self._auth({"X-Fantasy-Filter": json.dumps({"filterActive": {"value": True}})}))
                return [{"id": p["id"], "name": p.get("fullName") or "",
                         "pos": POS.get(p.get("defaultPositionId"), ""),
                         "team": p.get("proTeamId") or 0}
                        for p in raw if p.get("fullName")]
            self._index = self._cached("players", build)
        assert self._index is not None
        return self._index

    def find_players(self, query: str) -> list[dict]:
        """Best matches for a name: exact fold, then prefix, then substring.
        Fantasy positions first so 'Allen' finds Josh before an OT."""
        q = norm(query)
        if not q:
            return []
        exact, prefix, sub = [], [], []
        for p in self.players_index():
            n = norm(p["name"])
            if n == q:
                exact.append(p)
            elif n.startswith(q) or n.endswith(" " + q):
                prefix.append(p)
            elif q in n:
                sub.append(p)
        rank = lambda p: (0 if p["pos"] else 1, p["name"])
        return sorted(exact, key=rank) + sorted(prefix, key=rank) + sorted(sub, key=rank)

    def resolve_one(self, query: str) -> dict:
        """One player or a clear error listing the candidates."""
        if query.isdigit():
            hits = [p for p in self.players_index() if p["id"] == int(query)]
        else:
            hits = self.find_players(query)
        if not hits:
            raise EspnError(f"No active player matches '{query}'.")
        top = [p for p in hits if norm(p["name"]) == norm(query)] or hits
        fantasy = [p for p in top if p["pos"]]
        if len(fantasy) == 1:
            return fantasy[0]
        if len(top) == 1:
            return top[0]
        lines = "\n".join(f"  {p['id']:>8}  {p['name']:<26} {p['pos'] or '-':<5} "
                          f"{self.pro(p['team'])['abbrev']}" for p in top[:12])
        raise EspnError(f"'{query}' is ambiguous. Pass an id instead:\n{lines}")

    # ---- players ---------------------------------------------------------

    def pool(self, filt: dict, period: int | None = None) -> list[dict]:
        """kona_player_info entries under an X-Fantasy-Filter."""
        d = self.league("kona_player_info", period=period, filt={"players": filt})
        return d.get("players", [])

    def player_cards(self, ids: list[int], period: int | None = None) -> list[dict]:
        """Full player cards (weekly stat rows, ownership, injury) for ids."""
        if not ids:
            return []
        out: list[dict] = []
        for i in range(0, len(ids), 50):
            chunk = ids[i:i + 50]
            d = self.league("kona_playercard", period=period,
                            filt={"players": {"filterIds": {"value": chunk},
                                              "filterStatsForTopScoringPeriodIds": {
                                                  "value": 17,
                                                  "additionalValue": [f"00{self.season}", f"10{self.season}",
                                                                      f"00{self.season - 1}",
                                                                      f"11{self.season}{period or 1}",
                                                                      f"02{self.season}"]}}})
            out.extend(d.get("players", []))
        return out

    def stat_corrections(self, week: int) -> list[dict]:
        """ESPN's stat corrections for one scoring period: [{id, stats}], with
        one stat row for each game line that changed. This is the request of
        ESPN's own Stat Corrections page. The filter is flat: wrapped in
        `players`, this path ignores it and returns the whole pool (56 MB,
        measured 2026-12-26), which is not a list of corrections."""
        filt = {"filterStatCorrectionsForScoringPeriodId": {"value": week},
                "filterStatsForCurrentSeasonScoringPeriodId": {"value": [week]},
                "filterStatsForSourceIds": {"value": [SRC_ACTUAL]}}
        rows = self._get(f"{READS}/seasons/{self.season}/players?view=mStatCorrections",
                         self._auth({"X-Fantasy-Filter": json.dumps(filt)}))
        if not isinstance(rows, list) or len(rows) > MAX_CORRECTIONS:
            n = len(rows) if isinstance(rows, list) else type(rows).__name__
            raise EspnError(f"ESPN did not apply the stat-correction filter for week {week} ({n} rows).")
        return rows

    def names_for(self, ids: list[int]) -> dict[int, str]:
        """id -> name via the index, falling back to a card fetch for misses
        (retired players in an old transaction, D/STs by negative id)."""
        want = {int(i) for i in ids if i is not None}
        have = {p["id"]: p["name"] for p in self.players_index() if p["id"] in want}
        miss = sorted(want - set(have))
        for e in self.player_cards(miss):
            have[e["id"]] = e.get("player", {}).get("fullName") or f"player {e['id']}"
        return have

    # ---- league helpers --------------------------------------------------

    def my_team_id(self, data: dict) -> int | None:
        """Pinned team_id first, then the SWID's own team (see ff for why)."""
        pinned = self.creds.get("team_id")
        teams = data.get("teams", [])
        if pinned is not None and any(t["id"] == pinned for t in teams):
            return int(pinned)
        swid = self.creds["SWID"]
        owned = [t["id"] for t in teams if swid in (t.get("owners") or [])]
        if len(owned) == 1:
            return owned[0]
        if len(owned) > 1:
            raise EspnError(f"SWID owns multiple teams {owned}; set team_id in the credential file.")
        return None

    def pending_transactions(self) -> list[dict]:
        """Everything in flight that involves our team, sent OR received.

        The obvious filter, `teamId == team_id`, is wrong and was wrong from
        the start (found 2026-09-14). `teamId` on a pending row is the team
        that *proposed* it, so an incoming trade offer carries the other
        manager's id and this returned nothing while a live offer for Kenneth
        Walker III sat in the queue. That is the dangerous shape of bug: an
        empty list reads as "nothing in flight" rather than "I only looked at
        half the league".

        Lives here in the read layer, not in tx.py, so the read-only tools can
        print the pending banner without importing the write lane. Reading
        what is in flight is a read; `Tx.pending()` delegates to this.
        """
        team_id = int(self.creds["team_id"])
        out = []
        for t in self.league("mPendingTransactions").get("pendingTransactions", []) or []:
            items = t.get("items") or []
            party = any(i.get("fromTeamId") == team_id or i.get("toTeamId") == team_id
                        for i in items)
            if t.get("teamId") != team_id and not party:
                continue
            t = dict(t)
            t["direction"] = "out" if t.get("teamId") == team_id else "in"
            out.append(t)
        return out

    def resolve_team(self, data: dict, who: str | None) -> dict:
        """A team by id, abbrev, or name fragment; default is Alex's."""
        teams = data.get("teams", [])
        if who is None or who.lower() in ("me", "mine"):
            tid = self.my_team_id(data)
            for t in teams:
                if t["id"] == tid:
                    return t
            raise EspnError("Could not identify your team from the credentials.")
        if who.isdigit():
            for t in teams:
                if t["id"] == int(who):
                    return t
        w = who.lower()
        hits = [t for t in teams if (t.get("abbrev") or "").lower() == w]
        hits = hits or [t for t in teams if w in team_name(t).lower()]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise EspnError(f"No team matches '{who}'. Try `espn teams`.")
        raise EspnError(f"'{who}' matches {[team_name(t) for t in hits]}; be more specific.")

    @staticmethod
    def current_week(data: dict) -> int:
        """The scoring period ESPN is on. 0 in the preseason, so floor at 1."""
        wk = int(data.get("scoringPeriodId") or 0)
        if wk < 1:
            wk = int((data.get("status") or {}).get("currentMatchupPeriod") or 1)
        final = int((data.get("status") or {}).get("finalScoringPeriod") or 17)
        return max(1, min(wk, final))

    @staticmethod
    def starters(entries: list[dict]) -> list[dict]:
        return [e for e in entries if e.get("lineupSlotId") not in (BENCH, IR)]

    @staticmethod
    def roster_entries(data: dict, team_id: int) -> list[dict]:
        for t in data.get("teams", []):
            if t["id"] == team_id:
                return (t.get("roster") or {}).get("entries", [])
        return []


def pending_conflicts(api: Espn, txs: list[dict]) -> list[str]:
    """What the roster looks like if EVERY pending action succeeds, and what
    that breaks.

    The pending banner lists transactions one by one, which is enough to stop
    a duplicate but not enough to see a collision: on 2026-09-20 four separate
    routes to a quarterback were live at once (two Bryce Young claims, a Geno
    Smith backstop, and a Drake Maye trade under negotiation) and every one of
    them read as reasonable on its own row. Nothing was wrong with any single
    action. The problem only exists in the sum, so the sum is what gets
    printed.

    Resolving them all at once is deliberately the wrong model of reality:
    claims are ordered and mostly fail. It is the right model for a WARNING,
    because the question is not what will happen, it is what could, and a
    position that is fine in every branch needs no banner.
    """
    if not txs:
        return []
    me = int(api.creds["team_id"])
    try:
        settings = api.league("mSettings")["settings"]["rosterSettings"]
        slots = {SLOT.get(int(k), ""): v for k, v in settings["lineupSlotCounts"].items() if v}
        limits = {POS.get(int(k), ""): v for k, v in (settings.get("positionLimits") or {}).items()
                  if int(k) in POS and v not in (-1, None)}
        data = api.league("mRoster")
        entries = api.roster_entries(data, me)
        pos_of = {p["id"]: p["pos"] for p in api.players_index()}
    except Exception as e:  # noqa: BLE001 - advisory only, never break the command
        return [f"  (could not check for collisions: {e})"]

    def entry_pos(e: dict) -> str:
        player = (e.get("playerPoolEntry") or {}).get("player") or {}
        raw = player.get("defaultPositionId")
        return POS.get(int(raw), "?") if raw is not None else "?"

    def position(pid: int | None) -> str:
        if pid is None:
            return "?"
        entry = next((e for e in entries if (e.get("playerPoolEntry") or {}).get("id") == pid), None)
        return entry_pos(entry) if entry else pos_of.get(int(pid), "?")

    counts: dict[str, int] = {}
    for e in entries:
        if e.get("lineupSlotId") != IR:  # an IR body does not occupy a position slot
            counts[entry_pos(e)] = counts.get(entry_pos(e), 0) + 1

    warnings, adds_by_player, in_trade, dropped = [], {}, set(), set()
    for t in txs:
        for i in t.get("items") or []:
            pid, kind = i.get("playerId"), i.get("type")
            p = position(pid)
            if kind == "ADD" or (kind == "TRADE" and i.get("toTeamId") == me):
                # Count the body, not the row. Two claims for the same player
                # cannot both execute, so counting him twice would warn about a
                # roster that no branch can actually produce.
                if pid not in adds_by_player:
                    counts[p] = counts.get(p, 0) + 1
                adds_by_player[pid] = adds_by_player.get(pid, 0) + 1
            elif kind == "DROP" or (kind == "TRADE" and i.get("fromTeamId") == me):
                if pid not in dropped:  # same body, not the same row (see above)
                    counts[p] = counts.get(p, 0) - 1
                dropped.add(pid)
                if kind == "TRADE":
                    in_trade.add(pid)

    try:
        names = api.names_for(list(adds_by_player) + list(in_trade))
    except Exception:  # noqa: BLE001
        names = {}

    for pid, n in adds_by_player.items():
        if n > 1:
            warnings.append(f"  !! {names.get(pid, pid)} is added by {n} pending rows")
    for t in txs:
        for i in t.get("items") or []:
            if i.get("type") == "DROP" and i.get("playerId") in in_trade:
                warnings.append(f"  !! dropping {names.get(i['playerId'], i['playerId'])}, "
                                "who is in a pending trade; the drop voids the offer")
    for p, n in sorted(counts.items()):
        if p in limits and n > limits[p]:
            warnings.append(f"  !! {p} would be {n}, over the league max of {limits[p]}")
        startable = slots.get(p, 0)
        if startable and n - startable >= 2 and p in ("QB", "TE", "K", "D/ST"):
            warnings.append(f"  !! {p} would be {n} with {startable} startable: "
                            f"{n - startable} spare at a one-slot position")
    total = sum(counts.values())
    cap = sum(v for k, v in slots.items() if k != "IR")
    if total > cap:
        warnings.append(f"  !! roster would be {total}, over the {cap} active spots")
    elif total < cap:
        # 2026-11-10: the 11-07 drops of Deshaun Watson and Penix left a spot
        # open for three days. swap-scan prices only swaps, so no tool saw it.
        warnings.append(f"  !! roster would be {total} of {cap}: an open spot, an add needs no drop")
    if counts.get("QB", 0) < 2:
        # The playbook keeps QB two deep (the Daniels fallback, 2026-09-23).
        # The same two drops left us one QB deep and nothing said so.
        warnings.append(f"  !! QB would be {counts.get('QB', 0)}: the playbook keeps QB two deep")

    shape = ", ".join(f"{p} {n}" for p, n in sorted(counts.items()) if p != "?")
    head = f"  if every pending action lands: {shape} ({total}/{cap} active)"
    return [head, *warnings] if warnings else [head]


def pending_banner(api: Espn) -> list[str]:
    """One line per in-flight claim, offer or lineup move, for the banner every
    ESPN command prints to stderr before it runs.

    Alex's standing rule (2026-09-20): any time you touch ESPN, check what is
    already pending. It is a banner rather than a line in the skill file
    because the rule was already written down and got skipped three times in
    one evening, twice by re-deriving and re-filing a Bryce Young claim that
    was sitting in the queue. A precondition that has to be remembered is a
    precondition that gets missed, so the tools state it unasked.

    stderr on purpose: `--json` consumers keep a clean stdout.

    Never raises. A banner that can break `espn matchup` is worse than no
    banner, so a fetch failure renders as an explicit unknown rather than as
    silence, because silence here is indistinguishable from "nothing pending"
    and that is the exact confusion the banner exists to prevent.
    """
    try:
        txs = api.pending_transactions()
    except Exception as e:  # noqa: BLE001 - a banner must never break the command
        return [f"PENDING: unreadable ({e}). Check `espn-tx pending` before acting."] + league_lines(api)
    if not txs:
        return league_lines(api)

    me = int(api.creds["team_id"])
    ids = [i.get("playerId") for t in txs for i in (t.get("items") or [])]
    try:
        names = api.names_for([i for i in ids if i])
    except Exception:  # noqa: BLE001 - fall back to raw ids, still useful
        names = {}
    teams: dict[int, str] = {}
    if any((t.get("type") or "").startswith("TRADE") for t in txs):
        try:
            teams = {t["id"]: team_name(t) for t in api.league("mTeam").get("teams", [])}
        except Exception:  # noqa: BLE001
            teams = {}

    def nm(item: dict) -> str:
        pid = item.get("playerId")
        if pid is None:
            return "player ?"
        return names.get(int(pid)) or f"player {pid}"

    def describe(t: dict) -> str:
        items = t.get("items") or []
        if (t.get("type") or "").startswith("TRADE"):
            give = [nm(i) for i in items if i.get("fromTeamId") == me]
            get = [nm(i) for i in items if i.get("toTeamId") == me]
            others = sorted({int(i[k]) for i in items for k in ("fromTeamId", "toTeamId")
                             if i.get(k) not in (me, 0, None)})
            who = ", ".join(teams.get(o, f"team {o}") for o in others)
            bits = []
            if give:
                bits.append("give " + ", ".join(give))
            if get:
                bits.append("get " + ", ".join(get))
            return f"{' / '.join(bits)}  with {who or '?'}"
        adds = [nm(i) for i in items if i.get("type") == "ADD"]
        drops = [nm(i) for i in items if i.get("type") == "DROP"]
        moves = [nm(i) for i in items if i.get("type") == "LINEUP"]
        bits = []
        if adds:
            bits.append("ADD " + ", ".join(adds))
        if drops:
            bits.append("DROP " + ", ".join(drops))
        if moves:
            bits.append("MOVE " + ", ".join(moves))
        return " / ".join(bits) or "(no items)"

    lines = [f"PENDING ({len(txs)}) -- already in flight, do not re-file:"]
    for t in sorted(txs, key=lambda t: (t.get("subOrder") is None, t.get("subOrder") or 0)):
        kind = (t.get("type") or "?").replace("_PROPOSAL", "")
        order = f" #{t['subOrder']}" if t.get("subOrder") is not None else ""
        when_ = local(t.get("processDate"))
        at = when_.strftime("%a %-I:%M%p").replace("AM", "a").replace("PM", "p") if when_ else "?"
        lines.append(f"  {kind + order:<9} {t.get('direction', '?'):<3} {describe(t)}"
                     f"   week {t.get('scoringPeriodId')}, processes {at}")
    lines += pending_conflicts(api, txs)
    lines.append("  Season log in the playbook has the reasoning. `espn-tx pending` for the raw rows.")
    return lines + league_lines(api)


LEAGUE_TTL = 600


def league_lines(api: Espn) -> list[str]:
    """The other teams' moves in the last 48 hours and any trade in review,
    printed under the pending banner by every ESPN command.

    Alex, 2026-10-22: read the other teams every time we touch the fantasy
    system ("we want to play chess when everyone else is playing checkers").
    It is in the banner, not only in the skill, for the reason the banner
    exists: a check that must be remembered is a check that gets skipped.
    Cached for 10 minutes, so a routine's many commands cost one read. Never
    raises; `rival-scan` has the full board."""
    try:
        return api._cached("league-banner", lambda: _league_lines(api), ttl=LEAGUE_TTL)  # noqa: SLF001 - same module as the cache helper
    except Exception as e:  # noqa: BLE001 - a banner must never break the command
        return [f"LEAGUE: unreadable ({e}). `fantasy/bin/rival-scan` reads the other teams."]


def _league_lines(api: Espn) -> list[str]:
    from .league_log import TRADE_KINDS, feed_filter, group_trades, normalize, trade_text  # noqa: PLC0415 - league_log imports this module

    me = int(api.creds["team_id"])
    teams = {t["id"]: t.get("abbrev") or team_name(t) for t in api.league("mTeam").get("teams", [])}
    feed = api.league("kona_league_communication", path="/communication/", filt=feed_filter(80))
    pend = api.league("mPendingTransactions").get("pendingTransactions") or []
    log = normalize({"topics": feed.get("topics", []), "transactions": [], "pending": pend}, list(teams), me, [])
    cut = (time.time() - 48 * 3600) * 1000
    window = [e for e in log["events"] if e["kind"] != "lineup" and (e["at"] or 0) >= cut]
    # Every trade in the window, ours included, with both sides: a rival-only
    # reading drops the side we sent and merges two trades between one pair.
    trades = group_trades(window)
    recent = [e for e in window if e["team_id"] != me and e["kind"] not in TRADE_KINDS]
    names = api.names_for([e["player_id"] for e in window if e.get("player_id")])
    def nm(pid: Any) -> str:
        return names.get(int(pid), "?") if pid else "?"
    by_team: dict[int, list[str]] = {}
    for e in reversed(recent):
        sign = {"add": "+", "drop": "-"}.get(e["kind"], "")
        tail = " (waiver)" if e["kind"] == "add" and e["how"] == "waiver" else ""
        by_team.setdefault(e["team_id"], []).append(f"{sign}{nm(e['player_id'])}{tail}")
    parts = [f"{teams.get(t, t)} {' '.join(v)}" for t, v in by_team.items()]
    parts += ["TRADE " + trade_text(t, lambda i: teams.get(i, "?"), nm,
                                    (local(t["at"]) or datetime.now(TZ)).strftime("%a %-I:%M%p")) for t in trades]
    n = len(recent) + len(trades)
    lines = [f"LEAGUE, last 48h: {n} move{'s' if n != 1 else ''}"
             + (": " + "; ".join(parts) if parts else ".")
             + " `fantasy/bin/rival-scan` has the board, the wire and the opponent."]
    for p in log["pending"]:
        if p["direction"] != "league":
            continue
        at = local(p.get("process_at"))
        moved = ", ".join(f"{teams.get(i['from'], '?')}>{teams.get(i['to'], '?')} "
                          f"{names.get(int(i['player_id']), i['player_id']) if i.get('player_id') else '?'}"
                          for i in p["items"] if i.get("type") == "TRADE")
        lines.append(f"  TRADE IN REVIEW (veto window, processes {at.strftime('%a %-I:%M%p') if at else '?'}): {moved}")
    return lines


def warn(msg: str) -> None:
    print(msg, file=sys.stderr)
