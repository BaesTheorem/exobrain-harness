"""Command line for eventsync.

    eventsync plan                  read everything, print the difference, write nothing
    eventsync apply [--notify]      do it; --notify sends one digest when something happened
    eventsync run [--notify]        what the schedule calls: plan or apply, as config.json "mode" says
    eventsync adopt [--apply]       only link mirrors that exist already
    eventsync status                each event and its mirrors
    eventsync cancel EVT [--apply]  remove the mirrors of an event that left Luma
    eventsync link EVT TARGET ID    tie one existing mirror to a Luma event by hand
    eventsync release EVT TARGET    forget a held or gone link, so the next run looks again
    eventsync probe [TARGET]        one cheap read of a lane; a stopped lane starts again
    eventsync auth TARGET           store the login token for a forum
    eventsync fb here|login|check|explore   the Facebook lane's setup steps (see README.md)
    eventsync fb create EVENT [--submit]    fill and check the Page's form for one event; --submit posts it
    eventsync fb cancel EVENT [--submit]    open and check the cancel dialog of a mirror; --submit confirms it
    eventsync fb edit EVENT                 open the edit form of a mirror and record it (changes go through runs)

Exit status: 0 ok, 1 a lane or Luma failed, 2 usage error.
"""

from __future__ import annotations

import argparse
import fcntl
import sys
import time
from typing import Any

from evsync import config, digest
from evsync.canon import epoch, pretty
from evsync.ledger import LIVE_STATES, Ledger
from evsync.luma import Luma
from evsync.reconcile import DONE, FAILED, Adapter, LaneError, Run

TARGETS = ("meetup", "lesswrong", "eaforum", "facebook")


def build_adapters(cfg: dict[str, Any], venues: dict[str, dict[str, Any]], only: list[str] | None) -> list[Adapter]:
    from evsync import forummagnum, meetup

    out: list[Adapter] = []
    for name in TARGETS:
        tcfg = (cfg.get("targets") or {}).get(name) or {}
        if only and name not in only:
            continue
        if not tcfg.get("enabled") and not (only and name in only):
            continue
        if name == "meetup":
            out.append(meetup.Meetup(tcfg, venues))
        elif name in ("lesswrong", "eaforum"):
            out.append(forummagnum.Forum(name, tcfg, venues, token=forummagnum.load_token(name)))
        elif name == "facebook":
            from evsync import facebook
            out.append(facebook.Facebook(tcfg, venues))
    return out


def make_run(args: argparse.Namespace, *, apply: bool, adopt_only: bool = False) -> Run:
    cfg, venues = config.load(), config.venues()
    data = config.data_dir()
    now = int(time.time())
    return Run(
        cfg=cfg, venues=venues, ledger=Ledger.load(data / "ledger.json"),
        adapters=build_adapters(cfg, venues, getattr(args, "target", None)),
        source=Luma(cfg["luma"]["calendar"], cache_path=data / "docs.json", now=now, gap=0.2),
        now=now, apply=apply, adopt_only=adopt_only,
    )


def print_run(run: Run) -> None:
    if run.aborted:
        print(f"STOPPED: {run.aborted}")
        return
    print(f"{len(run.events)} event(s) on the Luma calendar")
    verb = {DONE: "did", FAILED: "FAILED"}
    for act in run.actions:
        print(f"  {verb.get(act.outcome, 'would'):6} {act.line()}")
    if not run.actions:
        print("  nothing to do")
    for line in run.held_lines() + run.waiting_lines():
        print(f"  {line}")
    for note in run.notes:
        print(f"  note: {note}")


def cmd_plan(args: argparse.Namespace) -> int:
    run = make_run(args, apply=False).go()
    print_run(run)
    return 1 if run.aborted else 0


def cmd_apply(args: argparse.Namespace) -> int:
    run = make_run(args, apply=True).go()
    print_run(run)
    lines = [f"STOPPED: {run.aborted}"] if run.aborted and run.notes else run.digest()
    if args.notify and lines:
        digest.send(lines, dry_run=args.dry_notify)
    failed = run.aborted or any(a.outcome == FAILED for a in run.actions)
    return 1 if failed else 0


def run_mode(cfg: dict[str, Any], now: int) -> str:
    """ "apply" when config.json says so, or when its apply_after instant has passed. That
    second form is the plan-only trial: the schedule only reports until then."""
    after = cfg.get("apply_after")
    if cfg.get("mode") == "apply" or (after and now >= epoch(str(after))):
        return "apply"
    return "plan"


def cmd_run(args: argparse.Namespace) -> int:
    """The scheduled entry. In "plan" mode nothing is written to a platform, and the digest
    says what a run would do, one time for each different plan."""
    if run_mode(config.load(), int(time.time())) == "apply":
        return cmd_apply(args)
    run = make_run(args, apply=False).go()
    print_run(run)
    lines = [f"STOPPED: {run.aborted}"] if run.aborted else [f"would {a.line()}" for a in run.actions if a.kind != "adopt"]
    seen = config.data_dir() / "plan-notified.txt"
    mark = "\n".join(lines)
    if args.notify and lines and (not seen.exists() or seen.read_text(encoding="utf-8") != mark):
        digest.send(["PLAN ONLY, nothing was changed (see mode and apply_after in eventsync/config.json):", *lines],
                    dry_run=args.dry_notify)
        seen.write_text(mark, encoding="utf-8")
    return 1 if run.aborted else 0


def cmd_adopt(args: argparse.Namespace) -> int:
    run = make_run(args, apply=args.apply, adopt_only=True).go()
    print_run(run)
    return 1 if run.aborted else 0


def cmd_status(args: argparse.Namespace) -> int:
    ledger = Ledger.load(config.data_dir() / "ledger.json")
    now = pretty(int(time.time()), "America/Chicago")
    print(f"ledger: {ledger.path}  ({now})")
    for name, lane in sorted(ledger.data["lanes"].items()):
        extra = f"  {lane.get('error')}" if lane.get("state") != "ok" else ""
        print(f"  lane {name:10} {lane.get('state')}{extra}")
    rows = sorted(ledger.data["events"].items(), key=lambda kv: kv[1].get("start", ""))
    for api_id, rec in rows:
        targets = rec.get("targets") or {}
        if not args.all and not any(link.get("state") in LIVE_STATES + ("held", "creating") for link in targets.values()):
            continue
        print(f"{rec.get('start', '')[:16]}Z  {rec.get('title')}  [{rec.get('slug')} {api_id}]")
        for name in TARGETS:
            link = targets.get(name)
            if link:
                rsvps = f"  {link['rsvps']} RSVP(s)" if link.get("rsvps") else ""
                print(f"    {name:10} {link.get('state', '?'):10} {link.get('url') or link.get('remote_id') or ''}{rsvps}")
    return 0


def find_event(ledger: Ledger, ref: str) -> tuple[str, dict[str, Any]]:
    ref = ref.rstrip("/").rsplit("/", 1)[-1]
    for api_id, rec in ledger.data["events"].items():
        if ref in (api_id, rec.get("slug")):
            return api_id, rec
    raise SystemExit(f"eventsync: no event {ref!r} in the ledger (see `eventsync status --all`)")


def cmd_cancel(args: argparse.Namespace) -> int:
    run = make_run(args, apply=args.apply)
    api_id, rec = find_event(run.ledger, args.event)
    if any(e.api_id == api_id for e in run.source.future()):
        print("eventsync: that event is still on the Luma calendar. Cancel it on Luma, and the next run removes its mirrors.")
        return 2
    live = {t: link for t, link in (rec.get("targets") or {}).items() if link.get("state") in LIVE_STATES}
    for ad in run.adapters:
        if ad.name in live:
            try:
                run.index[ad.name] = {r.id: r for r in ad.list_remote()}
            except LaneError as e:
                print(f"  {ad.name}: {e}")
    run.cancels_left = len(live)
    run.cancel_links(api_id, rec, live)
    run.ledger.save(run.now)
    print_run(run)
    return 0


def cmd_link(args: argparse.Namespace) -> int:
    run = make_run(args, apply=True)
    events = {e.slug: e for e in run.source.future()}
    events.update({e.api_id: e for e in events.values()})
    ev = events.get(args.event.rstrip("/").rsplit("/", 1)[-1])
    ad = next((a for a in build_adapters(run.cfg, run.venues, [args.target])), None)
    if ev is None or ad is None:
        raise SystemExit("eventsync: need an event that is on the Luma calendar and a known target")
    remote = ad.fetch(args.remote_id)
    if remote is None:
        raise SystemExit(f"eventsync: {ad.label} has no event {args.remote_id}")
    want = ad.want(ev, run.source.doc(ev))
    full = remote if remote.complete else ad.detail(remote)
    run.ledger.put(ev, ad.name, state=full.status, remote_id=full.id, url=full.url, sent=dict(want), seen=dict(full.fields))
    run.ledger.save(run.now)
    print(f"linked {ev.title} ({ev.when}) to {ad.label} {full.url or full.id}")
    return 0


def cmd_release(args: argparse.Namespace) -> int:
    ledger = Ledger.load(config.data_dir() / "ledger.json")
    api_id, rec = find_event(ledger, args.event)
    link = (rec.get("targets") or {}).pop(args.target, None)
    if link is None:
        print(f"eventsync: {rec.get('title')} has no link on {args.target}")
        return 2
    ledger.forget(f"gone:{args.target}:{api_id}")
    ledger.save()
    print(f"forgot the {args.target} link of {rec.get('title')} (it was {link.get('state')}). The next run looks again.")
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    cfg, venues = config.load(), config.venues()
    ledger = Ledger.load(config.data_dir() / "ledger.json")
    bad = 0
    for ad in build_adapters(cfg, venues, [args.target] if args.target else None):
        lane = ledger.lane(ad.name)
        try:
            n = len(ad.list_remote())
        except LaneError as e:
            bad += 1
            lane.update(error=str(e)[:300])
            print(f"{ad.name}: FAILED: {e}")
            continue
        was = lane.get("state")
        lane.update(state="ok", fails=0, error="")
        print(f"{ad.name}: ok, {n} event(s) of ours there" + (f" (was {was})" if was != "ok" else ""))
    ledger.save()
    return 1 if bad else 0


def cmd_auth(args: argparse.Namespace) -> int:
    from evsync import forummagnum

    cfg, venues = config.load(), config.venues()
    tcfg = cfg["targets"][args.target]
    if args.paste:
        token = sys.stdin.readline().strip()
    else:
        token = forummagnum.import_token(tcfg["site"], args.browser)
    forum = forummagnum.Forum(args.target, tcfg, venues, token=token)
    me = forum.me()
    path = forummagnum.save_token(args.target, token)
    ledger = Ledger.load(config.data_dir() / "ledger.json")
    ledger.lane(args.target).update(state="ok", fails=0, error="")
    ledger.save()
    print(f"{forum.label}: logged in as {me.get('displayName')} ({me.get('slug')}). Token stored in {path} (mode 0600).")
    return 0


def cmd_fb(args: argparse.Namespace) -> int:
    from evsync import facebook

    if args.step == "here":
        return facebook.cmd_here()
    if args.step == "login":
        return facebook.cmd_login()
    if args.step == "check":
        return facebook.cmd_check()
    if args.step == "drive":
        return facebook.cmd_drive(submit_ok=args.submit)
    if args.step in ("cancel", "edit"):
        if not args.event:
            raise SystemExit(f"eventsync: fb {args.step} needs a mirror: a series title, a Luma slug, an api_id or the Facebook id")
        return facebook.cmd_host(args.event, args.step, submit=args.submit)
    if args.step == "create":
        if not args.event:
            raise SystemExit("eventsync: fb create needs an event: a title, a Luma slug or an api_id")
        return facebook.cmd_create(args.event, submit=args.submit)
    return facebook.cmd_explore(str(config.load()["targets"]["facebook"]["page"]))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="eventsync", description="Publish the Luma events onto Meetup, LessWrong, the EA Forum and the Facebook Page.")
    sub = p.add_subparsers(dest="command", required=True, metavar="command")

    def targets(s: argparse.ArgumentParser) -> None:
        s.add_argument("--target", action="append", choices=TARGETS, help="only this platform (repeat for more)")

    s = sub.add_parser("plan", help="print what a run would do; writes nothing")
    targets(s)
    s.set_defaults(func=cmd_plan)

    s = sub.add_parser("apply", help="bring the mirrors to what Luma says")
    targets(s)
    s.add_argument("--notify", action="store_true", help="send one digest (banner and Discord) when something happened")
    s.add_argument("--dry-notify", action="store_true", help="with --notify: print the digest spec and send nothing")
    s.set_defaults(func=cmd_apply)

    s = sub.add_parser("run", help="the scheduled entry: plan or apply, as config.json mode says")
    targets(s)
    s.add_argument("--notify", action="store_true")
    s.add_argument("--dry-notify", action="store_true")
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("adopt", help="link mirrors that exist already; creates and changes nothing on a platform")
    targets(s)
    s.add_argument("--apply", action="store_true", help="write the links to the ledger")
    s.set_defaults(func=cmd_adopt)

    s = sub.add_parser("status", help="each event and its mirrors, from the ledger")
    s.add_argument("--all", action="store_true", help="include past, cancelled and gone links")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("cancel", help="remove the mirrors of an event that is no longer on Luma")
    s.add_argument("event", help="Luma slug, URL or api_id")
    targets(s)
    s.add_argument("--apply", action="store_true")
    s.set_defaults(func=cmd_cancel)

    s = sub.add_parser("link", help="tie one existing mirror to a Luma event")
    s.add_argument("event", help="Luma slug, URL or api_id")
    s.add_argument("target", choices=TARGETS)
    s.add_argument("remote_id", help="the event's id on that platform")
    s.set_defaults(func=cmd_link)

    s = sub.add_parser("release", help="forget one link, so the next run looks for the mirror again")
    s.add_argument("event")
    s.add_argument("target", choices=TARGETS)
    s.set_defaults(func=cmd_release)

    s = sub.add_parser("probe", help="one read of each lane; a stopped lane that answers starts again")
    s.add_argument("target", nargs="?", choices=TARGETS)
    s.set_defaults(func=cmd_probe)

    s = sub.add_parser("auth", help="store the login token for a forum (read from the browser, or pasted)")
    s.add_argument("target", choices=("lesswrong", "eaforum"))
    s.add_argument("--browser", default="chrome")
    s.add_argument("--paste", action="store_true", help="read the token from stdin")
    s.set_defaults(func=cmd_auth)

    s = sub.add_parser("fb", help="Facebook lane setup: here (add this network to the known networks), login (one manual "
                                  "sign-in in a window), check (one page view), explore (record the create form)")
    s.add_argument("step", choices=("here", "login", "check", "explore", "drive", "create", "cancel", "edit"))
    s.add_argument("event", nargs="?", help="create, cancel, edit: the event's title (a series by its title), Luma slug or api_id")
    s.add_argument("--submit", action="store_true",
                   help="create: press 'Create event' after the checks (without it, a dry run). "
                        "cancel: confirm the cancel (without it, the dialog is opened, checked and closed). "
                        "drive: let a step press a submit control when that step asks for it")
    s.set_defaults(func=cmd_fb)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    data = config.data_dir()
    data.mkdir(parents=True, exist_ok=True)
    if args.command == "fb" and not (args.step == "cancel" and args.submit):
        # Setup steps for a person. The sign-in window can stay open for minutes, and these
        # steps do not touch the ledger, so they do not hold the run lock.
        try:
            return int(args.func(args) or 0)
        except LaneError as e:
            print(f"eventsync: {e}", file=sys.stderr)
            return 1
    with (data / "lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("eventsync: another run holds the lock", file=sys.stderr)
            return 1
        try:
            return int(args.func(args) or 0)
        except LaneError as e:
            print(f"eventsync: {e}", file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            return 130
