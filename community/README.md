# Mods shared by players

This folder holds the list of mods that players have shared for Show Mod Manager. The manager reads
`index.json` from here and shows each mod under **GET MODS → SHARED BY PLAYERS**, together with the mods
on Mod the Show Manager's own list. Pressing **ADD** downloads the mod and adds it to your mods switched
off, so nothing changes in your game until you switch it on.

## Share a mod of your own

1. In the manager, open **MODS**, find your mod and press **SHARE**. The manager saves a share zip in the
   `Shared mods` folder next to it, opens that folder, and opens the share form on GitHub in your browser.
   It also tells you which files it left out.
2. On the share form, attach the zip (or paste a link to it) and fill in the name, who made it, a version
   and a short description. Nothing is sent until you press the form's own submit button.
3. Once the mod has been checked, it is added to `index.json` and every player sees it under
   **SHARED BY PLAYERS**.

## What a share zip may hold

Only files that change the game without running anything:

- `mod.json` with the mod's name, author, version and description
- a readme, a licence and `preview.png` (the picture shown for the mod)
- `textures/` pictures (`.png`, `.exr`), `rosters/` and `layouts/` files (`.json`), and `code/` patches (`.patch`)

Whole game files (`romfs/`), programs and scripts are never in a share zip. A mod with code patches is
shown as code someone else wrote and stays off until you switch it on.

## The list's format

`index.json` holds `{"mods": [...]}`, one entry per mod:

| Key | What it is |
|---|---|
| `id` | a short name for the entry, letters, digits, `-`, `_` and `.` (the manager remembers it in the mod's `mod.json` as `shared_id`) |
| `name` | the mod's name |
| `author` | who made it |
| `version` | its version |
| `kinds` | what it changes, such as `["Roster"]` or `["Scorebug"]` |
| `description` | one or two sentences |
| `url` | an `https://` link to the zip on `github.com` or `raw.githubusercontent.com` |

This is the same format Mod the Show Manager uses for its list, so an entry works in both managers.
