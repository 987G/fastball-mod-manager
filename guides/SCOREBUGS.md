# Scorebugs

The scorebug and the other overlays the game draws over a broadcast live in screen layout files
(`NSW/UI/GAME/THEME1.NSW` to `THEME4.NSW` for the four scorebug themes the game offers, `NSW/UI/GAME/PRES/*.NSW` for
the broadcast screens, `NSW/STADIUMS/<PARK>/SCOREBOARD/*.NSW` for each ballpark's boards). A mod changes them with
**layout recipes**: JSON files in its `layouts/` folder, read in name order, in the format Mod the Show Manager uses.
The **SCOREBOARDS** screen writes them for you and draws what Play will put in.

Each recipe file is a list of entries. Every entry names its layout in `"file"`.

## Moving a scorebug

```json
[{"file": "NSW/UI/GAME/THEME1.NSW", "asset": "Scorebar", "x": 40, "y": 848}]
```

`asset` is the overlay ("Scorebar" is the scorebug); `x` and `y` put its top left corner on a 1920 x 1080 screen,
and `scale` (above 0, at most 8) makes it bigger or smaller. It still slides in and out from where you put it.
**MODS → SAMPLE MODS → Scorebug Bottom Left** makes one such entry for every theme.

## Restyling

```json
[{"file": "NSW/UI/GAME/THEME1.NSW", "asset": "Scorebar",
  "colours": [{"from": "#000000", "to": "#0b1d3a"}, {"from": "#ffffff", "to": "#f4f1e8"}],
  "text": {"font": 9, "outline": "#000000"},
  "pieces": [{"texture": "plate", "opacity": 80}]}]
```

- `colours`: every image and text box of that colour, in the overlay and everything it shows, takes the new colour.
  A piece takes only the first rule that matches it, so `A -> B` then `B -> A` swaps two colours. `kind` ("image" or
  "text"), `texture`, `opacity` (0-100) and `"solid": true` (leave see-through pieces alone) narrow or add to a rule.
- `text`: every text box: `size` (`"x1.2"` or pixels), `font` (a game font number), `color`, `align` (left, centre,
  right), `outline`; `only_font` limits it to boxes in one font. A list of these is carried out in order.
- `pieces`: every piece drawing a texture: `color`, `opacity`, `size` (a factor), `dx`/`dy` (moved), `use` (drawn
  with another texture of the pack).

The two scorebug styles in **SAMPLE MODS** are `colours` entries made from the theme's own colours.

## Saved styles

**SAVE AS STYLE…** on SCOREBOARDS makes a mod "Scorebug: <name>" whose recipe holds the exact bytes the edits changed:

```json
[{"file": "NSW/UI/GAME/THEME1.NSW", "of": "<SHA-1 of the game's file>", "runs": [[1234, "ff00ff"], ...]}]
```

A style is carried out on the game's own file, and only when its SHA-1 matches; with another game version the mod
says it can't be switched on.

## Designs

A design is a scorebug (or a broadcast card) described as data and built into the game's layout when you play. It
takes the place of the overlay it replaces (the scorebug unless it says `"replaces"`). On SCOREBOARDS, **STYLES**
offers a blank design, ready designs and **Open a Design File…** (`.json`, or `.mtsbug`, a zip of the design with its
pictures and fonts).

```json
{"name": "SMM_SlateBar", "size": [760, 44], "x": 580, "y": 990, "pieces": [
  {"box": [0, 0, 760, 44], "color": "#14171f", "opacity": 92, "name": "plate"},
  {"team": "away", "at": [0, 0, 8, 44], "name": "away stripe"},
  {"text": "^d0^", "at": [16, 6, 70, 32], "size": 26, "data": ["AWAY_TEAM TEAM_PROF SHORT_NAME"], "align": "left", "name": "away club"},
  {"text": "^d0^", "at": [88, 6, 44, 32], "size": 28, "data": ["SCORER AWAY_SCORE"], "color": "#ffc83d", "align": "centre", "name": "away score"},
  {"team": "home", "at": [150, 0, 8, 44], "name": "home stripe"},
  {"text": "^d0^", "at": [166, 6, 70, 32], "size": 26, "data": ["HOME_TEAM TEAM_PROF SHORT_NAME"], "align": "left", "name": "home club"},
  {"text": "^d0^", "at": [238, 6, 44, 32], "size": 28, "data": ["SCORER HOME_SCORE"], "color": "#ffc83d", "align": "centre", "name": "home score"},
  {"box": [298, 8, 2, 28], "color": "#5a6070", "name": "divider"},
  {"switch": "IG IS_BOTTOM", "at": [312, 6, 40, 32], "name": "top or bottom", "looks": [[{"text": "TOP", "at": [0, 0, 40, 32], "size": 18}], [{"text": "BOT", "at": [0, 0, 40, 32], "size": 18}]]},
  {"text": "^d0^", "at": [352, 6, 40, 32], "size": 26, "data": ["SCOREBAR INNING_STR [ 0 ]"], "name": "inning"},
  {"group": [{"box": [24, 12, 10, 10], "color": "#3a4150", "name": "1st base"}, {"box": [24, 12, 10, 10], "color": "#ffc83d", "name": "runner on 1st", "when": {"data": "SCOREBAR 1ST_BASE_TAB", "is": "==", "value": 1}}, {"box": [12, 0, 10, 10], "color": "#3a4150", "name": "2nd base"}, {"box": [12, 0, 10, 10], "color": "#ffc83d", "name": "runner on 2nd", "when": {"data": "SCOREBAR 2ND_BASE_TAB", "is": "==", "value": 1}}, {"box": [0, 12, 10, 10], "color": "#3a4150", "name": "3rd base"}, {"box": [0, 12, 10, 10], "color": "#ffc83d", "name": "runner on 3rd", "when": {"data": "SCOREBAR 3RD_BASE_TAB", "is": "==", "value": 1}}], "at": [410, 6, 40, 32], "name": "bases"},
  {"text": "^d0^-^d1^", "at": [470, 6, 80, 32], "size": 26, "data": ["IG BALLS", "IG STRIKES"], "name": "count"},
  {"group": [{"box": [0, 0, 9, 9], "color": "#3a4150", "name": "out 1"}, {"box": [0, 0, 9, 9], "color": "#ffc83d", "name": "out 1 lit", "when": {"data": "SCORER OUTS", "is": ">=", "value": 1}}, {"box": [14, 0, 9, 9], "color": "#3a4150", "name": "out 2"}, {"box": [14, 0, 9, 9], "color": "#ffc83d", "name": "out 2 lit", "when": {"data": "SCORER OUTS", "is": ">=", "value": 2}}], "at": [560, 17, 30, 12], "name": "outs"},
  {"text": "^d0^ OUT", "at": [600, 6, 150, 32], "size": 22, "data": ["SCORER OUTS"], "align": "right", "color": "#c8ccd6", "name": "outs words"}
]}
```

Pieces: `box`, `image` (a texture of the theme's pack or a PNG of your own), `text` (with `^dN^` showing the answer
of `data[N]`, a live game value), `logo`, `team` (a box in a team's colour), `tint`, `switch` (look N while its query
answers N), `group`. Each takes `at` [x, y, w, h] inside its parent and any of `color`, `opacity`, `size`, `font`,
`align`, `when` (a rule: `{"data", "is", "value"}`, `all`, `any`) and `enter` (how it arrives: `from`, `fade`,
`frames`, `delay`). **ADD LIVE DATA** lists the game values a piece can show; **GRAPH VIEW** shows data, rules and
pieces joined by wires. The example is the ready design "Slate Bar" (**STYLES**): the two clubs with their
colour stripes and scores, top or bottom, the inning, the bases, the count and the outs.

**SAVE TO MY MOD** writes `layouts/design-<screen>.json` (an entry `{"file", "design", "pictures", "clubs"}`), the
design file under `designs/`, and the design's own pictures under `textures/`. **SAMPLE MODS → Scorebug Design: Slate
Bar** is a complete example.

### Writing a design by hand, or with help

A design is plain JSON, so any text editor will do: start from **SAVE DESIGN…** of a ready design, change it, and
open it again with **Open a Design File…**; the screen names the piece of anything it can't read. If you ask a chat
assistant to write one, give it this section and the list from **ADD LIVE DATA**, and ask for one JSON object in this
format; open what it writes the same way, so the manager checks every piece before anything is saved.

## Fonts

**IMPORT FONT…** (beside a text box's font, under **ALL TEXT**, or on a design's text) draws a `.ttf` or `.otf` file of
yours into the game in place of one game font, so everything drawn in that font, menus included, uses yours. Letters
the file lacks stay the game's. A design's `"fonts"` (`{"25": "<font name>"}`) carries its fonts into your mod and its
`.mtsbug` file.

## Ballpark boards and packages

On SCOREBOARDS, **SCREEN** opens each park's boards and the broadcast screens. Clicking a colour changes it on all of
a park's boards; **MATCH A SCOREBUG** repaints them in a scorebug's colours (optionally keeping the park's own);
**MATCH EVERY PARK…** does every park. These are `colours` entries too, one per board screen.
**MAKE A PACKAGE…** makes one mod with a design, every park's boards and the broadcast screens in its colours.

## What can't go in yet

A mod made with Mod the Show Manager's own scorebug designer or board matching (`"designs"` or `"match"` entries)
can't be switched on here; its row says so. Open its design file on SCOREBOARDS instead.
