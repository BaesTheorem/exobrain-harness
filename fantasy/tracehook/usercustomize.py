"""The recorder of fantasy/bin/espn-trace. Python imports a module with this
name at start when its folder is on PYTHONPATH, so each Python process that
the traced command starts loads it. It does nothing unless ESPN_TRACE_FILE
is set.

One JSON line per `urllib.request.urlopen` call: host, path, views, status,
bytes on the wire, time, and if the request asked for gzip. `key` is a hash
of the method, the full URL and the filter header, so the summary can tell a
request that was sent two times from two requests with different ids.

INVARIANTS
- Never writes a header, a cookie, a query value or a body. The `key` hash
  is the only thing that comes from them.
- Writes a path only for an ESPN host, with each id masked. For any other
  host the record holds the host name only: a webhook URL has a secret in
  its path.
- A fault in the recorder must not change the traced command: `_log` drops
  a line that it cannot write.
"""
import hashlib
import json
import os
import re
import time

_OUT = os.environ.get("ESPN_TRACE_FILE")
_ESPN = re.compile(r"(^|\.)espn\.(com|net)$")
_IDS = re.compile(r"/(leagues|events|competitions|athletes|teams|topics|players|fans|members|messages|odds)/[^/?]+")


def mask(host: str, path: str) -> str:
    """The path with each id replaced, or nothing for a host that is not ESPN's."""
    if not _ESPN.search(host.split(":")[0]):
        return ""
    return _IDS.sub(r"/\1/{}", path)


def _log(rec: dict) -> None:
    try:
        with open(_OUT or os.devnull, "a") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass


class _Counted:
    """An open response that counts the bytes read and writes the record when it closes."""

    def __init__(self, r, rec, t0):
        self._r, self._rec, self._t0, self._n, self._done = r, rec, t0, 0, False

    def read(self, *a):
        b = self._r.read(*a)
        self._n += len(b)
        return b

    def _finish(self):
        if not self._done:
            self._done = True
            self._rec.update(bytes=self._n, ms=round((time.perf_counter() - self._t0) * 1000),
                             enc=(self._r.headers.get("Content-Encoding") or "") if getattr(self._r, "headers", None) else "")
            _log(self._rec)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self._finish()
        return self._r.__exit__(*a)

    def close(self):
        self._finish()
        return self._r.close()

    def __del__(self):                      # a caller that never closes: json.load(urlopen(...))
        self._finish()

    def __getattr__(self, k):
        return getattr(self._r, k)

    def __iter__(self):
        return iter(self._r)


if _OUT:
    import urllib.error
    import urllib.parse
    import urllib.request

    _real = urllib.request.urlopen

    def _urlopen(req, *a, **kw):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        u = urllib.parse.urlsplit(url)
        q = urllib.parse.parse_qs(u.query) if _ESPN.search(u.netloc.split(":")[0]) else {}
        sent = {k.lower(): v for k, v in (req.header_items() if hasattr(req, "header_items") else [])}
        method = req.get_method() if hasattr(req, "get_method") else "GET"
        rec = {"pid": os.getpid(), "method": method,
               "host": u.netloc, "path": mask(u.netloc, u.path), "views": q.get("view", []),
               "period": (q.get("scoringPeriodId") or [None])[0],
               "filter": "x-fantasy-filter" in sent, "gzip_asked": "accept-encoding" in sent,
               "key": hashlib.sha256(f"{method} {url} {sent.get('x-fantasy-filter', '')}".encode()).hexdigest()[:16]}
        t0 = time.perf_counter()
        try:
            r = _real(req, *a, **kw)
        except urllib.error.HTTPError as e:
            rec.update(status=e.code, bytes=0, ms=round((time.perf_counter() - t0) * 1000), enc="")
            _log(rec)
            raise
        except Exception as e:
            rec.update(status=type(e).__name__, bytes=0, ms=round((time.perf_counter() - t0) * 1000), enc="")
            _log(rec)
            raise
        rec["status"] = getattr(r, "status", None) or 200
        return _Counted(r, rec, t0)

    urllib.request.urlopen = _urlopen
