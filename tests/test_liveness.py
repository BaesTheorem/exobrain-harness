"""liveness.check() must turn a dropped connection into `unknown`, never a crash.

One bad server used to stop the whole sweep (2026-12-25, IncompleteRead).
Each case uses a real local socket, so the exception is the one urllib raises.
"""

from __future__ import annotations

import socket
import struct
import threading

import pytest
from conftest import load_script

liveness = load_script("job-search/liveness.py")

PAGE = b"<html><body>" + b"An open position with a long description. " * 80 + b"</body></html>"
FULL = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(PAGE)
# Only a chunked body raises IncompleteRead here: with a Content-Length,
# read(n) returns the short body without an error.
CHUNKED = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n%x\r\n" % len(PAGE)


def serve(payload: bytes, *, reset: bool = False) -> str:
    """Answer one request with `payload`, then close (or reset) the connection."""
    srv = socket.create_server(("127.0.0.1", 0))

    def run() -> None:
        with srv:
            conn, _ = srv.accept()
            with conn:
                conn.recv(65536)
                conn.sendall(payload)
                if reset:
                    conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

    threading.Thread(target=run, daemon=True).start()
    return f"http://127.0.0.1:{srv.getsockname()[1]}/job"


@pytest.mark.parametrize(("payload", "reset"), [
    pytest.param(CHUNKED + PAGE[:100], False, id="chunk-cut-short"),
    pytest.param(b"", False, id="closed-with-no-answer"),
    pytest.param(FULL + PAGE[:100], True, id="reset-in-body"),
    pytest.param(b"not http at all\r\n\r\n", False, id="bad-status-line"),
])
def test_dropped_connection_is_unknown(payload: bytes, reset: bool) -> None:
    verdict, why = liveness.check(serve(payload, reset=reset))
    assert verdict == "unknown"
    assert why.startswith("error: ")


def test_full_page_is_open() -> None:
    """Positive control: the same server with a complete body reads as open."""
    assert liveness.check(serve(FULL + PAGE))[0] == "open"
