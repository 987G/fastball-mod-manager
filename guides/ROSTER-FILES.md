# Roster files

A roster file is a small JSON file in a mod's `rosters/` folder that changes teams and players. It uses the format
Mod the Show Manager writes (`"format": "modtheshow-roster"`), so files from either manager work in both. The manager
never writes roster changes straight into the game: at each Play it starts from the game's own rosters and carries
out every switched-on mod's roster files, in the order of the MODS screen and then by file name.

The ROSTERS screen writes these files for you (**SAVING TO** names the mod), and **SAVE A SAMPLE FILE TO EDIT** saves
a small one to start from. **EXPORT THIS TEAM** and **EXPORT ALL 30 MLB TEAMS** save the teams as they are in your
game.

Careers and seasons already under way keep the rosters saved with them; your changes show in new ones and in single
games.

## A small file

```json
{
  "format": "modtheshow-roster",
  "teams": [
    {
      "team": "Chicago Cubs",
      "rename": {"city": "Chicago", "name": "Whales", "short": "CHW"},
      "players": [
        {"first": "Sample", "last": "Slugger", "pos": "1B", "number": 44, "bats": "L", "throws": "R",
         "height": "6'3", "overall": 88, "ratings": {"contact_vs_r": 90, "power_vs_r": 99, "speed": 40}},
        {"id": 12345, "gear": {"batting_gloves": 0}}
      ]
    }
  ]
}
```

## Teams

| Key | Meaning |
|---|---|
| `team` | the team: its full name ("Chicago Cubs"), its name, its short name, or its number in the game's list as text ("12", which keeps working whatever another mod renames it to) |
| `rename` | any of `city`, `name`, `short` |
| `players` | players to put on the team or change |
| `replace` | `true`: everyone the entry does not list leaves for free agency |

## Players

A player is found by `id` first, then by his exact first and last name. A player the game does not have takes over
a spare player who has a built face (never a real player's scan).

| Key | Values |
|---|---|
| `id` | the game's player id |
| `first`, `last` | names (cut to what the game holds; letters it can't show become "?") |
| `pos` | P, SP, RP, C, 1B, 2B, 3B, SS, LF, CF, RF, or 0-8 |
| `number` | 0-99 |
| `bats` | R, L or S |
| `throws` | R or L |
| `height` | `6'3`, `75` (inches) and similar; 60 to 90 inches |
| `overall` | 0-255 |
| `ratings` | `contact_vs_l`, `contact_vs_r`, `power_vs_l`, `power_vs_r`, `vision`, `discipline`, `clutch`, `bunting`, `speed`, `stealing`, `arm_strength`, `arm_accuracy`, `fielding`, `reaction`, `durability`, `blocking`, `stamina`, `pitching_clutch`, `h_per_9`, `hr_per_9`, `k_per_9`, `bb_per_9`, `potential` (0-125) |
| `gear` | `bat`, `bat_grip`, `batting_gloves`, `glove`, `cleats`, `elbow_guard`, `shin_guard`, `wrist_guard`, `sleeve`, `eyewear`, `catcher_mask`, `chest_protector`, `leg_guards`: item numbers from the game's equipment list (the ROSTERS screen's gear tab names them); 0 is none |
| `like` | another player's name: this player takes his looks |

## Keys only this manager reads

Mod the Show Manager skips these; the mod's description says that some of its changes work only here.

| Key (beside `teams`) | Meaning |
|---|---|
| `"arcade": {"teams": "all" or "mlb", "ratings": {"hitting": 99, ...}, "overall": 99, "bat": 22, "head_size": 100, "head": 127, "body": {"shoulders": 200, ...}}` | every player at once: rating groups (hitting, pitching, fielding, running), the overall, one bat, `head_size` (the face builder's head size, width and height sliders, 0-100; players with a scanned face have no sliders and keep their heads; not yet seen to change a head in a game), `head` (the looks table's head scale, 127 is normal) and build (neck, shoulders, sleeves, spine, collarbone, hips, thighs, glutes, arms, weight; 0-255) |
| `"free_agents": [players]` | players made free agents, with any values above |
| `"auto_lineup": ["team", ...]` | teams whose lineups are made again from their best players, after everything else |
| `"lineup": "auto"` on a team | the same for one team |

## When something doesn't fit

The manager never turns a mod away for its roster file. A value the game can't take is trimmed, clamped or skipped,
and **SHOW CHANGES** and the Play log say what, in one sentence each. Only roster databases that can't be read stop
Play.

## Examples to look at

**MODS → SAMPLE MODS** makes Aluminum Bats (one `arcade` line) and Old-Time Look (a club's players
listed by id with their elbow guards and sleeves off: gear 0 is "none" only where the equipment list gives item 0 no
model).
