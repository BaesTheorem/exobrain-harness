"""Tests for news/news_publish.py: the step that puts the shared edition on the public site.

The site repository is a bare git repository in a temporary folder, and the "public site" of these tests
serves what that repository holds. So a test sees a page as live only when the push put the right bytes
there. No test reaches the network: NEWS_OFFLINE=1 is set, the web and the Discord sender are planted
functions, and the routine lock is a file in the temporary folder.
"""

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from conftest import REPO, load_script

npub = load_script("news/news_publish.py")
ns, npg, ng = npub.ns, npub.npg, npub.ng

DAY = "2026-12-11"
EVE = "2026-12-10"
TEN = datetime(2026, 12, 11, 10, 0)      # 76 minutes after the gate stamp of the planted note
ORIGIN = "https://site.example"
AP = "https://apnews.com/article/portals-b545"
BREIT = "https://www.breitbart.com/tech/2026/12/10/ai-powered/"
KCUR = "https://www.kcur.org/2026-12-10/portal-down"


def note_text(day: str, stamp: str = "08:44 (pass)", lead: str = "Attackers hit state systems on Tuesday.") -> str:
    return f"""---
date: {day}
verified: "{day} {stamp}"
generated: "{day} 07:20"
---

# News Briefing

*Generated 07:20 CST. 11-minute read.*

## Top Stories

### 1. Cyberattacks take down unemployment portals in at least 17 states
{lead}

**How it is framed:**

| Outlet | Headline | Lean |
|--------|----------|------|
| AP | ["Cyberattacks are affecting claims: what you need to know"]({AP}) | Lean Left |
| Breitbart | ["AI-Powered Cyberattacks Disrupt Unemployment Systems"]({BREIT}) | Right |

> **Framing divergence**: Medium. Breitbart's headline states "AI-powered" as fact.

**For you:** Your weekly claim is due on Sunday.

**Sources:** [AP]({AP}) | [Breitbart]({BREIT})

### 2. Car bomb in central Kyiv kills at least four
A blast on Velyka Street killed at least four people.

**Sources:** [AP]({AP})

## In Your Orbit

- **A private item.** It matters because of the interview on Tuesday.

## Kansas City

- **Kansas unemployment portal is down after a cyberattack.** Kansans cannot file claims until it returns. [KCUR]({KCUR})
- **A zone vote is near your street.** The city can vote next week. [KCUR]({KCUR})

## Blind Spots

- **A story that few outlets carried.** Text.

{"Filler so that the note has the size of a real note. " * 30}

*Verification: 12 links tested: 12 answer, 0 behind a bot wall, 0 dead. 2 quoted headlines match their article or feed. A second reader (a model) tested 20 claims against the cited pages: 0 corrected, 0 dismissed after a second look, 0 open. No open finding. news-gate, {day} 08:44.*
"""


PRIVATE = ("weekly claim", "near your street", "A private item", "the interview on Tuesday", "few outlets carried")


def sh(*cmd: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=60)
    assert r.returncode == 0, (cmd, r.stderr)
    return r


class World:
    """A state folder, a notes folder, a site repository, and what the outside is made to do."""

    def __init__(self, tmp: Path, seed: Path):
        self.tmp = tmp
        self.state, self.notes, self.bare, self.clone = tmp / "state", tmp / "notes", tmp / "site.git", tmp / "clone"
        self.state.mkdir()
        self.notes.mkdir()
        self.lock = tmp / "news-briefing.lock"
        self.up = True              # the public site answers
        self.folder = ""            # the folder of the repository that the site serves as /news/
        self.asked: list[str] = []
        self.sent: list[tuple[str, str, bool]] = []
        self.deleted: list[tuple[str, str]] = []
        self.alerts: list[str] = []
        self.send_fails = False
        shutil.copytree(seed, self.bare)
        self.config()

    def config(self, **over) -> dict:
        cfg = {"publish": True,
               "site": {"origin": ORIGIN, "base": "/news/"},
               "repo": {"remote": str(self.bare), "clone": str(self.clone), "branch": "main", "folder": ""},
               "discord": {"enabled": True, "channel": "C1", "silent": True, "until_hour": 21},
               "private_terms": []}
        for key, value in over.items():
            cfg[key] = {**cfg[key], **value} if isinstance(value, dict) else value
        (self.state / "share-config.json").write_text(json.dumps(cfg))
        return cfg

    def write(self, day: str = DAY, gate: bool = True, **kw) -> Path:
        path = self.notes / f"{day}.md"
        path.write_text(note_text(day, **kw))
        if gate:
            self.gate(day)
        return path

    def gate(self, day: str = DAY) -> None:
        """What a gate run with --fix leaves: the hash of the shared sections of the note as it is now."""
        lines = (self.notes / f"{day}.md").read_text().splitlines()
        npub.write_json(ng.report_path(day), {"counts": {"shared_sha": ns.shared_hash(lines)}})

    def remote(self, path: str) -> bytes | None:
        r = subprocess.run(["git", "-C", str(self.bare), "show", f"main:{path}"], capture_output=True, timeout=60)
        return r.stdout if r.returncode == 0 else None

    def files(self) -> list[str]:
        return sh("git", "-C", str(self.bare), "ls-tree", "-r", "--name-only", "main").stdout.decode().split()

    def log(self) -> list[str]:
        return sh("git", "-C", str(self.bare), "log", "--format=%an <%ae> %s", "main").stdout.decode().strip().splitlines()

    def web(self, url: str) -> tuple[int, bytes]:
        self.asked.append(url)
        if not self.up or not url.startswith(ORIGIN + "/news/"):
            return 0, b""
        path = url[len(ORIGIN + "/news/"):].split("?")[0]
        body = self.remote(self.folder + (path + "index.html" if path.endswith("/") or not path else path))
        return (200, body) if body is not None else (404, b"")

    def send(self, channel: str, text: str, silent: bool) -> str:
        if self.send_fails:
            raise npub.Failed("planted: HTTP 403 from Discord")
        self.sent.append((channel, text, silent))
        return f"M{len(self.sent)}"

    def delete(self, channel: str, message_id: str) -> bool:
        self.deleted.append((channel, message_id))
        return True

    def alert(self, message: str, address: str, context: str) -> bool:
        self.alerts.append(message)
        return True

    def publish(self, day: str | None = None, now: datetime = TEN, **kw):
        return npub.publish(day, now=now, fetch=self.web, send=self.send, alert=self.alert, wait=0, sleep=lambda s: None, **kw)

    def rec(self, day: str = DAY) -> dict:
        return npub.load_state()["days"].get(day, {})


@pytest.fixture(scope="session")
def seed(tmp_path_factory) -> Path:
    """A site repository with one commit. Each test gets a copy of it."""
    root = tmp_path_factory.mktemp("site-seed")
    bare, work = root / "site.git", root / "work"
    sh("git", "init", "--quiet", "--bare", "--initial-branch", "main", str(bare))
    sh("git", "clone", "--quiet", str(bare), str(work))
    (work / "other.txt").write_text("a file of the repository that is not a page\n")
    sh("git", "add", "-A", cwd=work)
    sh("git", "-c", "user.name=seed", "-c", "user.email=seed@localhost.invalid", "commit", "--quiet", "-m", "seed", cwd=work)
    sh("git", "push", "--quiet", "origin", "HEAD:main", cwd=work)
    return bare


@pytest.fixture
def w(tmp_path, monkeypatch, seed) -> World:
    monkeypatch.setenv("NEWS_OFFLINE", "1")
    monkeypatch.setenv("NEWS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("NEWS_NOTES_DIR", str(tmp_path / "notes"))
    monkeypatch.setattr(ng, "ROUTINE_LOCK", tmp_path / "news-briefing.lock")
    monkeypatch.setattr(npub.nd, "send_banner", lambda *a, **k: pytest.fail("a test raised a real banner"))
    monkeypatch.setattr(npub.subprocess, "run", guard(npub.subprocess.run))
    return World(tmp_path, seed)


def guard(real):
    """No process of these tests is the Discord sender or the notifier: such a call is a fault."""
    def run(cmd, *a, **k):
        assert not [c for c in cmd if "discord-send" in str(c) or "mist-notify" in str(c)], f"a test started {cmd[:3]}"
        return real(cmd, *a, **k)
    return run


# ---------------------------------------------------------------- off, and not ready

def test_with_no_config_publish_is_off_and_touches_nothing(w):
    (w.state / "share-config.json").unlink()
    w.write()
    out = w.publish()
    assert (out.code, out.line) == (0, 'publish: off (share-config.json has "publish": false)')
    assert not w.clone.exists() and not (w.state / "site").exists() and not npub.state_path().exists()
    assert w.asked == [] and w.sent == [] and w.files() == ["other.txt"]


def test_config_takes_a_value_of_the_wrong_kind_as_its_default(w):
    (w.state / "share-config.json").write_text(json.dumps({"publish": "yes", "site": "x", "private_terms": ["a", " ", 7], "backfill_days": "2"}))
    cfg = npub.config()
    assert cfg["publish"] is False and cfg["site"] == npub.DEFAULTS["site"] and cfg["private_terms"] == ["a", "7"] and cfg["backfill_days"] == 2
    (w.state / "share-config.json").write_text("[1, 2]")
    assert npub.config()["publish"] is False and npub.config()["discord"]["enabled"] is False


@pytest.mark.parametrize("case, line", [
    ("no note", f"publish: none (no note for {DAY})"),
    ("failed", f"publish: none (the note of {DAY} did not pass the gate ({DAY} 08:44 (2 open)))"),
    ("locked", "publish: wait (the news-briefing routine is at work)"),
    ("no hash", f"publish: wait (the gate report of {DAY} has no hash of the shared sections. Run news-gate on the note)"),
    ("changed", f"publish: wait (the shared sections of {DAY} changed after the gate run. Run news-gate on the note)"),
    ("no stamp", f"publish: wait (the note of {DAY} is UNVERIFIED)"),
])
def test_note_that_is_not_ready_does_not_go_out(w, case, line):
    if case == "failed":
        w.write(stamp="08:44 (2 open)")
    elif case == "locked":
        w.write()
        w.lock.mkdir()
    elif case == "no hash":
        w.write(gate=False)
    elif case == "changed":
        path = w.write()
        path.write_text(path.read_text().replace("Attackers hit state systems", "Ask Sam about the attackers who hit state systems"))
    elif case == "no stamp":
        path = w.write()
        path.write_text(path.read_text().replace(f'verified: "{DAY} 08:44 (pass)"\n', ""))
    out = w.publish()
    assert (out.code, out.line) == (0, line)
    assert w.files() == ["other.txt"] and w.sent == [] and w.asked == [] and w.alerts == [] and w.rec() == {}


def test_change_outside_the_shared_sections_does_not_stop_the_page(w):
    path = w.write()
    path.write_text(path.read_text().replace("A private item.", "A private item, with a new word."))
    assert w.publish().line.startswith("publish: out.")


# ---------------------------------------------------------------- the full run

def test_publish_puts_the_edition_out_tests_that_it_is_live_and_sends_one_link(w):
    w.write()
    out = w.publish()
    url = f"{ORIGIN}/news/{DAY}/"
    assert out.code == 0 and out.line.startswith(f"publish: out. {DAY}: pushed {DAY} as commit ") and out.line.endswith(f", live, link sent. {url}")

    files = w.files()
    assert {".nojekyll", "README.md", "index.html", f"{DAY}/index.html", f"data/{DAY}.json", "archive/index.html", "feed.xml", "news.css",
            "fonts/CREDITS", "fonts/newsreader-latin.woff2", "fonts/libre-franklin-latin.woff2", "other.txt"} <= set(files)
    page = w.remote(f"{DAY}/index.html")
    assert page == w.remote("index.html") and b"Cyberattacks take down unemployment portals" in page
    assert f'<link rel="canonical" href="{url}">'.encode() in page and b'<meta name="robots" content="noindex, noarchive">' in page
    assert b"The Base Rate Times" in page and b"Update your priors." in page
    assert w.remote("news.css") == (REPO / "news/page/news.css").read_bytes()
    assert w.remote("fonts/newsreader-latin.woff2") == (REPO / "news/page/fonts/newsreader-latin.woff2").read_bytes()
    data = json.loads(w.remote(f"data/{DAY}.json"))
    assert json.loads(json.dumps(ns.as_dict(ns.from_dict(data)))) == data and [st["n"] for st in data["stories"]] == [1, 2]
    for name in files:                                  # no line of the one reader, in no file
        blob = w.remote(name)
        for words in PRIVATE:
            assert words.encode() not in blob, (name, words)

    assert w.log() == [f"news-publish <news-publish@localhost.invalid> news: edition of {DAY}", "seed <seed@localhost.invalid> seed"]
    # The address with a query string is asked first, and the plain address one time, after the new page is out.
    assert len(w.asked) == 2 and w.asked[0].startswith(url + "?build=") and w.asked[1] == url
    assert w.sent == [("C1", f"(o.o) The Base Rate Times, Friday, December 11, 2026\n{url}", True)]
    rec = w.rec()
    assert rec["pushed"] == rec["live"] == "2026-12-11 10:00" and rec["link"] == {"id": "M1", "at": "2026-12-11 10:00"} and len(rec["sha"]) == 64

    again = w.publish(now=datetime(2026, 12, 11, 12, 15))
    assert again.line == f"publish: done ({DAY} is live)"
    assert len(w.log()) == 2 and len(w.sent) == 1 and len(w.asked) == 2          # no commit, no message, no request


def test_page_that_is_not_live_yet_waits_and_the_link_goes_out_after_it_is(w):
    w.write()
    w.up = False
    out = w.publish()
    assert out.line == f"publish: wait ({DAY} is pushed, and {ORIGIN}/news/{DAY}/ does not give the new page yet)"
    assert w.sent == [] and w.rec()["pushed"] and not w.rec()["live"] and len(w.log()) == 2
    assert w.asked == [w.asked[0]] and "?build=" in w.asked[0]                   # the plain address was not asked
    w.up = True
    out = w.publish(now=datetime(2026, 12, 11, 12, 15))
    assert out.line == f"publish: out. {DAY}: live, link sent. {ORIGIN}/news/{DAY}/"
    assert len(w.log()) == 2 and len(w.sent) == 1 and w.rec()["live"] == "2026-12-11 12:15"


def test_live_asks_the_plain_address_only_after_the_new_page_is_out():
    asked = []

    def old_page(url):
        asked.append(url)
        return 200, b"old"
    assert npub.live("https://s.example/d/", b"new", old_page, wait=0, sleep=lambda s: None) is False
    assert len(asked) == 1 and "?build=" in asked[0]

    def cache(url):                                     # the host has the new page, and its cache still gives the old one
        asked.append(url)
        return (200, b"new") if "?build=" in url else (200, b"old")
    assert npub.live("https://s.example/d/", b"new", cache, wait=0, sleep=lambda s: None) is False
    assert npub.live("https://s.example/d/", b"new", lambda url: (200, b"new"), wait=0, sleep=lambda s: None) is True


def test_note_that_passes_the_gate_again_updates_the_page_and_gets_no_second_link(w):
    w.write()
    w.publish()
    first = w.remote(f"{DAY}/index.html")
    w.write(stamp="09:30 (pass)", lead="Attackers hit the systems of 19 states.")
    out = w.publish(now=datetime(2026, 12, 11, 12, 30))
    assert out.line.startswith(f"publish: out. {DAY}: pushed {DAY} as commit ") and out.line.endswith(f", live. {ORIGIN}/news/{DAY}/")
    page = w.remote(f"{DAY}/index.html")
    assert page != first and b"19 states" in page and b"Tested at 9:30 a.m. Central" in page
    assert len(w.sent) == 1 and len(w.log()) == 3 and w.rec()["link"]["id"] == "M1"


def test_note_that_changes_after_it_is_out_keeps_the_tested_page(w):
    path = w.write()
    w.publish()
    first = w.remote(f"{DAY}/index.html")
    path.write_text(path.read_text().replace("Attackers hit state systems", "Ask Sam about the attackers who hit state systems"))
    out = w.publish(now=datetime(2026, 12, 11, 12, 30))
    assert out.line == f"publish: done ({DAY} is live. Its note: the shared sections of {DAY} changed after the gate run. Run news-gate on the note)"
    assert w.remote(f"{DAY}/index.html") == first and len(w.log()) == 2 and w.alerts == []


# ---------------------------------------------------------------- the link

@pytest.mark.parametrize("case", ["no-link", "off", "no channel", "late hour", "earlier day"])
def test_link_does_not_go_out(w, case):
    w.write()
    kw: dict = {}
    if case == "no-link":
        kw["no_link"] = True
    elif case == "off":
        w.config(discord={"enabled": False})
    elif case == "no channel":
        w.config(discord={"channel": ""})
    elif case == "late hour":
        kw["now"] = datetime(2026, 12, 11, 21, 5)
    elif case == "earlier day":
        kw.update(day=DAY, now=datetime(2026, 12, 12, 9, 0))
    out = w.publish(**kw)
    assert out.code == 0 and "live" in out.line and "link" not in out.line
    assert w.sent == [] and w.rec()["live"] and "link" not in w.rec()


def test_link_that_fails_is_sent_by_the_next_run_and_only_one_time(w):
    w.write()
    w.send_fails = True
    out = w.publish()
    assert (out.code, out.line) == (1, f"publish: FAILED ({DAY} is live, and the link message did not go out: planted: HTTP 403 from Discord)")
    assert w.rec()["live"] and "link" not in w.rec()
    w.send_fails = False
    assert w.publish().line == f"publish: out. {DAY}: link sent. {ORIGIN}/news/{DAY}/"
    assert w.publish().line == f"publish: done ({DAY} is live)" and len(w.sent) == 1


def test_link_text_can_come_from_the_config_and_a_bad_form_falls_back(w):
    cfg = w.config(discord={"text": "{name}: {url}"})
    assert npub.link_text(npub.config(), DAY, "https://x.example/") == "The Base Rate Times: https://x.example/"
    w.config(discord={"text": "{nope} {0}"})
    assert npub.link_text(npub.config(), DAY, "https://x.example/") == "(o.o) The Base Rate Times, Friday, December 11, 2026\nhttps://x.example/"
    assert cfg["discord"]["channel"] == "C1"


# ---------------------------------------------------------------- private terms

def test_line_with_a_private_term_is_not_in_the_output(w):
    w.config(private_terms=["Velyka"])
    w.write()
    assert w.publish().line.startswith("publish: out.")
    for name in w.files():
        assert b"Velyka" not in w.remote(name), name
    assert b"Car bomb in central Kyiv" not in w.remote(f"{DAY}/index.html")       # the story had no other text, so it is out


def test_private_term_in_a_stored_edition_stops_the_run_and_writes_nothing(w):
    w.write(EVE)
    assert w.publish(EVE, now=datetime(2026, 12, 10, 12, 0)).line.startswith("publish: out.")
    before = w.log()
    w.config(private_terms=["Velyka"])                  # the term is new, and the page of the day before has it
    w.write(DAY)
    out = w.publish()
    assert out.code == 1 and out.line.startswith("publish: FAILED (the output has a private term, so nothing was written: ")
    assert f"{EVE}/index.html: private term 1" in out.line and "Velyka" not in out.line
    assert w.log() == before and len(w.sent) == 1 and w.rec(DAY) == {}       # the one message is the link of the day before
    assert sh("git", "-C", str(w.clone), "status", "--porcelain").stdout == b""     # no file was written to the clone


def test_leaks_reads_the_text_as_a_reader_sees_it(w):
    files = {"a.html": b"<p>Sam&#x27;s house</p>", "b.json": b'{"t": "the Velyka street"}', "c.woff2": b"Velyka", "d.xml": b"<t>velyka</t>"}
    assert npub.leaks(files, ("Sam's", "Velyka")) == ["a.html: private term 1", "b.json: private term 2", "d.xml: private term 2"]
    assert npub.leaks(files, ()) == [] and npub.leaks(files, ("Vely",)) == []


# ---------------------------------------------------------------- days that were missed, and days that are withdrawn

def test_day_that_was_missed_goes_out_with_the_next_run_and_gets_no_link(w):
    w.write(EVE)
    w.write(DAY)
    out = w.publish()
    assert out.line.startswith(f"publish: out. {DAY}: pushed {EVE}, {DAY} as commit ") and len(w.log()) == 2
    assert w.remote("index.html") == w.remote(f"{DAY}/index.html") != w.remote(f"{EVE}/index.html")
    assert f'<a rel="next" href="/news/{DAY}/">Later: Friday, December 11</a>'.encode() in w.remote(f"{EVE}/index.html")
    assert f'<a rel="prev" href="/news/{EVE}/">Earlier: Thursday, December 10</a>'.encode() in w.remote(f"{DAY}/index.html")
    assert [text.split("\n")[1] for _c, text, _s in w.sent] == [f"{ORIGIN}/news/{DAY}/"]
    assert w.rec(EVE)["pushed"] and "link" not in w.rec(EVE)
    archive = w.remote("archive/index.html").decode()
    assert archive.index(f"/news/{DAY}/") < archive.index(f"/news/{EVE}/") and "<span>2 editions</span>" in archive


def test_missed_day_goes_out_when_today_has_no_note_yet(w):
    w.write(EVE)
    out = w.publish(now=datetime(2026, 12, 11, 6, 0))
    assert out.line.startswith(f"publish: out. pushed {EVE} as commit ") and out.line.endswith(f". {DAY}: none (no note for {DAY})")
    assert w.remote("index.html") == w.remote(f"{EVE}/index.html") and w.sent == [] and w.asked == []
    assert w.publish(now=datetime(2026, 12, 11, 6, 15)).line == f"publish: none (no note for {DAY})" and len(w.log()) == 2


def test_unpublish_takes_the_day_off_the_site_and_keeps_it_off(w):
    w.write(EVE)
    w.write(DAY)
    w.publish()
    out = npub.unpublish(DAY, delete=w.delete)
    assert out.code == 0 and out.line.startswith(f"unpublish: {DAY} is off the site (commit ") and out.line.endswith("its link message is deleted.")
    files = w.files()
    assert f"{DAY}/index.html" not in files and f"data/{DAY}.json" not in files and f"{EVE}/index.html" in files
    assert w.remote("index.html") == w.remote(f"{EVE}/index.html") and b"Later:" not in w.remote(f"{EVE}/index.html")
    assert DAY.encode() not in w.remote("archive/index.html") and DAY.encode() not in w.remote("feed.xml")
    assert w.deleted == [("C1", "M1")] and w.rec()["withheld"] is True and w.rec()["link"] == {}
    assert w.log()[0] == f"news-publish <news-publish@localhost.invalid> news: withdraw the edition of {DAY}"
    assert w.publish(now=datetime(2026, 12, 11, 13, 0)).line == f"publish: none ({DAY} was withdrawn)"
    assert f"{DAY}/index.html" not in w.files() and len(w.sent) == 1
    assert npub.unpublish("2026-13-40").code == 1 and npub.unpublish("../x").code == 1


def test_two_runs_at_one_time_send_one_link(w):
    """The tick and a run by hand can meet. Each can find that the day has no link message, and each can send one."""
    import fcntl

    w.write()
    before = w.log()
    with open(npub.lock_path(), "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)                      # a different run is at work
        out = w.publish()
        assert (out.code, out.line) == (0, "publish: wait (another run of the publisher is at work)")
        assert w.sent == [] and w.log() == before and not npub.state_path().exists()
        assert w.publish(dry=True).line.startswith(f"publish: dry run. {DAY} is ready.")      # a dry run writes nothing: no lock
        waits: list[float] = []
        gone = npub.unpublish(DAY, delete=w.delete, lock_wait=0, sleep=waits.append)
        assert gone.code == 1 and "held the lock" in gone.line and not npub.state_path().exists() and w.deleted == []
    assert w.publish().line.startswith(f"publish: out. {DAY}: pushed {DAY}") and len(w.sent) == 1
    assert w.publish().line == f"publish: done ({DAY} is live)" and len(w.sent) == 1
    assert npub.unpublish(DAY, delete=w.delete).code == 0 and w.deleted == [("C1", "M1")]     # the lock is free again


def test_the_lock_waits_and_gives_up_after_its_time(w, monkeypatch):
    import fcntl

    clock = iter(range(0, 1000, 2))
    monkeypatch.setattr(npub.time, "monotonic", lambda: next(clock))
    naps: list[float] = []
    with open(npub.lock_path(), "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with npub.one_run(wait=6, sleep=naps.append) as mine:
            assert mine is False and naps == [2, 2]                              # it tried again each 2 s, then gave up at 6 s
    with npub.one_run() as mine:
        assert mine is True
        with npub.one_run() as second:                                           # the lock holds inside its own process too
            assert second is False


def test_unpublish_works_when_publish_is_off(w):
    w.write()
    w.publish()
    w.config(publish=False)
    assert npub.unpublish(DAY, delete=w.delete).code == 0 and f"{DAY}/index.html" not in w.files()


# ---------------------------------------------------------------- the clone, the network, the alert

def test_folder_that_is_not_the_publishers_clone_is_never_touched(w):
    w.write()
    sh("git", "clone", "--quiet", str(w.bare), str(w.clone))                      # a clone that a person made: it has no marker
    (w.clone / "draft.txt").write_text("work of a person that is not committed\n")
    out = w.publish()
    assert out.code == 1 and "has no .git/news-publisher, so it is not the publisher's clone" in out.line
    assert (w.clone / "draft.txt").read_text() == "work of a person that is not committed\n" and w.files() == ["other.txt"]
    assert not (w.clone / "index.html").exists() and w.rec() == {}


def test_clone_with_another_origin_is_never_touched(w, tmp_path):
    w.write()
    assert w.publish().line.startswith("publish: out.")
    other = tmp_path / "other.git"
    sh("git", "init", "--quiet", "--bare", str(other))
    w.config(repo={"remote": str(other)})
    w.write(stamp="09:30 (pass)")
    out = w.publish()
    assert out.code == 1 and "is not repo.remote of share-config.json" in out.line


def test_pages_can_live_in_one_folder_of_a_larger_repository(w):
    w.config(repo={"folder": "news"})
    w.folder = "news/"
    w.write()
    assert w.publish().line.startswith("publish: out.")
    files = w.files()
    assert "news/index.html" in files and f"news/{DAY}/index.html" in files and "other.txt" in files
    assert "index.html" not in files and ".nojekyll" not in files and "news/.nojekyll" not in files
    with pytest.raises(npub.Failed):
        npub.site_folder({"repo": {"clone": str(w.clone), "folder": "../up"}})


def test_no_network_is_a_deferral_with_no_change_of_state(w, tmp_path):
    w.write()
    w.config(repo={"remote": "https://git.invalid/x/y.git"})
    out = w.publish()
    assert (out.code, out.line) == (0, "publish: wait (NEWS_OFFLINE=1 stops each call to a git remote)")
    assert w.rec() == {} and not w.clone.exists()


def test_git_fault_is_a_deferral_only_when_it_is_the_network():
    def done(stderr):
        return subprocess.CompletedProcess(["git"], 128, "", stderr)
    with pytest.raises(npub.Deferred):
        npub.must(done("fatal: unable to access 'https://github.com/o/r.git/': Could not resolve host: github.com"), "git fetch")
    with pytest.raises(npub.Failed, match="git push: remote: Permission to o/r.git denied"):
        npub.must(done("remote: Permission to o/r.git denied to x.\n"), "git push")
    npub.must(subprocess.CompletedProcess(["git"], 0, "", "warning: text"), "git fetch")


def test_one_banner_for_a_note_that_passed_long_ago_and_is_not_out(w):
    path = w.write()
    path.write_text(path.read_text().replace("Attackers hit state systems", "Ask Sam about the attackers who hit state systems"))
    assert w.publish(now=datetime(2026, 12, 11, 11, 40)).line.startswith("publish: wait") and w.alerts == []      # 176 minutes
    out = w.publish(now=datetime(2026, 12, 11, 11, 45))
    assert out.line.startswith("publish: wait") and len(w.alerts) == 1
    assert w.alerts[0] == (f"The news page of {DAY} is not out, 181 minutes after the note passed its gate: "
                           f"the shared sections of {DAY} changed after the gate run. Run news-gate on the note.")
    assert w.publish(now=datetime(2026, 12, 11, 12, 0)).line.startswith("publish: wait") and len(w.alerts) == 1
    assert w.rec() == {"alerted": True}
    w.gate()                                            # the gate ran again: the page goes out
    assert w.publish(now=datetime(2026, 12, 11, 12, 15)).line.startswith("publish: out.") and len(w.alerts) == 1


def test_one_banner_when_the_last_slot_is_over_and_the_note_did_not_pass(w):
    w.write(stamp="08:44 (fail)")
    assert w.publish(now=datetime(2026, 12, 11, 15, 59)).line.startswith("publish: none") and w.alerts == []
    out = w.publish(now=datetime(2026, 12, 11, 16, 5))
    assert out.code == 0 and len(w.alerts) == 1
    assert w.alerts[0].startswith("No news page today, and the last slot of the routine is over: ")
    assert "did not pass the gate" in w.alerts[0] and w.alerts[0].endswith("The site keeps the last edition.")
    assert w.publish(now=datetime(2026, 12, 11, 17, 0)).line.startswith("publish: none") and len(w.alerts) == 1
    assert w.rec() == {"alerted": True} and w.sent == [] and w.files() == ["other.txt"]


def test_no_banner_from_the_publisher_for_a_note_with_no_stamp_or_a_day_that_is_out(w):
    path = w.write()
    path.write_text(path.read_text().replace(f'verified: "{DAY} 08:44 (pass)"\n', ""))
    assert w.publish(now=datetime(2026, 12, 11, 16, 30)).line.startswith("publish:") and w.alerts == []   # news-gate deliver sends that one
    w.write()
    assert w.publish(now=datetime(2026, 12, 11, 16, 45)).line.startswith("publish: out.")
    assert w.publish(now=datetime(2026, 12, 11, 17, 0)).line.startswith("publish: done") and w.alerts == []


def test_dry_run_says_what_a_run_would_do_and_writes_nothing(w):
    w.write()
    w.config(publish=False)
    out = w.publish(dry=True)
    assert out.code == 0 and out.line.startswith(f"publish: dry run. {DAY} is ready. The site folder gets ")
    assert "for 1 edition, and" in out.line and out.line.endswith("No private term is in them.")
    assert not w.clone.exists() and not npub.state_path().exists() and w.files() == ["other.txt"] and w.asked == [] and w.sent == []


# ---------------------------------------------------------------- the files of the site

def test_tree_gives_the_same_bytes_for_the_same_editions(w):
    cfg = npub.config()
    one = ns.render(note_text(EVE).splitlines(), EVE)
    two = ns.render(note_text(DAY).splitlines(), DAY)
    files = npub.tree(cfg, {DAY: two, EVE: one})
    assert files == npub.tree(cfg, {EVE: one, DAY: two})
    assert files["index.html"] == files[f"{DAY}/index.html"] and files[".nojekyll"] == b""
    css = files["news.css"]
    tag = __import__("hashlib").sha256(css).hexdigest()[:10]
    assert f'href="/news/news.css?v={tag}"'.encode() in files["index.html"] and b"url(fonts/newsreader-latin.woff2)" in css
    assert b"https://site.example/news/" in files["README.md"] and b"SIL Open Font License" in files["README.md"]
    # The mark of the site is a file of the look: it goes into a page with an owner, and it is not a file of the site.
    assert "mark.svg" not in files and npub.site_of(cfg).mark.startswith("<svg") and b"brand-mark" not in files["index.html"]
    owned = npub.tree({**cfg, "site": {**cfg["site"], "home_name": "Home Site", "home": "https://home.example/"}}, {DAY: two})
    assert b'<a class="brand" href="https://home.example/"><svg class="brand-mark"' in owned["index.html"]
    # The site README names the code only when the settings give an address for it.
    assert b"The script, the style sheet" not in files["README.md"]
    for source, there in (("https://code.example/repo", True), ("javascript:alert(1)", False), ("", False)):
        readme = npub.tree({**cfg, "site": {**cfg["site"], "source": source}}, {DAY: two})["README.md"]
        assert (b" The script, the style sheet and the rules of the look are in https://code.example/repo." in readme) is there, source
    none = npub.tree(cfg, {})
    assert none["index.html"] == none["archive/index.html"] and b"No edition is out yet." in none["index.html"] and "feed.xml" in none


def test_stored_reads_only_edition_data_of_its_own_day(w, tmp_path):
    data = tmp_path / "f" / "data"
    data.mkdir(parents=True)
    good = ns.as_dict(ns.render(note_text(DAY).splitlines(), DAY))
    (data / f"{DAY}.json").write_text(json.dumps(good))
    (data / f"{EVE}.json").write_text(json.dumps(good))               # the data of another day under this name
    (data / "2026-12-09.json").write_text("{not json")
    (data / "2026-13-45.json").write_text(json.dumps({**good, "day": "2026-13-45"}))
    (data / "notes.txt").write_text("x")
    assert list(npub.stored(tmp_path / "f")) == [DAY] and npub.stored(tmp_path / "none") == {}


def test_write_tree_writes_only_what_differs(tmp_path):
    files = {"a.txt": b"one", "d/b.txt": b"two"}
    assert npub.write_tree(tmp_path, files) == 2 and npub.write_tree(tmp_path, files) == 0
    assert npub.write_tree(tmp_path, {**files, "a.txt": b"three"}) == 1 and (tmp_path / "a.txt").read_bytes() == b"three"
    assert sorted(p.name for p in tmp_path.rglob("*") if p.is_file()) == ["a.txt", "b.txt"]       # no temporary file stays


# ---------------------------------------------------------------- the commands

def run(w: World, script: str, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "NEWS_NOTES_DIR": str(w.notes), "NEWS_STATE_DIR": str(w.state), "NEWS_OFFLINE": "1"}
    return subprocess.run([sys.executable, str(REPO / "news/bin" / script), *args], env=env, capture_output=True, text=True, timeout=120)


def test_command_site_writes_the_site_to_a_local_folder(w, tmp_path):
    w.write(EVE, gate=False)
    w.write(DAY, gate=False, stamp="08:44 (2 open)")                  # a preview tests no gate stamp
    r = run(w, "news-share", "site", "--out", str(tmp_path / "preview"), "--day", DAY, "--days", "3")
    assert r.returncode == 0, r.stderr
    assert f"2 edition(s) ({EVE}, {DAY})" in r.stdout and "Nothing was published." in r.stdout
    root = tmp_path / "preview" / "news"
    assert (root / "index.html").read_bytes() == (root / DAY / "index.html").read_bytes()
    assert (root / "fonts" / "newsreader-latin.woff2").is_file() and (root / "feed.xml").is_file()
    assert w.files() == ["other.txt"] and not w.clone.exists()
    assert run(w, "news-share", "site", "--out", str(tmp_path / "p2"), "--day", "2026-11-01").returncode == 1


def test_command_publish_is_off_without_a_config_and_status_names_no_channel(w):
    today = datetime.now().strftime("%Y-%m-%d")       # `status` reads the real clock: it shows today and the two days before
    w.write(today)
    cfg = json.loads((w.state / "share-config.json").read_text())
    r = run(w, "news-share", "status")
    assert r.returncode == 0 and r.stdout.startswith("publish: on. Discord link: on. 0 private terms. Site: https://site.example/news/.")
    assert f"{today}: note ready" in r.stdout and cfg["discord"]["channel"] not in r.stdout.replace("Clone", "")
    (w.state / "share-config.json").unlink()
    r = run(w, "news-share", "publish")
    assert (r.returncode, r.stdout.strip()) == (0, 'publish: off (share-config.json has "publish": false)')
    assert w.files() == ["other.txt"]


def test_tick_has_the_publish_step_and_keeps_its_idle_lines_out_of_the_log(w):
    r = run(w, "news-tick", "--dry-run")
    assert r.returncode == 0 and "publish: " in r.stdout and "news-share publish (limit 300 s)" in r.stdout
    tick = (REPO / "news/bin/news-tick").read_text()
    for idle in ("publish: done", "publish: wait", "publish: off", "publish: none"):
        assert f'"{idle}"' in tick
    assert '"publish: out"' not in tick and '"publish: FAILED"' not in tick
