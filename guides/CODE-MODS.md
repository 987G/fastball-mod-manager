# Code mods and dials

A code mod changes instructions in the game's code. The manager puts every code mod of every mod into one build of
the game, each behind its own switch, so switching one on or off on **CODE MODS** (or in the game with **F4**) needs
no new build. The build happens at a Play when the list of code mods changes and takes a few minutes. Your game's
own `mlb.exe` is never replaced: Play starts the manager's build instead.

## Where they live

- In a mod's `code/` folder, one or more `*.patch` files, read in name order (the layout Mod the Show Manager uses).
- Or in one file named by `"patches"` in `mod.json`.

**CODE MODS → START A CODE MOD OF MY OWN** puts a commented starter file into a mod called "My Code Mods" and opens its
folder. **ADD A CODE MOD** takes someone's `.patch` file or a mod's `.zip`.

Code someone else made says "Made by ..." on its row and starts off until you switch it on.

## The lines of a patch file

```
#group Hitting
#: hard_hits: Hit balls leave the bat faster; the dial says how much.
#dial hard_hits 1.25 0.5 2 0.05 Speed off the bat x
set  hard_hits  MLB_MY_HARD_HITS  0
site hard_hits  main  167e588  bd404a60  bd404a60 $hard_hits:s2 1e200840 bd004a60
```

| Line | Meaning |
|---|---|
| `set <name> <SWITCH> <0 or 1>` | one code mod. `<SWITCH>` is the setting the game reads at start (letters, digits and `_`); the 0 or 1 counts only when the game starts without the manager, or with `"set_defaults": true` in `mod.json`. |
| `site <name> <module> <offset> <original> <new words...>` | puts one or more instructions in place of one: `<module>` is `main` or `sdk`, `<offset>` the instruction's place in that module (hex), `<original>` the word there now (hex), then ARM64 instruction words (hex). |
| `#group <heading>` | the code mods below it are listed under this heading |
| `#: <name>: <sentence>` | the sentence shown under the switch |
| `#tag <name>: <word>` | a short mark beside the name, like Experimental |
| `#dial <name> <start> <lowest> <highest> <step> [label]` | a number the player turns on CODE MODS or with Left/Right in the in-game list |
| `$<dial>:s<N>` in a site | loads the dial's number into the float register sN at that point |

Rules the build holds you to:

- The set line comes before its sites; each set is defined once.
- Only the last new word of a site may branch, and the new words must leave the CPU's flags as the original did.
- Two code mods of two different mods that are both on and change the same instruction stop Play with both named.
  Within one mod, the first switched-on set of a word runs.

## Checks before a build

Every site's original word is compared with your game. A code mod made for another game version is left out, and its
row says so; so is one whose name or switch another mod already uses, one that needs Mod the Show Manager's own code
(`#global`, `@page:` words, register hand-off sites), and one the game's builder can't read. If a build still stops
at someone else's code mod, the manager leaves that one out and builds again.

## In the game

**F4** opens the list of code mods over the game: Up and Down move, Enter switches, Left and Right turn a dial. What
you change there is kept for your next game and shows on CODE MODS afterwards. After a game, each row says how often
its code ran, and **LAST GAME** shows what the game recorded (hardest hit, air density, average break and more).

## Start-up Switches

The **DEVELOPER** box lists the game's own start-up switches. Ticked ones are written into the game at your next
Play and taken out again when you untick them. They were left in by the game's makers; none was meant for players.

## A worked example

A preset is a mod with no code of its own whose `mod.json` sets another mod's code mods and dials, for example

```json
{"needs": ["my-hitting"], "code_settings": {"sets": {"my-hitting/hard_hits": true},
                                            "dials": {"my-hitting/hard_hits": 1.3}}}
```

While it is on, those code mods are on and their dials at its numbers, whatever CODE MODS or the in-game list say;
switch it off and your own choices are back. It needs no build. **START A CODE MOD OF MY OWN** gives you a patch
file to start from.
