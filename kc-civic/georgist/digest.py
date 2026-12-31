"""The digest of a run: each update of each item in the base, in as many Discord messages as it needs.

INVARIANTS:
- Each update of an item with a note goes to Discord. Nothing is only counted (the
  owner's rule of 2026-12-30). An item with no note is not in the base, so it is not here.
- A run sends one banner, and never one message for each item: all updates of an item
  are one bullet, and the bullets fill messages of 2,000 characters.
- A line leaves `state["news"]` only after the message that has it went out.
- A reminder goes out one time for each hearing date and step, also when the runs
  before it were missed. A hearing that is over gets no reminder.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
import urllib.parse
from datetime import date
from pathlib import Path

from . import store, testimony, vault

LABEL = "com.exobrain.georgist-watch"
NAME = "KC Georgist Watch"
OPEN_NOTE = "https://baestheorem.github.io/obsidian-open/#"      # Discord makes no link of obsidian://. This page opens it, and the part after # stays in the browser
STEPS = {"plan commission": (2, 1),      # days before a hearing. The City Plan Commission takes written text until 24 hours before
         "comment deadline": (4, 1, 0)}  # a comment page still takes a text on its last day
USUAL = (4, 1)
INVITES = ("open house", "comment deadline")   # the city asks the public here, so an item with the view "watch" counts too
ROOM = 1900              # Discord cuts a DM at 2,000 characters, and the first line needs some of them
FULL = 8                 # when a run needs more messages, the last ones give only the name and the kind of the change
PAUSE = 1.2              # seconds between two messages
GROUPS = {
    "reminder": "Soon", "off": "Date removed", "hearing": "On an agenda", "new": "New", "release": "Can end now", "text": "Text changed",
    "view": "Changed view", "decided": "Decided", "lead": "Outside the city records", "date": "Dates", "stage": "Moved", "draft": "Testimony",
    "paper": "Papers", "letters": "Letters", "stalled": "No action for a long time", "old": "Old files", "fault": "No data",
}
ORDER = list(GROUPS)
READY = {"ready": "Draft ready", "check": "The draft has a fault, so check it first", "yours": "Your own text is in the note", "sent": "You sent your testimony"}

Row = tuple[tuple[str, ...], str, list[dict]]        # the headings over a bullet, the bullet, the news lines in it


def weight(it: dict) -> int:
    return int(str(vault.pick(it, "importance") or 0))


def reminders(items: dict[str, dict], sent: dict[str, str], today: date) -> list[dict]:
    """A line for each hearing that comes near. `sent` gets the mark, so the caller saves it with the news."""
    out = []
    for it in items.values():
        n = it.get("next")
        if not n or n["kind"] in vault.NO_ACTION or it.get("closed") or it.get("family") or not it.get("track", True) or not it.get("wants_note"):
            continue
        if vault.position(it) == "watch" and weight(it) < 4 and n["kind"] not in INVITES:
            continue
        left = (date.fromisoformat(n["date"]) - today).days
        due = [s for s in STEPS.get(n["kind"], USUAL) if 0 <= left <= s and f"{it['key']}|{n['date']}|{s}" not in sent]
        if not due:
            continue
        for s in due:
            sent[f"{it['key']}|{n['date']}|{s}"] = today.isoformat()
        out.append({"key": it["key"], "kind": "reminder", "at": today.isoformat(), "on": n["date"], "text": remark(it, left)})
    return out


def remark(it: dict, left: int) -> str:
    """What a resident must know about this date: a likely hold, an agenda that is not out, a deadline that is over."""
    n, (held, again, of) = it["next"], vault.odds(it)
    out = [f"Held {held} times in a row, so another hold is likely ({again} of {of} such files in 2026)"] if held >= 3 and vault.chance(it) else []
    if n.get("source") == "history":
        out.append("The city has not published this agenda yet")
    if n["kind"] == "plan commission" and left < 2:
        out.append("The time for a written text ends 24 hours before the hearing, so speak there")
    return ". ".join(out)


SOURCE = re.compile(r" \(?\[[^\]]*\]\([^)\s]+\)[^\[\]]*$")


def cut(text: str, n: int) -> str:
    """One sentence of at most n characters. A link at the end stays whole and does not count."""
    text = text.strip()
    link = SOURCE.search(text)
    tail = link[0] if link else ""
    text = text[: len(text) - len(tail)].rstrip(".")
    stop = "" if re.search(r"[.?!][\"')]*$", text) else "."
    return (f"{text}{stop}" if len(text) < n else text[: n - 1].rsplit(" ", 1)[0].rstrip(" ,.") + "…") + tail


def note_link(it: dict) -> str:
    return OPEN_NOTE + urllib.parse.urlencode({"vault": "Exobrain", "file": Path(it["note"]).stem}, quote_via=urllib.parse.quote)


def title(it: dict, short: bool = False) -> str:
    """The name of an item with a link to its note, and the city's number with a link to the record.

    A Council number means something to a reader. The program's own keys do not, so the source stands there.
    """
    label = vault.PREFIX.get(it.get("source", ""), it["key"])
    record = f"[{label}](<{it['url']}>)" if (it.get("url") or "").startswith("http") else label
    return f"**{it['short']}** ({record})" if short or not it.get("note") else f"**[{it['short']}](<{note_link(it)}>)** ({record})"


def meeting(it: dict, day: str, today: date) -> str:
    """The heading over the items of one hearing: the day, the body and where a text goes."""
    left, n = (date.fromisoformat(day) - today).days, it.get("next") or {}
    when = {0: "Today", 1: "Tomorrow"}.get(left, f"In {left} days")
    mail = (it.get("send") or {}).get("mail", "") if n.get("kind") not in INVITES else ""
    return f"**{when}: {vault.when(n) if n.get('date') == day else vault.nice(day)}**{f' (mail to {mail})' if mail else ''}"


def bullets(news: list[dict], items: dict[str, dict], today: date, brief: bool = False) -> list[Row]:
    """One row for each item with all its updates, the strongest first."""
    by: dict[str, list[dict]] = {}
    rows: list[tuple[tuple, Row]] = []
    for n in news:
        it = items.get(n["key"])
        if not n["key"]:
            rows.append(((ORDER.index(n["kind"]), "", 0, n["text"]), ((f"__{GROUPS[n['kind']]}__",), f"• {cut(n['text'], 330)}", [n])))
        elif it is not None and it.get("track", True) and (it.get("wants_note") or it.get("note")) and (n.get("on") or "9") >= today.isoformat():
            by.setdefault(n["key"], []).append(n)
    for key, told in by.items():
        it = items[key]
        told.sort(key=lambda n: ORDER.index(n["kind"]))
        kinds, day = [n["kind"] for n in told], next((n["on"] for n in told if n.get("on")), "")
        heads = (f"__{GROUPS[kinds[0]]}__", *([meeting(it, day, today)] if day else []))
        if brief:
            text = f"• {title(it, short=True)}: {', '.join(dict.fromkeys(GROUPS[k].lower() for k in kinds))}"
        else:
            said = [cut(t, 250) for t in dict.fromkeys(n["text"] for n in told) if t and not (day and t.startswith("On the agenda:"))]
            if "new" in kinds and it.get("next") and not day:
                said.append(f"Next: {vault.when(it['next'])}.")
            state = testimony.status(it)
            if state and "draft" not in kinds and {"reminder", "hearing", "new"} & set(kinds):
                said.append(f"{READY[state]}.")
            if day and state != "sent" and (ask := testimony.ask(it)):
                said.append(cut(f"Ask: {ask}", 190))
            view = testimony.stance(it) or vault.position(it)            # an open comment page says "Comment" here, and not "Watch"
            text = f"• {title(it)}. {view.capitalize()}. {' '.join(said)}".strip()
        rows.append(((ORDER.index(kinds[0]), day, -weight(it), key), (heads, text, told)))
    rows.sort(key=lambda r: r[0])
    first: dict[tuple[str, ...], int] = {}
    for n, (_, (heads, _, _)) in enumerate(rows):
        first.setdefault(heads, n)
    return [row for _, row in sorted(rows, key=lambda r: first[r[1][0]])]            # one hearing has one heading, at the place of its heaviest item


def pack(rows: list[Row]) -> list[tuple[str, list[dict]]]:
    """Fill messages with the bullets. A message starts with the headings of its first bullet."""
    parts: list[tuple[list[str], list[dict]]] = []
    over: tuple[str, ...] = ()
    for heads, text, told in rows:
        same = 0 if heads[:1] != over[:1] else len(heads) if heads == over else 1
        lines = [*heads[same:], text]
        if not parts or sum(len(x) + 1 for x in (*parts[-1][0], *lines)) > ROOM:
            parts.append(([], []))
            lines = [*heads, text]
        parts[-1][0].extend(lines)
        parts[-1][1].extend(told)
        over = heads
    return [("\n".join(lines), told) for lines, told in parts]


def compose(news: list[dict], items: dict[str, dict], today: date) -> tuple[str, list[tuple[str, list[dict]]]]:
    """(banner line, messages). Each message comes with the news lines that it tells. Empty when nothing changed."""
    rows = bullets(news, items, today)
    if not rows:
        return "", []
    parts = pack(rows)
    if len(parts) > FULL:
        full = sum(text.count("\n• ") + text.startswith("• ") for text, _ in parts[: FULL - 1])
        parts = pack([*rows[:full], *bullets(news, items, today, brief=True)[full:]])
    tally: dict[str, int] = {}
    for heads, _, _ in rows:
        tally[heads[0].strip("_")] = tally.get(heads[0].strip("_"), 0) + 1
    first = next((items[told[0]["key"]]["short"] for _, _, told in rows if told[0]["key"]), "")
    banner = ", ".join(f"{head}: {n}" for head, n in list(tally.items())[:4])
    return f"{banner}. First: {first}" if first else banner, parts


def send(banner: str, parts: list[tuple[str, list[dict]]], today: date, dry: bool = False) -> list[dict]:
    """One banner, and one DM for each part. Returns the lines that did not go out, in order."""
    heads = [f"(o.o) **{NAME}**, {today:%a, %b} {today.day}{f' ({n} of {len(parts)})' if len(parts) > 1 else ''}" for n in range(1, len(parts) + 1)]
    if dry:
        print(f"[banner] {NAME}: {banner}")
        for head, (text, _) in zip(heads, parts, strict=True):
            print(f"[dm, {len(head) + len(text) + 1} characters]\n{head}\n{text}\n")
        return []
    env = {**os.environ, "DISCORD_SEND_SOURCE": LABEL}
    left = list(parts)
    for head in heads:
        if len(left) < len(parts):
            time.sleep(PAUSE)
        dm = subprocess.run([str(store.HARNESS / "bin" / "discord-dm"), "-"], input=f"{head}\n{left[0][0]}",
                            env=env, capture_output=True, text=True, timeout=90, check=False)
        if dm.returncode:
            break
        left.pop(0)
    link = f"obsidian://open?vault=Exobrain&file={vault.BASE.replace(' ', '%20')}"
    late = " Discord did not take all of it." if left else ""
    everything = "\n".join(text for text, _ in parts)
    subprocess.run([str(store.HARNESS / "mist-voice" / "bin" / "mist-notify"), f"(o.o) {banner}{late}", NAME, "Purr", link, "--group", "watchers",
                    "--context", f"{everything[:12_000]}\n\nThe base: {vault.BASE}. The tool: kc-civic/bin/georgist-watch."],
                   env=env, capture_output=True, text=True, timeout=90, check=False)
    return [n for _, told in left for n in told]
