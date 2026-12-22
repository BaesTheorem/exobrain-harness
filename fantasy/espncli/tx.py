"""The write lane for Alex's ESPN league: lineup moves and waiver claims.

Kept out of client.py on purpose. `Espn` is read-only by invariant, and every
tool built on it (ff, espn) inherits that promise; this module is the one
place that POSTs, and bin/espn-tx is the only command that imports it. Every
write here verifies the RESULT with a read (roster slot changed, claim listed
as pending), never the request's status code alone.

ESPN's transaction endpoint, as the web client uses it (2026-09-07):

    POST {WRITES}/seasons/{season}/segments/0/leagues/{league}/transactions/
    {"isLeagueManager": false, "teamId": T, "type": "ROSTER" | "FUTURE_ROSTER" | "WAIVER" | "FREEAGENT",
     "memberId": "{SWID}", "scoringPeriodId": W, "executionType": "EXECUTE",
     "items": [{"playerId": P, "type": "LINEUP", "fromLineupSlotId": a, "toLineupSlotId": b}
               | {"playerId": P, "type": "ADD", "fromTeamId": 0, "toTeamId": T, "toLineupSlotId": 20}
               | {"playerId": P, "type": "DROP", "fromTeamId": T, "toTeamId": 0}]}
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import chat
from .client import BENCH, IR, SLOT, SLOT_BY_NAME, UA, Espn, EspnError

FLEX = SLOT_BY_NAME["FLEX"]
WRITES = "https://lm-api-writes.fantasy.espn.com/apis/v3/games/ffl"
FALLBACK = "https://fantasy.espn.com/apis/v3/games/ffl"
# Ids of offers we closed ourselves. bin/roster-watch reads it so that our own
# withdrawal is not announced as a resolved trade that needs judgment.
SELF_CLOSED = Path(__file__).resolve().parent.parent / ".cache" / "self-closed.json"


def self_closed() -> set[str]:
    """Transaction ids that MIST or Alex closed through this module."""
    try:
        return set(json.loads(SELF_CLOSED.read_text()))
    except (OSError, ValueError):
        return set()


def record_self_closed(transaction_id: str) -> None:
    ids = sorted(self_closed() | {transaction_id})
    SELF_CLOSED.parent.mkdir(parents=True, exist_ok=True)
    SELF_CLOSED.write_text(json.dumps(ids, indent=1))


def _slot_name(slot: int | None) -> str | int | None:
    """SLOT.get, tolerant of the None that slot_of returns for an unrostered player.

    Kept rather than asserting non-None: a verify read that cannot find the
    player is exactly the case these dicts are reporting on, so it has to
    survive long enough to come back "verified": false.
    """
    return None if slot is None else SLOT.get(slot, slot)


CHAT_DAILY_CAP = 6
CHAT_LOG = Path(__file__).resolve().parent.parent / ".cache" / "chat-sent.json"


def _today() -> str:
    from datetime import datetime  # noqa: PLC0415
    from zoneinfo import ZoneInfo  # noqa: PLC0415

    return datetime.now(ZoneInfo("America/Chicago")).strftime("%Y-%m-%d")


def sent_today(path: Path = CHAT_LOG) -> int:
    try:
        return int(json.loads(path.read_text()).get(_today(), 0))
    except (OSError, ValueError):
        return 0


def count_sent(path: Path = CHAT_LOG) -> None:
    try:
        d = json.loads(path.read_text())
    except (OSError, ValueError):
        d = {}
    d = {k: v for k, v in d.items() if k >= _today()[:8]}      # this month only
    d[_today()] = int(d.get(_today(), 0)) + 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(d))


class EspnWriter:
    def __init__(self, api: Espn | None = None):
        self.api = api or Espn()
        self.team_id = int(self.api.creds["team_id"])

    def _post(self, body: dict[str, Any], path: str = "/transactions/") -> Any:
        last: BaseException | None = None
        for base in (WRITES, FALLBACK):
            url = (f"{base}/seasons/{self.api.season}/segments/0/leagues/"
                   f"{self.api.league_id}{path}")
            h = {"User-Agent": UA, "Accept": "application/json",
                 "Content-Type": "application/json",
                 "Origin": "https://fantasy.espn.com",
                 "Referer": "https://fantasy.espn.com/",
                 "X-Fantasy-Source": "kona",
                 "X-Fantasy-Platform": "kona-PROD"}
            h.update(self.api._auth())  # noqa: SLF001 -- same cookies as every read; the writer is the client's one sibling
            req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=h, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    raw = r.read()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as e:
                text = e.read()[:600].decode(errors="replace")
                last = EspnError(f"ESPN HTTP {e.code} on {base.split('//')[1].split('/')[0]}: {text}")
                if e.code in (404, 405):
                    continue
                raise last from None
        raise last or EspnError("no write host answered")

    def _base(self, kind: str) -> dict[str, Any]:
        # scoringPeriodId is always the current week. A ROSTER write for a later
        # week is refused with 409 TRAN_INVALID_SCORINGPERIOD_NOT_CURRENT,
        # tested 2026-10-04 with a week 5 D/ST swap during week 4. A later
        # week's lineup is a different transaction type, FUTURE_ROSTER: see
        # plan_swap (2026-10-22, found in two rivals' rows).
        settings = self.api.league("mSettings")
        return {"isLeagueManager": False, "teamId": self.team_id, "type": kind,
                "memberId": self.api.creds["SWID"],
                "scoringPeriodId": settings.get("scoringPeriodId", 1),
                "executionType": "EXECUTE", "items": []}

    # ---- lineup ----------------------------------------------------------

    def slot_of(self, player_id: int) -> int | None:
        data = self.api.league("mRoster")
        for e in self.api.roster_entries(data, self.team_id):
            if e["playerId"] == player_id:
                return e["lineupSlotId"]
        return None

    def move(self, player_id: int, to_slot: int, dry_run: bool = False) -> dict[str, Any]:
        frm = self.slot_of(player_id)
        if frm is None:
            raise EspnError("that player is not on the roster")
        body = self._base("ROSTER")
        body["items"] = [{"playerId": player_id, "type": "LINEUP",
                          "fromLineupSlotId": frm, "toLineupSlotId": to_slot}]
        if dry_run:
            return {"dry_run": body}
        resp = self._post(body)
        now = self.slot_of(player_id)
        return {"from": _slot_name(frm), "to": _slot_name(to_slot),
                "verified": now == to_slot, "now": _slot_name(now), "response": resp}

    def roster_slots(self) -> dict[int, dict[str, Any]]:
        """player id -> his lineup slot and the slots he can play, from one roster read."""
        data = self.api.league("mRoster")
        out: dict[int, dict[str, Any]] = {}
        for e in self.api.roster_entries(data, self.team_id):
            player = (e.get("playerPoolEntry") or {}).get("player") or {}
            out[e["playerId"]] = {"slot": e["lineupSlotId"], "eligible": player.get("eligibleSlots") or []}
        return out

    def lineup(self, moves: list[tuple[int, int]], dry_run: bool = False) -> dict[str, Any]:
        """Several lineup moves, [(player id, to slot), ...], in ONE transaction.

        ESPN validates the roster after the whole transaction, so moves that
        depend on each other have to travel together: a lone "bench to WR" is
        rejected while the slot is occupied, and a lone "WR to bench" leaves
        the slot empty if the second call fails. Give the moves in the order
        that empties a slot before it is filled. Verified when the read-back
        shows every player in the slot he was sent to."""
        before = self.roster_slots()
        if any(pid not in before for pid, _ in moves):
            raise EspnError("every player in a lineup move must be on the roster")
        body = self._base("ROSTER")
        body["items"] = [{"playerId": pid, "type": "LINEUP", "fromLineupSlotId": before[pid]["slot"],
                          "toLineupSlotId": to} for pid, to in moves]
        if dry_run:
            return {"dry_run": body}
        resp = self._post(body)
        after = self.roster_slots()
        now = {pid: (after.get(pid) or {}).get("slot") for pid, _ in moves}
        return {"verified": all(now[pid] == to for pid, to in moves),
                "now": {pid: _slot_name(slot) for pid, slot in now.items()}, "response": resp}

    def flex_route(self, in_id: int, out_id: int, roster: dict[int, dict[str, Any]] | None = None) -> int | None:
        """The id of the FLEX occupant who can take the outgoing starter's slot
        when the bench player cannot, so the bench player enters through FLEX
        (`espncli.value.flex_route` is the engine's copy of this rule). None
        when the direct swap is legal or no such route exists."""
        roster = roster or self.roster_slots()
        out_slot, elig = roster[out_id]["slot"], roster[in_id]["eligible"]
        if out_slot == FLEX or out_slot in elig or FLEX not in elig:
            return None
        return next((pid for pid, r in roster.items()
                     if r["slot"] == FLEX and pid != out_id and out_slot in r["eligible"]), None)

    def swap(self, in_id: int, out_id: int, dry_run: bool = False) -> dict[str, Any]:
        """Bench player in, starter out, in ONE transaction.

        When the bench player cannot play the starter's slot and the FLEX
        occupant can, the FLEX occupant takes that slot and the bench player
        takes FLEX (2026-11-11). `via` names him in the result, and `slot` is
        where the bench player landed. With no such route the direct swap is
        sent as before, and ESPN's own check refuses an illegal one.
        """
        roster = self.roster_slots()
        if in_id not in roster or out_id not in roster:
            raise EspnError("both players must be on the roster")
        out_slot = roster[out_id]["slot"]
        if roster[in_id]["slot"] != BENCH:
            raise EspnError("the incoming player must be on the bench")
        via = self.flex_route(in_id, out_id, roster)
        land = FLEX if via is not None else out_slot
        moves = [(out_id, BENCH), (in_id, out_slot)] if via is None else [(out_id, BENCH), (via, out_slot), (in_id, FLEX)]
        res = self.lineup(moves, dry_run)
        if dry_run:
            return res
        after = self.roster_slots()
        now_in, now_out = (after.get(in_id) or {}).get("slot"), (after.get(out_id) or {}).get("slot")
        return {"slot": _slot_name(land), "verified": bool(res["verified"]), "via": via,
                "in_now": _slot_name(now_in), "out_now": _slot_name(now_out), "response": res["response"]}

    def exchange(self, a_id: int, b_id: int, dry_run: bool = False) -> dict[str, Any]:
        """Two starters trade slots in ONE transaction (the FLEX order rule:
        the starter who locks last sits in FLEX). No player enters or leaves
        the lineup, so no points move."""
        roster = self.roster_slots()
        if a_id not in roster or b_id not in roster:
            raise EspnError("both players must be on the roster")
        a_slot, b_slot = roster[a_id]["slot"], roster[b_id]["slot"]
        if BENCH in (a_slot, b_slot) or IR in (a_slot, b_slot):
            raise EspnError("an exchange is between two starters; use swap for a bench player")
        if b_slot not in roster[a_id]["eligible"] or a_slot not in roster[b_id]["eligible"]:
            raise EspnError("each player must be able to play the other's slot")
        return self.lineup([(a_id, b_slot), (b_id, a_slot)], dry_run)

    def plan_swap(self, week: int, in_id: int, out_id: int, dry_run: bool = False) -> dict[str, Any]:
        """Set a later week's lineup: `in_id` from the bench into `out_id`'s slot.

        ESPN's FUTURE_ROSTER, the transaction its app writes when a manager
        picks a future week, carried out at that week's Tuesday 2:00 AM
        rollover. Two rivals used it all season (2026-10-22); a plain ROSTER
        write for a later week is refused (see _base). Slots come from that
        week's roster read, which already shows earlier plans, and so does
        the read-back: Namaslay's week 12 and 14 plans read back there.
        ESPN stores the plan as the whole lineup: at the rollover it undoes
        changes made after the plan (Namaslay, 09-23 and 10-06), and later
        weeks inherit it. No routine plans ahead (Alex, 2026-10-22); this is
        for a one-off Alex asks for."""
        current = self.api.current_week(self.api.league("mStatus"))
        if week <= current:
            raise EspnError(f"week {week} is not a later week (this is week {current}); use swap")
        before = {e["playerId"]: e["lineupSlotId"]
                  for e in self.api.roster_entries(self.api.league("mRoster", period=week), self.team_id)}
        out_slot, in_slot = before.get(out_id), before.get(in_id)
        if out_slot is None or in_slot is None:
            raise EspnError("both players must be on the roster")
        if in_slot != BENCH or out_slot in (BENCH, IR):
            raise EspnError(f"week {week}: the incoming player must be on the bench and the other one starting")
        body = self._base("FUTURE_ROSTER")
        body["scoringPeriodId"] = week
        body["items"] = [
            {"playerId": out_id, "type": "LINEUP", "fromLineupSlotId": out_slot, "toLineupSlotId": BENCH},
            {"playerId": in_id, "type": "LINEUP", "fromLineupSlotId": BENCH, "toLineupSlotId": out_slot},
        ]
        if dry_run:
            return {"dry_run": body}
        resp = self._post(body)
        after = {e["playerId"]: e["lineupSlotId"]
                 for e in self.api.roster_entries(self.api.league("mRoster", period=week), self.team_id)}
        return {"week": week, "slot": _slot_name(out_slot),
                "verified": after.get(in_id) == out_slot and after.get(out_id) == BENCH,
                "in_now": _slot_name(after.get(in_id)), "out_now": _slot_name(after.get(out_id)), "response": resp}

    # ---- adds and claims -------------------------------------------------

    def claim(self, player_id: int, drop_id: int | None = None, waiver: bool = True,
              dry_run: bool = False) -> dict[str, Any]:
        body = self._base("WAIVER" if waiver else "FREEAGENT")
        body["items"] = [{"playerId": player_id, "type": "ADD", "fromTeamId": 0,
                          "toTeamId": self.team_id, "toLineupSlotId": BENCH}]
        if drop_id:
            body["items"].append({"playerId": drop_id, "type": "DROP",
                                  "fromTeamId": self.team_id, "toTeamId": 0})
        if dry_run:
            return {"dry_run": body}
        resp = self._post(body)
        pend = self.pending()
        listed = any(any(i.get("playerId") == player_id for i in p.get("items", [])) for p in pend)
        return {"verified": listed if waiver else self.slot_of(player_id) is not None,
                "pending_count": len(pend), "response": resp}

    def drop(self, player_id: int, dry_run: bool = False) -> dict[str, Any]:
        """Release one player to waivers with no add (a ROSTER row with only a
        DROP item; FREEAGENT refuses a row without an ADD). Refuses a player who is in a
        pending claim or trade, so a drop cannot void a move already in flight.
        Verified by the player leaving the roster."""
        busy = {i.get("playerId") for t in self.pending() for i in t.get("items", [])}
        if player_id in busy:
            raise EspnError("player is in a pending claim or trade; cancel that first")
        if self.slot_of(player_id) is None:
            raise EspnError("player is not on the roster")
        body = self._base("ROSTER")  # FREEAGENT 409s without an ADD (2026-11-07)
        body["items"] = [{"playerId": player_id, "type": "DROP",
                          "fromTeamId": self.team_id, "toTeamId": 0}]
        if dry_run:
            return {"dry_run": body}
        resp = self._post(body)
        return {"verified": self.slot_of(player_id) is None, "response": resp}

    def propose_trade(self, give_ids: list[int], get_ids: list[int], other_team: int,
                      dry_run: bool = False) -> dict[str, Any]:
        """Send a trade offer: our players to them, theirs to us, one proposal.
        Verified by the offer appearing in the league's pending transactions."""
        body = self._base("TRADE_PROPOSAL")
        body["items"] = (
            [{"playerId": pid, "type": "TRADE", "fromTeamId": self.team_id, "toTeamId": other_team} for pid in give_ids]
            + [{"playerId": pid, "type": "TRADE", "fromTeamId": other_team, "toTeamId": self.team_id} for pid in get_ids]
        )
        if dry_run:
            return {"dry_run": body}
        resp = self._post(body)
        pend = self.api.league("mPendingTransactions").get("pendingTransactions") or []
        mine = [t for t in pend if "TRADE" in str(t.get("type", ""))
                and {i.get("playerId") for i in t.get("items", [])} >= set(give_ids) | set(get_ids)]
        return {"verified": bool(mine), "id": mine[0].get("id") if mine else None,
                "status": mine[0].get("status") if mine else None, "response": resp}

    def pending(self) -> list[dict[str, Any]]:
        """Everything in flight that involves this team, sent OR received.

        The obvious filter, `teamId == team_id`, is wrong and was wrong from
        the start (found 2026-09-14). `teamId` on a pending row is the team
        that *proposed* it, so an incoming trade offer carries the other
        manager's id and this method returned nothing while a live offer for
        Kenneth Walker III sat in the queue. That is the dangerous shape of
        bug: an empty list reads as "nothing in flight" instead of "I only
        looked at half the league".

        It was load-bearing in two places. The routines treat an empty
        `espn-tx pending` as proof no trade is in review, and COMMON.md's
        never-drop-a-player-in-a-trade guard reads this list before a waiver
        drop, so a Tuesday claim could have voided an offer nobody knew about.

        So match on participation: we proposed it, or one of its items moves a
        player to or from us. `direction` is added for the caller's benefit
        ("in" needs Alex's tap, "out" is ours and cancellable).

        The participation logic moved to `Espn.pending_transactions` on
        2026-09-20 so the read-only tools could print it as a banner without
        importing this write lane. One implementation, two callers.
        """
        return self.api.pending_transactions()

    def chat_send(self, topic_id: str, text: str, dry_run: bool = False, force: bool = False) -> dict[str, Any]:
        """Post to a Fantasy Chat thread, splitting over ESPN's length cap.

        At most CHAT_DAILY_CAP messages a day leave this account through here,
        whoever started them (rule inventory R136, 2026-10-15: the playbook said
        the six-a-day cap "covers outbound too" and nothing counted). `force`
        is for an interactive session acting on Alex's explicit word.

        Verified by reading the thread back and confirming each chunk appears
        exactly once. A 201 per chunk only says the request was accepted; it
        does not say the thread reads correctly, and a partial send (chunk 1
        posted, chunk 2 rejected) is the failure that actually matters because
        it leaves half a sentence in somebody's inbox.
        """
        chunks = chat.split_message(text)
        if not chunks:
            raise EspnError("nothing to send")
        if dry_run:
            return {"topic": topic_id, "chunks": chunks, "sent": False}
        if not force and sent_today() >= CHAT_DAILY_CAP:
            raise EspnError(f"daily chat cap reached ({CHAT_DAILY_CAP} sent today); "
                            "send it tomorrow, or pass force on Alex's explicit word")

        sent, failed = [], []
        for chunk in chunks:
            body = {"author": str(self.api.creds["SWID"]), "content": chunk,
                    "topicId": topic_id, "messageTypeId": 0}
            try:
                self._post(body, path=f"/communication/topics/{topic_id}/messages")
                sent.append(chunk)
            except EspnError as e:
                failed.append({"chunk": chunk, "error": str(e)})
                break  # stop rather than scatter the rest out of order

        posted = self._chat_contents(topic_id)
        missing = [c for c in sent if posted.count(c) != 1]
        if sent:
            count_sent()
        return {
            "topic": topic_id,
            "chunks": len(chunks),
            "sent": len(sent),
            "failed": failed,
            "verified": not failed and not missing,
            "missing_or_duplicated": missing,
        }

    def _dm_topic(self, me: str, them: str, fresh: bool = False) -> str | None:
        """The DM topic id shared by exactly these two members, or None.

        Reads the raw topic list rather than `chat.fetch`, which drops threads
        that have no messages yet. A thread this method just created is exactly
        that case, so using the rendered view here made a live thread look
        absent and sent the caller back to POST a duplicate. Matching on
        viewableBy SWIDs also avoids comparing team names, which ESPN returns
        with stray trailing whitespace.
        """
        api = Espn(fresh=True) if fresh else self.api
        raw = api.league(chat.VIEW, path=chat.TOPICS_PATH)
        want = {me, them}
        for t in raw if isinstance(raw, list) else []:
            if (t.get("type") or "") != "CHAT_DIRECT_MESSAGE":
                continue
            if set(t.get("viewableBy") or []) == want:
                return t.get("id")
        return None

    def chat_open(self, team_id: int, force: bool = False, dry_run: bool = False,
                  subject: str = "") -> dict[str, Any]:
        """Find, or create, the direct-message thread with one other team.

        ESPN only exposes topics that already exist, and `chat_send` needs a
        topic id, so there is no way to start a conversation with a leaguemate
        nobody has messaged. This opens one.

        Returns the existing thread when there is one (`created` False) unless
        `force`, which exists so the POST path can be exercised against a team
        we ALREADY have a thread with. That is the only safe way to test it:
        the worst case is one empty duplicate thread that nobody sees, rather
        than a malformed thread appearing in a stranger's inbox.
        """
        data = self.api.league("mTeam")
        target = next((t for t in data.get("teams", []) if int(t["id"]) == int(team_id)), None)
        if not target:
            raise EspnError(f"no team {team_id} in this league")
        them = target.get("primaryOwner") or (target.get("owners") or [None])[0]
        if not them:
            raise EspnError(f"team {team_id} has no owner to message")
        me = str(self.api.creds["SWID"])

        existing = self._dm_topic(me, them)
        if existing and not force:
            return {"topic": existing, "team": target.get("name"), "created": False}

        # ESPN rejects a create without a subject (409 TOPIC_MISSING_SUBJECT) even
        # though no existing DM topic carries one on the read side, so it is
        # write-only metadata. Our own team name is the least surprising value if
        # it ever does surface as a thread title.
        mine = next((t.get("name") for t in data.get("teams", []) if int(t["id"]) == self.team_id), "")
        body = {"type": "CHAT_DIRECT_MESSAGE", "viewableBy": [me, them],
                "subject": (subject or mine or "Direct message").strip()}
        if dry_run:
            return {"team": target.get("name"), "body": body, "created": False, "sent": False}
        try:
            resp = self._post(body, path="/communication/topics")
        except EspnError as e:
            # ESPN dedupes DM threads by membership and says so: 409
            # TOPIC_IDENTICAL_MEMBERS, "The existing topic should be used." That
            # makes a duplicate thread impossible to create by accident, so the
            # right handling is to go find the one it is pointing at.
            if "TOPIC_IDENTICAL_MEMBERS" not in str(e):
                raise
            found = self._dm_topic(me, them, fresh=True)
            if found:
                return {"topic": found, "team": target.get("name"), "created": False, "deduped": True}
            raise
        topic = (resp or {}).get("id") if isinstance(resp, dict) else None
        return {"topic": topic, "team": target.get("name"), "created": bool(topic), "response": resp}

    def _chat_contents(self, topic_id: str) -> list[str]:
        """Message bodies currently in a thread, read fresh for verification."""
        api = Espn(fresh=True)
        for t in chat.fetch(api):
            if t["id"] == topic_id:
                return [m["content"] for m in t["messages"]]
        return []

    def decline_trade(self, transaction_id: str) -> dict[str, Any]:
        """Decline an incoming trade offer, verified by it leaving the pending list.

        The route is a TRADE_DECLINE transaction that names the offer in
        relatedTransactionId (confirmed 2026-09-30: ESPN answered EXECUTED and
        the offer left the pending list). It does NOT withdraw an offer we
        sent: ESPN answers 401 AUTH_UNAUTHORIZED_FOR_TEAM (2026-10-09). Use
        withdraw_trade for that.
        """
        body = self._base("TRADE_DECLINE")
        body["relatedTransactionId"] = transaction_id
        resp = self._post(body)
        still = any(t.get("id") == transaction_id for t in self.pending())
        if not still:
            record_self_closed(transaction_id)
        return {"verified": not still, "id": transaction_id, "response": resp}

    def withdraw_trade(self, transaction_id: str, dry_run: bool = False) -> dict[str, Any]:
        """Withdraw a trade offer we sent, verified by it leaving the pending list.

        The route is a TRADE_PROPOSAL with executionType CANCEL that names the
        offer in relatedTransactionId (confirmed 2026-10-09: the offer left the
        pending list). TRADE_DECLINE answers 401, and the types TRADE_CANCEL
        and TRADE_WITHDRAW answer 400 Invalid Input.
        """
        body = self._base("TRADE_PROPOSAL")
        body["executionType"] = "CANCEL"
        body["relatedTransactionId"] = transaction_id
        if dry_run:
            return {"dry_run": True, "body": body}
        resp = self._post(body)
        still = any(t.get("id") == transaction_id for t in self.pending())
        return {"verified": not still, "id": transaction_id, "response": resp}

    def cancel(self, transaction_id: str, dry_run: bool = False) -> dict[str, Any]:
        """Cancel one pending claim, verified by it leaving the pending list.

        The route is the claim's own type (WAIVER or FREEAGENT) with
        executionType CANCEL, the claim's id in relatedTransactionId, and the
        claim's items echoed back. That is the row the web client wrote when
        Alex cancelled claim ac7b3a94 by hand (CANCEL row bdc3d3e2, 2026-09-20),
        read from mTransactions2 on 2026-10-18. The 2026-09-08 attempts put the
        id in "id", which ESPN ignores (409 TRAN_NOT_FOUND "Transaction with ID
        null"); POST/PUT/DELETE to .../transactions/{id} answer 405.

        The claim is matched by id prefix against the pending list, so the
        8-character id that `espn-tx pending` banners print is enough.
        """
        rows = [t for t in self.pending() if str(t.get("id", "")).startswith(transaction_id)]
        if len(rows) != 1:
            raise EspnError(f"{len(rows)} pending rows match {transaction_id!r}; need exactly one")
        row = rows[0]
        if row.get("type") not in ("WAIVER", "FREEAGENT"):
            raise EspnError(f"{row['id']} is a {row.get('type')}; use withdraw for trades")
        full_id = row["id"]
        body = self._base(row["type"])
        body["executionType"] = "CANCEL"
        body["relatedTransactionId"] = full_id
        # The current period from _base, never the row's: a claim filed before the
        # Tuesday rollover keeps last week's period, and ESPN then answers 409
        # TRAN_INVALID_SCORINGPERIOD_NOT_CURRENT (2026-12-22).
        body["items"] = [{k: i[k] for k in ("playerId", "type", "fromTeamId", "toTeamId",
                                            "fromLineupSlotId", "toLineupSlotId") if k in i}
                         for i in row.get("items", [])]
        if dry_run:
            return {"dry_run": True, "body": body}
        resp = self._post(body)
        still = any(t.get("id") == full_id for t in self.pending())
        if not still:
            record_self_closed(full_id)
        return {"verified": not still, "id": full_id, "response": resp}


__all__ = ["EspnWriter", "BENCH", "IR", "SLOT_BY_NAME"]
