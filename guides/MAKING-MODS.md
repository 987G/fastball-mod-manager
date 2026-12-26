# Making a mod

A mod is a folder in the manager's mods folder (**SETTINGS → OPEN MODS FOLDER**) with a `mod.json` file in it. The
folder's name is the mod's id. **MODS → NEW MOD** makes an empty one for you, and every editor screen (ROSTERS,
TEXTURES, SOUNDS, 3D MODELS, SCOREBOARDS, GAME FILES) saves into a mod: an automatic one per kind ("My Rosters",
"My Uniforms" ...) or one of yours picked under **SAVING TO**.

Nothing in a mod goes into the game until you switch the mod on and press **PLAY**. Switching it off takes it out
again at the next Play. The game's original files are kept in `<game folder>\mod-backups`.

## What a folder can hold

Mods made with Mod the Show Manager use the same layout, so a mod made here works there too (code mods and a few
manager-only roster keys aside, see below).

| Folder or file | What it does |
|---|---|
| `mod.json` | the mod's name and details (below) |
| `romfs/<game path>` | a whole game file in place of the game's own, laid out as under `game\romfs` (`romfs/FRONTEND/STATS/PLAYERS.BIN`). The game must have that file. |
| `textures/<pack path>/<texture>.png` | one picture inside a texture pack: `textures/NSW/OBJECTS/BALLTEXTURES.TEX/ball-color.png`. The same size as the game's, or exactly 2, 4 or 8 times larger. See [Textures, sounds and models](TEXTURES-SOUNDS-MODELS.md). |
| `textures/<park's FLUX_LIGHTMAPS.TEX>/<texture>.exr` | a park's baked light, `<texture>__layer1.exr` and `<texture>__layer2.exr` where a texture has two layers. See [A park's lighting](TEXTURES-SOUNDS-MODELS.md#a-parks-lighting). |
| `rosters/*.json` | roster files, carried out in file-name order. See [Roster files](ROSTER-FILES.md). |
| `layouts/*.json` | screen layout recipes: scorebug moves, styles, restyles and designs. See [Scorebugs](SCOREBUGS.md). |
| `code/*.patch` | code mods. See [Code mods and dials](CODE-MODS.md). |
| `preview.png` | the picture on the mod's card (without it, the first colour picture in `textures/`). |
| `readme.md`, `readme.txt`, `LICENSE` | kept with the mod and in its shared zip. |

When two switched-on mods change the same thing, the one lower on the MODS screen wins: a whole file, a texture by
its name, a roster value or a layout piece. Two mods that replace the same roster database are merged byte by byte,
so mods that change different teams work together. **SHOW CHANGES** on a mod's row lists everything it changes and
who wins.

## mod.json

```json
{
  "name": "My Ballpark Signs",
  "author": "your name or handle",
  "version": "1.2",
  "description": "New signs for the outfield wall at three parks."
}
```

Only `name` is needed. Fields any mod may use:

| Field | Meaning |
|---|---|
| `name` | what the mod is called in the lists |
| `author` | who made it; shown on the card, and "Made by ..." on code mods |
| `version` | a version of your own (numbers and dots, like `1.2`) |
| `description` | one or two sentences shown on the card |
| `preview` | a picture in the folder for the card (default `preview.png`) |
| `textures`, `rosters`, `layouts`, `code` | another folder name for that part (defaults: the names above) |
| `romfs` | another folder name for the whole files (default `romfs`) |
| `order` | where the mod sits the first time it appears (lower first, default 100); after that the MODS screen order counts |
| `needs` | ids of mods that must be on whenever this one is: `["pitch-types"]` |
| `patches` | one code patch file of the mod's own (instead of a `code/` folder) |
| `set_defaults` | `true`: each code mod in `patches` starts as its `set` line's 0 or 1 says, until the player switches it |
| `code_settings` | a preset: `{"sets": {"<mod id>/<set>": true}, "dials": {"<mod id>/<dial>": 1.3}}` switches other mods' code mods and sets their dials while this mod is on (see [Code mods](CODE-MODS.md)) |
| `touches` | for mods that run an installer: the game files the installer changes. The manager then never plays it beside a mod that brings one of these files whole (`romfs`), and takes every mod that changes one out before the installer runs; pictures, sounds, layouts and roster files go back in on top of what the installer made |
| `workspace`, `shared_id` | written by Mod the Show Manager (the kind an automatic mod collects; the shared-list entry it came from); read here the same way |
| `art`, `card`, `features`, `folders` | the card's art strip, title card, feature list and extra "Open ... folder" buttons |

Keys the manager does not know are left alone, so a `mod.json` from Mod the Show Manager loads as it is. A folder
whose name starts with `_` is never switched on.

Mods with an installer (`files`), a local server (`server`), runtime code from a Fastball branch (`runtime`) or a
profile of their own (`profile`) are possible too; this repository's own mods use them, and the manager's source
(`manager/app/mods.py`) explains each field.

## When a mod can't be switched on

A mod that holds something the manager can't put in the game as it was meant (a scorebug made with Mod the Show
Manager's own designer, for example) stays off, and its row says why in one sentence. Nothing of it goes into the
game half way.

## Sharing

**SAVE AS ZIP** on the MODS screen saves the whole mod. **SHARE** makes a zip with only what other players can add
safely (pictures, roster files, layouts, code patches, readme, licence and `preview.png`), says what it left out and
opens the share form on GitHub. Players add a zip with **ADD A MOD FROM A ZIP** or by dropping it on the screen; it
comes in switched off, and a zip that would run programs is refused.
