"""mcp-lazy/bin/mcp-ondemand: store before remove, restore through the CLI, restart a Console chat.

No test touches the real ~/.claude.json, the real claude CLI or the real
Console: each run gets a fake CLI that logs its arguments, a temporary config,
and MIST_CONSOLE_SESSION only when a test sets it.
"""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TOOL = REPO / "mcp-lazy" / "bin" / "mcp-ondemand"
REA = {"type": "stdio", "command": "/opt/homebrew/bin/python3", "args": ["-I", "-S", "/x/mcp-lazy", "rea"]}
KIWI = {"type": "http", "url": "https://mcp.example/kiwi"}
POGO = {"type": "stdio", "command": "/x/mcp-lazy", "args": ["pokemon-go"]}
FAKE_CLAUDE = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")
sys.exit(int(os.environ.get("FAKE_CLAUDE_EXIT", "0")))
"""


@pytest.fixture
def env(tmp_path):
    (tmp_path / "proj").mkdir()
    (tmp_path / "claude.json").write_text(json.dumps({"mcpServers": {"rea": REA, "kiwi": KIWI, "things3": {}}}))
    (tmp_path / "proj" / ".mcp.json").write_text(json.dumps({"mcpServers": {"pokemon-go": POGO}}))
    fake = tmp_path / "claude"
    fake.write_text(FAKE_CLAUDE)
    fake.chmod(0o755)
    e = {k: v for k, v in os.environ.items() if k != "MIST_CONSOLE_SESSION"}
    e.update(MCP_ONDEMAND_CLAUDE=str(fake), MCP_ONDEMAND_CLAUDE_JSON=str(tmp_path / "claude.json"),
             MCP_ONDEMAND_PROJECT=str(tmp_path / "proj"), MCP_ONDEMAND_STORE=str(tmp_path / "store.json"),
             MCP_ONDEMAND_CONSOLE="http://127.0.0.1:9", FAKE_CLAUDE_LOG=str(tmp_path / "calls.log"))
    return e


def run(env, *args):
    return subprocess.run([sys.executable, str(TOOL), *args], env=env, capture_output=True, text=True, timeout=60)


def calls(env):
    p = Path(env["FAKE_CLAUDE_LOG"])
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def test_remove_stores_then_removes_with_the_right_scope(env):
    r = run(env, "remove", "rea", "pokemon-go")
    assert r.returncode == 0, r.stderr
    store = json.loads(Path(env["MCP_ONDEMAND_STORE"]).read_text())
    assert store == {"rea": REA, "pokemon-go": POGO}
    assert Path(env["MCP_ONDEMAND_STORE"]).stat().st_mode & 0o777 == 0o600
    assert calls(env) == [["mcp", "remove", "-s", "user", "rea"], ["mcp", "remove", "-s", "project", "pokemon-go"]]


def test_remove_stops_before_any_removal_when_the_store_cannot_be_written(env, tmp_path):
    env["MCP_ONDEMAND_STORE"] = str(tmp_path / "no-such-dir" / "store.json")
    r = run(env, "remove", "rea")
    assert r.returncode != 0
    assert calls(env) == []


def test_add_restores_the_stored_definition_and_skips_active_servers(env):
    Path(env["MCP_ONDEMAND_STORE"]).write_text(json.dumps({"fli": {"type": "stdio", "command": "fli-mcp"}}))
    r = run(env, "add", "fli", "rea")
    assert r.returncode == 0, r.stderr
    assert calls(env) == [["mcp", "add-json", "-s", "user", "fli", json.dumps({"type": "stdio", "command": "fli-mcp"})]]
    assert "new session" in r.stdout


def test_add_without_a_stored_definition_fails_and_names_the_server(env):
    r = run(env, "add", "gondola")
    assert r.returncode == 1
    assert "gondola: no stored definition" in r.stderr
    assert calls(env) == []


def test_groups_expand_and_unknown_names_are_refused(env):
    r = run(env, "remove", "travel", "--dry-run")
    assert r.returncode == 0
    assert "would run: claude mcp remove -s user kiwi" in r.stdout
    assert calls(env) == [] and not Path(env["MCP_ONDEMAND_STORE"]).exists()
    bad = run(env, "remove", "things3")
    assert bad.returncode != 0 and "not an on-demand server" in bad.stderr
    assert calls(env) == []


def test_add_in_a_console_chat_asks_the_console_to_restart_it(env):
    hits = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 -- http.server names
            hits.append(self.path)
            body = json.dumps({"ok": True, "stopped": False, "deferred": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        Path(env["MCP_ONDEMAND_STORE"]).write_text(json.dumps({"fli": {"type": "stdio", "command": "fli-mcp"}}))
        env.update(MIST_CONSOLE_SESSION="s123", MCP_ONDEMAND_CONSOLE=f"http://127.0.0.1:{srv.server_port}")
        r = run(env, "add", "fli")
    finally:
        srv.shutdown()
    assert r.returncode == 0, r.stderr
    assert hits == ["/sessions/s123/restart"]
    assert "restarts at its next message" in r.stdout


def test_list_shows_each_state(env):
    Path(env["MCP_ONDEMAND_STORE"]).write_text(json.dumps({"gondola": KIWI}))
    state = {line.split()[0]: line.split(None, 3)[3] for line in run(env, "list").stdout.splitlines()[1:]}
    assert state["rea"] == "active"
    assert state["gondola"] == "stored"
    assert state["letsfg"].startswith("MISSING")
