# westmarches

Tools for a West Marches campaign with one shared world and several volunteer GMs. Players sign up for each session.

## wm-econ-sim

`bin/wm-econ-sim` simulates one year of open-table play. It compares leveling and reward schemes before a campaign commits to one.

Each simulated week, players with different attendance habits want seats, and a small number of GMs hold sessions. Seats go first to the player with the oldest last session. A session needs 3 players to start and holds 6. Characters can die. Some players go away and new players come. For each scheme, the simulator records:

- the level range of active characters at weeks 13, 26 and 52 (10th, 50th and 90th percentile)
- the median level of each attendance class
- the share of seat wishes that got no seat (regular, semi-regular, occasional, newcomer)
- the gold that a character earned before it reached level 5 and level 11
- sessions held, sessions cancelled, deaths, and deaths that ended with raise dead

### Use it

```sh
westmarches/bin/wm-econ-sim --reps 200 --schemes time-xp+catchup,keystone-hybrid --bands 6,99
```

| Flag | Default | Effect |
| --- | --- | --- |
| `--reps` | 200 | Simulated years for each configuration. |
| `--seed` | 1 | First seed. The same seed gives the same table. |
| `--players` | 24 | Number of players in the pool. |
| `--gms` | 4 | GMs on the team. Each GM holds a session in a given week with a chance of 0.75. |
| `--p-death` | 0.04 | Chance that a character dies in a session. |
| `--p-recover` | 1.0 | Chance that the party brings the body back, so a raise is possible. |
| `--replace` | half | Level of a replacement character: `half`, `minus2`, `floor` (season cap minus 4) or `one`. |
| `--schemes` | all | Comma-separated schemes, from the schemes below. |
| `--bands` | 3,4,99 | Largest level difference permitted at one table. 99 means no band. |
| `--caps` | 0:20 | Season level caps as week:cap pairs, for example `0:5,13:7,26:9,39:11`. |
| `--newcomer-start` | one | `one` starts new players at level 1. `floor` starts them at the season cap minus 4. |

### Schemes

- `per-session`: one level for each session played (the Adventurers League v14 rule).
- `time-xp`: XP and gold for each 30 minutes of play, from the westmarches.games 5e table, at the tier of the party's median level.
- `expeditions`: a fixed number of sessions for each level (1, 2, 2, 3, 3, 3, 4 and up), 41 sessions to level 13.
- `gm-xp`: the GM gives half of a DMG adventuring day of XP, times a generosity number for each GM. This models a table with no shared reward rule.
- `+catchup`: double progress for a character that is two or more levels below the median active level.
- `keystone-hybrid`: `expeditions` with catch-up, and a 35% chance of half a session of more credit for a discovery.

### Sources for the fixed numbers

- PHB p.15 XP thresholds and DMG p.84 adventuring-day XP, from the 5etools 2014 data.
- The 30-minute reward table at westmarches.games/guide/dnd-5e-west-marches.
- Raise dead from an NPC priest, 1,000 gp, from the Adventurers League DM's Guide v14.

All other numbers are assumptions. Each has a flag or a constant at the top of `wm_econ_sim.py`: the attendance classes, a churn of 1 player in 78 each week, a 3.5-hour session, and the seat rules.

### Limits

- The model has no combat math. Death is a fixed chance for each character in each session.
- Gold has no sinks other than raise dead. The gold columns show what a scheme pays, not what characters keep.
- A regular player can want a second session in a week. The miss rate for regulars includes those second wishes.
- GMs never play, and a player never changes attendance class.
