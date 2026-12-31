"""One digest for each run, and only when something is worth a message.

INVARIANTS:
- A run sends at most one banner and one Discord DM. A line that is not worth a
  message is counted, and the base shows it.
- A line leaves `state["news"]` only after the message went out.
- A reminder goes out one time for each hearing date and step, also when the runs
  before it were missed. A hearing that is over gets no reminder.
"""

from __future__ import annotations

import os
import subprocess
from datetime import date

from . import store, vault

LABEL = "com.exobrain.georgist-watch"
STEPS = (4, 1)           # days before a hearing
INVITES = ("open house", "comment deadline")   # the city asks the public here, so an item with the view "watch" counts too
LIMIT = 1850             # Discord cuts a DM at 2,000 characters
GROUPS = [
    ("reminder", "Soon"), ("off", "Date removed"), ("hearing", "On an agenda"), ("new", "New"), ("release", "Can end now"), ("text", "Text changed"),
    ("view", "Changed view"), ("decided", "Decided"), ("lead", "Outside the city records"), ("date", "Dates"), ("stage", "Moved"),
    ("paper", "Papers"), ("letters", "Letters"), ("stalled", "No action for a long time"), ("old", "Old files"),
]
ALWAYS = {"reminder", "release", "lead"}
STRONG = {"off", "hearing", "new", "text", "view", "decided"}


def weight(it: dict) -> int:
    return int(str(vault.pick(it, "importance") or 0))


def loud(it: dict, kind: str, today: date) -> bool:
    if kind in ALWAYS or it.get("my_position"):
        return True
    if kind in STRONG:
        n = (it.get("next") or {}).get("date")
        near = bool(n) and 0 <= (date.fromisoformat(n) - today).days <= 14
        return weight(it) >= 3 or (weight(it) == 2 and near and kind in ("new", "hearing") and vault.position(it) != "watch")
    return weight(it) >= 4


def reminders(items: dict[str, dict], sent: dict[str, str], today: date) -> list[dict]:
    """A line for each hearing that comes near. `sent` gets the mark, so the caller saves it with the news."""
    out = []
    for it in items.values():
        n = it.get("next")
        if not n or n["kind"] in vault.NO_ACTION or it.get("closed") or it.get("family") or not it.get("track", True):
            continue
        if vault.position(it) == "watch" and weight(it) < 4 and n["kind"] not in INVITES or weight(it) < 3 and not it.get("my_position"):
            continue
        left = (date.fromisoformat(n["date"]) - today).days
        if left < 0:
            continue
        due = [s for s in STEPS if left <= s and f"{it['key']}|{n['date']}|{s}" not in sent]
        if not due:
            continue
        for s in due:
            sent[f"{it['key']}|{n['date']}|{s}"] = today.isoformat()
        when = {0: "Today", 1: "Tomorrow"}.get(left, f"In {left} days")
        ask = f" Ask: {it['ask']}" if it.get("ask") else ""
        holds, again, of = vault.odds(it)
        held = f" Held {holds} times in a row, so another hold is likely ({again} of {of} such files in 2026)." if holds >= 3 and vault.chance(it) else ""
        unsure = " The city has not published this agenda yet." if n.get("source") == "history" else ""
        out.append({"key": it["key"], "kind": "reminder", "at": today.isoformat(), "text": f"{when}: {vault.when(n)}.{unsure}{held}{ask}"})
    return out


def _cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0].rstrip(" ,.") + "…"


def title(it: dict) -> str:
    """The name of an item with its link. A Council number means something to a reader, and the program's own keys do not."""
    label = vault.PREFIX.get(it.get("source", ""), it["key"])
    return f"**{it['short']}** ([{label}](<{it['url']}>))" if (it.get("url") or "").startswith("http") else f"**{it['short']}** ({label})"


def next_date(it: dict) -> str:
    n = it.get("next")
    return f" Next: {vault.when(n)}." if n else ""


def compose(news: list[dict], items: dict[str, dict], today: date) -> tuple[str, str]:
    """(banner line, digest text). Two empty strings when nothing is worth a message."""
    lines: dict[str, list[tuple[int, str, str]]] = {}
    quiet, used = 0, set()
    for n in news:
        it = items.get(n["key"])
        if n["kind"] == "lead" or it is None:
            if n["kind"] == "lead":
                lines.setdefault("lead", []).append((9, n["key"], f"• {_cut(n['text'], 260)}"))
            continue
        mark = (n["key"], n["kind"], n["text"])
        if mark in used or not it.get("track", True):
            continue
        used.add(mark)
        if not loud(it, n["kind"], today):
            quiet += 1
            continue
        view = vault.position(it).capitalize()
        after = next_date(it) if n["kind"] == "new" else ""
        room = 330 if n["kind"] == "reminder" else 230
        lines.setdefault(n["kind"], []).append((weight(it), n["key"], f"• {title(it)}. {view}. {_cut(n['text'], room - len(after))}{after}"))
    if not lines:
        return "", ""
    out, heads, left = [], [], 0
    size = 0
    for kind, head in GROUPS:
        rows = sorted(lines.get(kind, []), key=lambda r: (-r[0], r[1]))
        if not rows:
            continue
        heads.append((len(rows), kind, items.get(rows[0][1], {}).get("short", "")))
        first = True
        for _, _, row in rows:
            block = (f"__{head}__\n" if first else "") + row
            if size + len(block) + 1 > LIMIT - 60:
                left += 1
                continue
            out.append(block)
            size += len(block) + 1
            first = False
    if left or quiet:
        more = [f"{left} more line{'s' if left > 1 else ''}"] if left else []
        more += [f"{quiet} small change{'s' if quiet > 1 else ''}"] if quiet else []
        out.append(f"The base has {' and '.join(more)}.")
    words = {"reminder": "hearing soon", "off": "date removed", "hearing": "on an agenda", "new": "new", "decided": "decided", "text": "changed text",
             "release": "can end now", "lead": "outside lead"}
    banner = ", ".join(f"{n} {words.get(k, k)}" for n, k, _ in heads[:3])
    return f"{banner}. First: {heads[0][2]}" if heads[0][2] else banner, "\n".join(out)


def send(banner: str, text: str, today: date, dry: bool = False) -> bool:
    """One banner and one DM. True when both programs accepted the message."""
    title = "KC Georgist Watch"
    link = f"obsidian://open?vault=Exobrain&file={vault.BASE.replace(' ', '%20')}"
    if dry:
        print(f"[banner] {title}: {banner}\n[dm]\n{text}")
        return True
    env = {**os.environ, "DISCORD_SEND_SOURCE": LABEL}
    note = subprocess.run([str(store.HARNESS / "mist-voice" / "bin" / "mist-notify"), f"(o.o) {banner}", title, "Purr", link,
                           "--group", "watchers", "--context", f"{text}\n\nThe base: {vault.BASE}. The tool: kc-civic/bin/georgist-watch."],
                          env=env, capture_output=True, text=True, timeout=90, check=False)
    dm = subprocess.run([str(store.HARNESS / "bin" / "discord-dm"), "-"], input=f"(o.o) **{title}**, {today:%a, %b} {today.day}\n{text}",
                        env=env, capture_output=True, text=True, timeout=90, check=False)
    return note.returncode == 0 and dm.returncode == 0
