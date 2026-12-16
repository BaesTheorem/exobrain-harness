"""Price each API call in a window and attribute it to the source that started it.

cost() returns one row per group (source, group, model, effort, ctx or day)
with tokens and API-equivalent USD. The rates come from `bin/claude-spend
--rates` ($/MTok: input, output, cache write 5m, cache write 1h, cache read),
matched by the longest model-name prefix, so one table prices both tools.

A call's source is the class of its session's first prompt (classify()). A
subagent call carries its parent's session_id, so it takes the parent's class.
A session_id with several main transcripts (resumes) takes the class of the
earliest one. README.md documents the classes.

INVARIANTS
- Each API call counts once: dedupe by (message_id, request_id), the first row
  by (ts, file_id) wins, as in trace_db.baseline. API-error rows are dropped
  after the dedupe (the CLI writes them locally; they are not billed calls).
- Every call in the window lands in exactly one row for every `by`, so the
  rows sum to the window total. A model with no rate counts with usd 0 and is
  named in "unpriced". A session with no main transcript is "unattributed".
- classify() is pure: it reads only the prompt text, the prompt category, the
  session kind and the routine bodies, so a test can pin each rule.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # only for annotations, so the pure rules load without the traces venv
    import duckdb

MEMORY_MARK = "<!-- session-memory-writer -->"
MEMORY_KINDS = (
    ("writing her own memory", "memory: session note"),
    ("maintaining your own Zette", "memory: zettel maintenance"),
    ("writing a structure note", "memory: structure note"),
)
ROUTINE_MARK = "PREFLIGHT (do this first"
# run-routine.sh writes this line between its preflight and the SKILL.md body.
# Since 2026-12-16 it names the routine in the parentheses.
ROUTINE_SPLIT = re.compile(r"--- ROUTINE BEGINS(?: \(([\w.-]+)\))? ---")
MIN_ROUTINE_MATCH = 40  # shared characters before a body counts as a match
PREFIX_RULES = (
    ("Run the daily /job-search discovery scan", "job-search scan"),
    ("You are a compensation researcher", "job-search comp research"),
    ("Run /process-transcript to check", "plaud processing"),
    ("Blocks marked UNTRUSTED below", "framed runners"),
    ("A MIST notification that Alex tapped", "console: notification chats"),
    ("An item from the operations dashboard of the MIST Console", "console: ops dashboard chats"),
)
WATCHER_ANALYST = re.compile(r"You are the [^\n]{0,80}watcher analyst")
FIRST_PROMPT_CATEGORIES = ("human", "system_injected", "slash_command")
BY = ("source", "group", "model", "effort", "ctx", "day")
CTX = "(c.inp + c.cr + c.w5 + c.w1)"
DIM = {
    "source": "coalesce(s.cls, 'unattributed')",
    "group": "coalesce(s.grp, 'other')",
    "model": "c.m",
    "effort": "c.effort",
    "ctx": (f"CASE WHEN {CTX} < 100000 THEN 'a <100K' WHEN {CTX} < 200000 THEN 'b 100-200K' "
            f"WHEN {CTX} < 300000 THEN 'c 200-300K' ELSE 'd >=300K' END"),
    "day": "strftime(c.ts, '%Y-%m-%d')",
}
SORT_BY_KEY = ("ctx", "day")
Rates = Mapping[str, Sequence[float]]


def squash(text: str) -> str:
    return " ".join(text.split())


def routine_body(skill_md: str) -> str:
    """The SKILL.md body that run-routine.sh sends, whitespace squashed.

    Same rule as its awk: drop every line that is only '---', keep the lines
    after the second one.
    """
    fences, out = 0, []
    for line in skill_md.splitlines():
        if re.fullmatch(r"---\s*", line):
            fences += 1
            continue
        if fences >= 2:
            out.append(line)
    return squash("\n".join(out))


def routine_bodies(sched_dir: Path) -> dict[str, str]:
    return {p.parent.name: routine_body(p.read_text(errors="replace")) for p in sorted(sched_dir.glob("*/SKILL.md"))}


def _tie_label(names: list[str]) -> str:
    if len(names) == 1:
        return names[0]
    names = sorted(names)
    stem = os.path.commonprefix(names).rstrip("-_")
    return f"{stem}*" if len(stem) >= 3 else "|".join(names)


def match_routine(text: str, bodies: Mapping[str, str]) -> str:
    """Name the routine a run-routine.sh prompt came from.

    The name in the split line wins. Older prompts have no name, so the body
    with the longest common prefix wins. Routines with identical bodies cannot
    be told apart, so a tie gets the shared name stem with a '*'.
    """
    split = ROUTINE_SPLIT.search(text)
    if split and split.group(1):
        return split.group(1)
    body = squash(text[split.end():] if split else text)
    best, names = 0, []
    for name, ref in bodies.items():
        n = len(os.path.commonprefix([body, ref]))
        if n > best:
            best, names = n, [name]
        elif n == best and n:
            names.append(name)
    return _tie_label(names) if best >= MIN_ROUTINE_MATCH else "unmatched"


def classify(text: str | None, category: str | None, kind: str | None, bodies: Mapping[str, str]) -> str:
    """Source class of a session from its first prompt. First matching rule wins."""
    if not text:
        return "no prompt"
    t = text.lstrip()
    if t.startswith(MEMORY_MARK):
        return next((label for key, label in MEMORY_KINDS if key in t), "memory: other")
    if t.startswith(ROUTINE_MARK):
        return "routine: " + match_routine(t, bodies)
    for prefix, label in PREFIX_RULES:
        if t.startswith(prefix):
            return label
    if WATCHER_ANALYST.match(t):
        return "watcher analysts"
    if kind == "multi_turn":
        return "console: multi-turn chats"
    if category == "slash_command":
        return "console: slash-command chats"
    return "console: single-prompt chats"


def group_of(cls: str) -> str:
    if cls.startswith("console"):
        return "console"
    if cls.startswith("memory"):
        return "memory"
    if cls in ("no prompt", "unattributed"):
        return "other"
    return "headless"


def rate_for(model: str, rates: Rates) -> Sequence[float] | None:
    for key in sorted(rates, key=len, reverse=True):
        if model.startswith(key):
            return rates[key]
    return None


def _load_calls(con: duckdb.DuckDBPyConnection, start: datetime, end: datetime) -> None:
    con.execute("""
        CREATE OR REPLACE TEMP TABLE calls AS
        WITH d AS (
          SELECT * FROM api_calls WHERE ts >= ? AND ts < ? AND message_id IS NOT NULL
          QUALIFY row_number() OVER (PARTITION BY message_id, request_id ORDER BY ts, file_id) = 1)
        SELECT session_id, ts, regexp_replace(coalesce(model, ''), '\\[.*\\]$', '') AS m,
          coalesce(effort, '?') AS effort, coalesce(input_tokens, 0) AS inp, coalesce(output_tokens, 0) AS outp,
          coalesce(cache_read_tokens, 0) AS cr,
          CASE WHEN cache_write_5m IS NULL AND cache_write_1h IS NULL THEN coalesce(cache_write_tokens, 0)
               ELSE coalesce(cache_write_5m, 0) END AS w5,
          coalesce(cache_write_1h, 0) AS w1
        FROM d WHERE NOT coalesce(is_api_error, false)""", [start, end])


def _load_sources(con: duckdb.DuckDBPyConnection, bodies: Mapping[str, str]) -> None:
    rows = con.execute(f"""
        WITH mains AS (
          SELECT s.file_id, s.session_id, s.kind FROM sessions s
          WHERE NOT s.is_subagent AND s.session_id IN (SELECT DISTINCT session_id FROM calls)
          QUALIFY row_number() OVER (PARTITION BY s.session_id ORDER BY s.first_ts, s.file_id) = 1),
        fp AS (
          SELECT p.file_id, p.category, left(p.text, 20000) AS text FROM prompts p
          WHERE p.file_id IN (SELECT file_id FROM mains)
            AND p.category IN ({", ".join(f"'{c}'" for c in FIRST_PROMPT_CATEGORIES)})
          QUALIFY row_number() OVER (PARTITION BY p.file_id ORDER BY p.ts, p.uuid) = 1)
        SELECT m.session_id, m.kind, fp.category, fp.text FROM mains m LEFT JOIN fp USING (file_id)""").fetchall()
    con.execute("CREATE OR REPLACE TEMP TABLE src (session_id VARCHAR, cls VARCHAR, grp VARCHAR)")
    out = []
    for session_id, kind, category, text in rows:
        cls = classify(text, category, kind, bodies)
        out.append((session_id, cls, group_of(cls)))
    if out:
        con.executemany("INSERT INTO src VALUES (?, ?, ?)", out)


def _load_prices(con: duckdb.DuckDBPyConnection, rates: Rates) -> None:
    con.execute("CREATE OR REPLACE TEMP TABLE price (m VARCHAR, r_in DOUBLE, r_out DOUBLE, r_w5 DOUBLE, "
                "r_w1 DOUBLE, r_cr DOUBLE)")
    priced = []
    for (model,) in con.execute("SELECT DISTINCT m FROM calls").fetchall():
        r = rate_for(model, rates)
        if r is not None:
            priced.append((model, *r))
    if priced:
        con.executemany("INSERT INTO price VALUES (?, ?, ?, ?, ?, ?)", priced)


def cost(con: duckdb.DuckDBPyConnection, start: datetime, end: datetime, rates: Rates,
         bodies: Mapping[str, str], by: str = "source", source: str | None = None) -> dict:
    """Rows of tokens and USD for [start, end), grouped by `by`.

    `source` is a SQL LIKE pattern on the source class ('console%'), which
    keeps only the calls of matching sessions; the total then covers those.
    """
    if by not in DIM:
        raise ValueError(f"by must be one of {', '.join(BY)}")
    _load_calls(con, start, end)
    _load_sources(con, bodies)
    _load_prices(con, rates)
    keep = "?::VARCHAR IS NULL OR coalesce(s.cls, 'unattributed') LIKE ?"
    rows = con.execute(f"""
        SELECT {DIM[by]} AS key, count(DISTINCT c.session_id) AS runs, count(*) AS calls,
          sum(c.inp) AS input, sum(c.outp) AS output, sum(c.cr) AS cache_read,
          sum(c.w5) AS cache_write_5m, sum(c.w1) AS cache_write_1h,
          sum(c.inp * coalesce(p.r_in, 0)) / 1e6 AS usd_input,
          sum(c.outp * coalesce(p.r_out, 0)) / 1e6 AS usd_output,
          sum(c.w5 * coalesce(p.r_w5, 0) + c.w1 * coalesce(p.r_w1, 0)) / 1e6 AS usd_cache_write,
          sum(c.cr * coalesce(p.r_cr, 0)) / 1e6 AS usd_cache_read
        FROM calls c LEFT JOIN src s USING (session_id) LEFT JOIN price p USING (m)
        WHERE {keep}
        GROUP BY 1""", [source, source]).fetchall()
    cols = [d[0] for d in con.description]
    out = []
    for r in rows:
        row = dict(zip(cols, r, strict=True))
        for k in ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h"):
            row[k] = int(row[k] or 0)
        row["usd"] = row["usd_input"] + row["usd_output"] + row["usd_cache_write"] + row["usd_cache_read"]
        row["usd_per_run"] = row["usd"] / row["runs"] if row["runs"] else None
        writes = row["cache_write_5m"] + row["cache_write_1h"]
        row["write_1h_share"] = row["cache_write_1h"] / writes if writes else None
        out.append(row)
    total = sum(r["usd"] for r in out)
    for row in out:
        row["share"] = row["usd"] / total if total else None
    out.sort(key=(lambda r: r["key"]) if by in SORT_BY_KEY else (lambda r: -r["usd"]))
    runs = con.execute(f"SELECT count(DISTINCT c.session_id) FROM calls c LEFT JOIN src s USING (session_id) "
                       f"WHERE {keep}", [source, source]).fetchone()
    unpriced = dict(con.execute(
        f"SELECT c.m, count(*) FROM calls c LEFT JOIN src s USING (session_id) LEFT JOIN price p USING (m) "
        f"WHERE p.m IS NULL AND ({keep}) GROUP BY 1 ORDER BY 1", [source, source]).fetchall())
    return {
        "start": start.isoformat(), "end": end.isoformat(), "by": by, "source": source,
        "total": {"usd": total, "calls": sum(r["calls"] for r in out), "runs": runs[0] if runs else 0},
        "rows": out, "unpriced": unpriced,
    }


def render(res: dict) -> str:
    rows = res["rows"]
    width = max([len(str(r["key"])) for r in rows] + [len(res["by"]), 5])
    head = (f"{res['by']:<{width}} {'runs':>6} {'calls':>7} {'usd':>9} {'$/run':>7} {'share':>6} "
            f"{'write $':>8} {'1h':>4} {'read $':>8} {'out $':>8}")
    lines = [f"API-equivalent USD, {res['start'][:10]} to {res['end'][:10]}, by {res['by']}"
             + (f", source LIKE '{res['source']}'" if res["source"] else ""), head, "-" * len(head)]
    for r in rows:
        per_run = f"{r['usd_per_run']:7.2f}" if r["usd_per_run"] is not None else "      -"
        share = f"{100 * r['share']:5.1f}%" if r["share"] is not None else "     -"
        w1h = f"{100 * r['write_1h_share']:3.0f}%" if r["write_1h_share"] is not None else "   -"
        lines.append(f"{str(r['key']):<{width}} {r['runs']:6} {r['calls']:7} {r['usd']:9.2f} {per_run} {share} "
                     f"{r['usd_cache_write']:8.2f} {w1h} {r['usd_cache_read']:8.2f} {r['usd_output']:8.2f}")
    t = res["total"]
    lines.append("-" * len(head))
    lines.append(f"{'total':<{width}} {t['runs']:6} {t['calls']:7} {t['usd']:9.2f}")
    if res["unpriced"]:
        lines.append(f"unpriced models (counted at $0): {res['unpriced']}")
    return "\n".join(lines)
