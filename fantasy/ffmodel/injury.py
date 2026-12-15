"""injury: what an injury report says about Sunday, measured.

The lineup routine read a QUESTIONABLE tag through news text ("expected to
play", "game-time decision"). The raw material under that text is the
official report: a game status (Out, Doubtful, Questionable, or listed with
none) and the practice participation behind it (did not participate,
limited, full). nflverse keeps the final report of every week since 2009;
this joins ten seasons of them to snap counts (did he play) and to Sleeper's
pre-game projection (did he score what he was projected to when he played).

    build()            the table: P(plays) and the points-given-plays ratio
                       by position, game status and practice status, with
                       Wilson intervals; writes ffmodel/injury_table.json
    load()             read the table
    lookup(pos, status, practice)
                       the cell for one player, falling back to the
                       position-pooled cell and then to the status alone
    current(season, week)
                       this week's practice status by (name, team), from
                       nflverse's in-week report (Wednesday onward)

`plays` = at least one offensive snap (special-teams snap for a kicker).
Only regular contributors are counted: 40% or more of the offensive snaps in
one of the six weeks before (a kicker: any kick). The first build counted
the report's healthy backups, who never take a snap, as players who sat,
and put a listed-with-no-status QB at 0.82 to play.
`ratio` = mean actual / mean projection over the player-games where he
played, against the same ratio for players not on the report that week, so
it measures what the projection missed, not what injuries cost in general.

INVARIANTS
- The table is aggregate counts with no personal data; it is tracked so a
  fresh clone reads the same numbers.
- A cell with fewer than MIN_N player-games is never used on its own; the
  lookup falls back to a pooled cell instead.
- Read-only against every source.
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TABLE = HERE / "injury_table.json"
SEASONS = tuple(range(2016, 2026))
PROJ_SEASONS = (2022, 2023, 2024, 2025)
POSITIONS = ("QB", "RB", "WR", "TE", "K")
MIN_N = 40
REGULAR_PCT, REGULAR_LOOKBACK = 0.40, 6
PRACTICE = {"Did Not Participate In Practice": "DNP", "Limited Participation in Practice": "LP",
            "Full Participation in Practice": "FP"}
STATUS = {"Out": "O", "Doubtful": "D", "Questionable": "Q"}
ESPN_STATUS = {"OUT": "O", "O": "O", "D": "D", "DOUBTFUL": "D", "Q": "Q", "QUESTIONABLE": "Q"}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(max(0.0, c - h), 3), round(min(1.0, c + h), 3))


def _frame():
    import nflreadpy as nfl  # noqa: PLC0415 -- heavy, build path only
    import polars as pl  # noqa: PLC0415

    sys.path.insert(0, str(HERE.parent))
    from ffmodel import nflraw  # noqa: PLC0415

    seasons = list(SEASONS)
    inj = nfl.load_injuries(seasons=seasons).filter(pl.col("game_type") == "REG")
    inj = inj.with_columns(
        pl.col("position").replace({"FB": "RB", "HB": "RB"}).alias("pos"),
        pl.col("report_status").replace_strict(STATUS, default="none").fill_null("none").alias("status"),
        pl.col("practice_status").replace_strict(PRACTICE, default="none").fill_null("none").alias("practice"),
    ).filter(pl.col("pos").is_in(list(POSITIONS)))
    inj = inj.select([pl.col("season").cast(pl.Int64), pl.col("week").cast(pl.Int64), "gsis_id", "pos", "status",
                      "practice"]).unique(["season", "week", "gsis_id"])
    snaps = nfl.load_snap_counts(seasons=seasons).filter(pl.col("game_type") == "REG")
    ids = nfl.load_ff_playerids().select(["gsis_id", "pfr_id"]).filter(
        pl.col("pfr_id").is_not_null() & pl.col("gsis_id").is_not_null()).unique("pfr_id")
    snaps = snaps.join(ids, left_on="pfr_player_id", right_on="pfr_id", how="inner").select(
        [pl.col("season").cast(pl.Int64), pl.col("week").cast(pl.Int64), "gsis_id", "offense_snaps", "st_snaps",
         "offense_pct"]
    ).group_by(["season", "week", "gsis_id"]).agg(pl.col("offense_snaps").sum(), pl.col("st_snaps").sum(),
                                                  pl.col("offense_pct").max())
    # Only regular contributors count: 40% of the offensive snaps (a kicker: any
    # kick) in one of the six weeks before. Without this the report's backups,
    # who never take a snap healthy or hurt, read as players who sat.
    prev = pl.concat([snaps.select(["season", (pl.col("week") + k).alias("week"), "gsis_id", "offense_pct", "st_snaps"])
                      for k in range(1, REGULAR_LOOKBACK + 1)]).group_by(["season", "week", "gsis_id"]).agg(
        pl.col("offense_pct").max().alias("prev_pct"), pl.col("st_snaps").max().alias("prev_st"))
    df = inj.join(snaps, on=["season", "week", "gsis_id"], how="left").join(
        prev, on=["season", "week", "gsis_id"], how="left").with_columns(
        pl.when(pl.col("pos") == "K").then(pl.col("st_snaps").fill_null(0) > 0)
        .otherwise(pl.col("offense_snaps").fill_null(0) > 0).alias("plays"),
        pl.when(pl.col("pos") == "K").then(pl.col("prev_st").fill_null(0) > 0)
        .otherwise(pl.col("prev_pct").fill_null(0) >= REGULAR_PCT).alias("regular"))
    df = df.filter(pl.col("regular"))
    proj = nflraw.sleeper_weeks(list(PROJ_SEASONS)).filter(pl.col("gsis_id").is_not_null()).select(
        [pl.col("season").cast(pl.Int64), pl.col("week").cast(pl.Int64), "gsis_id", "proj"])
    pts = nflraw.player_weeks(list(PROJ_SEASONS)).select(
        [pl.col("season").cast(pl.Int64), pl.col("week").cast(pl.Int64), "player_id", "pts"])
    base = proj.join(pts, left_on=["season", "week", "gsis_id"], right_on=["season", "week", "player_id"], how="inner")
    return df, base


def build(path: Path = TABLE) -> dict:
    import polars as pl  # noqa: PLC0415

    df, base = _frame()
    out: dict = {"built_from": f"nflverse injury reports and snap counts {SEASONS[0]}-{SEASONS[-1]}; "
                               f"Sleeper projections {PROJ_SEASONS[0]}-{PROJ_SEASONS[-1]} for the points ratio",
                 "cells": {}}
    listed = df.select(["season", "week", "gsis_id"]).with_columns(pl.lit(True).alias("listed"))
    joined = df.join(base, on=["season", "week", "gsis_id"], how="left")
    clean = base.join(listed, on=["season", "week", "gsis_id"], how="anti").filter(pl.col("proj") >= 3)
    clean_ratio = float(clean["pts"].sum()) / float(clean["proj"].sum())
    out["clean_ratio"] = round(clean_ratio, 3)
    for pos in (*POSITIONS, "ALL"):
        sub = joined if pos == "ALL" else joined.filter(pl.col("pos") == pos)
        for status in ("O", "D", "Q", "none", "*"):
            s1 = sub if status == "*" else sub.filter(pl.col("status") == status)
            for practice in ("DNP", "LP", "FP", "none", "*"):
                s2 = s1 if practice == "*" else s1.filter(pl.col("practice") == practice)
                n = s2.height
                if n == 0:
                    continue
                k = int(s2["plays"].sum())
                cell = {"n": n, "p_play": round(k / n, 3), "ci": wilson(k, n)}
                played = s2.filter(pl.col("plays") & pl.col("proj").is_not_null() & (pl.col("proj") >= 3))
                if played.height >= 20:
                    r = float(played["pts"].sum()) / float(played["proj"].sum())
                    cell["ratio"] = round(r / clean_ratio, 3)       # relative to players not on the report
                    cell["ratio_n"] = played.height
                out["cells"][f"{pos}|{status}|{practice}"] = cell
    path.write_text(json.dumps(out, indent=1) + "\n")
    return out


def load(path: Path = TABLE) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def lookup(table: dict, pos: str, status: str | None, practice: str | None) -> dict | None:
    """The best-supported cell for a player, or None when he is not on the report."""
    st = ESPN_STATUS.get((status or "").upper())
    pr = practice if practice in ("DNP", "LP", "FP") else "none"
    if st is None and pr == "none":
        return None
    st = st or "none"
    cells = table.get("cells") or {}
    for key in (f"{pos}|{st}|{pr}", f"ALL|{st}|{pr}", f"{pos}|{st}|*", f"ALL|{st}|*"):
        c = cells.get(key)
        if c and c["n"] >= MIN_N:
            return {"cell": key, **c}
    return None


def current_cached(season: int, week: int, ttl: float = 3600.0) -> dict[str, str]:
    """current(), kept an hour in .cache/practice-<season>-wNN.json, so a
    watcher that runs every 15 minutes does not refetch the report each time."""
    import time  # noqa: PLC0415

    path = HERE.parent / ".cache" / f"practice-{season}-w{week:02d}.json"
    try:
        if path.exists() and time.time() - path.stat().st_mtime < ttl:
            return json.loads(path.read_text())
        out = current(season, week)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(out))
        return out
    except Exception as e:  # noqa: BLE001 - the lineup check runs without practice data
        print(f"injury: practice report unavailable ({e})", file=sys.stderr)
        return {}


def current(season: int, week: int) -> dict[str, str]:
    """ESPN player id -> practice code (DNP, LP, FP) from nflverse's in-week
    report, joined through the cross-site id table. Joined on ids, never
    names: "D.J. Moore" and "DJ Moore" are one player and two strings."""
    import nflreadpy as nfl  # noqa: PLC0415
    import polars as pl  # noqa: PLC0415

    sys.path.insert(0, str(HERE.parent))
    from ffmodel import nflraw  # noqa: PLC0415

    try:
        inj = nfl.load_injuries(seasons=[season]).filter(pl.col("week") == week)
    except Exception:  # noqa: BLE001 -- no report yet means no practice information
        return {}
    ids = nflraw.id_table().select(["gsis_id", "espn_id"]).filter(
        pl.col("gsis_id").is_not_null() & pl.col("espn_id").is_not_null()).unique("gsis_id")
    rows = inj.select(["gsis_id", "practice_status"]).join(ids, on="gsis_id", how="inner").to_dicts()
    return {str(r["espn_id"]): code for r in rows if (code := PRACTICE.get(r["practice_status"] or ""))}



# ---- same-day practice sources ---------------------------------------------
#
# nflverse builds its in-week file once a day: on 2026-12-10 the release asset
# read 07:00 UTC, and at 12:46 CST it held 221 lines against 268 on the NFL's
# page. A Thursday practice report thus reaches it after a Thursday-night
# lock. Two sources are read on the day itself:
#
#   official()        the NFL's own report page: the practice strings that
#                     nflverse stores, as an HTML table, with no player id
#   news_practice()   the ESPN news feed (Rotowire's beat lines), which often
#                     posts before the club files its report
#
# pick_practice() says which one a player's line comes from.

OFFICIAL_URL = "https://www.nfl.com/injuries/league/{season}/reg{week}"
OFFICIAL_UA = "exobrain-harness/1.0 (+https://github.com/BaesTheorem/exobrain-harness)"
OFFICIAL_TTL = 900.0   # seconds; lineup-watch runs every 15 minutes
_PRACTICE_LC = {k.lower(): v for k, v in PRACTICE.items()}
_OFFICIAL_UNIT = re.compile(r'<section[^>]*class="[^"]*nfl-o-injury-report__unit')
_OFFICIAL_ABBR = re.compile(r'nfl-c-matchup-strip__team-abbreviation"[^>]*>\s*([A-Z]{2,3})\s*<')
_OFFICIAL_ROW = re.compile(
    r'<tr[^>]*>\s*<td[^>]*>\s*<a[^>]*href="/players/[^"]*"[^>]*>\s*([^<]+?)\s*</a>\s*</td>'
    + r"\s*<td[^>]*>\s*([^<]*?)\s*</td>" * 4, re.S)
_SUFFIX = re.compile(r"\s+(?:jr|sr|ii|iii|iv|v)$")


def name_key(name: str | None, pos: str | None = None) -> str:
    """"jamarr chase|WR": the join key between an ESPN roster row and the
    official report, which carries no player id. Case, punctuation and a
    generational suffix are dropped, so "Ollie Gordon II" and "Ollie Gordon"
    are one key. Without `pos` the key is the name alone."""
    n = re.sub(r"[^a-z ]", "", (name or "").lower().replace("-", " "))
    n = _SUFFIX.sub("", " ".join(n.split()))
    return f"{n}|{pos.upper()}" if pos else n


def parse_official(page: str) -> dict[str, dict]:
    """name_key(name, pos) -> {"name", "pos", "practice" (DNP, LP, FP or
    None), "status" (the game status text or None), "game" (the two clubs of
    the table's matchup, "MIN@NE")} from the report page. A key that two
    different lines claim is dropped: another player's line is worse than no
    line."""
    import html  # noqa: PLC0415

    out: dict[str, dict] = {}
    clash: set[str] = set()
    units = [m.start() for m in _OFFICIAL_UNIT.finditer(page)] or [0]
    for i, start in enumerate(units):
        unit = page[start:units[i + 1] if i + 1 < len(units) else len(page)]
        game = "@".join(_OFFICIAL_ABBR.findall(unit)[:2])
        for m in _OFFICIAL_ROW.finditer(unit):
            name, pos, _injury, practice, status = (html.unescape(x).strip() for x in m.groups())
            row = {"name": name, "pos": pos.upper(), "practice": _PRACTICE_LC.get(practice.lower()),
                   "status": status or None, "game": game}
            key = name_key(name, pos)
            if key in out and out[key] != row:
                clash.add(key)
            out[key] = row
    for key in clash:
        del out[key]
    return out


def official(season: int, week: int, timeout: float = 20.0) -> dict[str, dict]:
    """parse_official() of this week's page. Raises when the page still has
    its tables and no line matched, which means the markup changed."""
    import urllib.request  # noqa: PLC0415

    req = urllib.request.Request(OFFICIAL_URL.format(season=season, week=week),
                                 headers={"User-Agent": OFFICIAL_UA, "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 -- a fixed https URL
        page = r.read().decode("utf-8", "replace")
    rows = parse_official(page)
    if not rows and "Practice Status" in page:
        raise ValueError("the report page has tables but no line matched; the markup changed")
    return rows


def _game_digest(rows: dict[str, dict]) -> dict[str, str]:
    """game -> a digest of its lines, to see when a club's report changes."""
    import hashlib  # noqa: PLC0415

    by_game: dict[str, list[str]] = {}
    for key in sorted(rows):
        r = rows[key]
        by_game.setdefault(r.get("game") or "", []).append(f"{key}|{r.get('practice')}|{r.get('status')}")
    return {g: hashlib.sha1("\n".join(v).encode()).hexdigest()[:12] for g, v in by_game.items()}  # noqa: S324


def official_cached(season: int, week: int, ttl: float = OFFICIAL_TTL) -> dict:
    """{"at": when the page was read, "rows": official(), "changed": {game:
    when its lines last changed}}, kept `ttl` seconds in
    .cache/official-practice-<season>-wNN.json. `changed` is how
    pick_practice() knows that a club's report posted after a news line. A
    game seen for the first time counts as changed at that read. When the
    fetch fails, the last good copy of the week is returned with its old
    "at", and {} when there is none. Each change is also one line in
    .cache/official-changes.jsonl, which measures how late the page posts,
    and one line per changed game in .cache/official-lines.jsonl with that
    game's lines ({name key: [practice, status]}). nflverse keeps only the
    final report of a week, and this cache keeps only the newest copy of the
    page. Thus before 2026-12-14 the harness kept no Wednesday or Thursday
    line, and it could not measure what such a line says of Sunday
    (ffmodel.carry, limits)."""
    import time  # noqa: PLC0415

    path = HERE.parent / ".cache" / f"official-practice-{season}-w{week:02d}.json"
    try:
        old = json.loads(path.read_text()) if path.exists() else {}
    except ValueError:
        old = {}
    now = time.time()
    if old and now - float(old.get("at") or 0) < ttl:
        return old
    try:
        rows = official(season, week)
    except Exception as e:  # noqa: BLE001 - the lineup check runs without the official page
        print(f"injury: official report unavailable ({e})", file=sys.stderr)
        return old
    digest, was = _game_digest(rows), old.get("digest") or {}
    changed = {g: (old.get("changed") or {}).get(g, now) if was.get(g) == h else now for g, h in digest.items()}
    new = {"at": now, "rows": rows, "digest": digest, "changed": changed}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(new))
        tmp.replace(path)
        moved = sorted(g for g, h in digest.items() if was.get(g) != h)
        if moved:
            with (path.parent / "official-changes.jsonl").open("a") as f:
                f.write(json.dumps({"at": round(now), "season": season, "week": week, "games": moved,
                                    "first_read": not was}) + "\n")
            with (path.parent / "official-lines.jsonl").open("a") as f:
                for g in moved:
                    f.write(json.dumps({"at": round(now), "season": season, "week": week, "game": g, "lines": {
                        k: [r.get("practice"), r.get("status")] for k, r in sorted(rows.items()) if r.get("game") == g}})
                            + "\n")
    except OSError:
        pass
    return new


def same_game(report_game: str | None, game: str | None) -> bool:
    """True when a report line's matchup ("HOU@WAS": the NFL's club codes,
    away club first) is `game` ("HOU@WSH": ESPN's codes, as
    espncli.cli.game_code() writes them). The NFL serves the last report
    under the new week's address until the clubs file the new one: on
    2026-12-14 /reg15 held the 329 lines of week 14, and the lineup check
    read them as the practice lines of week 15. A line thus counts for a
    week only when its matchup is the team's game of that week."""
    if not report_game or not game:
        return False
    from ffmodel.nflraw import TEAM_ESPN  # noqa: PLC0415

    return "@".join(TEAM_ESPN.get(c, c) for c in report_game.upper().split("@")) == game.upper()


def report_lines(season: int, week: int) -> dict[str, dict]:
    """ESPN player id -> {"status": the game status word or None,
    "practice": DNP, LP, FP or None} for every line of one week's report in
    nflverse's file, joined on ids as current() is. For a week that is over
    these are the lines of its final report, which espncli.cli.attach_injury
    reads for a player who missed that week's game (ffmodel.carry)."""
    import nflreadpy as nfl  # noqa: PLC0415
    import polars as pl  # noqa: PLC0415

    sys.path.insert(0, str(HERE.parent))
    from ffmodel import nflraw  # noqa: PLC0415

    inj = nfl.load_injuries(seasons=[season]).filter(pl.col("week") == week)
    ids = nflraw.id_table().select(["gsis_id", "espn_id"]).filter(
        pl.col("gsis_id").is_not_null() & pl.col("espn_id").is_not_null()).unique("gsis_id")
    rows = inj.select(["gsis_id", "report_status", "practice_status"]).join(ids, on="gsis_id", how="inner").to_dicts()
    return {str(r["espn_id"]): {"status": r["report_status"] if r["report_status"] in STATUS else None,
                                "practice": PRACTICE.get(r["practice_status"] or "")} for r in rows}


def report_lines_cached(season: int, week: int, ttl: float = 6 * 3600.0) -> dict[str, dict]:
    """report_lines(), kept `ttl` seconds in
    .cache/report-lines-<season>-wNN.json. When the read fails, the last
    good copy of the week, and {} when there is none."""
    import time  # noqa: PLC0415

    path = HERE.parent / ".cache" / f"report-lines-{season}-w{week:02d}.json"
    try:
        old = json.loads(path.read_text()) if path.exists() else None
    except ValueError:
        old = None
    if old is not None and time.time() - path.stat().st_mtime < ttl:
        return old
    try:
        out = report_lines(season, week)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(out))
        tmp.replace(path)
        return out
    except Exception as e:  # noqa: BLE001 - the lineup check runs without the last report
        print(f"injury: report lines for week {week} unavailable ({e})", file=sys.stderr)
        return old or {}


def official_line(rows: dict[str, dict], name: str | None, pos: str | None) -> dict | None:
    """A player's line in parse_official()'s rows: by name and position, and
    by the name alone when the report lists that name once (the two sites do
    not always agree on a position, FB against RB for one)."""
    hit = rows.get(name_key(name, pos))
    if hit:
        return hit
    bare = name_key(name)
    same = [r for k, r in rows.items() if k.split("|")[0] == bare]
    return same[0] if len(same) == 1 else None


# The news text is prose, so it is read under rules, and the rules were scored
# against the official report before they went live (2026-12-10). A first cut
# that took the first practice phrase from the headline or the next three
# sentences was wrong in about 9 of 24 story reads: a story recaps earlier days and
# earlier weeks ("didn't practice Wednesday before he was listed as limited
# Thursday", "despite logging a full practice on the Friday leading into Week
# 13"). So each statement is tied to the weekday it names; the latest day
# wins; a day outside the NFL week, or after the item's own date, does not
# count; and a statement behind a prediction word ("is set to be", "expected
# to") does not count.
NEWS_SENTENCES = 3   # story sentences read after the headline. Against the official final practice status
#                      of 377 player-weeks (2026 weeks 5-13, 80 players, 3,010 items): the headline alone gave a
#                      final-day code 24 times, 24 right; with three sentences 66 times, 65 right, and the one
#                      miss is a line whose own text differs from the report.
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"(])")
_ABBREV_END = re.compile(r"(?:\b[A-Z]\.|\b(?:Jr|Sr|St|Dr|Mr|Mrs|Ms|No|vs|Sen|Rep|Gov|Lt|Col|Gen|Rev)\.)$")
_CLAUSE = re.compile(r";|\s--\s|,?\s+(?:but|before|after|while|whereas|though|although|despite|following)\s+"
                     r"|,\s+(?:and|so|which|who)\s+")
_DAY_NAMES = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_DAY = re.compile(r"\b(" + "|".join(_DAY_NAMES) + r")\b(?!(?:'s)?(?: [\w-]+){0,2} "
                  r"(?:night|game|matchup|contest|win|loss|opener|tilt|clash|showdown|meeting|victory|defeat)\b)")
_DAY_AND = re.compile(r"^(?:'s)?,?\s*(?:and|or|through|&)\s*$")   # "Wednesday and Thursday"
_DAY_COMMA = re.compile(r"^(?:'s)?,\s*$")                          # "Wednesday, Thursday and Friday"
DAY_REACH = 40          # characters from a statement to the weekday after it
DAY_REACH_BEFORE = 30   # and to the weekday ahead of it ("Friday's injury report as a non-participant")
_LIMITED_VERB = re.compile(r"\b(?:was|were|being|been|remained|stayed|listed as|deemed)\s*$")
_CONTEXT = re.compile(r"practic|walk-?through|session|drills|participa|workout|\bdnp\b|estimate|injury report")
_CUE = re.compile(r"\b(?:set to|expected|expects?|expecting|should|could|might|may|projected|on track|"
                  r"hop(?:es|ed|ing)|plans?|planning|aims?|likely|anticipat\w+|predict\w+|remains to be seen|"
                  r"whether|unclear|uncertain|chance|would|if|unless|appears?|apparently|seems?|seemingly|"
                  r"presumably|potential(?:ly)?|poised|slated|in line|go(?:es)? down as|not to say|trending|"
                  r"looks?|tentatively|assuming|provided|at least|as long as)\b")
_NEGATED = re.compile(r"(?:\b(?:never|not|yet to|without|short of|unable to|fail(?:ed|s)? to)\b|n't\b)"
                      r"(?:\s+[\w'-]+){0,4}\s*$")   # "didn't log a [full practice]", up to four words on
_CUE_STORY = re.compile(r"\b(?:will|going to)\b|'ll\b")   # a story's future tense; a headline's is a coach's word
_TEAM_SUBJECT = re.compile(
    r"\b(?:team|club|49ers|bears|bengals|bills|broncos|browns|buccaneers|cardinals|chargers|chiefs|colts|"
    r"commanders|cowboys|dolphins|eagles|falcons|giants|jaguars|jets|lions|packers|panthers|patriots|raiders|"
    r"rams|ravens|saints|seahawks|steelers|texans|titans|vikings)\s*$")
_NEWS_CODES = (
    ("DNP", re.compile(
        r"\b(?:did not|didn't|won't|will not|wasn't|isn't|is not|was not|unable to|couldn't|could not|not) "
        r"(?:able to )?(?:practic\w+|participat\w+|take part|taking part)\b|\bnon-participant\b|"
        r"\bs(?:at|its|itting) out\b|\bdnp\b|"
        r"\b(?:held out of|sidelined (?:at|for|from|during|in)|absent (?:from|at)|miss(?:ed|es|ing)?) "
        r"(?:\w+(?:'s)? ){0,3}practice")),
    ("FP", re.compile(
        r"\bfull(?:y)? (?:practice )?participa\w+\b|\bpractic\w+ (?:fully|in full)\b|\bfull (?:practice|session)\b|"
        r"\bwithout (?:any )?limitations?\b|\bno limitations\b|\bwas a full\b|"
        r"\bto full(?= participa| practice| for\b| on\b|[,.]|$)")),
    ("LP", re.compile(r"(?<!from )(?<!from a )\blimited\b(?! to\b)")),
)
_REGIMEN = re.compile(r"\b(?:dnp|lp|fp)(?:\s*/\s*(?:dnp|lp|fp))+\b")   # "DNP/LP/LP ... Wednesday through Friday"


def _sentences(story: str, n: int) -> list[str]:
    """The first `n` sentences of a story. A split after an initial or a
    title ("A.J.", "Jr.") is undone, so a prediction word stays in the
    sentence it governs."""
    out: list[str] = []
    for part in _SENTENCE_END.split((story or "").strip()):
        if out and _ABBREV_END.search(out[-1]):
            out[-1] = f"{out[-1]} {part}"
        elif part:
            out.append(part)
    return out[:n]


def sentence_days(text: str | None, pub, headline: bool = True, last_name: str | None = None) -> list[tuple]:
    """(date, code) for each practice statement in one sentence. `pub` is the
    item's date. A statement takes the weekday nearest to it in its clause,
    and that weekday is the newest such day on or before `pub`. A headline
    statement that names no day takes `pub`; a story statement that names no
    day is dropped. A story sentence often speaks of a teammate, so with
    `last_name` a story statement counts only when the sentence opens with
    the player ("He", "His", or his name in the first words) or his name
    stands in the clause ahead of the statement."""
    from datetime import timedelta  # noqa: PLC0415

    out: list[tuple] = []
    low = (text or "").lower()
    all_days = list(_DAY.finditer(low))
    who = (last_name or "").lower()
    opens = headline or not who or low.startswith(("he ", "his ")) or who in low[:40]
    pos = 0
    in_context = bool(_CONTEXT.search(low))
    for raw in _CLAUSE.split(low):
        at = low.find(raw, pos)
        pos = at + len(raw)
        if not raw or not in_context:
            continue
        own_context = bool(_CONTEXT.search(raw))
        days = list(_DAY.finditer(raw))
        found = [(m, m.group(0).split("/")[-1].strip().upper()) for m in _REGIMEN.finditer(raw)]
        clause = _REGIMEN.sub(lambda m: " " * len(m.group(0)), raw)
        found += [(m, code) for code, rx in _NEWS_CODES for m in rx.finditer(clause)]
        for m, code in found:
            before = clause[:m.start()]
            if _CUE.search(before) or (code == "DNP" and _TEAM_SUBJECT.search(before)):
                continue
            if code != "DNP" and _NEGATED.search(before):
                continue   # "was not a full participant" says only what he was not
            if not own_context and not (code == "LP" and _LIMITED_VERB.search(before)):
                continue   # "being limited Thursday" borrows the sentence's practice word; "a limited role" does not
            if not headline and (_CUE_STORY.search(before) or not (opens or who in before)):
                continue
            day = None
            gaps = [d.start() - m.end() if d.start() >= m.end() else m.start() - d.end() for d in days]
            near = [k for k, g in enumerate(gaps) if (g <= DAY_REACH if days[k].start() >= m.end() else
                                                      g <= DAY_REACH_BEFORE and "," not in clause[days[k].end():m.start()])]
            if near:
                i = min(near, key=lambda k: (gaps[k], days[k].start() < m.end()))
                while i + 1 < len(days):
                    gap = clause[days[i].end():days[i + 1].start()]
                    more = clause[days[i + 1].end():days[i + 2].start()] if i + 2 < len(days) else ""
                    if not (_DAY_AND.match(gap) or (_DAY_COMMA.match(gap) and (_DAY_AND.match(more) or _DAY_COMMA.match(more)))):
                        break
                    i += 1
                day = days[i].group(1)
            elif headline and not days:
                earlier = [d for d in all_days if d.end() <= at + m.start()]
                day = earlier[-1].group(1) if earlier else ""
            if day is None:
                continue
            when = pub - timedelta(days=(pub.weekday() - _DAY_NAMES.index(day)) % 7) if day else pub
            out.append((when, code))
    return out


def item_practice(item: dict, week_start, n: int = NEWS_SENTENCES, last_name: str | None = None) -> tuple | None:
    """(code, date) of the latest practice day that one news item reports, or
    None. The headline is read, then the first `n` story sentences (under
    sentence_days()'s `last_name` rule). A day before `week_start` is dropped. On one day the
    headline wins over the story, and two codes left on one day cancel."""
    from datetime import datetime  # noqa: PLC0415
    from zoneinfo import ZoneInfo  # noqa: PLC0415

    try:
        pub = datetime.fromisoformat(str(item.get("published")).replace("Z", "+00:00")).astimezone(
            ZoneInfo("America/Chicago")).date()
    except ValueError:
        return None
    by_day: dict = {}
    for when, code in sentence_days(item.get("headline"), pub, headline=True):
        if when >= week_start:
            by_day.setdefault(when, set()).add(code)
    head_days = set(by_day)
    for sentence in _sentences(item.get("story") or "", n):
        for when, code in sentence_days(sentence, pub, headline=False, last_name=last_name):
            if when >= week_start and when not in head_days:
                by_day.setdefault(when, set()).add(code)
    for when in sorted(by_day, reverse=True):
        if len(by_day[when]) == 1:
            return next(iter(by_day[when])), when
        return None
    return None


def news_code(headline: str | None) -> str | None:
    """DNP, LP or FP from one headline, with no date rules: the code of the
    last practice statement in it, or None."""
    from datetime import date  # noqa: PLC0415

    got = sentence_days(headline, date(2000, 1, 1), headline=True)
    return got[-1][1] if got else None


def news_practice(items: list[dict], since_ms: int, n: int = NEWS_SENTENCES,
                  last_name: str | None = None) -> tuple[str, str, str] | None:
    """(code, practice day, published) for the latest practice day that the
    items report (item_practice), or None. `items` are espn news feed rows
    ({"published": ISO, "headline": str, "story": str}) in any order;
    `since_ms` is the start of the NFL week. Between two items on one
    practice day, the one published later wins."""
    from datetime import datetime  # noqa: PLC0415
    from zoneinfo import ZoneInfo  # noqa: PLC0415

    week_start = datetime.fromtimestamp(since_ms / 1000, ZoneInfo("America/Chicago")).date()
    best = None
    for it in items:
        got = item_practice(it, week_start, n, last_name)
        if not got:
            continue
        rank = (got[1], str(it.get("published")))
        if best is None or rank > best[0]:
            best = (rank, got[0])
    return (best[1], best[0][0].isoformat(), best[0][1]) if best else None


def pick_practice(base: str | None, base_changed: float | None, news: tuple[str, str, str] | None,
                  base_day: str) -> tuple[str | None, str]:
    """(code, source) for one player. `base` is his line in the official
    report (or nflverse's copy of it), `base_day` the newest practice day
    that source can hold (today for the live page, yesterday for nflverse's
    daily build) and `base_changed` the time his club's report last changed,
    when that is known. The news line wins only while it is the newer word:
    it reports a practice on or after `base_day`, and the club's report has
    not changed since the line was published. So a beat line read at
    practice gives way when the report posts, and a wrong read of the news
    is gone at midnight at the latest. With no base line, a news line of
    this week stands."""
    from datetime import datetime  # noqa: PLC0415

    if not news:
        return base, "report" if base else "none"
    if base is None:
        return news[0], "news"
    if news[1] < base_day:
        return base, "report"
    if base_changed is not None:
        try:
            published = datetime.fromisoformat(news[2].replace("Z", "+00:00")).timestamp()
        except ValueError:
            return base, "report"
        if published <= base_changed:
            return base, "report"
    return news[0], "news"

if __name__ == "__main__":
    t = build()
    print(f"injury: clean ratio {t['clean_ratio']}; {len(t['cells'])} cells -> {TABLE}")
    for key in sorted(t["cells"]):
        if key.startswith("ALL|") or key.endswith("|*"):
            c = t["cells"][key]
            print(f"  {key:16} n {c['n']:6d}  P(play) {c['p_play']:.3f} {c['ci']}  ratio {c.get('ratio', '-')} (n {c.get('ratio_n', '-')})")
