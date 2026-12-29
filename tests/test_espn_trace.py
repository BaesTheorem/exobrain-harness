"""fantasy/bin/espn-trace and its recorder: what a trace holds, and what it must not hold.

Also the rule that the trace found on 2026-12-26: each fetcher under fantasy/
asks for gzip. ESPN and Sleeper compress only on request, and no fetcher
asked, so the watchers moved approximately 7 times the bytes they needed.
"""

import importlib.machinery
import importlib.util
import json
import re
import shutil
import subprocess
import urllib.request

import pytest
from conftest import REPO

FANTASY = REPO / "fantasy"
TOOL = FANTASY / "bin" / "espn-trace"
_loader = importlib.machinery.SourceFileLoader("espn_trace", str(TOOL))
_spec = importlib.util.spec_from_loader("espn_trace", _loader)
assert _spec
et = importlib.util.module_from_spec(_spec)
_loader.exec_module(et)

SECRET = "AEB-cookie-value"
LEAGUE_ID = "8675309"


class _Body:
    status = 200

    def __init__(self, data: bytes, encoding: str = "gzip"):
        self._data, self.headers = data, {"Content-Encoding": encoding}

    def read(self, *a):
        data, self._data = self._data, b""
        return data

    def close(self):
        pass

    def __exit__(self, *a):
        return False


@pytest.fixture
def hook(monkeypatch, tmp_path):
    """The recorder, loaded with a trace file and a transport that makes no request."""
    log = tmp_path / "trace.jsonl"
    monkeypatch.setenv("ESPN_TRACE_FILE", str(log))
    monkeypatch.setattr(urllib.request, "urlopen", urllib.request.urlopen)       # teardown puts the real one back
    spec = importlib.util.spec_from_file_location("trace_hook_under_test", FANTASY / "tracehook" / "usercustomize.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "_real", lambda req, *a, **kw: _Body(b"x" * 1234))
    return mod, log


def test_a_record_has_counts_and_no_secret(hook):
    mod, log = hook
    req = urllib.request.Request(
        f"https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/2026/segments/0/leagues/{LEAGUE_ID}/teams/7"
        "?view=mTeam&view=mRoster&scoringPeriodId=16&token=query-secret",
        headers={"Cookie": f"espn_s2={SECRET}", "X-Fantasy-Filter": '{"players": {}}', "Accept-Encoding": "gzip"})
    with mod._urlopen(req) as r:
        assert len(r.read()) == 1234 and r.status == 200          # the caller sees the response unchanged
    text = log.read_text()
    rec = json.loads(text)
    assert rec["path"] == "/apis/v3/games/ffl/seasons/2026/segments/0/leagues/{}/teams/{}"
    assert (rec["views"], rec["period"], rec["filter"], rec["gzip_asked"]) == (["mTeam", "mRoster"], "16", True, True)
    assert (rec["bytes"], rec["status"], rec["enc"]) == (1234, 200, "gzip")
    for private in (SECRET, LEAGUE_ID, "query-secret", "players"):
        assert private not in text
    with mod._urlopen(req) as r:                                  # the same request again has the same key
        r.read()
    other = urllib.request.Request(req.full_url, headers={"X-Fantasy-Filter": '{"players": {"limit": 1}}'})
    mod._urlopen(other).close()                                   # a different filter is a different request
    keys = [json.loads(line)["key"] for line in log.read_text().splitlines()]
    assert keys[0] == keys[1] != keys[2]


def test_a_host_that_is_not_espn_gets_no_path(hook):
    mod, log = hook
    mod._urlopen(urllib.request.Request("https://discord.com/api/webhooks/123/hook-token?view=x")).close()
    rec = json.loads(log.read_text())
    assert (rec["host"], rec["path"], rec["views"], rec["gzip_asked"]) == ("discord.com", "", [], False)
    assert "hook-token" not in log.read_text()


def test_a_response_that_is_never_closed_is_still_recorded(hook):
    mod, log = hook
    body = mod._urlopen(urllib.request.Request("https://site.web.api.espn.com/apis/x")).read()      # as json.load(urlopen(...)) does
    assert len(body) == 1234
    assert json.loads(log.read_text())["bytes"] == 1234


def test_summary_groups_equal_requests_and_counts_the_plain_ones():
    row = {"host": "lm-api-reads.fantasy.espn.com", "path": "/leagues/{}", "views": ["mTeam"], "period": "16", "filter": False,
           "gzip_asked": True, "status": 200, "bytes": 100, "ms": 500, "pid": 1, "key": "a"}
    rows = [row, dict(row, pid=2), dict(row, key="b"),                    # the same URL two times, then a different id
            dict(row, views=["mRoster"], bytes=9000, gzip_asked=False, key="c"),
            dict(row, host="api.sleeper.app", path="", status=503, bytes=0, key="d")]
    s = et.summarize(rows)
    assert (s["requests"], s["bytes"], s["seconds"], s["processes"]) == (5, 9300, 2.5, 2)
    assert (s["repeated"], s["plain"], s["failed"]) == (1, 1, 1)
    assert [(g["views"], g["n"], g["repeated"], g["bytes"]) for g in s["rows"]] == [("mRoster", 1, 0, 9000), ("mTeam", 3, 1, 300), ("mTeam", 1, 0, 0)]
    assert "  no    lm-api-reads.fantasy.espn.com/leagues/{}  views=mRoster  period=16" in et.table(s)


def test_the_recorder_loads_in_a_child_process(tmp_path):
    """End to end with no network: the child reads a local file through urlopen."""
    python = shutil.which("python3") or ""
    if not python:
        pytest.skip("no python3 on PATH")
    data = tmp_path / "body.json"
    data.write_text('{"ok": true}')
    child = f"import urllib.request, json; print(json.load(urllib.request.urlopen({data.as_uri()!r})))"
    if subprocess.run([python, "-c", "import site, sys; sys.exit(0 if site.ENABLE_USER_SITE else 1)"], check=False).returncode:
        pytest.skip("this python3 does not load usercustomize (a virtual environment)")
    out = subprocess.run([str(TOOL), "--json", "--", python, "-c", child], capture_output=True, text=True, timeout=60, check=False)
    s = json.loads(out.stdout)
    assert (out.returncode, s["exit"], s["requests"], s["bytes"]) == (0, 0, 1, len('{"ok": true}'))
    assert s["rows"][0]["plain"] == 1                                     # the child did not ask for gzip, and the trace says so


# Files that call urlopen and do not ask for gzip, each with the reason. A new
# fetcher must ask for gzip, and a fetcher that starts to ask leaves this list.
PLAIN = {
    "bin/chat-watch": "posts to the local Console",
    "bin/cloud-sync": "posts state to our own Worker",
    "bin/season": "small Cloudflare API calls, only when the season starts or stops",
    "espncli/tx.py": "the write lane: small bodies",
    "consensus.py": "HTML pages: the gzip copy of a page can be a different cached render (CBS, 2026-12-26)",
    "examiner.py": "an HTML page, read one time each week",
    "ffmodel/fpranks.py": "an HTML page, read one time each week",
    "ffmodel/injury.py": "an HTML page",
    "ffmodel/nflraw.py": "weekly model data",
    "ffmodel/role.py": "release files that are compressed already",
    "ledger.py": "one 13.5 MB read each week",
    "promo_data.py": "runs only for a promo video",
    "scorebug/snapshot.py": "runs only for a scorebug snapshot",
    "vor.py": "runs only before the draft",
}


def test_each_fetcher_asks_for_gzip_or_is_on_the_list_with_a_reason():
    listed = subprocess.run(["git", "-C", str(FANTASY), "ls-files", "-co", "--exclude-standard"],
                            capture_output=True, text=True, check=True).stdout.split("\n")
    plain = set()
    for rel in filter(None, listed):
        f = FANTASY / rel
        if rel.startswith(("research/", "tracehook/")) or not f.is_file() or not (f.suffix == ".py" or (rel.startswith("bin/") and not f.suffix)):
            continue
        text = f.read_text("utf-8", "replace")
        if re.search(r"\burlopen\(", text) and "Accept-Encoding" not in text:
            plain.add(rel)
    assert plain == set(PLAIN), {"new fetchers without gzip": sorted(plain - set(PLAIN)), "stale entries": sorted(set(PLAIN) - plain)}
