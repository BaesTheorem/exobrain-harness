"""Publish the shared edition: build the pages of the site, push them, test that they are live, send one link.

The site folder is a projection. data/DAY.json holds each published edition, and each run writes all pages
again from that data, so the pages of all days have one form. The note is the source only for a day that is
not published yet, and for today's edition while its note still changes.

INVARIANTS
- Only text that the gate tested goes out: the note has a pass stamp, the routine holds no lock, and the hash
  of the shared sections is the hash in the gate report of that day.
- No file of the output has a private term of the share config. A run that finds one writes nothing.
- All writes go to the publisher's own clone of the site repository. A folder without the marker file
  .git/news-publisher is never reset, cleaned or written.
- One link message for a day. Its id goes into the state file right after the send, and a day with an id
  gets no second message. The message goes out only after the public address gives the new page.
- No network is a deferral: the run says so, changes no state, and a later run does the work.
- With `publish: false` in the config, publish() changes nothing and reaches no network.
- One run at a time. A lock file in the state folder lets one run work. A second publish() stops with
  "publish: wait", and unpublish() waits for the lock, so the tick and a run by hand never send two links.
- NEWS_OFFLINE=1 (the tests): no HTTP request, no banner, no message, and no git remote that is not a local folder.
"""

from __future__ import annotations

import fcntl
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Iterator

import news_deliver as nd
import news_gate as ng
import news_net as nnet
import news_page as npg
import news_share as ns
from news_paths import API_UA, HARNESS, ROOT, note_path, read_json, share_config_path, state_dir, write_json

PAGE_DIR = ROOT / "page"                    # the look: the style sheet, the fonts and the mark of the site
SEND = HARNESS / "discord" / "discord-send.py"
MARKER = "news-publisher"
DAY_FILE = re.compile(r"^(\d{4}-\d\d-\d\d)\.json$")
NO_NET = re.compile(r"could not resolve host|unable to access|failed to connect|timed out|network is unreachable|"
                    r"connection (?:refused|reset)|returned error: 5\d\d|could not read from remote", re.I)
RACE = re.compile(r"rejected|fetch first|non-fast-forward", re.I)

DEFAULTS: dict = {
    "publish": False,
    "site": {"name": "The Base Rate Times", "motto": "Update your priors.", "origin": "", "base": "/news/", "home_name": "",
             "home": "", "icon": "", "report": "", "counter": "", "noindex": True, "theme_key": "", "source": ""},
    "repo": {"remote": "", "clone": "", "branch": "main", "folder": ""},
    "commit": {"name": "news-publish", "email": "news-publish@localhost.invalid"},
    "discord": {"enabled": False, "channel": "", "silent": True, "until_hour": 21, "text": "(o.o) {name}, {date}\n{url}"},
    "private_terms": [],
    "backfill_days": 2,
    "alert_after_min": 180,
}

README = """# {name}

The pages of {name}, a daily news page{where}.

A script writes each file of this folder from the data in `data/`. A change that a person makes here by hand
is lost at the next run.{source}

The fonts in `fonts/` have the SIL Open Font License. Their license files are in that folder.

The lean of each outlet is its rating from AllSides. AllSides Media Bias Ratings(TM) by AllSides.com are
licensed under a Creative Commons Attribution-NonCommercial 4.0 International License, so these pages carry
no advertising.
"""

Fetch = Callable[[str], tuple[int, bytes]]      # address -> (status, body). Status 0 is "no answer"
Send = Callable[[str, str, bool], str]          # (channel, text, silent) -> the id of the message
Delete = Callable[[str, str], bool]             # (channel, message id) -> the message is gone
Alert = Callable[[str, str, str], bool]         # (message, address to open, context) -> a banner went out


class Deferred(Exception):
    """No network, or another push came first. A later run does the work."""


class Failed(Exception):
    """A fault that a later run does not clear by itself."""


@dataclass
class Outcome:
    code: int       # 0: done, or work that waits. 1: a fault
    line: str       # starts with "publish: done", "wait", "off", "none", "out" or "FAILED"


@dataclass
class Ready:
    state: str                          # ready | wait | none
    why: str = ""
    edition: ns.Edition | None = None
    passed_at: datetime | None = None   # the time of the pass stamp, when the note has one


# ---------------------------------------------------------------- config and state

def config() -> dict:
    """The share config over the defaults. A value of the wrong kind falls back to its default."""
    raw = read_json(share_config_path(), {})
    raw = raw if isinstance(raw, dict) else {}
    cfg: dict = {}
    for key, default in DEFAULTS.items():
        value = raw.get(key, default)
        if isinstance(default, dict):
            cfg[key] = {**default, **(value if isinstance(value, dict) else {})}
        elif isinstance(value, type(default)):
            cfg[key] = value
        else:
            cfg[key] = default
    cfg["private_terms"] = [str(t) for t in cfg["private_terms"] if str(t).strip()]
    return cfg


def state_path() -> Path:
    return state_dir() / "share-state.json"


def load_state() -> dict:
    st = read_json(state_path(), {})
    st = st if isinstance(st, dict) else {}
    if not isinstance(st.get("days"), dict):
        st["days"] = {}
    return st


def site_of(cfg: dict, css_tag: str = "") -> npg.Site:
    site = npg.Site(css_tag=css_tag)
    for key, value in cfg["site"].items():
        if hasattr(site, key) and value not in ("", None):
            setattr(site, key, value)
    mark = PAGE_DIR / "mark.svg"
    if mark.is_file():
        site.mark = mark.read_text(encoding="utf-8").strip()
    return site


def clone_path(cfg: dict) -> Path:
    return Path(cfg["repo"]["clone"]).expanduser() if cfg["repo"]["clone"] else state_dir() / "site"


def site_folder(cfg: dict) -> Path:
    """The folder of the clone that holds the pages: the clone, or one folder in it."""
    folder = cfg["repo"]["folder"].strip("/")
    if folder and not re.fullmatch(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*", folder) or ".." in folder:
        raise Failed("repo.folder in share-config.json is not a plain folder name")
    return clone_path(cfg) / folder if folder else clone_path(cfg)


def valid_day(day: str) -> bool:
    try:
        return bool(npg.DAY.match(day)) and bool(datetime.strptime(day, "%Y-%m-%d"))
    except ValueError:
        return False


# ---------------------------------------------------------------- is the note of a day ready

def ready(day: str, private: tuple[str, ...] = (), now: datetime | None = None) -> Ready:
    """Whether the note of `day` can go out. "wait" clears by itself or with a gate run, "none" does not."""
    path = note_path(day)
    if not path.exists():
        return Ready("none", f"no note for {day}")
    state, _detail = ng.status(day, now)
    if state == "RUNNING" or ng.lock_alive():
        return Ready("wait", "the news-briefing routine is at work")
    if state != "FRESH":
        return Ready("wait", f"the note of {day} is {state}")
    lines = path.read_text(encoding="utf-8").splitlines()
    ed = ns.render(lines, day, private)
    if not ed.checks.passed:
        return Ready("none", f"the note of {day} did not pass the gate ({ed.verified})")
    try:
        passed_at = datetime.strptime(ed.verified[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        passed_at = None
    report = read_json(ng.report_path(day), {})
    counts = report.get("counts") if isinstance(report, dict) else None
    gated = counts.get("shared_sha", "") if isinstance(counts, dict) else ""
    if not gated:
        return Ready("wait", f"the gate report of {day} has no hash of the shared sections. Run news-gate on the note", None, passed_at)
    if gated != ns.shared_hash(lines):
        return Ready("wait", f"the shared sections of {day} changed after the gate run. Run news-gate on the note", None, passed_at)
    if not ed.stories:
        return Ready("none", f"the note of {day} has no story for other readers")
    return Ready("ready", "", ed, passed_at)


def fingerprint(ed: ns.Edition, cfg: dict) -> str:
    """Changes when the edition, the site settings, the style sheet or the page code changes."""
    h = hashlib.sha256()
    h.update(json.dumps(ns.as_dict(ed), sort_keys=True, ensure_ascii=False).encode())
    h.update(json.dumps(cfg["site"], sort_keys=True, ensure_ascii=False).encode())
    for f in (PAGE_DIR / "news.css", PAGE_DIR / "mark.svg", ROOT / "news_page.py"):
        if f.is_file():
            h.update(f.read_bytes())
    return h.hexdigest()


# ---------------------------------------------------------------- the files of the site folder

def assets() -> dict[str, bytes]:
    """The style sheet and the fonts of the look, by their path in the site folder."""
    out = {"news.css": (PAGE_DIR / "news.css").read_bytes()}
    for f in sorted((PAGE_DIR / "fonts").iterdir()):
        if f.is_file() and not f.name.startswith("."):
            out[f"fonts/{f.name}"] = f.read_bytes()
    return out


def tree(cfg: dict, editions: dict[str, ns.Edition]) -> dict[str, bytes]:
    """Each file of the site folder: path in the folder -> content. The same input gives the same bytes."""
    files = assets()
    site = site_of(cfg, hashlib.sha256(files["news.css"]).hexdigest()[:10])
    days = sorted(editions)
    for k, day in enumerate(days):
        ed = editions[day]
        text = npg.page(ed, site, days[k - 1] if k else "", days[k + 1] if k + 1 < len(days) else "")
        files[f"{day}/index.html"] = text.encode()
        files[f"data/{day}.json"] = (json.dumps(ns.as_dict(ed), ensure_ascii=False, indent=1) + "\n").encode()
    every = [editions[d] for d in days]
    files["archive/index.html"] = npg.archive(every, site).encode()
    files["index.html"] = files[f"{days[-1]}/index.html"] if days else files["archive/index.html"]
    feed = npg.feed(every, site)
    if feed:
        files["feed.xml"] = feed.encode()
    home = npg.public(site, site.base)
    source = cfg["site"].get("source") or ""
    files["README.md"] = README.format(
        name=site.name, where=f": {home}" if home else "",
        source=f" The script, the style sheet and the rules of the look are in {source}." if npg.SAFE_URL.match(source) else "").encode()
    if not cfg["repo"]["folder"].strip("/"):
        files[".nojekyll"] = b""            # the folder is the root of its repository: GitHub Pages serves the files as they are
    return files


def leaks(files: dict[str, bytes], private: tuple[str, ...]) -> list[str]:
    """Each text file of the output that has a private term, as "path: private term N". The term is not in the answer."""
    found = []
    for path, blob in sorted(files.items()):
        if path.endswith(".woff2"):
            continue
        text = html.unescape(blob.decode("utf-8", "replace"))
        found += [f"{path}: private term {n}" for n, term in enumerate(private, 1) if ns.named(text, (term,))]
    return found


def stored(folder: Path) -> dict[str, ns.Edition]:
    """The editions in data/ of a site folder. A file that cannot be read is not in the answer."""
    out: dict[str, ns.Edition] = {}
    data = folder / "data"
    if not data.is_dir():
        return out
    for f in sorted(data.iterdir()):
        m = DAY_FILE.match(f.name)
        if not m or not valid_day(m.group(1)):
            continue
        try:
            ed = ns.from_dict(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, KeyError):
            continue
        if ed.day == m.group(1):
            out[ed.day] = ed
    return out


def write_tree(dest: Path, files: dict[str, bytes]) -> int:
    """Write each file that is not on disk with the same bytes. The number of files written."""
    n = 0
    for rel, blob in files.items():
        target = dest / rel
        try:
            if target.read_bytes() == blob:
                continue
        except OSError:
            pass
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(blob)
        os.replace(tmp, target)
        n += 1
    return n


# ---------------------------------------------------------------- the publisher's clone

def git(clone: Path, *args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        return subprocess.run(["git", "-C", str(clone), *args], capture_output=True, text=True, timeout=timeout, check=False, env=env)
    except subprocess.TimeoutExpired as e:
        raise Deferred(f"git {args[0]} did not end in {timeout} s") from e
    except OSError as e:
        raise Failed(f"git did not start: {e}") from e


def must(r: subprocess.CompletedProcess, what: str) -> None:
    if r.returncode:
        words = (r.stderr or r.stdout).strip().splitlines()
        raise (Deferred if NO_NET.search(r.stderr or "") else Failed)(f"{what}: {words[-1][:200] if words else r.returncode}")


def sync(cfg: dict) -> Path:
    """The publisher's clone, at the newest commit of the remote branch, with no other file in it."""
    remote, branch, clone = cfg["repo"]["remote"], cfg["repo"]["branch"], clone_path(cfg)
    if not remote:
        raise Failed("share-config.json has no repo.remote")
    if nnet.offline() and not Path(remote).exists():
        raise Deferred("NEWS_OFFLINE=1 stops each call to a git remote")
    marker = clone / ".git" / MARKER
    if not clone.exists() or not any(clone.iterdir()):
        clone.parent.mkdir(parents=True, exist_ok=True)
        must(git(clone.parent, "clone", "--quiet", "--branch", branch, "--depth", "1", remote, str(clone), timeout=180), "git clone")
        marker.write_text("The news publisher owns this clone. Each run resets it to the remote branch.\n", encoding="utf-8")
        return clone
    if not marker.exists():
        raise Failed(f"{clone} has no .git/{MARKER}, so it is not the publisher's clone. The publisher did not touch it")
    if git(clone, "remote", "get-url", "origin").stdout.strip() != remote:
        raise Failed(f"the origin of {clone} is not repo.remote of share-config.json")
    must(git(clone, "fetch", "--quiet", "--depth", "1", "origin", branch, timeout=90), "git fetch")
    must(git(clone, "reset", "--quiet", "--hard", "FETCH_HEAD"), "git reset")
    must(git(clone, "clean", "-fdq"), "git clean")
    return clone


def commit_push(cfg: dict, message: str) -> str:
    """Commit what changed in the site folder and push it. The short id of the commit, "" when nothing changed."""
    clone, who = clone_path(cfg), cfg["commit"]
    must(git(clone, "add", "-A", "--", cfg["repo"]["folder"].strip("/") or "."), "git add")
    if git(clone, "diff", "--cached", "--quiet").returncode == 0:
        return ""
    must(git(clone, "-c", f"user.name={who['name']}", "-c", f"user.email={who['email']}", "-c", "commit.gpgsign=false",
             "commit", "--quiet", "-m", message), "git commit")
    r = git(clone, "push", "--quiet", "origin", f"HEAD:{cfg['repo']['branch']}", timeout=120)
    if r.returncode and RACE.search(r.stderr or ""):
        raise Deferred("another push came first")
    must(r, "git push")
    return git(clone, "rev-parse", "--short", "HEAD").stdout.strip()


# ---------------------------------------------------------------- the calls that leave the Mac

def http_get(url: str) -> tuple[int, bytes]:
    """GET with the project User-Agent. (0, b"") with no network, and with NEWS_OFFLINE=1."""
    if nnet.offline():
        return 0, b""
    req = urllib.request.Request(url, headers={"User-Agent": API_UA})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(4_000_000)
    except urllib.error.HTTPError as e:
        return e.code, b""
    except Exception:  # noqa: BLE001 - each network fault is "no answer" here
        return 0, b""


def live(url: str, want: bytes, fetch: Fetch = http_get, wait: int = 90, sleep: Callable[[float], None] = time.sleep) -> bool:
    """True when the public address gives `want`.

    The first requests carry a query string, so they do not go through the cache of the host. The plain address
    is read one time, and only after the new page is out: a request before that can put the old answer into
    the cache of the host for some minutes.
    """
    probe = f"{url}?build={hashlib.sha256(want).hexdigest()[:12]}"
    end = time.monotonic() + wait
    while fetch(probe) != (200, want):
        if time.monotonic() >= end:
            return False
        sleep(10)
    return fetch(url) == (200, want)


def discord_send(channel: str, text: str, silent: bool) -> str:
    """One message in a Discord channel, through discord/discord-send.py. The id of the message."""
    if nnet.offline():
        raise Failed("NEWS_OFFLINE=1 stops each message")
    cmd = [sys.executable, str(SEND), channel, text, "--no-ping", *(["--silent"] if silent else [])]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False,
                           env={**os.environ, "DISCORD_SEND_SOURCE": "news-share"})
    except (OSError, subprocess.SubprocessError) as e:
        raise Failed(f"discord-send did not run: {e}") from e
    m = re.search(r"^sent (\d+) ", r.stdout, re.M)
    if r.returncode or not m:
        raise Failed(f"discord-send: {(r.stderr or r.stdout).strip()[-200:]}")
    return m.group(1)


def discord_delete(channel: str, message_id: str) -> bool:
    if nnet.offline():
        return False
    try:
        r = subprocess.run([sys.executable, str(SEND), channel, "--delete", message_id], capture_output=True, text=True,
                           timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def banner(message: str, address: str, context: str) -> bool:
    return nd.send_banner(message, "News page", address, context)


# ---------------------------------------------------------------- publish

def link_text(cfg: dict, day: str, url: str) -> str:
    site = site_of(cfg)
    try:
        return str(cfg["discord"]["text"]).format(name=site.name, date=npg.long_date(day), url=url)
    except (KeyError, IndexError, ValueError):
        return DEFAULTS["discord"]["text"].format(name=site.name, date=npg.long_date(day), url=url)


def lock_path() -> Path:
    return state_dir() / "share.lock"


@contextmanager
def one_run(wait: float = 0, sleep: Callable[[float], None] = time.sleep) -> Iterator[bool]:
    """The lock of the publisher. Gives False when a different run holds it after `wait` seconds.

    The tick starts a run each 15 minutes, and a person can start one by hand. Two runs at one time can each
    find that the day has no link message, and each send one. The system releases the lock when its process ends.
    """
    path = lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        end = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= end:
                    yield False
                    return
                sleep(2)
        try:
            yield True
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def publish(day: str | None = None, *, now: datetime | None = None, dry: bool = False, no_link: bool = False,
            fetch: Fetch = http_get, send: Send = discord_send, alert: Alert = banner, wait: int = 90,
            sleep: Callable[[float], None] = time.sleep) -> Outcome:
    """Bring the site up to date with the note of `day` (default: today, and the days before it that are not out)."""
    if dry:                                           # a dry run writes nothing, so it needs no lock
        return _publish(day, now, dry, no_link, fetch, send, alert, wait, sleep)
    with one_run() as mine:
        if not mine:
            return Outcome(0, "publish: wait (another run of the publisher is at work)")
        return _publish(day, now, dry, no_link, fetch, send, alert, wait, sleep)


def _publish(day: str | None, now: datetime | None, dry: bool, no_link: bool, fetch: Fetch, send: Send, alert: Alert,
             wait: int, sleep: Callable[[float], None]) -> Outcome:
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    target = day or today
    if not valid_day(target):
        return Outcome(1, f"publish: FAILED ({target} is not a day)")
    cfg = config()
    if not cfg["publish"] and not dry:
        return Outcome(0, 'publish: off (share-config.json has "publish": false)')
    private = tuple(cfg["private_terms"])
    st = load_state()
    rec = dict(st["days"].get(target) or {})          # a copy: it goes into the state file only after a step is done
    if rec.get("withheld"):
        return Outcome(0, f"publish: none ({target} was withdrawn)")
    site = site_of(cfg)
    url = npg.public(site, npg.day_path(site, target))
    r = ready(target, private, now)
    todo: dict[str, ns.Edition] = {}
    if r.edition:
        mark = fingerprint(r.edition, cfg)
        if rec.get("mark") != mark:
            todo[target] = r.edition
            rec.update({"mark": mark, "live": ""})
    if not day:                                       # the days before today that have a good note and are not out
        for k in range(int(cfg["backfill_days"]), 0, -1):
            d = (now - timedelta(days=k)).strftime("%Y-%m-%d")
            old = st["days"].get(d) or {}
            if not old.get("pushed") and not old.get("withheld"):
                rb = ready(d, private, now)
                if rb.edition:
                    todo[d] = rb.edition

    def save() -> None:
        st["days"][target] = rec
        write_json(state_path(), st)

    def end(code: int, line: str) -> Outcome:
        """The outcome. One banner a day goes out when the edition of the day is not on the page.

        It goes out for a note that passed its gate `alert_after_min` minutes ago and is not live, or after the
        last slot of the routine (news_deliver.GIVE_UP) for a note with a gate stamp that gives no edition. A day
        with no stamped note gets the banner of news-gate deliver at that time, so this one stays out.
        """
        passed = r.passed_at
        on_disk = st["days"].get(target) or {}
        if on_disk.get("alerted") or rec.get("live"):
            return Outcome(code, line)
        why = line.split("(", 1)[1].rsplit(")", 1)[0] if "(" in line else line
        message = ""
        if passed and now - passed >= timedelta(minutes=int(cfg["alert_after_min"])):
            ago = int((now - passed).total_seconds() // 60)
            message = f"The news page of {target} is not out, {ago} minutes after the note passed its gate: {why}."
        elif (target == today and not rec.get("pushed") and (now.hour, now.minute) >= nd.GIVE_UP
              and ng.status(target, now)[0] == "FRESH"):
            message = f"No news page today, and the last slot of the routine is over: {why}. The site keeps the last edition."
        if message and alert(message, npg.public(site, site.base) or str(share_config_path().parent),
                             f"news-share publish, {now:%Y-%m-%d %H:%M}\n{line}\nConfig: {share_config_path()}\nState: {state_path()}"):
            st["days"][target] = {**on_disk, "alerted": True}     # only this key: `rec` can hold a step that is not done
            write_json(state_path(), st)
        return Outcome(code, line)

    commit = ""
    try:
        folder = site_folder(cfg)
        if dry:
            editions = {d: e for d, e in stored(folder).items() if not (st["days"].get(d) or {}).get("withheld")}
            editions.update(todo)
            files = tree(cfg, editions)
            bad = leaks(files, private)
            differ = sum(1 for rel, blob in files.items() if not (folder / rel).is_file() or (folder / rel).read_bytes() != blob)
            state = "ready" if r.edition else f"{r.state} ({r.why})"
            n = len(editions)
            return Outcome(1 if bad else 0, f"publish: dry run. {target} is {state}. The site folder gets {len(files)} files for {n} "
                           f"edition{'' if n == 1 else 's'}, and {differ} differ from {folder}. "
                           + (f"STOP: {'; '.join(bad[:6])}." if bad else "No private term is in them."))
        if todo:
            sync(cfg)
            editions = {d: e for d, e in stored(folder).items() if not (st["days"].get(d) or {}).get("withheld")}
            editions.update(todo)
            files = tree(cfg, editions)
            bad = leaks(files, private)
            if bad:
                raise Failed("the output has a private term, so nothing was written: " + "; ".join(bad[:6]))
            write_tree(folder, files)
            commit = commit_push(cfg, f"news: edition of {', '.join(sorted(todo))}")
            at = now.strftime("%Y-%m-%d %H:%M")
            for d in todo:
                one = rec if d == target else dict(st["days"].get(d) or {})
                one.update({"pushed": at, "commit": commit or one.get("commit", ""),
                            "sha": hashlib.sha256(files[f"{d}/index.html"]).hexdigest()})
                st["days"][d] = one
            write_json(state_path(), st)              # the push is done: a later run does not build these days again
    except Deferred as e:
        return end(0, f"publish: wait ({e})")
    except Failed as e:
        return end(1, f"publish: FAILED ({e})")

    did = [f"pushed {', '.join(sorted(todo))}" + (f" as commit {commit}" if commit else "")] if todo else []
    if not rec.get("pushed"):                         # the note of the day cannot go out now, and no page of it is out
        why = f"{r.state} ({r.why})"
        return end(0, f"publish: out. {did[0]}. {target}: {why}" if did else f"publish: {why}")

    if not rec.get("live"):
        page_file = folder / target / "index.html"
        if not url or not page_file.is_file():
            return end(1, "publish: FAILED (the page has no public address to test: set site.origin in share-config.json)")
        if not live(url, page_file.read_bytes(), fetch, wait, sleep):
            return end(0, f"publish: wait ({target} is pushed, and {url} does not give the new page yet)")
        rec["live"] = now.strftime("%Y-%m-%d %H:%M")
        save()
        did.append("live")

    d = cfg["discord"]
    if (d["enabled"] and d["channel"] and not no_link and target == today and now.hour < int(d["until_hour"])
            and not (rec.get("link") or {}).get("id")):
        try:
            mid = send(str(d["channel"]), link_text(cfg, target, url), bool(d["silent"]))
        except Failed as e:
            return end(1, f"publish: FAILED ({target} is live, and the link message did not go out: {e})")
        rec["link"] = {"id": mid, "at": now.strftime("%Y-%m-%d %H:%M")}
        save()
        did.append("link sent")
    if did:
        return Outcome(0, f"publish: out. {target}: {', '.join(did)}. {url}")
    return Outcome(0, f"publish: done ({target} is live" + (f". Its note: {r.why}" if r.state != "ready" and r.why else "") + ")")


def unpublish(day: str, *, delete: Delete = discord_delete, lock_wait: float = 150,
              sleep: Callable[[float], None] = time.sleep) -> Outcome:
    """Take one edition off the site, and keep it off. This works when `publish` is false too."""
    if not valid_day(day):
        return Outcome(1, f"unpublish: FAILED ({day} is not a day)")
    with one_run(lock_wait, sleep) as mine:           # it waits: a publish run that is at work ends first
        if not mine:
            return Outcome(1, f"unpublish: FAILED (another run of the publisher held the lock for {lock_wait:g} s. "
                              f"Nothing changed. Run the command again)")
        return _unpublish(day, delete)


def _unpublish(day: str, delete: Delete) -> Outcome:
    cfg = config()
    st = load_state()
    rec = dict(st["days"].get(day) or {})
    rec["withheld"] = True
    st["days"][day] = rec
    write_json(state_path(), st)                      # first, so that no run puts the day out again
    try:
        sync(cfg)
        folder = site_folder(cfg)
        (folder / "data" / f"{day}.json").unlink(missing_ok=True)
        shutil.rmtree(folder / day, ignore_errors=True)
        write_tree(folder, tree(cfg, stored(folder)))
        commit = commit_push(cfg, f"news: withdraw the edition of {day}")
    except (Deferred, Failed) as e:
        return Outcome(1, f"unpublish: FAILED ({e}). {day} is marked as withdrawn, so no run publishes it. Run the command again to remove the page")
    link = rec.get("link") or {}
    gone = bool(link.get("id")) and delete(str(cfg["discord"]["channel"]), str(link["id"]))
    rec.update({"live": "", "mark": "", "link": {} if gone else link})
    st["days"][day] = rec
    write_json(state_path(), st)
    words = "its link message is deleted" if gone else "its link message is still in the channel" if link.get("id") else "it had no link message"
    return Outcome(0, f"unpublish: {day} is off the site" + (f" (commit {commit})" if commit else " (it was not on the site)") + f", and {words}.")


def status_text(now: datetime | None = None) -> str:
    """The settings and the last days, for a person. No private term and no channel id is in the text."""
    now = now or datetime.now()
    cfg, st = config(), load_state()
    site = site_of(cfg)
    private = tuple(cfg["private_terms"])
    out = [f"publish: {'on' if cfg['publish'] else 'off'}. Discord link: {'on' if cfg['discord']['enabled'] and cfg['discord']['channel'] else 'off'}. "
           f"{len(private)} private terms. Site: {npg.public(site, site.base) or '(no origin set)'}. Clone: {clone_path(cfg)}."]
    for k in range(3):
        d = (now - timedelta(days=k)).strftime("%Y-%m-%d")
        rec = st["days"].get(d) or {}
        r = ready(d, private, now)
        bits = [f"note {r.state}" + (f" ({r.why})" if r.why else "")]
        bits += [f"{key} {rec[key]}" for key in ("pushed", "live") if rec.get(key)]
        if (rec.get("link") or {}).get("at"):
            bits.append(f"link sent {rec['link']['at']}")
        if rec.get("withheld"):
            bits.append("WITHDRAWN")
        out.append(f"{d}: " + ", ".join(bits))
    return "\n".join(out)
