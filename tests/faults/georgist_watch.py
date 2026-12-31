"""Planted faults for KC Georgist Watch and the Georgist events lane (bin/plant-faults).

    bin/plant-faults tests/faults/georgist_watch.py

Each fault is one wrong line in a part whose failure is silent: a hearing with the
wrong date, a record that leaves the queue with no answer, a cursor that moves before
the work is done, text of the owner that a pass writes over, a message that is lost or
goes out two times, a number in a note that no paper holds. When a line here no longer
matches its file, the tool says so and stops: write the fault again from the new code.
"""

PKG = "kc-civic/georgist"
CITY, BOARDS, WATCH, JUDGE = f"{PKG}/city.py", f"{PKG}/boards.py", f"{PKG}/watch.py", f"{PKG}/judge.py"
VAULT, DIGEST, WEEKLY, CLI = f"{PKG}/vault.py", f"{PKG}/digest.py", f"{PKG}/weekly.py", f"{PKG}/cli.py"
PAPERS, SPEAK, TIF = f"{PKG}/papers.py", f"{PKG}/speak.py", f"{PKG}/tif.py"
LANE = "local-events/bin/georgist-events"

TESTS = ["tests/test_georgist_watch.py", "tests/test_georgist_lane.py"]
COPY = ["pyproject.toml", PKG, "kc-civic/kccivic", "kc-civic/georgist-rubric.md", "security", LANE, "local-events/georgist-lane.json",
        "local-events/sync-to-vault.py", "tests/conftest.py", *TESTS]
FAULTS = [
    # --- the Council: dates and stages ---
    ("a date before the action counts as the next date", CITY,
     "        d = _day(int(m.group(3)), int(m.group(1)), int(m.group(2)))\n        if d and d >= acted:",
     "        d = _day(int(m.group(3)), int(m.group(1)), int(m.group(2)))\n        if d:"),
    ("a failed motion ends a file that went back on the docket", CITY,
     "        if OPENING.match(name):\n            return None\n", "        if OPENING.match(name):\n            continue\n"),
    ("the history wins over the agenda", CITY, "    if real:\n", "    if real and not rows:\n"),
    ("a file that the agenda only holds has a hearing that day", CITY, 'if a["hold"] is None), None)', 'if True), None)'),
    ("a hold note with an old date counts", CITY, "        if until and until > day:\n", "        if until:\n"),
    ("words of the ordinance count as a hold note", CITY, '            continue                                                # words of the ordinance and not a note\n', "            pass\n"),
    ("a first reading counts as a vote", CITY, '"first reading": "referral", ', ""),
    ("a file that the Council decides on its first day looks like a referral", CITY,
     'if i["file"] and (i["file"] not in rows or kind == "council vote"):', 'if i["file"] and i["file"] not in rows:'),
    ("a stored agenda of an older version stays", CITY, 'stamp = f"{FORMAT}|{ev', 'stamp = f"{ev'),
    ("a first reading gets a reminder", DIGEST, 'if not n or n["kind"] in vault.NO_ACTION or ', "if not n or "),
    ("a cancelled meeting gives a date", CITY, '        if ev["cancelled"]:\n            continue\n', ""),
    ("the cancelled status is not read", "kc-civic/kccivic/legistar.py", 'for k in ("EventAgendaStatusName", "EventLocation"', 'for k in ("EventLocation"'),
    ("the history gives the date of a cancelled meeting", CITY, '            out[key] = "cancelled"\n', "            pass\n"),
    ("the history gives a date that the published agenda does not list", CITY, '            out[key] = "not listed"\n', "            pass\n"),
    ("a lost date is told again on each day", WATCH, '            elif step["lost"] and (old or was != step["stage"]):\n', '            elif step["lost"]:\n'),
    ("a lost date counts as a small change", DIGEST, 'STRONG = {"off", ', "STRONG = {"),
    ("a reminder does not say that the agenda is not published", DIGEST, 'if n.get("source") == "history" else ""', 'if False else ""'),
    ("a vote with the flag Fail counts as passed", CITY,
     'return "failed" if name.startswith("failed") or end.get("MatterHistoryPassedFlagName") == "Fail" else "passed"',
     'return "failed" if name.startswith("failed") else "passed"'),
    # --- the sort and the reading ---
    ("a record that the model left out gets no second try", JUDGE, "    for _ in range(3):\n        todo =", "    for _ in range(1):\n        todo ="),
    ("a record that the model left out is not reported", JUDGE,
     "    missing = [k for k in want if k not in hits and k not in out]", "    missing: list[str] = []"),
    ("the sort sees the second part of the rubric", JUDGE,
     '    system = "\\n\\n".join([SORT_TASK, rubric(False), _frame("--preamble")])', '    system = "\\n\\n".join([SORT_TASK, rubric(True), _frame("--preamble")])'),
    ("a quote that no paper holds counts as checked", JUDGE, '"verified": bool(source)})', '"verified": True})'),
    ("a call runs without the guard flag", JUDGE, 'env.update(MIST_UNATTENDED="1", FORCE_PROMPT_CACHING_5M="1")', 'env.update(FORCE_PROMPT_CACHING_5M="1")'),
    ("the model can use a key that is not tracked", JUDGE,
     '"same_as": i["same_as"] if i["same_as"] in keys else ""}', '"same_as": i["same_as"]}'),
    ("the parts of a quote can come in any order", PAPERS, "            at = body.find(p, at)\n", "            at = body.find(p)\n"),
    ("a paper that the server refused one time is lost", PAPERS,
     """            why = f"not available ({getattr(e, 'code', '') or type(e).__name__})"\n""",
     """            why = f"not available ({getattr(e, 'code', '') or type(e).__name__})"\n            break\n"""),
    # --- one pass ---
    ("a record that was left out does not go in the queue", WATCH,
     '                    self.state["unsorted"][k] = self.state["unsorted"].get(k, 0) + 1\n', "                    pass\n"),
    ("a changed text gets no new reading", WATCH, "        if words and words != it.get(\"words\"):", "        if words and not it.get(\"words\"):"),
    ("a letter from a resident is opened as a paper", WATCH, "        rest = [a for a in links if a not in letters]", "        rest = list(links)"),
    ("the queue of board papers is empty after the first paper", WATCH,
     "            self.split(queue[0])\n            queue.pop(0)\n", "            self.split(queue[0])\n            queue.clear()\n"),
    ("a board item does not end when the Council gets it", WATCH,
     '            it.update(closed=True, silent=False, decided=self.day, stage=MOVED, next=None, result=f"The Council has it as {links}")\n', "            pass\n"),
    ("a comment page ends when the Council gets the file", WATCH, '        if it["source"] == "city engagement":\n', "        if False:\n"),
    ("a comment page that is over cannot hand over its position", WATCH,
     'or it.get("source") == "city engagement" and in_last(365)', 'or it.get("source") == "city engagement" and in_last(0)'),
    ("a stopped board item comes back under a new key", WATCH,
     'if (self.alive(it) or not it.get("track", True))\n', "if self.alive(it)\n"),
    ("a board paper takes the date away from a comment page", WATCH,
     'if it is not None and it["source"] in ("council", "city engagement"):', 'if it is not None and it["source"] == "council":'),
    ("a code change stays open when it is off the list", WATCH, "            self.off_the_page(named)\n", "            pass\n"),
    ("the owner's position stays behind on the board item", WATCH, '            to["my_position"] = it["my_position"]\n', "            pass\n"),
    ("a board item keeps the date of a meeting that is over", WATCH,
     '            if old and old["date"] < self.day:\n                it.update(next=None, stage="after a board meeting"',
     '            if old and old["date"] < "2000":\n                it.update(next=None, stage="after a board meeting"'),
    ("a cancelled board meeting keeps its date", WATCH, '            elif old and any(d["cancelled"] and d["date"] == old["date"] for d in days):\n', "            elif False:\n"),
    ("the meeting of a different board counts", BOARDS, 'if m and e["body"].startswith(f"{m[1]} Board")]', "if m]"),
    ("a memo that did not open gives no second reading", WATCH,
     '            if it.get("unopened") and it.get("tries", 0) < TRIES:', '            if it.get("unopened") and it.get("tries", 0) < 0:'),
    ("two projects of one agenda get one key", WATCH,
     'n = next(n for n in range(1, 1000) if f"{paper[\'id\']}-{n}" not in self.items)', "n = 1"),
    ("a planning case that went to the Council stays open", WATCH,
     '                it.update(closed=True, decided=self.day, stage=MOVED, next=None,\n', "                it.update(stage=MOVED, next=None,\n"),
    # --- the owner ---
    ("a pass writes over the text of the owner", VAULT,
     "        body = BLOCK.sub(lambda _: new, body, count=1)\n", '        body = f"{new}\\n{NOTES}\\n"\n'),
    ("a callout inside the block is lost", VAULT, "{with_callouts(block(it), callouts(body))}{END}", "{block(it)}{END}"),
    ("the owner's position goes away on the next pass", VAULT, "        if k in OWNED and k in front:\n            lines += front[k]\n        elif", "        if"),
    ("a missing folder drops each item", VAULT, "    if gone and len(gone) >= MANY and len(gone) * 3 > live:", "    if gone and len(gone) >= 10**6:"),
    ("a deleted note does not stop the item", VAULT, "        items[k].update(track=False, dropped=today)\n", "        pass\n"),
    ("a longer number counts as the file number", VAULT, r'NUMBER = re.compile(r"(?<![\w-])(?:', r'NUMBER = re.compile(r"(?:'),
    ("the testimony of the owner gets no link", VAULT, 'MEETINGS = ("Meeting Prep", "Testimony")', 'MEETINGS = ("Meeting Prep",)'),
    ("a comment period ends with no reminder", DIGEST, ' and n["kind"] not in INVITES or', " or"),
    ("the intro sends its reminders again the next day", CLI, '        p.state["reminded"] = marks', '        p.state["reminded"] = {}'),
    ("the weight of the owner goes away", VAULT,
     "    return (it.get(\"fixed\") or {}).get(field, it.get(field))", "    return it.get(field)"),
    # --- the message ---
    ("a reminder goes out on each run", DIGEST,
     '            sent[f"{it[\'key\']}|{n[\'date\']}|{s}"] = today.isoformat()\n', "            pass\n"),
    ("a hearing that is over gets a reminder", DIGEST, "        if left < 0:\n            continue\n", ""),
    ("the message is longer than Discord permits", DIGEST, "            if size + len(block) + 1 > LIMIT - 60:", "            if size < 0:"),
    ("a line shows two times", DIGEST, '        if mark in used or not it.get("track", True):', '        if not it.get("track", True):'),
    ("small news sends a message", DIGEST, "        if not loud(it, n[\"kind\"], today):", "        if False:"),
    ("news is lost when the message did not go out", CLI,
     '        say("the message did not go out, so the next run sends it again")\n', '        p.state["news"] = []\n'),
    # --- missed runs ---
    ("a second slot of the same evening works again", CLI, "    return not last or datetime.fromisoformat(last) < edge\n", "    return True\n"),
    ("a pass from the morning stops the evening pass", CLI, "    return not last or datetime.fromisoformat(last) < edge\n",
     "    return not last or datetime.fromisoformat(last).date() < now.date()\n"),
    ("the cursor starts at the end of the run", CLI,
     '    p.state["council_cursor"] = start.strftime("%Y-%m-%dT%H:%M:%S")\n    p.state["last_success"]',
     '    p.state["council_cursor"] = "2099-01-01T00:00:00"\n    p.state["last_success"]'),
    # --- the boards ---
    ("the meeting date comes from the wrong place in an agenda", BOARDS, "    m = DAY.search(text)\n    return _written_day(m.group(0)) if m else \"\"",
     "    m = [*DAY.finditer(text)]\n    return _written_day(m[-1].group(0)) if m else \"\""),
    ("a file that changed under its old address is skipped", BOARDS,
     "        if url in seen and (not tag or tag == seen[url]) or", "        if url in seen or"),
    ("minutes of old meetings come in", BOARDS, '"sources": {f"{body} minutes {day}": part}} for day, part in parts if day >= oldest]',
     '"sources": {f"{body} minutes {day}": part}} for day, part in parts]'),
    ("the feedback form counts as a change of the code page", BOARDS,
     'text = re.split(r"\\n[^\\n]*Feedback Form|\\nContact Us\\n", _page_text(pg))[0].strip()', "text = _page_text(pg).strip()"),
    ("a paper of the first source is lost when the second one fails", BOARDS,
     "    return found, faults\n\n\ndef _edc_feed", "    return [] if faults else found, faults\n\n\ndef _edc_feed"),
    # --- the comment site ---
    ("a phase that ends at midnight gets one day too many", SPEAK, "        end -= timedelta(minutes=1) ", "        end -= timedelta(minutes=0) "),
    # --- the weekly work ---
    ("a board item never ends by silence", WEEKLY, "SILENT_DAYS = 90", "SILENT_DAYS = 9000"),
    ("a web find with no quote on its page counts", WEEKLY, "        if not source:\n            refused += 1\n            continue\n", ""),
    # --- the events lane ---
    ("one dead group stops the lane", LANE,
     '            failed.append({"group": name, "why": str(e)[:160]})\n            continue\n', "            raise\n"),
    ("a UTC time is read as a local time", LANE, 'dt.timezone.utc if value.endswith("Z") else', "TZ if value.endswith(\"Z\") else"),
    ("a comment deadline shows as a meeting", CLI, 'n["kind"] not in ("open house", "comment deadline", "second reading"', 'n["kind"] not in ("open house", "second reading"'),
]
