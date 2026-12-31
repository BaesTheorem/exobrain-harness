"""Prompt-cache policy of the headless runners (token audit 2026-12-15).

Batch runners write the 5-minute cache. The calls of one run come back to back
(98% of the gaps are under 5 min), so a write at 1.25x the input price costs
less than a 1-hour write at 2x. A call-level simulation of 30 days put the
saving at 6% to 9% of headless spend. The memory writer makes one call per run,
so it turns the cache off. Chats with long gaps between turns (the Discord
chatter, the phone server, the Zulip listener) keep the 1-hour default: the
same simulation showed that a 5-minute cache costs more for Console chats.
The routine runner (mist-console/run-routine.sh) and the gitignored watchers
follow the same rule but are not in this repo.
"""

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

BATCH_RUNNERS = [
    "job-search/run-job-scan.sh",
    "job-search/nearby_fit.py",
    "kc-civic/run-sync.sh",
    "kc-civic/kccivic/prep.py",
    "kc-civic/run-georgist.sh",
    "kc-civic/georgist/judge.py",
    "kcurbex/kcurbexcli/cli.py",
    "salon-ramon/run-haircut-check.sh",
    "transcript-processing/run-process-supernote.sh",
    "transcript-processing/run-process-transcript.sh",
    "expert-panel/panel.py",
    "fantasy/bin/chat-watch",
    "fantasy/bin/roster-watch",
    "pokemon-go/pogocli.py",
]
CHAT_RUNNERS = [
    "claude-bot/modules/chatter.py",
    "phone/server.py",
    "zulip/com.exobrain.zulip-listener.plist",
]


def text(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


def test_batch_runners_write_the_5_minute_cache():
    missing = [r for r in BATCH_RUNNERS if "FORCE_PROMPT_CACHING_5M" not in text(r)]
    assert missing == [], f"batch runners without FORCE_PROMPT_CACHING_5M: {missing}"


def test_chat_runners_keep_the_1_hour_cache():
    assert [r for r in CHAT_RUNNERS if "FORCE_PROMPT_CACHING_5M" in text(r)] == []


def test_memory_writer_turns_the_cache_off():
    src = text("scripts/session_memory.py")
    assert 'env[f"DISABLE_PROMPT_CACHING_{family}"] = "1"' in src
    assert "FORCE_PROMPT_CACHING_5M" not in src
