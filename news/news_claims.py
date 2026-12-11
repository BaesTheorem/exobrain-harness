"""The second reader: a record of the claims that the cited pages do not support.

A script can test a link, a figure and a name. It cannot test that a sentence follows from a page. On
2026-12-11 the first note of the new pipeline passed every script test and still held four sentences that its
pages did not support: a district where the page named only the city, a position of one politician that no
linked page stated, a claim from a live page that changed, and a summary that dropped one of two failures.
A second reader found them. It is a model that reads only the note and the cited pages.

The reader makes errors of its own, so its finding is never a repair. Control of 2026-12-11 (a note with 10
known errors, the cheapest model): 8 found, and 2 of its 11 findings were not errors of the note (a page that
came back as a teaser, and a title that the Senate vote list states and the linked roll-call page does not).
Thus the editor reads the page again for each finding, and then corrects the sentence or dismisses the finding.

This module holds the fixed parts: the reader's prompt, the parser of its reply, the store, and the test of
which findings are still open (the sentence is still in the note, and no one dismissed the finding).

INVARIANTS
- A finding changes no line of the note. Only the editor changes a sentence.
- A finding is closed in two ways only: its sentence left the note, or `dismiss` gave a reason.
- The counts that the note's footer prints come from this store, not from a number that a model reports.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

import news_note as nn
from news_paths import read_json, state_dir, write_json

PROMPT_FILE = Path(__file__).resolve().parent / "claims_prompt.md"
VERDICTS = ("CONTRADICTED", "NOT ON PAGE", "NOT CHECKABLE")
ACTIONABLE = ("CONTRADICTED", "NOT ON PAGE")       # NOT CHECKABLE is a fact about the page, not about the note


def store_path(day: str) -> Path:
    d = state_dir() / "claims"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{day}.json"


# Two readers, each with half of the note. A reader reads its whole context again at each step, so two short
# contexts cost less than one long context, and the two run at the same time.
PARTS = {1: "Top Stories, In Your Orbit", 2: "Washington, Kansas City, Blind Spots"}


def prompt(note: Path, part: int) -> str:
    """The text that starts one of the two second readers for a note."""
    harness = Path(__file__).resolve().parent.parent
    text = PROMPT_FILE.read_text(encoding="utf-8")
    return text.replace("NOTE_PATH", str(note)).replace("HARNESS_DIR", str(harness)).replace("SECTION_NAMES", PARTS[part])


def squash(s: str) -> str:
    """Text for a comparison: no link targets, no markup, one form of quote mark, lower case."""
    s = nn.LINK.sub(lambda m: m.group(1), s or "")
    s = re.sub(r"[*_`]", "", s).replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip().lower()


def parse_reply(text: str) -> dict:
    """Read the reader's reply. Lines that do not fit the shape are left out, and their number is recorded."""
    out: dict = {"claims": None, "supported": None, "findings": [], "unread": 0}
    for raw in (text or "").splitlines():
        ln = raw.strip().lstrip("-* ").strip()
        m = re.match(r"^(CLAIMS|SUPPORTED)\s*:\s*(\d+)", ln, flags=re.I)
        if m:                                   # the replies of the two readers arrive as one text: the counts add
            key = m.group(1).lower()
            out[key] = (out[key] or 0) + int(m.group(2))
            continue
        if not re.match(r"^FINDING\b", ln, flags=re.I):
            continue
        parts = [p.strip() for p in ln.split(" | ")]
        verdict = parts[1].upper() if len(parts) > 1 else ""
        if len(parts) < 4 or verdict not in VERDICTS:
            out["unread"] += 1
            continue
        url = parts[-1] if parts[-1].startswith("http") else ""
        middle = parts[2:-1] if url else parts[2:]
        out["findings"].append({"verdict": verdict, "sentence": middle[0], "evidence": " | ".join(middle[1:]), "url": url})
    return out


def locate(lines: list[str], sentence: str) -> int | None:
    """The line of the note that holds the sentence, or None. The reader copies a sentence with small changes."""
    want = squash(sentence)
    if len(want) < 12:
        return None
    _, body = nn.split_frontmatter(lines)
    plain = [squash(ln) for ln in lines]
    for i in range(body, len(lines)):
        if want in plain[i]:
            return i
    words = [w for w in re.findall(r"[a-z0-9']+", want) if len(w) > 2]
    if len(words) < 5:
        return None
    best, best_share = None, 0.0
    for i in range(body, len(lines)):
        have = set(re.findall(r"[a-z0-9']+", plain[i]))
        share = sum(1 for w in words if w in have) / len(words)
        if share > best_share:
            best, best_share = i, share
    return best if best_share >= 0.9 else None


def load(day: str) -> dict | None:
    return read_json(store_path(day))


def record(day: str, reply: str, lines: list[str]) -> dict:
    """Store one reply of the reader. A finding that was dismissed before stays dismissed."""
    parsed = parse_reply(reply)
    old = load(day) or {}
    dismissed = {(squash(f["sentence"]), f["verdict"]): f for f in old.get("findings", []) if f.get("state") == "dismissed"}
    findings = []
    for n, f in enumerate(parsed["findings"], 1):
        was = dismissed.get((squash(f["sentence"]), f["verdict"]))
        at = locate(lines, f["sentence"])
        findings.append({"n": n, **f, "state": "dismissed" if was else "open", "why": was.get("why", "") if was else "",
                         "located": at is not None})
    data = {"day": day, "at": datetime.now().isoformat(timespec="seconds"), "rounds": int(old.get("rounds", 0)) + 1,
            "claims": parsed["claims"], "supported": parsed["supported"], "unread": parsed["unread"],
            "findings": findings, "closed_before": int(old.get("closed_before", 0)) + _closed(old, lines)}
    write_json(store_path(day), data)
    return data


def _closed(data: dict, lines: list[str]) -> int:
    """Findings of an earlier round whose sentence left the note."""
    return sum(1 for f in data.get("findings", [])
               if f["verdict"] in ACTIONABLE and f.get("state") == "open" and f.get("located") and locate(lines, f["sentence"]) is None)


def dismiss(day: str, n: int, why: str) -> dict | None:
    data = load(day)
    if not data:
        return None
    for f in data["findings"]:
        if f["n"] == n:
            f["state"], f["why"] = "dismissed", why.strip()
            write_json(store_path(day), data)
            return f
    return None


def review(day: str, lines: list[str]) -> dict | None:
    """The state of the day's findings against the note as it is now. None when no reader ran."""
    data = load(day)
    if not data:
        return None
    still: list[dict] = []
    corrected = int(data.get("closed_before", 0))
    dismissed = not_checkable = 0
    for f in data["findings"]:
        if f["verdict"] not in ACTIONABLE:
            not_checkable += 1
        elif f.get("state") == "dismissed":
            dismissed += 1
        else:
            at = locate(lines, f["sentence"])
            if at is None and f.get("located"):
                corrected += 1
            else:
                still.append({**f, "line": at})
    return {"claims": data.get("claims"), "supported": data.get("supported"), "rounds": data.get("rounds", 1),
            "open": still, "corrected": corrected, "dismissed": dismissed, "not_checkable": not_checkable}


def text(day: str, lines: list[str]) -> str:
    """The findings as the editor reads them."""
    data = load(day)
    if not data:
        return f"no second-reader record for {day}"
    rv = review(day, lines) or {}
    open_n = {f["n"] for f in rv.get("open", [])}
    out = [f"SECOND READER {day}, round {data.get('rounds', 1)}: {data.get('claims')} claims tested, {data.get('supported')} supported, "
           f"{len(data['findings'])} findings."]
    for f in data["findings"]:
        if f["verdict"] not in ACTIONABLE:
            state = "page not read"
        elif f.get("state") == "dismissed":
            state = "dismissed: " + f.get("why", "")
        elif f["n"] in open_n:
            state = "OPEN" if f.get("located") else "OPEN (the sentence was not found in the note: find it by its words)"
        else:
            state = "closed: the sentence changed"
        out.append(f"{f['n']}. {f['verdict']} [{state}]\n   note: {f['sentence']}\n   page: {f['evidence']}\n   {f['url']}".rstrip())
    if data.get("unread"):
        out.append(f"({data['unread']} FINDING lines did not fit the shape and were left out.)")
    return "\n".join(out)
