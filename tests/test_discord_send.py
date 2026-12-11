"""Tests for discord/discord-send.py: the flags of a message, and that the earlier call forms did not change.

No test sends: the token reader, the log and the HTTP call are planted, and a request that the plants do not
catch raises.
"""

import io
import json
import sys

import pytest

from conftest import load_script

ds = load_script("discord/discord-send.py")


@pytest.fixture
def wire(monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(ds, "load_token", lambda: "T")
    monkeypatch.setattr(ds, "record", lambda *a, **k: calls.append(("record", a[0], a[1])))
    monkeypatch.setattr(ds, "send", lambda token, channel, content, silent=False, no_ping=False:
                        calls.append(("send", channel, content, silent, no_ping)) or {"id": "9"})
    monkeypatch.setattr(ds, "send_file", lambda token, channel, content, path:
                        calls.append(("file", channel, content, path)) or {"id": "8", "attachments": [1]})
    monkeypatch.setattr(ds, "delete", lambda token, channel, mid: calls.append(("delete", channel, mid)) or 204)

    def no_network(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(ds.urllib.request, "urlopen", no_network)
    return calls


def run(monkeypatch, *argv: str) -> None:
    monkeypatch.setattr(sys, "argv", ["discord-send.py", *argv])
    ds.main()


def test_payload_has_a_flag_only_when_it_is_asked_for():
    assert ds.payload("hi") == {"content": "hi"}
    assert ds.payload("hi", silent=True) == {"content": "hi", "flags": 4096}
    assert ds.payload("hi", no_ping=True) == {"content": "hi", "allowed_mentions": {"parse": []}}
    assert ds.payload("hi", True, True) == {"content": "hi", "flags": 4096, "allowed_mentions": {"parse": []}}


def test_flags_can_stand_in_any_position(wire, monkeypatch, capsys):
    run(monkeypatch, "C1", "hello @everyone", "--silent", "--no-ping")
    run(monkeypatch, "--silent", "C1", "hello")
    run(monkeypatch, "C1", "--no-ping", "hello")
    assert [c for c in wire if c[0] == "send"] == [("send", "C1", "hello @everyone", True, True), ("send", "C1", "hello", True, False),
                                                   ("send", "C1", "hello", False, True)]
    assert capsys.readouterr().out.splitlines()[0] == "sent 9 (15 chars)"


def test_call_forms_from_before_the_flags_are_the_same(wire, monkeypatch, tmp_path, capsys):
    run(monkeypatch, "C1", "plain text")
    text = tmp_path / "m.txt"
    text.write_text("from a file\n")
    run(monkeypatch, "C1", "--file", str(text))
    run(monkeypatch, "C1", "a caption", "--attach", str(text))
    assert [c for c in wire if c[0] != "record"] == [("send", "C1", "plain text", False, False), ("send", "C1", "from a file", False, False),
                                                     ("file", "C1", "a caption", str(text))]
    assert "sent 8 with 1 attachment(s)" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", ["discord-send.py", "C1"])
    with pytest.raises(SystemExit):
        ds.main()
    monkeypatch.setattr(sys, "argv", ["discord-send.py", "C1", "--silent"])       # a flag is not a message
    with pytest.raises(SystemExit):
        ds.main()


def test_delete_removes_one_message(wire, monkeypatch, capsys):
    run(monkeypatch, "C1", "--delete", "77")
    assert wire == [("delete", "C1", "77")] and capsys.readouterr().out.strip() == "deleted 77"


def test_request_of_a_silent_message(monkeypatch):
    seen = {}

    class Answer(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout=0):
        seen.update(url=req.full_url, method=req.get_method(), body=json.loads(req.data) if req.data else None, auth=req.get_header("Authorization"))
        return Answer(b'{"id": "5"}')
    monkeypatch.setattr(ds.urllib.request, "urlopen", urlopen)
    assert ds.send("T", "C1", "hi", silent=True, no_ping=True) == {"id": "5"}
    assert seen == {"url": "https://discord.com/api/v10/channels/C1/messages", "method": "POST", "auth": "Bot T",
                    "body": {"content": "hi", "flags": 4096, "allowed_mentions": {"parse": []}}}
    assert ds.delete("T", "C1", "77") == 200
    assert (seen["method"], seen["body"], seen["auth"]) == ("DELETE", None, "Bot T") and seen["url"].endswith("/channels/C1/messages/77")
