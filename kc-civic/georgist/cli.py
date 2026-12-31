"""georgist-watch: the command line.

    georgist-watch run [--force] [--no-send] [--no-walled]   one pass, when it is due
    georgist-watch backfill --since 2026-01-01 [--workers 3]  read a past period, with no digest
    georgist-watch read [--reads 500] [--workers 3]           do the full readings that wait, and write the notes
    georgist-watch list [--all]                               open items by date and weight
    georgist-watch show KEY                                   everything that is stored on one item
    georgist-watch events [--days 90] [--weight 4]            open houses and important hearings as JSON, for the local events scan
    georgist-watch add FILE                                   track a Council file that the sort left out
    georgist-watch drop KEY                                   stop tracking an item
    georgist-watch check                                      compare the sort with the city's incentive map
    georgist-watch render                                     write the notes again from the stored data
    georgist-watch intro [--no-send]                          one digest of the open items and the dates of the next three weeks
    georgist-watch status

Exit codes: 0 done or not due, 75 a source or the model did not answer (the run
defers and the next slot tries again), 1 a fault to look at.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone

from . import city, digest, judge, store, vault, watch, weekly

DUE = (17, 30)
READS = 30
DEFER = 75


def due(last: str | None, now: datetime) -> bool:
    """True when no pass succeeded since the last 5:30 PM."""
    edge = now.replace(hour=DUE[0], minute=DUE[1], second=0, microsecond=0)
    if now < edge:
        edge -= timedelta(days=1)
    return not last or datetime.fromisoformat(last) < edge


def weekly_due(last: str | None, now: datetime) -> bool:
    if not last:
        return True
    age = now - datetime.fromisoformat(last)
    return age > timedelta(days=8) or (age > timedelta(days=5, hours=12) and now.weekday() >= 5)


def say(text: str) -> None:
    print(f"[{store.now():%Y-%m-%d %H:%M:%S}] {text}", flush=True)


def take_owner(p: watch.Pass) -> dict[str, dict]:
    notes = vault.scan()
    for line in vault.apply_owner(p.items, notes, p.day):
        say(line)
    return notes


def write_vault(p: watch.Pass, notes: dict[str, dict]) -> None:
    n = vault.write_notes(p.items, notes)
    vault.write_base()
    vault.write_table("Council votes.md", vault.votes_note(p.items))
    say(f"{n} notes changed in the vault")


def note_faults(p: watch.Pass) -> None:
    """Keep the first day of each fault, so a source that stays silent gets a line in the digest."""
    old = p.state.get("faults") or {}
    names = {f.split(":", 1)[0]: f for f in p.faults}
    p.state["faults"] = {k: {"since": old.get(k, {}).get("since", p.day), "text": v} for k, v in names.items()}
    for f in p.faults:
        say(f"FAULT {f}")


def fault_lines(p: watch.Pass) -> list[str]:
    out = []
    for name, f in (p.state.get("faults") or {}).items():
        if (p.today - datetime.fromisoformat(f["since"]).date()).days >= 3:
            out.append(f"No data from {name} since {vault.nice(f['since'])}.")
    return out


def tell_owner(p: watch.Pass, send: bool) -> None:
    p.state["news"] += digest.reminders(p.items, p.state["reminded"], p.today)
    p.save()
    banner, text = digest.compose(p.state["news"], p.items, p.today)
    broken = fault_lines(p)
    if broken and p.state.get("fault_told") != p.today.strftime("%G-%V"):
        p.state["fault_told"] = p.today.strftime("%G-%V")
        text = "\n".join([text, *broken]).strip()
        banner = banner or broken[0]
    if not banner:
        say(f"no message: {len(p.state['news'])} small changes")
        p.state["news"] = []
    elif digest.send(banner, text, p.today, dry=not send):
        if send:
            p.state["news"] = []
            say(f"sent: {banner}")
    else:
        say("the message did not go out, so the next run sends it again")
    p.save()


def one_pass(p: watch.Pass, matters: list[dict], index: dict, notes: dict, *, walled: bool, limit: int, week: bool) -> None:
    p.council(matters, index)
    watch.semiannual(p, matters)
    dead = watch.expire(p)
    if dead:
        say(f"{dead} old files are not on the clerk's docket, so they are over")
    if not walled:
        p.state["walled_at"] = p.state.get("walled_at") or p.now.isoformat()
    p.board_papers()                   # before the planning cases, because the docket gives them their hearing dates
    for name, step in (("planning cases", p.plan_cases), ("SpeakEasy KCMO", p.engagement)):
        try:
            step()
        except (judge.ModelDown, city.Offline):
            raise
        except Exception as e:  # noqa: BLE001 - one source must not stop the run; the fault is reported
            p.faults.append(f"{name}: {store.squeeze(str(e))[:160]}")
    p.split_all()
    p.board_dates()
    watch.families(p.items)
    p.save()
    p.read_all(limit)
    p.settle()
    if week:
        weekly.run(p)
    note_faults(p)
    write_vault(p, notes)
    p.save()


def cmd_run(args: argparse.Namespace) -> int:
    state = store.load("state.json", {})
    if not args.force and not due(state.get("last_success"), store.now()):
        say("not due")
        return 0
    t0 = time.time()
    p = watch.Pass(log=say)
    notes = take_owner(p)
    start = datetime.now(timezone.utc) - timedelta(minutes=10)
    since = p.state.get("council_cursor") or (start - timedelta(days=8)).strftime("%Y-%m-%dT%H:%M:%S")
    index = p.meetings()
    matters = city.changed_since(since)
    have = {m["MatterFile"] for m in matters}
    matters += [m for k in p.state["unsorted"] if k not in have and (m := city.by_file(k)) and city.is_live(m)]
    say(f"{len(matters)} Council files changed since {since} UTC")
    one_pass(p, matters, index, notes, walled=not args.no_walled, limit=READS, week=weekly_due(p.state.get("last_weekly"), p.now))
    p.state["council_cursor"] = start.strftime("%Y-%m-%dT%H:%M:%S")
    p.state["last_success"] = p.now.isoformat()
    tell_owner(p, send=not args.no_send)
    finish(p, "run", t0)
    return 0


def cmd_backfill(args: argparse.Namespace) -> int:
    t0 = time.time()
    p = watch.Pass(log=say, workers=args.workers, quiet=True)
    notes = take_owner(p)
    start = datetime.now(timezone.utc) - timedelta(minutes=10)
    index = p.meetings()
    matters = city.introduced_since(args.since)
    old = city.paged("/matters", {"$filter": f"MatterIntroDate lt datetime'{args.since}' and MatterIntroDate ge datetime'2016-01-01' and "
                                             "(MatterStatusName eq 'Held' or MatterStatusName eq 'Agenda Ready' or MatterStatusName eq 'Referred' "
                                             "or MatterStatusName eq 'Final Reading, Debate')", "$orderby": "MatterId"})
    matters += [m for m in old if city.is_live(m)]
    say(f"{len(matters)} Council files: those from {args.since} on, and the older ones that the city shows as open")
    one_pass(p, matters, index, notes, walled=not args.no_walled, limit=args.reads, week=False)
    p.state["council_cursor"] = p.state.get("council_cursor") or start.strftime("%Y-%m-%dT%H:%M:%S")
    p.save()
    finish(p, "backfill", t0)
    return 0


def cmd_read(args: argparse.Namespace) -> int:
    t0 = time.time()
    p = watch.Pass(log=say, workers=args.workers, quiet=True)
    notes = take_owner(p)
    p.read_all(args.reads)
    p.settle()
    write_vault(p, notes)
    p.save()
    finish(p, "read", t0)
    return 0


def finish(p: watch.Pass, what: str, t0: float) -> None:
    line = {"at": p.now.isoformat(), "what": what, **p.count, "usd": round(p.cost, 2), "seconds": round(time.time() - t0), "faults": p.faults}
    store.append_line("runs.jsonl", line)
    say(json.dumps(line, ensure_ascii=False))


def cmd_list(args: argparse.Namespace) -> int:
    items = store.load("items.json", {}).values()
    rows = [it for it in items if args.all or (not it.get("closed") and it.get("wants_note"))]
    rows.sort(key=lambda it: ((it.get("next") or {}).get("date") or "9", -digest.weight(it), it["key"]))
    for it in rows:
        n = it.get("next") or {}
        print(f"{n.get('date', '-'):10}  {digest.weight(it)}  {vault.position(it):8} {it.get('stage', ''):14.14} {it['key']:18} {it['short']}")
    print(f"{len(rows)} items")
    return 0


def city_events(items: dict[str, dict], today: date, days: int, least: int) -> list[dict]:
    """The meetings of tracked items that a resident can go to. One hearing with many items is one entry."""
    last = (today + timedelta(days=days)).isoformat()
    out: dict[tuple[str, str, str], dict] = {}
    for it in items.values():
        if it.get("closed") or it.get("family") or not it.get("track", True):
            continue
        n = it.get("next")
        rows = list(it.get("meetings") or [])
        if n and n["kind"] not in ("open house", "comment deadline", "second reading", *vault.NO_ACTION) and (digest.weight(it) >= least or it.get("my_position")):
            rows.append(n)
        for m in rows:
            if not today.isoformat() <= m["date"] <= last or m["kind"] == "open house" and digest.weight(it) < 2:
                continue
            e = out.setdefault((m["date"], m["time"], m["body"]), {
                "id": f"kccivic-{m['date']}-{re.sub(r'[^a-z0-9]+', '-', m['body'].lower()).strip('-')[:60]}", "name": m["body"], "date": m["date"],
                "time": m["time"], "venue": m["place"], "url": m["url"] or it["url"], "kind": m["kind"], "weight": 0, "items": []})
            e["weight"] = max(e["weight"], digest.weight(it))
            e["items"].append({"name": it["short"], "position": vault.position(it), "yours": bool(it.get("my_position")), "url": it["url"]})
    return [out[k] for k in sorted(out)]


def cmd_events(args: argparse.Namespace) -> int:
    print(json.dumps(city_events(store.load("items.json", {}), store.now().date(), args.days, args.weight), indent=1, ensure_ascii=False))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    it = store.load("items.json", {}).get(args.key)
    print(json.dumps(it or store.load("seen.json", {}).get(args.key) or f"{args.key}: no record of it", indent=1, ensure_ascii=False))
    return 0 if it else 1


def cmd_add(args: argparse.Namespace) -> int:
    m = city.by_file(args.file)
    if not m:
        print(f"{args.file}: the city has no such file")
        return 1
    p = watch.Pass(log=say, quiet=True)
    notes = take_owner(p)
    r = watch.council_record(m)
    hit = p.seen.get(args.file) or {}
    if not hit.get("in"):
        p.seen[args.file] = {"mark": watch.mark(r), "at": p.day, "in": True, "mechanism": "assessment and records", "importance": 3,
                             "position": "watch", "short": r["title"][:80], "reason": "You added this file by hand."}
    p.council([m], p.meetings())
    if args.file in p.items:
        p.items[args.file]["track"] = True
        p.items[args.file].setdefault("fixed", {}).setdefault("importance", max(3, digest.weight(p.items[args.file])))
    p.read_all(3)
    p.settle()
    store.save("seen.json", p.seen)
    write_vault(p, notes)
    p.save()
    return 0


def cmd_drop(args: argparse.Namespace) -> int:
    p = watch.Pass(log=say, quiet=True)
    it = p.items.get(args.key)
    if not it:
        print(f"{args.key} is not tracked")
        return 1
    it.update(track=False, dropped=p.day)
    note = vault.scan().get(args.key)
    if note:
        front, body = vault.split_note(note["text"])
        front["track"] = ["track: false"]
        lines = [ln for raw in front.values() for ln in raw]
        store.write_text(note["path"], "---\n" + "\n".join(lines) + "\n---\n" + body)
    p.save()
    print(f"{args.key} is no longer tracked. The note stays in the vault.")
    return 0


def cmd_check(_: argparse.Namespace) -> int:
    seen, year = store.load("seen.json", {}), store.now().year
    good, missed = weekly.map_check(seen, year)
    print(f"The city's incentive map has {len(good) + len(missed)} ordinances of {year}. The sort found {len(good)}.")
    print("\n".join([f"  found   {g}" for g in good] + [f"  MISSED  {m}" for m in missed]))
    return 1 if missed else 0


def cmd_render(_: argparse.Namespace) -> int:
    p = watch.Pass(log=say, quiet=True)
    notes = take_owner(p)
    watch.families(p.items)
    p.settle()
    write_vault(p, notes)
    p.save()
    return 0


def cmd_intro(args: argparse.Namespace) -> int:
    p = watch.Pass(log=say, quiet=True)
    live = [it for it in p.items.values() if it.get("wants_note") and not it.get("closed")]
    last = (p.today + timedelta(days=21)).isoformat()
    marks = dict(p.state["reminded"])
    news = digest.reminders(p.items, marks, p.today)
    soon = {n["key"] for n in news}
    news += [{"key": it["key"], "kind": "hearing", "at": p.day, "text": vault.when(n)}
             for it in live if (n := it.get("next")) and n["date"] <= last and digest.weight(it) >= 3 and it["key"] not in soon
             and n["kind"] not in vault.NO_ACTION
             and (vault.position(it) != "watch" or n["kind"] in digest.INVITES)]
    _, text = digest.compose(news, p.items, p.today)
    tally = {k: sum(1 for it in live if vault.position(it) == k) for k in ("support", "amend", "oppose", "watch")}
    head = (f"The tracker is ready. It follows {len(live)} open items: {tally['support']} to support, {tally['amend']} to amend, "
            f"{tally['oppose']} to oppose and {tally['watch']} to watch.")
    ok = digest.send(f"{len(live)} open items are in the base", f"{head}\n{text}", p.today, dry=args.no_send)
    if ok and not args.no_send:
        p.state["reminded"] = marks                    # the next run does not send the same reminders again
        p.save()
    return 0 if ok else 1


def cmd_status(_: argparse.Namespace) -> int:
    state, items = store.load("state.json", {}), store.load("items.json", {})
    now = store.now()
    print(f"last success  {state.get('last_success', 'never')}   due now: {due(state.get('last_success'), now)}")
    print(f"last weekly   {state.get('last_weekly', 'never')}")
    print(f"cursor        {state.get('council_cursor', 'none')} UTC")
    print(f"items         {len(items)}, open {sum(1 for i in items.values() if not i.get('closed'))}, records sorted {len(store.load('seen.json', {}))}")
    print(f"faults        {json.dumps(state.get('faults') or {}, ensure_ascii=False)}")
    print(f"map check     {json.dumps(state.get('map_check') or {}, ensure_ascii=False)[:300]}")
    runs = store.data_dir() / "runs.jsonl"
    if runs.exists():
        print("\n".join(runs.read_text(encoding="utf-8").strip().split("\n")[-5:]))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="georgist-watch", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("run")
    s.add_argument("--force", action="store_true")
    s.add_argument("--no-send", action="store_true")
    s.add_argument("--no-walled", action="store_true")
    s = sub.add_parser("backfill")
    s.add_argument("--since", required=True)
    s.add_argument("--workers", type=int, default=3)
    s.add_argument("--reads", type=int, default=500)
    s.add_argument("--no-walled", action="store_true")
    s = sub.add_parser("read")
    s.add_argument("--workers", type=int, default=3)
    s.add_argument("--reads", type=int, default=500)
    s = sub.add_parser("list")
    s.add_argument("--all", action="store_true")
    sub.add_parser("show").add_argument("key")
    s = sub.add_parser("events")
    s.add_argument("--days", type=int, default=90)
    s.add_argument("--weight", type=int, default=4)
    sub.add_parser("add").add_argument("file")
    sub.add_parser("drop").add_argument("key")
    sub.add_parser("intro").add_argument("--no-send", action="store_true")
    for name in ("check", "render", "status"):
        sub.add_parser(name)
    args = ap.parse_args(argv)
    try:
        import truststore
        truststore.inject_into_ssl()   # the city's map server sends an incomplete certificate chain
    except ImportError:
        pass
    store.data_dir().mkdir(parents=True, exist_ok=True)
    with (store.data_dir() / "lock").open("w") as lock:
        if args.cmd in ("run", "backfill", "read", "add", "drop", "render", "intro"):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                say("another run holds the lock")
                return 0
        try:
            return globals()[f"cmd_{args.cmd}"](args)
        except (city.Offline, judge.ModelDown) as e:
            say(f"DEFER {e}")
            return DEFER


if __name__ == "__main__":
    sys.exit(main())
