#!/usr/bin/env python3
"""
iMessage Reader for Exobrain
Reads chat.db (requires Full Disk Access on the terminal app).

Usage:
    python3 imessage-reader.py recent [--hours N] [--limit N]
    python3 imessage-reader.py chat "Chat Name or Phone" [--days N] [--limit N]
    python3 imessage-reader.py list [--limit N]
    python3 imessage-reader.py search "keyword" [--days N] [--limit N]
    python3 imessage-reader.py unread
    python3 imessage-reader.py dump [--hours N] [--limit N]
    python3 imessage-reader.py json [--hours N] [--limit N]   (JSON lines, for scripts)

INVARIANTS (do not break these in an edit):
  - Strictly read-only against chat.db; prefer the synced cache snapshot so
    Claude never needs Full Disk Access (see the DB resolution order below).
  - Apple timestamps are nanoseconds since 2001-01-01 UTC. The conversion
    helpers are characterization-tested (tests/test_imessage_reader.py);
    change behavior there and the tests must change deliberately with it.
  - Name-based `chat` resolves through the AddressBook databases
    (handles_for_name, fixed 2026-09-22): chat.db stores no name for a 1:1
    thread, so a name lookup that skips Contacts reports an empty result for
    a thread that exists. `search` filters text and attributedBody in Python.
"""

import json
import sqlite3
import os
import sys
import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

# DB source resolution (so Claude never needs Full Disk Access):
#   1. $IMESSAGE_DB if set
#   2. the launchd-synced cache snapshot (imessage/cache/chat.db) if present
#   3. the live protected DB (needs FDA -- the old, CC-update-fragile path)
# The cache is populated by imessage-sync.py running under launchd with a stable
# FDA'd interpreter. See imessage-sync.py for the why.
_LIVE_DB = os.path.expanduser("~/Library/Messages/chat.db")
_CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")
_CACHE_DB = os.path.join(_CACHE_DIR, "chat.db")
_CACHE_CONTACTS = os.path.join(_CACHE_DIR, "contacts.json")
_STATUS_FILE = os.path.join(_CACHE_DIR, "sync-status.json")


def _resolve_db_path():
    env = os.environ.get("IMESSAGE_DB")
    if env:
        return env
    if os.path.exists(_CACHE_DB):
        return _CACHE_DB
    return _LIVE_DB


DB_PATH = _resolve_db_path()
CONTACTS_DIR = os.path.expanduser("~/Library/Application Support/AddressBook/Sources")

# Apple's epoch: 2001-01-01 00:00:00 UTC
APPLE_EPOCH = datetime(2001, 1, 1)

# Global contact lookup cache: normalized_phone -> "First Last"
_CONTACTS = None


def _normalize_phone(number):
    """Strip non-digit chars, keep leading +."""
    if not number:
        return number
    digits = "".join(c for c in number if c.isdigit() or c == "+")
    # Ensure US numbers have +1 prefix for consistent matching
    if digits.startswith("1") and len(digits) == 11:
        digits = "+" + digits
    elif len(digits) == 10:
        digits = "+1" + digits
    return digits


def get_contacts():
    """Phone→name lookup. Prefers the FDA-free synced cache, falls back to live."""
    global _CONTACTS
    if _CONTACTS is not None:
        return _CONTACTS
    # Prefer the cached contacts map written by imessage-sync.py (no FDA needed).
    if os.path.exists(_CACHE_CONTACTS):
        try:
            with open(_CACHE_CONTACTS, encoding="utf-8") as f:
                _CONTACTS = json.load(f)
            return _CONTACTS
        except Exception:
            pass  # fall through to live AddressBook
    _CONTACTS = {}
    if not os.path.isdir(CONTACTS_DIR):
        return _CONTACTS
    for source in os.listdir(CONTACTS_DIR):
        db_path = os.path.join(CONTACTS_DIR, source, "AddressBook-v22.abcddb")
        if not os.path.isfile(db_path):
            continue
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            rows = conn.execute("""
                SELECT p.ZFULLNUMBER, r.ZFIRSTNAME, r.ZLASTNAME
                FROM ZABCDPHONENUMBER p
                JOIN ZABCDRECORD r ON p.ZOWNER = r.Z_PK
                WHERE p.ZFULLNUMBER IS NOT NULL
            """).fetchall()
            for phone, first, last in rows:
                name = " ".join(filter(None, [first, last])) or None
                if name:
                    _CONTACTS[_normalize_phone(phone)] = name
            conn.close()
        except Exception:
            continue
    return _CONTACTS


def resolve_sender(identifier):
    """Resolve a phone number or email to a contact name, or return as-is."""
    if not identifier:
        return "?"
    contacts = get_contacts()
    normalized = _normalize_phone(identifier)
    return contacts.get(normalized, identifier)


def apple_ts_to_datetime(ts):
    """Convert Apple's CoreData timestamp (nanoseconds since 2001-01-01 UTC) to local datetime."""
    if ts is None or ts == 0:
        return None
    try:
        seconds = ts / 1_000_000_000
        # Timestamps are UTC-based; convert to local for display
        utc_dt = APPLE_EPOCH + timedelta(seconds=seconds)
        local_offset = datetime.now() - datetime.now(timezone.utc).replace(tzinfo=None)
        return utc_dt + local_offset
    except (OverflowError, OSError):
        return None


def utc_cutoff_ts(hours=0, days=0):
    """Get an Apple-epoch nanosecond timestamp for N hours/days ago (UTC)."""
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=hours, days=days)
    return int((cutoff - APPLE_EPOCH).total_seconds() * 1_000_000_000)


def extract_body_text(blob):
    """Extract plain text from NSAttributedString / NSArchiver blob (attributedBody column).

    The blob is an Apple typedstream (NSArchiver) serialization. The text payload
    lives after the first 'NSString' marker with the byte pattern:
        NSString <class metadata> 0x2b('+') <length encoding> <utf-8 text>

    Length encoding follows the typedstream variable-length integer convention:
        - byte < 0x81           -> the byte itself is the length (text follows immediately)
        - 0x81 <u16 little-end> -> 2-byte length (used for messages 128..65535 bytes)
        - 0x82 <u32 little-end> -> 4-byte length
        - 0x83 <u64 little-end> -> 8-byte length
    The escape marker is consumed along with its length bytes before the text begins,
    so a 0x81-tagged string starts 3 bytes after the marker, not 2.
    """
    if not blob:
        return None
    try:
        idx = blob.find(b"NSString")
        if idx == -1:
            return None
        # Jump past 'NSString' and scan for the '+' (0x2b) marker that precedes the text.
        remaining = blob[idx + 8:]
        plus_idx = remaining.find(b"+")
        if plus_idx == -1 or plus_idx > 20:
            return None
        after_plus = remaining[plus_idx + 1:]
        # Decode the typedstream length integer.
        tag = after_plus[0]
        if tag == 0x81:
            length = int.from_bytes(after_plus[1:3], "little")
            text_start = 3
        elif tag == 0x82:
            length = int.from_bytes(after_plus[1:5], "little")
            text_start = 5
        elif tag == 0x83:
            length = int.from_bytes(after_plus[1:9], "little")
            text_start = 9
        else:
            # Lengths below 0x81 are stored directly in the marker byte.
            length = tag
            text_start = 1
        raw = after_plus[text_start : text_start + length]
        return raw.decode("utf-8", errors="replace")
    except Exception:
        return None


def show_status():
    """Report which DB source is in use and how fresh the synced cache is."""
    source = "cache snapshot" if DB_PATH == _CACHE_DB else ("env override" if DB_PATH not in (_CACHE_DB, _LIVE_DB) else "LIVE (needs FDA -- fragile)")
    print(f"DB source: {source}")
    print(f"DB path:   {DB_PATH}")
    if os.path.exists(_STATUS_FILE):
        try:
            with open(_STATUS_FILE, encoding="utf-8") as f:
                st = json.load(f)
            synced = st.get("synced_at")
            print(f"Last sync: {synced}  (ok={st.get('ok')}, messages={st.get('message_count')})")
            if synced:
                age = datetime.now() - datetime.fromisoformat(synced)
                mins = int(age.total_seconds() // 60)
                staleness = "fresh" if mins < 30 else ("stale" if mins < 180 else "STALE -- sync may be broken")
                print(f"Age:       {mins} min ({staleness})")
            if not st.get("ok"):
                print(f"Last error: {st.get('error')}")
        except Exception as e:
            print(f"(could not read sync-status.json: {e})")
    else:
        print("No sync-status.json yet -- the launchd sync hasn't run successfully.")
        print("See imessage/README.md for the one-time Full Disk Access setup.")


def get_db():
    if not os.path.exists(DB_PATH):
        print("Error: chat.db not found at", DB_PATH, file=sys.stderr)
        sys.exit(1)
    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn
    except (sqlite3.OperationalError, sqlite3.DatabaseError) as e:
        if "authorization denied" in str(e) or "unable to open" in str(e):
            if DB_PATH == _LIVE_DB:
                print("Error: reading the LIVE chat.db but Full Disk Access is not granted", file=sys.stderr)
                print("       to this process (this breaks on every Claude Code update).", file=sys.stderr)
                print("Fix (permanent): set up the launchd sync so Claude reads the cache instead:", file=sys.stderr)
                print("  1. Grant Full Disk Access to imessage/.venv/bin/mist-imessage-python3 (see imessage-sync.py)", file=sys.stderr)
                print("  2. launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.exobrain.imessage-sync.plist", file=sys.stderr)
                print("  3. Re-run this reader -- it will read imessage/cache/chat.db, no FDA needed.", file=sys.stderr)
            else:
                print(f"Error: cache DB unreadable at {DB_PATH}", file=sys.stderr)
            sys.exit(1)
        raise


# ---------------------------------------------------------------------------
# Queries now select both `text` and `attributedBody` so we can fall back.
# `associated_message_type = 0` filters out tapbacks/reactions.
# ---------------------------------------------------------------------------

MSG_QUERY_COLS = """
    m.date as msg_date,
    m.text,
    m.attributedBody,
    m.is_from_me,
    m.service,
    h.id as sender_id,
    c.ROWID as chat_rowid,
    -- 1:1 chats store display_name as '' (not NULL), so COALESCE alone
    -- returns '' and every 1:1 thread collapsed into one "Unknown" block.
    COALESCE(NULLIF(c.display_name, ''), c.chat_identifier) as chat_name,
    NULLIF(c.display_name, '') IS NOT NULL as chat_named
"""

MSG_JOINS = """
    FROM message m
    LEFT JOIN handle h ON m.handle_id = h.ROWID
    LEFT JOIN chat_message_join cmj ON m.ROWID = cmj.message_id
    LEFT JOIN chat c ON cmj.chat_id = c.ROWID
"""


def chat_label(row):
    """Human name for a message row's chat.

    A named group chat keeps its display name. Any other chat (1:1 threads,
    unnamed groups) resolves its identifier, phone or e-mail, through
    Contacts. A message with no chat row (chat.db sometimes drops the
    chat_message_join entry) falls back to its sender's handle, then to
    "Unknown".
    """
    raw = row["chat_name"]
    if not raw:
        sender = row["sender_id"]
        return f"{resolve_sender(sender)} (no chat row)" if sender else "Unknown"
    if row["chat_named"]:
        return raw
    return resolve_sender(raw)


def _row_text(row):
    """Return the best available text from a message row."""
    return row["text"] or extract_body_text(row["attributedBody"]) or ""


def list_chats(limit=30):
    """List recent chats with last message date."""
    conn = get_db()
    query = """
        SELECT
            c.ROWID,
            c.chat_identifier,
            c.display_name,
            c.service_name,
            MAX(m.date) as last_msg_date,
            COUNT(m.ROWID) as msg_count
        FROM chat c
        LEFT JOIN chat_message_join cmj ON c.ROWID = cmj.chat_id
        LEFT JOIN message m ON cmj.message_id = m.ROWID
        GROUP BY c.ROWID
        ORDER BY last_msg_date DESC
        LIMIT ?
    """
    rows = conn.execute(query, (limit,)).fetchall()
    print(f"{'Last Active':<20} {'Messages':>8}  {'Name/ID'}")
    print("-" * 70)
    for row in rows:
        dt = apple_ts_to_datetime(row["last_msg_date"])
        date_str = dt.strftime("%Y-%m-%d %H:%M") if dt else "unknown"
        raw_name = row["display_name"] or row["chat_identifier"]
        name = raw_name if row["display_name"] else resolve_sender(raw_name)
        print(f"{date_str:<20} {row['msg_count']:>8}  {name}")
    conn.close()


def get_messages_recent(hours=24, limit=100):
    """Get recent messages across all chats."""
    conn = get_db()
    cutoff = utc_cutoff_ts(hours=hours)
    query = f"""
        SELECT {MSG_QUERY_COLS}
        {MSG_JOINS}
        WHERE m.date > ?
            AND m.associated_message_type = 0
            AND (m.text IS NOT NULL OR m.attributedBody IS NOT NULL)
        ORDER BY m.date ASC
        LIMIT ?
    """
    rows = conn.execute(query, (cutoff, limit)).fetchall()
    _print_messages(rows)
    conn.close()


def handles_for_name(name_query):
    """Handles whose Contacts name matches name_query.

    chat.db only stores display_name for group chats, so a 1:1 thread with a
    person is nameless in the database and only `list` looked the name up in
    Contacts. Without this, `chat "[Name]"` reported "No messages found" for a
    thread that plainly exists, which reads as an answer instead of a miss.
    """
    needle = name_query.strip().lower()
    if not needle:
        return []
    return [h for h, n in get_contacts().items() if needle in n.lower()]


def get_messages_chat(chat_query, days=7, limit=100):
    """Get messages from a specific chat by name or phone number."""
    conn = get_db()
    cutoff = utc_cutoff_ts(days=days)
    chat_search = f"%{chat_query}%"
    handles = handles_for_name(chat_query)
    placeholders = ",".join("?" * len(handles))
    handle_clause = (
        f" OR h.id IN ({placeholders}) OR c.chat_identifier IN ({placeholders})"
        if handles else ""
    )
    query = f"""
        SELECT {MSG_QUERY_COLS}
        {MSG_JOINS}
        WHERE (c.display_name LIKE ? OR c.chat_identifier LIKE ? OR h.id LIKE ?{handle_clause})
            AND m.date > ?
            AND m.associated_message_type = 0
            AND (m.text IS NOT NULL OR m.attributedBody IS NOT NULL)
        ORDER BY m.date ASC
        LIMIT ?
    """
    params = [chat_search, chat_search, chat_search] + handles * 2 + [cutoff, limit]
    rows = conn.execute(query, params).fetchall()
    if not rows:
        print(f"No messages found matching '{chat_query}' in the last {days} days.")
    else:
        _print_messages(rows)
    conn.close()


def search_messages(keyword, days=30, limit=50):
    """Search message text across all chats. Prints the newest `limit` matches
    and says when it dropped older ones: a silent cap read as "not found"
    (a 365-day link search, 2026-12-01)."""
    conn = get_db()
    cutoff = utc_cutoff_ts(days=days)
    # Pull all messages in range and filter in Python (attributedBody is binary,
    # so SQL LIKE doesn't reliably search within the serialized text).
    query = f"""
        SELECT {MSG_QUERY_COLS}
        {MSG_JOINS}
        WHERE m.date > ?
            AND m.associated_message_type = 0
            AND (m.text IS NOT NULL OR m.attributedBody IS NOT NULL)
        ORDER BY m.date DESC
    """
    rows = conn.execute(query, (cutoff,)).fetchall()
    keyword_lower = keyword.lower()
    matches = [r for r in rows if keyword_lower in (_row_text(r) or "").lower()]
    if not matches:
        print(f"No messages containing '{keyword}' in the last {days} days.")
    else:
        _print_messages(matches[:limit])
        if len(matches) > limit:
            print(f"\n(showing the newest {limit} of {len(matches)} matches; "
                  f"pass --limit {len(matches)} to see all)")
    conn.close()


def get_unread():
    """Show chats where the most recent message is not from you (last 48h)."""
    conn = get_db()
    cutoff = utc_cutoff_ts(hours=48)
    query = f"""
        SELECT
            c.ROWID as chat_rowid,
            COALESCE(NULLIF(c.display_name, ''), c.chat_identifier) as chat_name,
            NULLIF(c.display_name, '') IS NOT NULL as chat_named,
            m.date as msg_date,
            m.text,
            m.attributedBody,
            m.is_from_me,
            h.id as sender_id
        {MSG_JOINS}
        WHERE m.date > ?
            AND m.associated_message_type = 0
            AND (m.text IS NOT NULL OR m.attributedBody IS NOT NULL)
        ORDER BY c.ROWID, m.date ASC
    """
    rows = conn.execute(query, (cutoff,)).fetchall()

    chats = {}
    for row in rows:
        cid = row["chat_rowid"]
        if cid not in chats:
            chats[cid] = {"name": chat_label(row), "messages": []}
        chats[cid]["messages"].append(row)

    unanswered = []
    for data in chats.values():
        last_msg = data["messages"][-1]
        if not last_msg["is_from_me"]:
            unanswered.append({
                "chat": data["name"],
                "last_msg": last_msg,
                "count_since_reply": sum(
                    1 for m in reversed(data["messages"])
                    if not m["is_from_me"]
                ),
            })

    if not unanswered:
        print("No unanswered messages in the last 48 hours.")
    else:
        print(f"Unanswered chats ({len(unanswered)}):\n")
        for item in unanswered:
            dt = apple_ts_to_datetime(item["last_msg"]["msg_date"])
            date_str = dt.strftime("%Y-%m-%d %H:%M") if dt else "unknown"
            sender = resolve_sender(item["last_msg"]["sender_id"] or "unknown")
            text = (
                item["last_msg"]["text"]
                or extract_body_text(item["last_msg"]["attributedBody"])
                or ""
            )[:200]
            print(f"[{item['chat']}] ({item['count_since_reply']} msg waiting)")
            print(f"  Last from: {sender} at {date_str}")
            print(f"  > {text}")
            print()
    conn.close()


GDRIVE_IMESSAGE = Path.home() / "My Drive" / "iMessage"


def dump_messages(hours=24):
    """Dump ALL conversations from the last N hours to Google Drive, grouped by chat.

    Captures every message (sent and received) with no limit, organized by
    conversation for pattern analysis over time.
    """
    conn = get_db()
    cutoff = utc_cutoff_ts(hours=hours)
    query = f"""
        SELECT {MSG_QUERY_COLS}
        {MSG_JOINS}
        WHERE m.date > ?
            AND m.associated_message_type = 0
            AND (m.text IS NOT NULL OR m.attributedBody IS NOT NULL)
        ORDER BY m.date ASC
    """
    rows = conn.execute(query, (cutoff,)).fetchall()

    # Group by chat
    chats = {}
    total = 0
    for row in rows:
        dt = apple_ts_to_datetime(row["msg_date"])
        chat_name = chat_label(row)

        if chat_name not in chats:
            chats[chat_name] = {
                "messages": [],
                "sent": 0,
                "received": 0,
            }

        is_from_me = bool(row["is_from_me"])
        chats[chat_name]["messages"].append({
            "timestamp": dt.isoformat() if dt else None,
            "sender": "Me" if is_from_me else resolve_sender(row["sender_id"]),
            "is_from_me": is_from_me,
            "text": _row_text(row),
        })
        if is_from_me:
            chats[chat_name]["sent"] += 1
        else:
            chats[chat_name]["received"] += 1
        total += 1

    GDRIVE_IMESSAGE.mkdir(parents=True, exist_ok=True)
    out_file = GDRIVE_IMESSAGE / f"{datetime.now().strftime('%Y-%m-%d')}.json"
    dump = {
        "generated_at": datetime.now().isoformat(),
        "hours_back": hours,
        "total_messages": total,
        "total_chats": len(chats),
        "chats": chats,
    }
    out_file.write_text(json.dumps(dump, indent=2, ensure_ascii=False))
    print(f"Dumped {total} messages across {len(chats)} chats to {out_file}")
    conn.close()


def json_messages(hours=24, limit=5000):
    """Print the newest `limit` messages as JSON lines, oldest first.

    Tapbacks are included (kind "tapback"), because a thumbs-up on a proposal
    is how many plans get agreed. chat_id is the stable key of a thread.
    """
    conn = get_db()
    query = f"""
        SELECT m.guid, m.associated_message_type AS assoc, {MSG_QUERY_COLS}
        {MSG_JOINS}
        WHERE m.date > ?
            AND (m.associated_message_type = 0 OR m.associated_message_type BETWEEN 2000 AND 2006)
        ORDER BY m.date DESC
        LIMIT ?
    """
    rows = conn.execute(query, (utc_cutoff_ts(hours=hours), limit)).fetchall()
    conn.close()
    for row in reversed(rows):
        text = _row_text(row)
        when = apple_ts_to_datetime(row["msg_date"])
        if not text or when is None or row["chat_rowid"] is None:
            continue
        print(json.dumps({
            "id": row["guid"], "chat_id": row["chat_rowid"], "chat": chat_label(row),
            "from_me": bool(row["is_from_me"]),
            "sender": "Alex" if row["is_from_me"] else resolve_sender(row["sender_id"]),
            "time": when.isoformat(timespec="seconds"),
            "kind": "tapback" if row["assoc"] else "message", "text": text,
        }, ensure_ascii=False))


def _print_messages(rows):
    # Start a new block on a change of chat ROWID, not of the printed name:
    # two different chats must never share a header, even if both names
    # resolve to the same string.
    current_chat = object()
    for row in rows:
        if row["chat_rowid"] != current_chat:
            print(f"\n{'=' * 60}")
            print(f"  {chat_label(row)}")
            print(f"{'=' * 60}")
            current_chat = row["chat_rowid"]

        dt = apple_ts_to_datetime(row["msg_date"])
        time_str = dt.strftime("%Y-%m-%d %H:%M") if dt else "?"
        sender = "Me" if row["is_from_me"] else resolve_sender(row["sender_id"])
        text = _row_text(row)
        if text:
            print(f"[{time_str}] {sender}: {text}")


def main():
    parser = argparse.ArgumentParser(description="iMessage Reader for Exobrain")
    subparsers = parser.add_subparsers(dest="command")

    p_recent = subparsers.add_parser("recent", help="Recent messages across all chats")
    p_recent.add_argument("--hours", type=int, default=24)
    p_recent.add_argument("--limit", type=int, default=100)

    p_chat = subparsers.add_parser("chat", help="Messages from a specific chat")
    p_chat.add_argument("query", help="Chat name or phone number to search for")
    p_chat.add_argument("--days", type=int, default=7)
    p_chat.add_argument("--limit", type=int, default=100)

    p_list = subparsers.add_parser("list", help="List recent chats")
    p_list.add_argument("--limit", type=int, default=30)

    p_search = subparsers.add_parser("search", help="Search message text")
    p_search.add_argument("keyword", help="Text to search for")
    p_search.add_argument("--days", type=int, default=30)
    p_search.add_argument("--limit", type=int, default=50)

    subparsers.add_parser("unread", help="Show unanswered messages (last 48h)")

    subparsers.add_parser("status", help="Show DB source + synced-cache freshness")

    p_dump = subparsers.add_parser("dump", help="Dump all conversations to Google Drive as JSON")
    p_dump.add_argument("--hours", type=int, default=24)

    p_json = subparsers.add_parser("json", help="Newest messages as JSON lines, tapbacks included")
    p_json.add_argument("--hours", type=int, default=24)
    p_json.add_argument("--limit", type=int, default=5000)

    args = parser.parse_args()

    if args.command == "recent":
        get_messages_recent(hours=args.hours, limit=args.limit)
    elif args.command == "chat":
        get_messages_chat(args.query, days=args.days, limit=args.limit)
    elif args.command == "list":
        list_chats(limit=args.limit)
    elif args.command == "search":
        search_messages(args.keyword, days=args.days, limit=args.limit)
    elif args.command == "unread":
        get_unread()
    elif args.command == "status":
        show_status()
    elif args.command == "dump":
        dump_messages(hours=args.hours)
    elif args.command == "json":
        json_messages(hours=args.hours, limit=args.limit)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
