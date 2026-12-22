# DBZ Budokai 3 — Archipelago

An [Archipelago](https://archipelago.gg) randomizer for **Dragon Ball Z: Budokai 3** (PS2) via **PCSX2**.

Dragon Universe fights, the Skill Shop, character unlocks, and skill capsules become Archipelago checks and items.

> Alpha — back up your saves.

## Requirements
- [Archipelago](https://github.com/ArchipelagoMW/Archipelago/releases)
- PCSX2 with **PINE** enabled
- DBZ Budokai 3: Greatest Hits (CRC `c97ef0a4`) or Black Label (CRC `2a4b60eb`)

## Setup
1. Drop `budokai3.apworld` into Archipelago's `custom_worlds/`.
2. Enable PINE in PCSX2 and load Budokai 3.
3. Create a player YAML for Dragon Ball Z Budokai 3 (see options below), put it in `Players/`, and generate.
4. Launch the **Budokai 3 Client**, connect to your server. It auto-detects the game.
5. Play — win DU fights and buy shop capsules to send checks.

Install steps are also in the English setup guide (`docs/setup_en.md`).

## Options
Defaults below match `Options.py`.

| Option | Default | Description |
|---|---|---|
| `goal` | `dark_star_dragon_balls` | How to win. `du_completions`: complete `required_du_completions` Dragon Universe campaigns. `dark_star_dragon_balls`: collect `dark_star_balls_required` Dark Star Dragon Balls. `both`: satisfy both conditions |
| `starting_character` | `random` | Dragon Universe character unlocked at the start: `random`, `goku`, `kid_gohan`, `teen_gohan`, `adult_gohan`, `vegeta`, `krillin`, `piccolo`, `tien`, `yamcha`, `uub`, or `broly`. That character's DU unlock is precollected |
| `dark_star_balls_required` | 7 | Dark Star Dragon Balls needed to win for `dark_star_dragon_balls` and `both` (1–7) |
| `dark_star_balls_total` | 7 | Dark Star Dragon Balls placed in the pool (1–7). Generation raises this to at least `dark_star_balls_required` |
| `randomize_fights` | true | Master toggle for DU fight randomization |
| `randomize_player1` | false | Randomize your character (P1) |
| `randomize_player2` | true | Randomize the opponent (P2) |
| `randomize_stages` | true | Randomize battle stages |
| `randomize_music` | false | Randomize battle music (tracks 0–22). Cosmetic only |
| `randomize_transformations` | false | Give randomized fighters a random starting transformation/form each fight |
| `shop_slots` | 30 | Skill Shop checks (0–50); shows 10 at a time, more via Shop Restock |
| `drain_trap` | false | Include HP Drain traps |
| `start_with_dragon_radar` | true | Start every Dragon Universe with the Dragon Radar already obtained |
| `required_du_completions` | 1 | DU campaigns needed to win when the goal uses completions (1–11) |
| `dragon_arena_fights` | 10 | Dragon Arena fights as checks (0–380). 0 disables the arena. Ignored when `arenasanity` is on. The arena shows 10 at a time; Dragon Arena Rank Up items reveal more |
| `arenasanity` | false | Add all 380 Dragon Arena fights as checks. Overrides `dragon_arena_fights` |
| `dragonsanity` | all | `all`: every Dragon Ball picked up (77) and each character's Shenron wish (11) is a check. `wishes`: only the wishes; a pickup just gives the ball. `off`: neither |
| `map_helper` | true | Show every interaction on the Dragon Universe map and move between chapters / sagas with markers (see below). Adds 28 fights as checks |
| `map_free_travel` | false | With `map_helper`: off = the next-chapter / next-saga marker only appears once you beat the fight that opens it. On = always there, so story fights can be skipped |
| `map_item_labels` | true | With `map_helper`: hovering over a map point shows the Archipelago item waiting there and who it is for (plum = progression, blue = useful, cyan = filler, salmon = trap), and what each marker does |
| `shop_item_labels` | true | The Skill Shop's list shows the Archipelago item each capsule sends and who it is for, coloured like the map labels |
| `saga_locks` | true | Frieza, Cell and Buu sagas need a `Saga Unlock` item to move on to (needs `map_helper`; off whenever it is off). The saga a character's story starts in stays open |
| `fighter_unlocks` | true | The 27 fighters without a Dragon Universe (Frieza, Cell, Trunks...) are `Fighter` items; locked in every mode until found |
| `extra_skills` | true | Every other skill capsule (187: the other fighters' skills and Breakthroughs, fusion forms, the remaining DU character skills) becomes an item, as far as there is room |
| `interactsanity` | both | Visiting map points sends checks: `off`, `items` (204 pickups), `talks` (312 talk scenes) or `both` (needs `map_helper`; off whenever it is off) |
| `death_link` | false | Losing a Dragon Universe battle or arena fight sends a death to other DeathLink players. A received death drains your fighter's health so the opponent finishes the current fight; if you are not in a fight, it applies to the next one |

## Map helper
With `map_helper` on, the Dragon Universe map shows everything the current chapter has to offer, each with an overworld marker and a coloured dot on the overview map:

| Dot | Meaning |
|---|---|
| Red | a fight (or a talk scene that runs straight into one) |
| Green | a talk scene |
| Blue | a battle spot |
| Yellow / orange | an item / a Dragon Ball |
| Purple / pink | next / previous chapter |
| White / grey | next / previous saga |

- A saga is split into **chapters**: what the game places between two story fights. Winning a story fight opens the next chapter; the purple and pink markers move between the chapters you have opened.
- Winning a saga's last fight no longer leaves the saga. Take the **white** marker on the last chapter when you are done with it; the **grey** marker on the first chapter goes back.
- Winning the story's last fight no longer ends the Dragon Universe either: a **white** marker appears that plays the ending when you want to finish.
- Requirements from a second playthrough are removed, so every route's fights are on the map.
- `/map` in the client shows its state; `/map off` and `/map on` switch it for the session.
- Works on Greatest Hits (CRC `c97ef0a4`) and Black Label (CRC `2a4b60eb`). Black Label has no Cooler-route Frieza fight for Goku; that check is sent together with `Goku DU - Frieza Saga - Ch.3 - Frieza Final Form`.

## Checks
- **DU fights (100, or 128 with `map_helper`)** — win a fight = a check (Goku, Vegeta, Piccolo, Krillin, Tien, Broly, the Gohans, Uub, Yamcha)
- **Skill Shop (0–50)** — buy a capsule = a check; capsules are just triggers (not kept)
- **DU completions** — finish a campaign
- **Dragon Arena fights** — the first `dragon_arena_fights` fights (default 10), or all 380 with `arenasanity`. Needs the Dragon Arena Ticket; fights past the first 10 also need Dragon Arena Rank Up
- **Wishes (11)**, and with `dragonsanity: all` every **Dragon Ball** picked up (77)
- **Map interactions (0–516)** — with `interactsanity`: every item pickup and/or talk scene on the Dragon Universe map

## Items
- **Character unlocks (11)** — start with the character from `starting_character` (`random` by default), unlock the rest
- **Skills (57)** — Super Saiyan forms, Kamehameha, Final Flash, Fusions/Potara, Breakthroughs, etc. Gated: only obtainable via AP
- **Fighters (27)** — with `fighter_unlocks`: everyone who has no Dragon Universe of their own
- **Extra skills (up to 187)** — with `extra_skills`: every other skill capsule, placed where filler would go
- **Shop Restock** — reveals more shop capsules
- **Dragon Arena Ticket** and **Dragon Arena Rank Up** — when Dragon Arena fights are in the seed
- **Saga Unlocks (3)** — with `saga_locks`: Frieza, Cell and Buu Saga Unlock
- **Dark Star Dragon Ball** — placed `dark_star_balls_total` times when `goal` is `dark_star_dragon_balls` or `both`
- **Zenie** and **Experience** bundles (filler), **HP Drain Trap** (optional). Experience goes to the Dragon Universe character you are playing when it arrives (or the next one you play); the level-ups come with the next fight you win

## Victory
The win condition follows `goal`:
- `dark_star_dragon_balls` (default): collect `dark_star_balls_required` Dark Star Dragon Balls (7 by default)
- `du_completions`: complete `required_du_completions` Dragon Universe campaigns (1 by default)
- `both`: satisfy both of those conditions

## Known limitations
- Some unlocks need one normal in-game save to persist into menus

## Troubleshooting
- *Client can't find game* → check PCSX2 is running Budokai 3 (CRC `c97ef0a4` or `2a4b60eb`) with PINE enabled

## Tests
Offline checks of the seed tables run without PCSX2 or Archipelago. They cover
id uniqueness, fight and Interactsanity table agreement, `slot_data` keys the
client reads, and the v0.4.3 item and location ids and names.

Syntax-check every Python module:

```
python3 -m compileall -x '(^|/)\.git(/|$)' .
```

Run the offline tests:

```
python3 -m unittest discover -s tests -v
```

GitHub Actions runs the offline checks on pushes to `master` and on pull
requests targeting `master`, using Python 3.12 and 3.13. Archipelago 0.6.8
`ModuleUpdate.py` accepts 3.11.0 through 3.13.x on Linux; official Windows and
macOS builds of that release require 3.11.9 or newer and older than 3.14.

### Archipelago integration tests

These tests install the world as `budokai3.apworld` into a real Archipelago
0.6.8 checkout, generate YAML templates, and generate seeds. They do not use
PCSX2. The pinned release is Archipelago 0.6.8, commit
`54803be064fc7e80c4628777ed0b46a9390f255f`.

```
git clone --depth 1 --branch 0.6.8 https://github.com/ArchipelagoMW/Archipelago.git /tmp/Archipelago-0.6.8
python3.12 -m venv /tmp/ap-venv-068
/tmp/ap-venv-068/bin/pip install -U pip
/tmp/ap-venv-068/bin/pip install "setuptools>=75,<81"
/tmp/ap-venv-068/bin/pip install -r /tmp/Archipelago-0.6.8/requirements.txt
ARCHIPELAGO_ROOT=/tmp/Archipelago-0.6.8 SKIP_REQUIREMENTS_UPDATE=1 \
  /tmp/ap-venv-068/bin/python -m unittest tests.test_archipelago_integration -v

Run that command from the Budokai 3 world folder. The tests put the
Archipelago checkout ahead of the world folder on `sys.path`, because this
repository's `Options.py` would otherwise shadow Archipelago's `Options`
module.
```

GitHub Actions runs the same integration tests in a separate job. The offline
job still runs without Archipelago. Integration tests skip unless
`ARCHIPELAGO_ROOT` is set.

Two integration checks currently fail and are left failing:

- `test_apworld_manifest_is_readable`: the packaged `budokai3.apworld` has no
  `archipelago.json`. Archipelago 0.6.8 still loads the world and logs that
  this will stop working in 0.7.0.
- `test_dark_star_slot_data_total_matches_placed_balls`: with
  `dark_star_balls_required: 7` and `dark_star_balls_total: 1`, generation
  places 7 Dark Star Dragon Balls, while `slot_data["dark_star_balls_total"]`
  stays 1. Reproduce with seed 1 and that option pair. The client reads
  `dark_star_balls_required`, not the total.
