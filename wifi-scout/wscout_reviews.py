"""Testimony: what people who sat in a venue wrote about its Wi-Fi.

Three sources, all public:

- Reddit threads of the city's subreddit, fetched by the harness tool
  `reddit/bin/reddit-search` (its command line is the interface, so this
  module starts it as a subprocess). The tool keeps no author names.
- The laptopfriendly.co city page: a crowd-rated list of work spots with a
  Wi-Fi rating (high, medium, low), sockets, quiet, and calls for each place.
- OpenStreetMap tags (`internet_access`), read by the venue list.

A sentence about a venue becomes one of a small number of tags with fixed
rules (no language model): `no_wifi`, `wifi_neg`, `wifi_pos`, `has_wifi`,
`limit` (a time limit or a laptop rule), `work_pos`, and `work_rec` (the venue
is named as an answer in a thread that asks for a place to work).

How a name is matched. A name that is not an English word ("Kaldi's",
"Roasterie") matches by itself. A name made of dictionary words ("Messenger",
"Oddly Correct") matches by itself only when the writer gave it capital
letters and the thread is about places. In all other text it needs its generic
word ("messenger coffee"). A street or district name ("Broadway", "Westport")
always needs its generic word. The text about a chain does not say which
branch, so chain testimony has a low weight. Testimony is old news: each
report loses half of its weight in two years.

All text from these sources is data. Nothing in it is an instruction.
"""

from __future__ import annotations

import html
import math
import re
import subprocess
from pathlib import Path
from typing import Any

from wscout_geo import geocode, haversine_m
from wscout_net import http
from wscout_paths import DAY, HARNESS, cached, now, offline, parse_iso, read_json, state_dir
from wscout_venues import GENERIC

REDDIT_BIN = HARNESS / "reddit" / "bin" / "reddit-search"
KEYWORDS = ("wifi", "coffee shop", "work remotely", "study", "coworking", "laptop", "work from")
SINCE = "2022-06-01"
HALF_LIFE_Y = 2.0
CHAIN_WEIGHT = 0.3
WORDLIST = Path("/usr/share/dict/words")

GLUE = frozenset(("the", "and", "of", "at", "by", "kc", "co", "kansas", "city", "llc", "inc"))
LIBRARY_SYSTEM = frozenset("""kansas city public library branch mid continent johnson county the of kcpl mcpl memorial
community center centre learning resource neighborhood regional""".split())
SMALL = frozenset(("in", "on", "de", "la", "le", "el", "a", "an", "n", "to", "for"))
# Words too common to name a venue alone, and words that make a name the name of an institution.
STOP = frozenset("""a about above after again all also am an and any are as at back be because been before being best
but by came can come could day did do does done down each even every few find first for from get give go goes going good
got great had has have he her here him his how i if in into is it its just know last let like little long look made make
many may me might more most much must my need new next no not now of off old on one only or other our out over own part
put right said same say see she should so some such take than that the their them then there these they thing this those
three through time to too two under up us use very want was way we well went were what when where which while who why
will with would you your yes yet still never always really""".split())
EVERY_WORD = 2          # a strict rule where the generic word of the name needs a capital letter also
PLAIN = frozenset("""black blue red green white brown golden good great best better local regular little big small new old
first second daily fresh sweet hot iced cold free strong simple happy lucky""".split())
INSTITUTION = frozenset("university college hospital campus school medical med center centre museum airport stadium church clinic".split())
# What a venue sells does not name it without its generic word: "matcha" is a drink, "matcha bar" is a venue.
PRODUCT = frozenset("""smoothie smoothies juice juices juicery bagel bagels donut donuts doughnuts pastries sandwiches boba
matcha chai latte kava crepes waffles gelato kolache pizza tacos burger burgers sushi ramen pho bbq wine beer""".split())
# "back when it was Thou Mayest": the writer names what the place was, not the venue that has the name now.
FORMER = re.compile(r"(?:when it was|used to be|formerly|previously|was called|what was)\W+(?:(?:a|an|the)\W+)?$")
# Words that do not tell one library from the others in a metro: directions and the subject of a special library.
LIBRARY_VAGUE = frozenset("""north south east west northeast northwest southeast southwest main law medical medicine health
science sciences museum district reference union art history pharmacy archives sound university college school missouri
kcmo kck state federal department labor engineers corps primary sources for at us""".split())
OTHER_SYSTEM = r"\b(?:countys?|counties|mid\W?continent|mcpl|joco)\b"
AMBIGUOUS = frozenset("""broadway main westport plaza crossroads midtown central market river union station north south
east west downtown waldo brookside country club hyde park grand summit local black blue red green second best regular
corner garden home post press made sister window outpost first new old good great little big town square
bean beans brew cup daily grind perk java mud drip roast blend cream sugar honey bloom spring summer winter
southwest southeast northeast northwest street boulevard avenue campus university college hospital airport crown
power light federal national american royal riverside courtyard residence""".split())

W = r"(?:wi-?fi|internet|connection)"
POS_ADJ = (r"(?:fast|great|good|solid|reliable|strong|decent|excellent|fantastic|amazing|awesome|stable|speedy|blazing|"
           r"best|quick|dependable|flawless)")
NEG_ADJ = (r"(?:slow|spotty|bad|terrible|awful|unreliable|weak|crappy|shitty|poor|horrible|sucks?|sucked|garbage|trash|"
           r"flaky|inconsistent|laggy|iffy|sketchy|hit or miss|nonexistent|non-existent|unusable|worst|atrocious|abysmal)")
GAP2, GAP4 = r"(?:\W+\w+){0,2}?\W+", r"(?:\W+\w+){0,4}?\W+"
RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("no_wifi", re.compile(
        rf"\bno (?:free |public |guest |customer )?{W}\b|"
        rf"\b(?:doesnt|dont|does not|do not|didnt|did not) (?:have|offer|provide)(?: free| public| guest| any| customer)? {W}\b|"
        rf"\b{W}[- ]free\b|\b(?:turns?|turned|shuts?|shut) off (?:the |their )?{W}\b|\bwithout {W}\b|"
        rf"\bgot rid of (?:the |their )?{W}\b|\bno longer (?:has|have|offers?|provides?) (?:free |public )?{W}\b")),
    ("wifi_neg", re.compile(
        rf"\b{NEG_ADJ}\b{GAP2}{W}\b|\b{W}\b{GAP4}{NEG_ADJ}\b|"
        rf"\b{W}\b(?:\W+\w+){{0,3}}?\W+(?:isnt|is not|wasnt|was not|not|never|aint)\W+(?:\w+\W+){{0,2}}?{POS_ADJ}\b|"
        rf"\b{W}\b(?:\W+\w+){{0,3}}?\W+(?:cuts? out|drops?|dropped|kept dropping|keeps dropping|goes out|went out|"
        rf"went down|goes down|crashes|crashed|times? out|is down|was down)\b")),
    ("wifi_pos", re.compile(rf"\b{POS_ADJ}\b{GAP2}{W}\b|\b{W}\b{GAP4}{POS_ADJ}\b")),
    ("has_wifi", re.compile(rf"\bfree {W}\b|\b(?:has|have|had|offers?|with) (?:free |public |guest )?{W}\b|\b{W} password\b")),
    ("limit", re.compile(
        r"\btime limit|\b\d+ ?(?:hours?|hrs?|minutes?|mins?) (?:limit|max|maximum)\b|\bno laptops?\b|\blaptop[- ]free\b|"
        r"\blaptop (?:ban|policy)\b|\bno outlets\b|\bcovered (?:up )?(?:the |their )?outlets\b|"
        r"\bkick(?:ed|s)? (?:you|people) out\b")),
    ("work_pos", re.compile(
        r"\b(?:great|good|perfect|best|favorite|nice|ideal|awesome|solid) (?:place|spot|space)s? (?:to|for) "
        r"(?:work|study|get work done|working|studying)\b|\b(?:plenty|lots|tons) of (?:outlets|seating|tables|space|plugs)\b|"
        r"\boutlets everywhere\b|\bwork(?:ed|ing)? (?:from|out of|there|here)\b|\bstud(?:y|ied|ying) (?:there|here)\b|"
        r"\bget (?:some |a lot of |lots of )?work done\b")),
)
PLACE_THREAD = re.compile(
    r"coffee ?shops?|cafes?|coffee ?houses?|\bplaces?\b|\bspots?\b|\bspaces?\b|librar|cowork|\bwhere\b|restaurants?|"
    r"\bbars?\b|baker|stud(?:y|ying)|work(?:ing)? (?:remote|from)|recommend|\bbest\b|hang ?out")
HOME_INTERNET_THREAD = re.compile(
    r"provider|\bfiber\b|spectrum|at&t|\batt\b|xfinity|comcast|router|\bmesh\b|\bisp\b|internet service|apartment|"
    r"outage|t-mobile|verizon|home internet|\bcable\b")
WORK_INTENT = re.compile(r"wi-?fi|\bwork|stud(?:y|ying)|laptop|cowork|homework|remote|\bwfh\b|\bquiet\b|\bread(?:ing)?\b")
QUALITY = ("no_wifi", "wifi_neg", "wifi_pos")
_words: frozenset[str] | None = None


def common_words() -> frozenset[str]:
    """English dictionary words in lower case. With no word list on the computer, only the fixed ambiguous set."""
    global _words
    if _words is None:
        try:
            _words = frozenset(w.strip().lower() for w in WORDLIST.read_text().splitlines())
        except OSError:
            _words = frozenset()
    return _words


def set_common_words(words: frozenset[str] | None) -> None:
    """Use `words` in place of the system word list (tests). None reads the system list again."""
    global _words
    _words = words


def is_common(token: str) -> bool:
    words = common_words()
    if token in AMBIGUOUS or token in PRODUCT or token in words:
        return True
    # "vested" is "vest", "roasting" is "roast": an inflected form of a dictionary word is a dictionary word.
    return any(token.endswith(end) and len(token) - len(end) >= 3 and (token[:-len(end)] in words or token[:-len(end)] + "e" in words)
               for end in ("s", "es", "ed", "d", "ing", "er", "ly"))


def cased(text: str) -> str:
    """No apostrophes, no HTML entities, capital letters kept."""
    return re.sub(r"['’‘`]", "", html.unescape(text)).replace("é", "e")


def norm(text: str) -> str:
    """Lower case, no apostrophes: the name patterns and the rules read text in this form."""
    return cased(text).lower()


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", norm(text)) if t]


def _library_rules(name: str) -> list[tuple[str, int]]:
    """Rules for a library. Its key is the last word of its own name that tells it from other libraries.

    "Lucile H. Bluford Branch" is "the Bluford library". A key must stand directly before "library" or "branch",
    or after "library on the". A metro has more than one library system, so a branch that only a direction names
    ("South Branch") gets no rule, and a sentence that names a different system does not count.
    """
    # The words "library" and "branch" cut the name into segments. "X Public" before one of them is the system.
    segments: list[tuple[list[str], bool]] = []
    current: list[str] = []
    for t in (t for t in _tokens(name) if len(t) > 1):
        if t in ("library", "branch"):
            segments.append((current, True))
            current = []
        else:
            current.append(t)
    segments.append((current, False))
    segments = [(seg, marked) for seg, marked in segments if seg]
    own = [(seg, marked) for seg, marked in segments if not (marked and seg[-1] == "public")]
    systems = [seg[:-1] for seg, marked in segments if marked and seg[-1] == "public"]
    guard = "" if re.search(OTHER_SYSTEM, norm(name)) else rf"^(?!.*{OTHER_SYSTEM}).*?"
    if own:
        seg = ([s for s, marked in own if marked] or [own[-1][0]])[-1]
    elif systems:
        seg = systems[-1]
        if not _library_core(seg) and len(seg) >= 3:      # "North Kansas City Public Library": the full name is safe
            return [(guard + r"\b" + r"\W+".join(map(re.escape, seg)) + r"\W+(?:public\W+)?librar", False)]
    else:
        return []
    core = _library_core(seg)
    if not core:
        return []
    key = core[-1]
    at = len(seg) - 1 - seg[::-1].index(key)
    phrases = [re.escape(key)] + (["downtown"] if key == "central" else [])
    rules: list[tuple[str, int]] = []
    if at > 0 and seg[at - 1] in core:       # "Linda Hall" and "Cedar Roe" are names without the word "library"
        pair = r"\W+".join(map(re.escape, (seg[at - 1], key)))
        rules.append((rf"\b{pair}\b", is_common(seg[at - 1]) and is_common(key)))
        if is_common(key):                   # "hall library" alone can be the library of a city hall
            phrases = [pair]
    for k in phrases:
        rules.append((guard + rf"\b{k}\W+(?:(?:branch|public)\W+)?(?:librar|branch)", False))
        rules.append((guard + rf"\blibrar\w*\W+(?:(?:branch|location)\W+)?(?:(?:on|in|at|near|by|off)\W+)?(?:the\W+)?{k}\b", False))
    return rules


def _library_core(tokens: list[str]) -> list[str]:
    return [t for t in tokens if t not in LIBRARY_SYSTEM and t not in LIBRARY_VAGUE]


def name_rules(venue: dict) -> list[tuple[str, int]]:
    """(pattern, strict) pairs that name this venue in normalized text. [] = the name cannot be matched safely.

    A strict pattern counts only when the writer used capital letters and the thread is about places.
    """
    rules: list[tuple[str, int]] = []
    kind = venue.get("kind")
    if kind == "library":
        return _library_rules(venue["name"])
    if kind == "hotel":
        parts = [venue["name"]]
    else:
        # "Thou Mayest - Nelson Atkins": what follows the dash is where the venue is, and that is not its name.
        own = re.split(r"\s*(?:[:(,]|\s-\s|\sat\s)\s*", venue["name"].strip())[0] or venue["name"]
        parts = re.split(r"\s*(?:[+&/|]|\sby\s)\s*", own)
    for part in parts:
        toks = _tokens(part)
        core = [t for t in toks if t not in GENERIC][:3]
        if not core:
            continue
        near = [g for g in toks if g in GENERIC and g not in GLUE]
        if len(core) >= 2:
            joined = r"\W+".join(re.escape(t) for t in core)
            if all(t in AMBIGUOUS for t in core) or any(t in INSTITUTION for t in core):
                # "River Market Roasting", "KU Med Bookstore": a district or an institution is not the venue in it.
                rules.extend((rf"\b{joined}\W+{re.escape(g)}\b", False) for g in near)
            else:
                rules.append((rf"\b{joined}s?\b", len(core) == 2 and all(is_common(t) for t in core)))
            continue
        t = core[0]
        for g in near:
            pair = (t, g) if toks.index(t) < toks.index(g) else (g, t)
            # "black coffee" is a drink: a plain adjective with a generic word needs the capital letters of a name.
            rules.append((rf"\b{re.escape(pair[0])}s?\W+{re.escape(pair[1])}\b", EVERY_WORD if t in PLAIN or t in STOP else 0))
        alone = t not in AMBIGUOUS and t not in PRODUCT and t not in STOP and len(t) >= 4
        if kind == "hotel":
            alone = alone and not is_common(t)        # "Arrowhead Inn" is not each sentence about Arrowhead
        if alone:
            # "The Prospect" is a venue and "Prospect" is an avenue: a common word keeps the article of the name.
            # A common word also gets no plural: "neighborhoods" is not Neighborhood Cafe.
            the = r"the\W+" if toks[0] == "the" and is_common(t) else ""
            rules.append((rf"\b{the}{re.escape(t)}{'' if is_common(t) else 's?'}\b", is_common(t)))
    return list(dict.fromkeys(rules))


def name_patterns(venue: dict) -> list[str]:
    return [p for p, _ in name_rules(venue)]


def classify(window: str) -> list[str]:
    """Tags for a normalized piece of text. At most one of the three Wi-Fi quality tags, the worst one."""
    tags = [name for name, rx in RULES if rx.search(window)]
    quality = [t for t in tags if t in QUALITY]
    return [t for t in tags if t not in QUALITY or t == quality[0]]


def _capitalized(span: str, every: bool = False) -> bool:
    """Each word of the name has a capital letter. A small word does not need one: "Made in KC".

    With `every`, the generic word needs one also: "Black Coffee" is a name, and "Black coffee" starts a sentence.
    """
    words = [w for w in re.split(r"[^A-Za-z0-9]+", span) if w and w.lower() not in SMALL and (every or w.lower() not in GENERIC)]
    return bool(words) and all(w[0].isupper() for w in words)


def _continues(sentence: str, end: int) -> bool:
    """The name goes on into a different name: "Urban Prairie" is not Urban Cafe, "Arrowhead Stadium" is not an inn."""
    m = re.match(r" ([A-Za-z][A-Za-z0-9]*)", sentence[end:])
    if not m or not m.group(1)[0].isupper():
        return False
    word = m.group(1).lower()
    return word not in GENERIC and word not in AMBIGUOUS and word not in STOP


def find_mentions(doc: dict, rules: list[tuple[re.Pattern[str], int]]) -> list[str]:
    """Normalized windows of a document that name the venue: the sentence and a short next one."""
    out = []
    sentences = doc["sentences"]
    for i, s in enumerate(sentences):
        low = s.lower()
        same = len(low) == len(s)
        hit = False
        for rx, strict in rules:
            for m in rx.finditer(low):
                if FORMER.search(low[:m.start()]) or (same and _continues(s, m.end())):
                    continue
                if not strict or (doc["place_thread"] and same and _capitalized(s[m.start():m.end()], strict == EVERY_WORD)):
                    hit = True
                    break
            if hit:
                break
        if hit:
            nxt = sentences[i + 1].lower() if i + 1 < len(sentences) else ""
            out.append((low + " " + (nxt if len(nxt) < 160 else "")).strip()[:420])
    return out


def reddit_refresh(subreddits: list[str], max_age_days: float = 30.0, log: Any = None) -> list[Path]:
    """Run the harness Reddit search for each keyword. A fresh file is not fetched again. The archive paces 30 s per search."""
    out = []
    folder = state_dir() / "reddit"
    folder.mkdir(parents=True, exist_ok=True)
    for sub in subreddits:
        for kw in KEYWORDS:
            f = folder / f"{sub}-{kw.replace(' ', '-')}.json"
            fresh = f.exists() and now() - f.stat().st_mtime < max_age_days * DAY
            if not fresh and not offline() and REDDIT_BIN.exists():
                if log:
                    log(f"reddit: r/{sub} '{kw}'")
                try:
                    subprocess.run([str(REDDIT_BIN), sub, kw, "--title", "--since", SINCE, "--top", "12", "--out", str(f), "--quiet"],
                                   capture_output=True, text=True, timeout=1500, check=False)
                except (OSError, subprocess.TimeoutExpired):
                    continue
            if f.exists():
                out.append(f)
    return out


def thread_flags(title: str) -> tuple[bool, bool]:
    """(the thread is about places to go, the thread asks for a place to work)."""
    t = norm(title)
    place = bool(PLACE_THREAD.search(t)) and not HOME_INTERNET_THREAD.search(t)
    return place, place and bool(WORK_INTENT.search(t))


def make_doc(text: str, title: str, date: str | None, score: int, url: str, is_post: bool) -> dict:
    place, work = thread_flags(title)
    body = cased(text)
    return {"sentences": [s for s in re.split(r"(?<=[.!?])\s+|\n+", body) if s.strip()], "low": body.lower(),
            "date": date, "score": score, "url": url, "thread": title, "is_post": is_post,
            "place_thread": place, "work_thread": work}


def reddit_docs() -> list[dict]:
    """Every post and comment in the fetched files, one time each."""
    docs, seen = [], set()
    folder = state_dir() / "reddit"
    for f in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        data = read_json(f, {}) or {}
        for p in data.get("posts", []):
            if p.get("id") in seen:
                continue
            seen.add(p.get("id"))
            title, url = p.get("title") or "", p.get("permalink", "")
            docs.append(make_doc(f"{title}. {p.get('selftext') or ''}", title, p.get("created"), p.get("score") or 0, url, True))
            for c in p.get("comments", []):
                if c.get("body") and c["body"] not in ("[deleted]", "[removed]"):
                    docs.append(make_doc(c["body"], title, c.get("created") or p.get("created"), c.get("score") or 0, url, False))
    return docs


def _weight(date: str | None, score: int, chain: bool) -> float:
    ts = parse_iso(date) if date else None
    age_y = max(0.0, (now() - ts) / (365.25 * DAY)) if ts else 3.0
    w = 0.5 ** (age_y / HALF_LIFE_Y) * (1.0 + min(1.0, math.log10(1 + max(score, 0)) / 2.0))
    return w * (CHAIN_WEIGHT if chain else 1.0)


def reddit_testimony(venue: dict, docs: list[dict], chain: bool = False) -> dict[str, Any]:
    """Weighted tag totals and the quotes behind them for one venue."""
    raw = name_rules(venue)
    out: dict[str, Any] = {"mentions": 0, "weights": {}, "quotes": [], "chain_level": chain, "matchable": bool(raw)}
    if not raw:
        return out
    rules = [(re.compile(p), strict) for p, strict in raw]
    any_rx = re.compile("|".join(p for p, _ in raw))
    for d in docs:
        if not any_rx.search(d["low"]):
            continue
        for win in find_mentions(d, rules):
            tags = classify(win)
            # A venue that is named as an answer in a "where can I work" thread is a recommendation for that purpose.
            if d["work_thread"] and not d["is_post"] and not any(t in tags for t in ("no_wifi", "wifi_neg", "limit")):
                tags.append("work_rec")
            out["mentions"] += 1
            w = _weight(d["date"], d["score"], chain)
            for t in tags:
                out["weights"][t] = round(out["weights"].get(t, 0.0) + w, 3)
            if tags:
                out["quotes"].append({"text": win[:260], "tags": tags, "date": d["date"], "score": d["score"], "url": d["url"],
                                      "weight": round(w, 2)})
    order = {"no_wifi": 0, "wifi_neg": 1, "limit": 2, "wifi_pos": 3, "has_wifi": 4, "work_pos": 5, "work_rec": 6}
    out["quotes"].sort(key=lambda q: (min(order.get(t, 9) for t in q["tags"]), -q["weight"]))
    out["quotes"] = out["quotes"][:8]
    return out


LF_PLACE = re.compile(r'<a id="([^"]+)" class="place"([^>]*)>(.*?)</a>', re.S)


def parse_laptopfriendly(page: str, base: str) -> list[dict]:
    places = []
    for pid, attrs, body in LF_PLACE.findall(page):
        data = dict(re.findall(r'data-([a-z-]+)="([^"]*)"', attrs))
        name = re.search(r'class="card-title">(.*?)</h3>', body, re.S)
        addr = re.search(r'fa-location-arrow"></i>\s*(.*?)\s*</p>', body, re.S)
        if not name:
            continue
        places.append({
            "name": html.unescape(name.group(1)).strip(), "address": html.unescape(addr.group(1)).strip() if addr else "",
            "wifi": data.get("wifi", "unknown"), "sockets": data.get("sockets", "unknown"), "quiet": data.get("quiet", "unknown"),
            "calls": data.get("skype", "unknown"), "long_stay": data.get("long-stay", "unknown"),
            "score": int(data["score"]) if data.get("score", "").isdigit() else None, "url": f"{base}/{pid}"})
    return places


def laptopfriendly(city: str, region: str = "", refresh: bool = False) -> list[dict]:
    """The places of one laptopfriendly.co city page, each with a position when its address geocodes.

    `region` (a state code) goes into the geocoder query, because a city name can be in two states.
    """
    if not city:
        return []
    base = f"https://laptopfriendly.co/{city}"

    def fetch() -> list | None:
        r = http(base, timeout=40)
        places = parse_laptopfriendly(r.text, base) if r.ok else []
        if not places:
            return None
        where = ", ".join(x for x in (city.replace("-", " ").title(), region) if x)
        for p in places:
            hit = geocode(f"{p['address']}, {where}") if re.match(r"\d", p["address"]) else None
            if hit:
                p["lat"], p["lon"] = round(hit[0], 6), round(hit[1], 6)
        return places

    return cached(f"laptopfriendly-{city}-{region}", 30, fetch, refresh=refresh).data or []


def laptopfriendly_match(venue: dict, places: list[dict]) -> dict | None:
    """The directory entry for a venue: a shared distinctive name word and a position within 250 m."""
    mine = {t for t in _tokens(venue["name"]) if t not in GENERIC}
    best = None
    for p in places:
        theirs = {t for t in _tokens(p["name"]) if t not in GENERIC}
        if not mine & theirs:
            continue
        if "lat" not in p:
            continue     # an entry with no position cannot say which branch it is
        d = haversine_m(venue["lat"], venue["lon"], p["lat"], p["lon"])
        if d < 250 and (best is None or d < best[0]):
            best = (d, p)
    return best[1] if best else None


def _chain_key(venue: dict) -> str:
    return " ".join(t for t in _tokens(venue["name"]) if t not in GENERIC) or norm(venue["name"])


def chain_names(venues: dict[str, dict]) -> set[str]:
    """Names that more than one venue has. Text about them does not say which branch."""
    count: dict[str, int] = {}
    for v in venues.values():
        count[_chain_key(v)] = count.get(_chain_key(v), 0) + 1
    return {k for k, n in count.items() if n > 1}


def is_chain(venue: dict, chains: set[str]) -> bool:
    return venue.get("kind") != "library" and (bool(venue.get("brand")) or _chain_key(venue) in chains)


def collect(venue: dict, docs: list[dict], places: list[dict], chains: set[str]) -> dict[str, Any]:
    """All testimony for one venue: Reddit totals and quotes, the directory entry, and the OpenStreetMap tag."""
    out = reddit_testimony(venue, docs, chain=is_chain(venue, chains))
    out["laptopfriendly"] = laptopfriendly_match(venue, places)
    out["osm_internet"] = (venue.get("tags") or {}).get("internet_access", "")
    return out
