"""Planted faults for the add and drop pairing of the season review (bin/plant-faults).

    bin/plant-faults tests/faults/season_retro.py

Each fault is one wrong line in the code behind tests/test_season_retro.py:
the read of ESPN's transaction rows (swaps), the match of an add to its own
row, the stay on the roster that an add starts, the first week an add can
score, and the summary counts. The first version of the script paired by
time and passed no test, because it had none. When a line here no longer
matches its file, the tool says so and stops: write the fault again from the
new code.
"""

RETRO = 'fantasy/research/season_retro.py'

TESTS = ['tests/test_season_retro.py']
COPY = ['pyproject.toml', 'fantasy/espncli', 'fantasy/ffmodel', RETRO, 'tests/conftest.py', 'tests/test_season_retro.py']
FAULTS = [
    # --- swaps: ESPN's own rows ---
    ('a failed claim counts as a swap',
     RETRO,
     'if x.get("status") != "EXECUTED" or x.get("type") not in ("WAIVER", "FREEAGENT") or x.get("id") in seen:',
     'if x.get("type") not in ("WAIVER", "FREEAGENT") or x.get("id") in seen:'),
    ('a row that two periods return counts two times',
     RETRO,
     'x.get("type") not in ("WAIVER", "FREEAGENT") or x.get("id") in seen:',
     'x.get("type") not in ("WAIVER", "FREEAGENT"):'),
    ('a waiver row is dated when it was filed',
     RETRO,
     '"at": x.get("processDate") or x.get("proposedDate"), "add": add,',
     '"at": x.get("proposedDate"), "add": add,'),
    # --- the match of an add to its row ---
    ('an add takes the nearest row of any player',
     RETRO,
     'for i, s in enumerate(ours) if s["add"] == pid and i not in used),',
     'for i, s in enumerate(ours) if i not in used),'),
    ('another team\'s row pairs with our add',
     RETRO,
     '    ours = [s for s in raw["swaps"] if s["team"] == me]\n',
     '    ours = list(raw["swaps"])\n'),
    ('an add with no row takes one that is hours away',
     RETRO,
     '        if gap <= PAIR_WINDOW_MS:\n',
     '        if i >= 0:\n'),
    ('an add with no row is not counted',
     RETRO,
     '            unpaired += 1\n',
     '            unpaired += 0\n'),
    # --- the stay ---
    ('a stay does not end at our next drop of the player',
     RETRO,
     'range(int(e["week"] or 1), int(gone["week"] or 1) if gone else last + 1)',
     'range(int(e["week"] or 1), last + 1)'),
    ('a stay ends at a drop that came before the add',
     RETRO,
     'if q["player_id"] == pid and (q["at"] or 0) > at), None)',
     'if q["player_id"] == pid), None)'),
    ('bench points count as started',
     RETRO,
     '                                          if w in counted and on[w][pid]["slotId"] not in (BENCH, IR)), 1),',
     '                                          if w in counted), 1),'),
    # --- the first week an add can score ---
    ('a Sunday morning add waits a week',
     RETRO,
     'late = at.weekday() == 0 or (at.weekday() == 6 and at.hour >= 12)',
     'late = at.weekday() in (0, 6)'),
    ('a Monday add counts for the week that is over',
     RETRO,
     'late = at.weekday() == 0 or (at.weekday() == 6 and at.hour >= 12)',
     'late = at.weekday() == 6 and at.hour >= 12'),
    # --- the summary ---
    ('a tie counts as a win for the add',
     RETRO,
     '            row[0] += a["add_after"] > a["drop_after"]\n',
     '            row[0] += a["add_after"] >= a["drop_after"]\n'),
    ('an add with no drop enters the comparison',
     RETRO,
     '        if a["drop_after"] is None:\n            continue\n',
     '        if a["drop_after"] is None:\n            a = {**a, "drop_after": 0.0}\n'),
    ('two stays of one player count as two players',
     RETRO,
     '"players": len({a["id"] for a in adds}),',
     '"players": len(adds),'),
]
