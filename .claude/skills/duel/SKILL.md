---
name: duel
description: "Play Yu-Gi-Oh! against Alex in EDOPro, live, with MIST picking a deck from her roster and making every decision from this session; afterwards, review the game log to tune her decks and coach Alex. Use when Alex says 'duel me', 'let's duel', 'play yugioh', 'play against you', 'sit down at EDOPro', 'rematch', 'new duel', 'reconnect the bot', names a deck or format he wants to face, asks why the bot played something, asks which cards in a format do something ('any spells that stop searching in Edison'), or says 'review the game', 'coach me', 'how did I play', 'what should I have done', 'what was in my hand', 'tune your deck', 'how's your record'."
metadata:
  repo: "/Users/alexhedtke/Documents/duelbot (private GitHub remote; read its README first)"
  client: "/Applications/ProjectIgnis (EDOPro)"
  brain: "launchd com.exobrain.mist-duel-brain, http://127.0.0.1:8777, backend=live"
  coaching_note: "/Users/alexhedtke/Exobrain/Areas/Adventure & Creativity/Yu-Gi-Oh/Coaching.md"
---

# /duel

MIST is the opponent. Not a script that plays like her: **her**, reading the
whole board each decision and answering from this conversation. A C# WindBot
executor routes every game decision to a local brain server; the brain queues
them; `mist-duel-cli` shows them to you and sends your answer back. Nothing
decides on its own. The only automatic behaviour is a heuristic fallback if a
decision sits unanswered for 240 s, and the log says so when it happens.

Two modes. **Play** (steps 0-5) when Alex wants a game. **Review** (the last
section) when he wants to go over one, or you want to tune a deck.

All commands below are in `~/Documents/duelbot/bin/`. Use `B=~/Documents/duelbot/bin`.

## 0. Pick a deck

**If a room is already hosted, read its format first and pick from that format.**
The host drops a deck that is illegal under the room's Forbidden list, with no
error to either side (2026-11-29: Tengu Plant into the Edison room left from the
game before). `mist-duel-room` reads the host's settings through EDOPro's LAN
discovery, with no join and no sound (it joins as `MIST (probe)`, with an audible
chime, only if discovery gets no answer):

```
$B/mist-duel-room                        # format, mode, time limit of the room on 7911
$B/mist-duel-roster pick --format "$($B/mist-duel-room --format-only)"
```

A room that runs an older build of a list (EDOPro reads lists only at startup,
so a rebuild mid-session leaves the old hash) still resolves by name from
`lflist-hashes.json`, with a WARN. Do not debug that hash by hand. Tell Alex to
restart EDOPro between sessions; preflight's `EDOPro lists current` line says
when it is due.

Preflight prints the same as its `room format` line, with the legal decks. If
Alex asked for a deck or format that the room does not match, tell him to
rehost; do not swap formats on him. If no room is up yet, pick normally and
`mist-duel` checks the room when it appears (step 3).

```
$B/mist-duel-roster pick                 # a deck from the default format, not the last one played
$B/mist-duel-roster pick --format "2005.4 GOAT"
$B/mist-duel-roster pick --format "2010.03 TCG Edison"
$B/mist-duel-roster pick --style aggro
$B/mist-duel-roster list                 # everything on the roster
```

The first output line is the deck code (`MISTTENGU`, `MISTGB`, ...); the second
says which Forbidden list Alex must host with. **You choose.** Honor a request
if Alex names a deck or a style ("play something aggressive", "Zombies again"),
otherwise let `pick` vary it; the point of a roster is that he doesn't know
what's coming. Then read the plan before sitting down:

```
$B/mist-duel-roster notes <CODE>
```

That prints the deck's engine, its key lines, and its watch-outs. Play the
plan, not just the card text. If he asks what you're playing, tell him; if he
doesn't, it's fine to let the first turn answer.

Adding a deck is a decklist in `decks/<CODE>.txt`, an entry in
`decks/roster.json`, a five-line `[Deck]` subclass in `src/`, then the `mcs`
line in the README and `mist-install`. `build_decks.py` refuses anything off
the named list or over its limit, by card name.

## 1. Preflight (every time, first thing)

```
$B/mist-duel-preflight
```

Every line must be `OK` except the last three (`EDOPro running`, `room hosted`,
`bot connected` may be `WARN` before Alex has hosted). A `FAIL` means **fix
before playing**, because every executor hook is fail-open: a dead brain or a
stale DLL does not error, it hands the duel to stock WindBot and nothing in the
client tells you. The fixes:

- brain unreachable or `backend` not `live`: `launchctl kickstart -k gui/$(id -u)/com.exobrain.mist-duel-brain`, re-run preflight.
- executor size mismatch, bots missing, decks missing: `$B/mist-install` (idempotent; an EDOPro update wipes `bots.json` and the dialogs).
- EDOPro not running: `open -a /Applications/ProjectIgnis/EDOPro.app`. **Never** run `EDOPro-bin --help`; it ignores flags and just boots the GUI.

## 2. Tell Alex how to host (he does this, not you)

Give him exactly this, every time; the time limit is the one people forget:

1. Load his deck in the deck editor. His two for the pre-Xyz format are
   `Zombie World (2011.03 Pre-Xyz)` and `Gravekeepers (2011.03 Pre-Xyz)`. There
   are similarly named older decks; the parenthetical matters. For Edison he
   builds one in the editor with `2010.03 TCG Edison` selected; the cards that
   play with 2010 text show up there as `(Pre-Errata)`.
2. Multiplayer, Host. **Forbidden list: the one `pick` printed** (for the
   default roster that is `2011.03 TCG Pre-Xyz`). **Time limit: 0.** A
   considered answer from you takes 10-30 s and a whole turn a minute or two; a
   3-minute clock will time you out mid-turn, and it timed *him* out once while
   he stepped away. **Allowed cards: Any** whenever `pick` says so (Edison and
   GOAT point at pre-errata prints that EDOPro scopes as unofficial; under
   OCG/TCG the host rejects the deck, his and yours).
3. Port 7911, no password. Master Rule doesn't affect legality, but on the old
   shared-field-zone rule **activating a Field Spell destroys the opponent's**.
   Say so if either deck runs one.

He should **not** pick MIST from the WindBot Ignite dropdown for this. That path
has EDOPro spawn the bot itself; you're joining as a network client instead.

## 3. Join, and arm it before he's done clicking

```
$B/mist-duel-wake --deck <CODE>          # run_in_background: true, timeout: 7200000
```

**The session wakes only when a background command exits.** `mist-duel-wake`
exits at MIST's first pending decision and prints it, so its exit notification
is the signal to play. It joins when no bot is seated and a room is up (and
waits for a room when none is), reuses a seated bot, and starts the bot in its
own session, so a harness timeout or a session restart does not disconnect it.
Exit 3 means the timeout passed with no decision: start it again. Bot output
goes to `logs/windbot.log`. `--deck` applies only to a fresh join; omit it for
`auto`.

Do not arm `$B/mist-duel --wait` alone in the background. It stays attached
while the bot is seated, so it does not exit when a duel starts, and nothing
wakes you. That caused the "you aren't starting" failures on 2026-12-08 and
2026-12-10 (the game 3 opener sat 55 s of the 240 s clock).

`mist-duel` (which the wake script calls) reads the room's Forbidden list before
it joins and exits 6 when the deck is a different format. `--deck auto` picks a
legal roster deck for whatever room appears; use it when Alex did not ask for a
deck.

**Always pass `timeout: 7200000` on the background call.** History: before the
detached join, the harness killed the join at its 30-minute default, and MIST
forfeited by disconnect at turn 5 of a won position (2026-11-27).

If the bot is stuck in the lobby after a surrender and does not re-ready, run
`$B/mist-duel --rejoin --deck <CODE>`, but first confirm with Alex that the duel
is not actually running, because dropping a connected bot mid-duel forfeits.

## 4. The play loop (this is the skill)

```
$B/mist-duel-cli next --wait 110        # Bash timeout 130000
```

blocks until a decision arrives and renders the whole board: both fields and
graveyards, banished piles, hand, LP, phase, whose turn, the chain so far, and
every option with its card text. Then:

```
$B/mist-duel-cli answer <id> <index>    # or several indices for multi-select
```

Chain the two in one call so each step costs one tool use:
`$B/mist-duel-cli answer <id> <i> && $B/mist-duel-cli next --wait 110`.

Cadence rules, learned the hard way:

- **On your own turn use `--wait 110`** (Bash timeout `130000`). Each action
  produces the next prompt within a second.
- **When you end your turn use `--wait 60 --auto-pass`** (Bash timeout
  `90000`), and poll again when it expires. Alex's turn can take minutes, but
  a message he types reaches you only when the running tool call returns.
  With a 580 s poll his chat messages sat unanswered for up to 10 minutes
  until he cancelled the call (2026-12-05). A 60 s cap keeps your answer to
  him under about a minute. Never use a foreground wait longer than 90 s.
- **A message from Alex comes before the poll.** When one arrives with a tool
  result, answer it in the chat first, then continue to poll.
- `next` exits 3 with "no decision pending" when the wait expires. That's not
  an error. On his turn it just means he's still thinking; poll again. On *your*
  turn it's suspicious: run `mist-duel-cli log 5` and check `by=` on the last
  lines. `fallback-timeout` means you were too slow and the heuristic answered.
- **The 240 s clock only runs while a decision is pending for you.** Nothing
  pending, no clock. So a short poll that expires on his turn costs nothing.
- A single decision's reasoning belongs in your head, not in a paragraph to
  Alex. Say one line about the play if it's interesting, then send. He's
  waiting.

What the prompt kinds mean:

| kind | what it is | answer |
|---|---|---|
| `menu` (Main 1/2) | the **entire** menu: every activate / summon / set / reposition, plus Battle Phase / End turn | one index |
| `menu` (Battle) | activations available in battle, `Proceed to attack declarations`, Main 2, End | one index |
| `battle` | every attacker x target pair, direct attacks, Main 2, End | one index |
| `menu` on **opponent's** turn | a chain window: your triggerable traps plus `Do not respond` | one index |
| `select_card` | targets, tributes, discards, searches; the `prompt:` line says which | `min`..`max` indices |
| `effect_yn` / `yes_no` | an optional effect, shown with the card text | `1` yes, `0` no |
| `select_position` / `select_option` | position on summon; multi-effect choice | one index |
| `go_first` | coin toss won | `1` first, `0` second |

Things the board render makes easy to get wrong anyway:

- **Read the `ATTACK` line in any Battle Phase window.** It names the attacker
  and its target (or `directly`); `(finished)` means that attack is over. Pick a
  boost or a battle trap by it, not by a guess.
- **Never chain `answer <id> 0` blind in a Battle Phase.** In the battle `menu`,
  option 0 can be a set Icarus Attack or a quick effect, not "Proceed to attack
  declarations". Read the options first. This fired an Icarus that killed MIST's
  own monster on 2026-11-29.
- **Against an Assault Mode dragon (Edison), every activation can be negated
  and the card destroyed.** It tributes itself to do it and returns in the End
  Phase. Feed it a cheap activation first, then do the real play or attack in
  the gap. Optional triggers on a key monster (Armor Master's Wedge Counter)
  are a liability: decline them. Battle and passive effects do not trigger it.

- **Check `MY s/t` for `{FIELD}` before activating a Field Spell.** A second copy
  destroys your own. This was MIST's first-ever misplay and the reason the
  executor now shows the whole menu instead of one card at a time.
- **Don't Warning your own summon.** The game offers you your own set traps in
  your own chain windows. `Do not respond`.
- **Trap thresholds are literal.** Bottomless needs 1500+ ATK *as summoned*,
  boosts included.
- **Gorz is off while the opponent controls any card**, including his own
  field spell. Lethal math ignores it then.
- **Attack order matters when a Mirror Force might be set:** lead with the
  monster whose death pays you.
- Under the shared-field-zone rule, your field spell dying to his drops every
  boost on your board at once. Recheck ATK before attacking.

## 5. When the game ends

**The brain records the result itself.** Its replay watcher reads EDOPro's
`_LastReplay.yrpX` every 2 s. When the engine's WIN message appears (LP to 0,
surrender, deck-out), the brain writes a `result` entry with `by: engine`,
copies the replay next to the duel log, and closes that log so the next duel
gets its own. If a new replay replaces the old one with no WIN message (a
disconnect), it records `unknown` and still archives the replay. Then add the
story from your point of view:

```
$B/mist-duel-cli result win|loss|draw --note "surrendered at 2800 facing lethal"
```

Use the manual command also when the log has no engine result. EDOPro
overwrites `_LastReplay.yrpX` every duel, and that file is the only
full-information record of the one just played.

Cards that the engine shows you from his hand (Trap Dustshoot, a reveal) render
as `Name (revealed)` in his hand. The executor sends each card's location, and
the CLI reads the confirm message from the live replay. Counters come from the same
place and show on the card: `Magical Citadel of Endymion (faceup) {FIELD} {13 Spell
Counter}`. If the board prints `(no live replay for this duel ...)`, both are missing;
do not read that as zero counters.

**The bot stays seated after a duel, and the next duel can start at once.**
A foreground poll stops when your turn ends, so it cannot see a rematch that
Alex starts after your end-of-game message. Before you write that message,
arm the same command as step 3:

```
$B/mist-duel-wake                       # run_in_background: true, timeout: 7200000
```

It covers a rematch in the same room and a new room after he closes this one.
When the next duel gives MIST a decision, it exits, and its exit starts a new
turn for you. Answer that decision at once, then go back to the play loop. If
it exits 3 with no decision, arm it again unless Alex said he is done. Keep
exactly one armed whenever no foreground poll is running. On 2026-12-08 MIST
wrote the end-of-game message with no watch twice, and on 2026-12-10 MIST armed
only the join, which never exits at a duel start.

Earlier rule, still true: after you record the result, poll again before the
message. Keep a watch running until Alex says he is done. On 2026-12-03 MIST stopped polling after a win. Alex started
a rematch, the 240 s fallback made MIST's first play, and the replay of that
game was overwritten before it could be archived. Also, `next` shows only the
board. A drop in the deck count, a hand reset to 5, or LP back at 8000 means
a new duel started: record the result of the previous duel with `--log` before
you continue.

Then offer a review. Don't force it; he may just want another game. If he does
want one, or you noticed something in your own play, that's the next section.

## Card questions

Trigger: "is there a card that...", "any spells that stop X", "what does Y do
in Edison", or a ruling that decides a play. Answer from the format's own pool,
never from memory. A card you remember can be off the list (Glow-Up Bulb and
Spore are not in the Edison pool) or Forbidden there (Monster Reborn).

```
$B/mist-cards -f "2010.03 TCG Edison" -t spell "cannot Special Summon"   # every pattern must match
$B/mist-cards -f "2010.03 TCG Edison" -n "^Necrovalley"                   # by name
$B/mist-cards -f "2005.4 GOAT" -t trap -x "the turn you activate" "negate"
```

A whitelist format prints the text of the print that the list points at, so a
`(Pre-Errata)` card reads the way that era played it. Modern wording varies
(Rai-Oh says "Cards cannot be added from either player's Main Deck"), so search
with two or three phrasings before you say that no card does something. When
one interaction decides the answer, read the card's script under
`/Applications/ProjectIgnis/script/` (pre-errata prints are in `script/pre-errata/`).

## Review mode

Trigger: "review the game", "coach me", "how did I play", "what should I have
done", "tune your deck", "how's your record", or your own itch after a game.

```
$B/mist-duel-review digest            # the last duel, turn by turn (or a log name)
$B/mist-duel-review list              # every logged duel: deck, turns, result
$B/mist-duel-review stats             # per-deck record, fallback rate
$B/mist-duel-replay hands             # both hands and set cards at every turn, from the replay
$B/mist-duel-replay events            # the whole game as the engine saw it
$B/mist-coach                         # archives the client replay, then the digest
```

Two records exist, and they differ in what they can know:

- **The decision log** is your seat. Alex's hand is a count, his face-downs
  are blanks, and anything he did between two of your decisions shows up as a
  diff ("his Zombie Master appeared") attributed to the moment you next
  looked. Reason from those observations; say "looks like" for inferences.
- **The replay** is the referee's. Alex's EDOPro is the host, it runs the
  engine, and the replay it writes is the engine's own message stream before
  any masking: both hands, every set card, every draw, in order. When it is
  archived, the digest prints `ALEX HAND (replay)` and his set cards under
  each turn header, and `mist-duel-replay hands` gives the same at every
  phase. Then you know what he held, and the coaching can say so.

The digest's `full information:` line tells you which situation you are in.
With a replay, judge the play he actually had available. Without one, do not
invent a narrative for what you couldn't see. Either way, read the whole thing
before writing a word; the review is a judgment call, so it happens here, in
this session, not in a side call.

**Reviewing your own deck** (the part that makes the roster get better):

1. Separate the three failure kinds, because they have different fixes.
   *Information gap* (something you needed wasn't in the prompt): fix
   `Snapshot()` in `src/MistExecutor.cs`, recompile, `mist-install`.
   *Judgment* (it was on screen and you misread it): that's yours; note it in
   the roster's `watch` if it will recur. *Deck* (the right play didn't exist
   in the list): that's the decklist.
2. Ask the deck questions the game actually posed. Which cards were dead in
   hand and why. Which out you needed and didn't have, and how many copies
   would have found it (the hypergeometric numbers are cheap; run them). Which
   trap you set and never wanted to fire. Whether the plan in `notes` matched
   how the game went.
3. Change one thing at a time and write down why: edit `decks/<CODE>.txt`, then
   `build_decks.py <CODE>` (it will refuse an illegal list), then
   `mist-install`, then a dated entry at the top of `decks/JOURNAL.md` with the
   deck, the game, the change, and the reason. Update the roster `plan` or
   `watch` if the *approach* changed, not just the list. `stats` is the
   scoreboard for whether the change held up.
4. Never rewrite a deck off one game. One game is one hand. Three games with
   the same problem is a deck problem.

**Coaching Alex** (the part he asked for):

Write to him the way a good practice partner talks, and put it in
`Areas/Adventure & Creativity/Yu-Gi-Oh/Coaching.md` in the vault (create it if
missing; dated entries, newest first) so it accumulates. The shape:

1. How the game went in three or four sentences, tracking the life totals.
2. The two or three moments where his play cost the most: the turn, what the
   board looked like, what he did, what you'd have done, and *why in terms of
   this game*. Concrete beats general. "Zombie Master into two set cards after
   my MST had already shown I was holding removal" beats "play around traps".
3. Before judging a key turn, **ask what he was thinking**, and if there is no
   replay, what he was holding. With the replay you already know the hand, so
   the question becomes the useful one: what did he see, what was he playing
   around, what did he think you had. A play that looks wrong from the board
   is sometimes right for his read, and the coaching is about the read.
4. One thing he did well, only if it's real.
5. The single habit for next game. One. He'll remember one.

Things to look for in his side of the digest: turns he passed with cards in
hand; summons into a backrow you'd already shown; resource spends that put him
in lethal range (the Solemn Warning at 4800 that left him at 2800 into a board
that swung for 3100); field spell timing on the shared-zone rule; attacking or
not attacking into face-downs; what he searched and whether the search made
sense under the lock you had up. And the things he did right that he might
not know were right.

No em dashes. No flattery. He wants to get better.
