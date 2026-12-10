"""bin/discord-dm: the notify policy decides which DMs go out, and it fails open."""

import importlib.machinery
import importlib.util
import json
import os
import pathlib
import time

import pytest

# Before the module loads: no test may reach Discord, whatever it calls.
os.environ["DISCORD_DM_DRY_RUN"] = "1"

_PATH = pathlib.Path(__file__).resolve().parent.parent / "bin" / "discord-dm"
_loader = importlib.machinery.SourceFileLoader("discord_dm", str(_PATH))
_spec = importlib.util.spec_from_loader("discord_dm", _loader)
assert _spec is not None
dm = importlib.util.module_from_spec(_spec)
_loader.exec_module(dm)


def at(hhmm):
    """An epoch time today at local HH:MM."""
    h, m = (int(x) for x in hhmm.split(":"))
    lt = time.localtime()
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, m, 0, 0, 0, -1))


@pytest.fixture
def box(tmp_path, monkeypatch):
    """Policy, queue and ledger in a temp folder; a fake token; no network."""
    monkeypatch.setattr(dm, "POLICY_DIR", tmp_path)
    monkeypatch.setattr(dm, "POLICY", tmp_path / "policy.json")
    monkeypatch.setattr(dm, "HELD", tmp_path / "held.jsonl")
    monkeypatch.setattr(dm, "LEDGER", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(dm, "record", lambda *a, **k: None)
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "test-token")
    monkeypatch.setenv("DISCORD_NOTIFY_CHAT_ID", "1")
    monkeypatch.setenv("DISCORD_SEND_SOURCE", "com.exobrain.test-watch")
    monkeypatch.delenv("DISCORD_URGENT", raising=False)

    def refuse(*a, **k):
        raise AssertionError("a test reached the network")
    monkeypatch.setattr(dm.urllib.request, "urlopen", refuse)

    class Box:
        path = tmp_path

        @staticmethod
        def policy(discord):
            (tmp_path / "policy.json").write_text(json.dumps({"discord": discord}))

        @staticmethod
        def ledger():
            p = tmp_path / "ledger.jsonl"
            return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

        @staticmethod
        def held():
            return dm.read_held()
    return Box


def test_source_is_the_launchd_label_then_the_console_then_the_shell():
    assert dm.source_id({"DISCORD_SEND_SOURCE": "x", "XPC_SERVICE_NAME": "com.exobrain.a"}) == "x"
    assert dm.source_id({"XPC_SERVICE_NAME": "com.exobrain.a", "MIST_CONSOLE_SESSION": "s1"}) == "com.exobrain.a"
    assert dm.source_id({"XPC_SERVICE_NAME": "application.com.exobrain.mist-console.1.2",
                         "MIST_CONSOLE_SESSION": "s1"}) == "console"
    assert dm.source_id({"XPC_SERVICE_NAME": "0"}) == "shell"
    assert dm.source_id({}) == "shell"


def test_no_policy_and_a_broken_policy_both_send(box):
    assert dm.decide(dm.load_policy(), "a") == ("send", "")
    (box.path / "policy.json").write_text("{not json")
    assert dm.decide(dm.load_policy(), "a") == ("send", "")
    (box.path / "policy.json").write_text('["a list"]')
    assert dm.decide(dm.load_policy(), "a") == ("send", "")


def test_switches_mutes_and_quiet_hours():
    now = at("12:00")
    pol = {"discord": {"sources": {"off": {"send": False}, "muted": {"mute_until": now + 60},
                                   "expired": {"mute_until": now - 60}}}}
    assert dm.decide(pol, "off", now)[0] == "off"
    assert dm.decide(pol, "muted", now)[0] == "muted"
    assert dm.decide(pol, "expired", now)[0] == "send"
    assert dm.decide(pol, "other", now)[0] == "send"
    assert dm.decide({"discord": {"enabled": False}}, "other", now)[0] == "off"
    quiet = {"discord": {"quiet": {"enabled": True, "start": "23:00", "end": "07:00"},
                         "sources": {"off": {"send": False}}}}
    assert dm.decide(quiet, "a", at("23:30"))[0] == "hold"
    assert dm.decide(quiet, "a", at("06:59"))[0] == "hold"
    assert dm.decide(quiet, "a", at("07:00"))[0] == "send"
    assert dm.decide(quiet, "a", at("23:30"), urgent=True)[0] == "send"
    assert dm.decide(quiet, "off", at("12:00"), urgent=True)[0] == "off"      # urgent never beats a switch
    day = {"discord": {"quiet": {"enabled": True, "start": "09:00", "end": "17:00"}}}
    assert dm.decide(day, "a", at("12:00"))[0] == "hold" and dm.decide(day, "a", at("18:00"))[0] == "send"
    same = {"discord": {"quiet": {"enabled": True, "start": "09:00", "end": "09:00"}}}
    assert dm.decide(same, "a", at("09:00"))[0] == "send"


def test_a_source_that_is_off_sends_nothing_and_says_so_in_the_ledger(box):
    box.policy({"sources": {"com.exobrain.test-watch": {"send": False}}})
    assert dm.send("**Watch**\nprice drop") == 0
    (row,) = box.ledger()
    assert row["action"] == "off" and row["source"] == "com.exobrain.test-watch" and "price drop" in row["text"]


def test_an_allowed_dm_is_sent_and_recorded(box):
    assert dm.send("hello") == 0
    (row,) = box.ledger()
    assert row["action"] == "sent" and row["message_id"] == "dry-run"


def test_quiet_hours_hold_then_one_digest_goes_out(box, monkeypatch):
    box.policy({"quiet": {"enabled": True, "start": "00:00", "end": "23:59"}})
    assert dm.send("**A**\none") == 0 and dm.send("**B**\ntwo") == 0
    assert [r["text"] for r in box.held()] == ["**A**\none", "**B**\ntwo"]
    assert dm.flush() is True and len(box.held()) == 2          # still quiet: nothing moves
    box.policy({"quiet": {"enabled": False}})
    sent = []
    monkeypatch.setattr(dm, "post", lambda text, source: sent.append(text) or "m1")
    assert dm.flush() is True
    assert len(sent) == 1 and "2 alerts" in sent[0] and "**A** one" in sent[0] and "**B** two" in sent[0]
    assert box.held() == [] and [r["action"] for r in box.ledger()] == ["held", "held", "digest"]


def test_send_now_does_not_wait_for_quiet_hours_to_end(box, monkeypatch):
    box.policy({"quiet": {"enabled": True, "start": "00:00", "end": "23:59"}})
    assert dm.send("**A**\none") == 0
    sent = []
    monkeypatch.setattr(dm, "post", lambda text, source: sent.append(text) or "m1")
    assert dm.flush() is True and sent == []                   # the timer path still waits
    assert dm.flush(force=True) is True and len(sent) == 1
    assert box.held() == []


def test_send_now_still_obeys_the_primary_switch(box, monkeypatch):
    box.policy({"enabled": False})
    dm.hold("a", "first")
    monkeypatch.setattr(dm, "post", lambda text, source: pytest.fail("the switch is off"))
    assert dm.flush(force=True) is True
    assert [r["text"] for r in box.held()] == ["first"]


def test_discard_drops_the_queue_and_the_ledger_keeps_the_count(box):
    dm.hold("a", "first")
    dm.hold("b", "second")
    assert dm.discard_held() == 2 and box.held() == []
    last = box.ledger()[-1]
    assert last["action"] == "discarded" and last["count"] == 2
    assert dm.discard_held() == 0


def test_a_failed_digest_keeps_the_queue_in_order(box, monkeypatch):
    dm.hold("a", "first")
    dm.hold("b", "second")
    monkeypatch.setattr(dm, "post", lambda text, source: None)
    assert dm.flush() is False
    assert [r["text"] for r in box.held()] == ["first", "second"]


def test_urgent_goes_through_quiet_hours(box, monkeypatch):
    box.policy({"quiet": {"enabled": True, "start": "00:00", "end": "23:59"}})
    monkeypatch.setenv("DISCORD_URGENT", "1")
    assert dm.send("leave now") == 0
    assert box.held() == [] and box.ledger()[-1]["action"] == "sent"


def test_gate_tells_an_outside_sender_what_to_do(box):
    assert dm.send("one", gate_only=True) == 0
    assert box.ledger()[-1]["action"] == "passed"
    box.policy({"sources": {"com.exobrain.test-watch": {"mute_until": time.time() + 3600}}})
    assert dm.send("two", gate_only=True) == dm.GATE_TAKEN
    assert box.ledger()[-1]["action"] == "muted"


def test_digest_of_many_stays_under_the_discord_limit():
    rows = [{"ts": at("01:00") + i, "source": "s", "text": f"**T{i}**\n" + "x" * 300} for i in range(40)]
    text = dm.digest(rows)
    assert len(text) < 2000 and "more" in text and text.startswith("**Held in quiet hours**: 40 alerts")



# ---- which launchd job a call belongs to -----------------------------------
def fake_tool(ps, jobs):
    """ps: {pid: ppid}. jobs: {pid: label}. Answers as /bin/ps and launchctl do."""
    def tool(argv):
        if argv[0].endswith("ps"):
            return "".join(f"{pid:>5} {ppid:>5}\n" for pid, ppid in ps.items())
        return "PID\tStatus\tLabel\n-\t0\tcom.exobrain.idle\n" + "".join(
            f"{pid}\t0\t{label}\n" for pid, label in jobs.items())
    return tool


def test_child_of_a_job_gets_the_job_label_from_the_process_tree():
    # macOS gives a child XPC_SERVICE_NAME=0, so the tree is the record.
    tool = fake_tool({900: 800, 800: 700, 700: 1}, {700: "com.exobrain.penny-lane-scan"})
    assert dm.launchd_job({"XPC_SERVICE_NAME": "0"}, pid=900, tool=tool) == "com.exobrain.penny-lane-scan"
    assert dm.launchd_job({}, pid=900, tool=tool) == "com.exobrain.penny-lane-scan"


def test_the_first_process_of_a_job_uses_its_own_label():
    def no_tool(argv):
        raise AssertionError("the environment was enough")
    assert dm.launchd_job({"XPC_SERVICE_NAME": "com.exobrain.ops-tick"}, pid=5, tool=no_tool) == "com.exobrain.ops-tick"


def test_nearest_launchd_ancestor_decides():
    # A chat under the Console app, which a job started long ago: not that job.
    tool = fake_tool({900: 800, 800: 700, 700: 1},
                     {800: "application.com.exobrain.mist-console.1.2", 700: "com.exobrain.old"})
    assert dm.launchd_job({"XPC_SERVICE_NAME": "0"}, pid=900, tool=tool) == ""
    assert dm.source_id({"XPC_SERVICE_NAME": "0", "MIST_CONSOLE_SESSION": "s1"}, tool=tool) == "console"


def test_no_job_in_the_tree_is_a_shell_and_silent_tools_do_not_raise():
    tool = fake_tool({900: 800, 800: 1}, {})
    assert dm.launchd_job({}, pid=900, tool=tool) == ""
    assert dm.source_id({}, tool=tool) == "shell"
    assert dm.source_id({}, tool=lambda argv: "") == "shell"
    loop = fake_tool({900: 800, 800: 900}, {})          # bad data must not hang
    assert dm.launchd_job({}, pid=900, tool=loop) == ""


def test_explicit_source_wins_over_the_tree():
    tool = fake_tool({900: 700, 700: 1}, {700: "com.exobrain.a"})
    assert dm.source_id({"DISCORD_SEND_SOURCE": "com.exobrain.b"}, tool=tool) == "com.exobrain.b"


def test_help_and_an_unknown_option_send_nothing(box, capsys):
    assert dm.main(["discord-dm", "--help"]) == 0
    assert "discord-dm --check" in capsys.readouterr().out
    assert dm.main(["discord-dm", "--helpp"]) == 2
    assert "unknown option --helpp" in capsys.readouterr().err
    assert box.ledger() == []                                   # no send, no ledger line
    assert dm.main(["discord-dm", "--", "two", "words"]) == 0   # text that only starts with dashes is a message
    assert dm.main(["discord-dm", "--3 items left"]) == 0
    assert [r["action"] for r in box.ledger()] == ["sent", "sent"]

