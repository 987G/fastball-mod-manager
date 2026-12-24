# Show Mod Manager

Show Mod Manager adds mods to MLB The Show 26 on PC, the game you built with Fastball. You pick mods from a list,
download them and press Play; the manager puts each mod in place and takes it out again when you switch it off.

New here? Read the [quick start](guides/QUICK-START.md). Making mods? The [guides](guides/README.md) cover mod
folders, code mods, roster files, scorebugs, textures, sounds and models.

## What you need

- Windows 10 or 11 (64-bit).
- Fastball 0.2.2, with the game installed by it on this PC, and the game's 1.0.20 update (the mods are made for that
  update; the manager says so when your game is on 1.0.15).
- A processor with AVX2 for the mods that change the game's code (Intel Haswell, AMD Zen or newer).
- Fastball's setup folder (the folder with `Fastball.exe`), kept where it is: the manager builds the game with your
  mods using the tools in it.

## Download and start

1. Open the Releases page of this repository and download `ShowModManager-<version>.zip` from the newest release.
2. Unzip it into a folder of its own.
3. Start `Show Mod Manager.exe` in that folder. The manager opens in a window of its own.

Windows may say it does not know the app the first time: choose **More info**, then **Run anyway**. Nothing is
installed anywhere else; the manager keeps everything in its own folder.

### If nothing opens

The manager opens in your default browser at http://127.0.0.1:8645/: in a window of its own in Chrome, Edge and
other Chromium browsers, in a normal tab in Firefox and others. You can also type that address into a browser while
the manager runs. Closing a browser tab leaves the manager running: close it with **SETTINGS**, **QUIT MANAGER**. If another program uses port 8645, the
manager says so: set `"port"` to another number, such as 8646, in `state\settings.json` in the manager folder (a new
file holding `{"port": 8646}` will do) and start it again.

## First run

1. Open **SETTINGS**.
2. Check **Setup folder**: the manager looks for your Fastball setup folder by itself (next to the manager, next to
   the game, in Downloads, Desktop and Documents, and at the top of each drive and its `Games` folder). If it is
   empty or wrong, set it to the folder you installed the game from.
3. Press **SAVE**. The manager finds the game by itself: first the install folder Fastball's setup
   remembers, then `Games\MLB The Show 26` on each drive.
4. Check that **Game folder** is the folder with `mlb.exe`, and correct it if it is not (press **SAVE** again). Then go
   back to **HOME**.

HOME now shows the mods of this release. Tick the ones you want (click the box, or press Space), then press
**DOWNLOAD SELECTED**. The manager downloads them and the runtime they need.

## If a mod says it can't find game files

HOME shows a line above the mod list when **Game folder** has no game in it. Open **SETTINGS**, set **Game folder** to
the folder with `mlb.exe` (the one Fastball installed the game into), and press **SAVE**.

## Play

The strip at the top of HOME shows your game: whether its files are the game's own or changed by mods, which Fastball
made it and when, how long you have played in the profile Play uses, and which `mlb.exe` Play starts.

Press **PLAY** at the bottom right. When the mods you have switched on change the game's code, the first Play builds
the game with them, which takes a few minutes; later Plays use that build until you change your mods.

## Switch mods off, get more, remove one

- On HOME, each mod has an ON / OFF switch, and its card has **TURN ON** / **TURN OFF**. A mod you switch off stays
  downloaded, and its files come out of the game at your next Play.
- **GET MODS** shows this release's list again: tick more mods and press **DOWNLOAD SELECTED**. Each mod shows its
  version, and a mod you have shows, for example, **v5 → v6** when this release updates it.
- **GET MODS → SHARED BY PLAYERS** lists mods other players made: this project's own list and Mod the Show
  Manager's. Each one says who made it and which list it is on. **ADD** downloads it and puts it in your mods
  switched off; a mod you have already says **IN YOUR MODS**. Code in a shared mod is marked as someone else's and
  stays off until you switch it on. **REFRESH** gets both lists again.
- To delete a mod, press **REMOVE** on its row on the MODS screen; the mod goes to the Recycle Bin. A mod you
  downloaded with **GET MODS** also has a **REMOVE** button beside it there, which deletes it from your mods folder.

## The MODS screen

Press **MODS** at the top to see every mod you have, in an order that matters: when two mods change
the same game file, the game gets the version from the mod lower in the list. A mod that wins over another says "Wins over ..." on its row.

- **MOVE UP** and **MOVE DOWN** move a mod one place in the list; the new order is used at your next Play.
- **SHOW CHANGES** says in plain words what a mod changes ("Scorebug, all 4 styles: new colours", "Ball pictures: 5
  replaced") and which other mods win over it or lose to it; hover a line for the game files behind it. A mod that only
  changes the game's code, or whose own installer changes game files, says so.
- **SAVE AS ZIP** saves the mod as a zip file in the `Saved mods` folder next to the manager and opens that folder.
- **SHARE** saves a zip other players can add (only its pictures, rosters, layouts, code patches, readme, licence and
  `preview.png`; it says what it left out) in the `Shared mods` folder next to the manager, opens that folder, and
  opens the share form on GitHub in your browser. Nothing is sent until you send the form; see
  [community/README.md](community/README.md).
- **EDIT INFO** changes the name, author, version and description of a mod you made yourself.
- **REMOVE** deletes one mod and sends it to the Recycle Bin.
- **REMOVE SWITCHED-OFF MODS** sends every mod that is off to the Recycle Bin.
- **NEW MOD** makes an empty mod of your own that you can fill with files.
- **SAMPLE MODS** makes ready-made mods from your own game's files: Aluminum Bats, Old-Time Look (a club of your choice in its oldest home and
  road uniforms, its players without elbow guards and sleeves; one mod per club), Scorebug Bottom Left, two scorebug styles (Midnight, Ballpark), a scorebug design (Slate Bar) and Fireball Ball
  (fire over the ball, its seams still showing). Big Heads is listed but not offered yet: the game keeps head sizes the
  same. Each one is a normal mod, made switched off at the bottom of your list; one
  whose game files are missing says so and nothing is made.
- **ALL ON** and **ALL OFF** switch every mod on or off at once.
- **PUT THE GAME BACK TO HOW IT WAS** (under **SETTINGS**) switches off every mod that changes game files and puts
  every original file back; your mods stay in the list, and **OFFLINE EXTRAS** stays as you chose it.

Two roster mods that change different parts of the same roster file are combined, and only a spot both change goes to
the mod lower in the list.

A mod's PNG pictures go into the game's texture packs at your next Play; a picture two, four or eight times the size
is kept sharper.

A mod's roster files (`rosters/*.json`, the format Mod the Show Manager uses) change the game's rosters at your next
Play; anything the game can't take is skipped or trimmed, and the Play log and SHOW CHANGES say what.

A mod's screen layout recipes go in at your next Play too: a saved scorebug style, a scorebug moved to another
spot (it still slides in and out where you put it), and pieces, colours and text restyled.

Scorebug designs made in this manager go in too. A mod made with Mod the Show Manager's own scorebug designer or its
stadium-board matching cannot be switched on yet; its row says why. Open its design file in SCOREBOARDS instead.

### Add a mod from a zip

Press **ADD A MOD FROM A ZIP** and pick one or more `.zip` files. The manager unpacks each mod into your mods folder
and leaves it switched off until you turn it on. It refuses a zip whose mod runs programs. A zip may bring code mods
(changes to the game's code): they show on **CODE MODS** with who made them, switched off until you switch them on.

## The CODE MODS screen

Press **CODE MODS** at the top to see every code mod of every mod you have. Each mod is one section that says how many
code mods it has and how many are on; click it to open it and see its code mods, each with its own switch and a line
saying what it does. **ALL ON** and **ALL OFF** switch every code mod of that mod. The sections you open stay open next
time, and typing in the search box opens the sections that match. A code mod runs only while its mod is on; your switches count
from your next Play. Switching on a code mod someone else made, or one from a mod's `code` folder, makes that Play
build the game first, which takes a few minutes.

- A mod made of many separate code mods to pick from may start them all off: switch on the ones you want.
- When two of your mods have code mods switched on that change the same part of the game's code, Play stops and
  names both; switch one of them off. Play can't check the list in the game (F4): switching such a code mod on
  there makes one of the two do nothing until the game ends.
- A code mod made for another game version, one that needs Mod the Show Manager's own code, one whose file the
  game's builder can't read, one whose name another mod uses already, or one with a dial when your mods runtime
  is too old for dials, is left out of the game and its row says so.
  If the build stops at someone else's code mod, the manager leaves that one out and builds again.
- A code mod someone else made says "Made by ..." on its row. A code mod with a number you can turn (a dial) has a
  slider under it; the game gets the new number at your next Play.
- In the game, **F4** opens a list of the code mods over the game: Up and Down move, Enter switches the one picked on
  or off, Left and Right turn its dial (on one without a dial, they switch it off and on). F4 or Esc closes it. While
  it is open the game ignores the controller. Changes count at once and are kept for your next game, here too. A
  code mod someone else made that you switch off there stays in the game, off, until you change it here.
- After a game, each code mod says how many times its code ran in that game, and **LAST GAME** shows what the game
  itself recorded: the hardest hit and bunt, the air density, how far pitches broke on average and the distance
  between your PCI and the ball on your last swing.
- **ADD A CODE MOD** takes a `.patch` file (it goes into a mod called My Code Mods) or a mod's `.zip`.
- **START A CODE MOD OF MY OWN** puts a starter file that explains the format into My Code Mods and opens its folder.
- With **Developer tools** on in SETTINGS, the **DEVELOPER** box lists the game's own Start-up Switches, left in by
  the people who made it. Tick one and your next Play writes it into the game; untick it and the next Play takes it
  out again. None was meant for players, and some may do nothing.

## The ROSTERS screen

Press **ROSTERS** at the top to see every team (MLB, the minor leagues, the other teams the game has, and the free
agents) and its players as they will be in your game: the game's own rosters with every switched-on mod's roster
changes. A team or player another mod changes says which mod.

- Your changes never go straight into the game. They go into a roster mod, **My Rosters** unless you pick another of
  your own mods under **SAVING TO**, as a roster file in the format Mod the Show Manager uses, so they combine with
  other roster mods; your next Play puts them in. Saving into a mod switches it on.
- Careers and seasons you have already started keep the rosters saved with them; your changes show in new ones and
  in single games.
- With a mod that brings its own rosters switched on (a "real rosters" mod), the screen shows and changes those
  rosters, and says so at the top; on MODS that mod says it too. Your changes follow each player by who he is, so if
  you switch that mod off later, changes to players only it has are skipped at Play with one sentence saying so, and
  nobody else gets them.
- Pick a team to change its city, name and short name, make its lineups again from its best players (**AUTO
  LINEUP**), or add a made-up hitter or pitcher with a name from the game's own name lists.
- Pick a player to change his name, position, number, bats and throws, height, overall and ratings (0 to 125), his
  gear (item numbers) or his face picture (**EXPORT PNG**, **REPLACE WITH PNG**), or to move him to another club or to
  free agency. **PUT BACK AS HE WAS** takes your changes to him out again.
- **IMPORT A ROSTER FILE** adds a roster file to the mod; **EXPORT THIS TEAM** and **EXPORT ALL 30 MLB TEAMS** save
  roster files; **SAVE A SAMPLE FILE TO EDIT** saves a small one to start from.
- **ARCADE ROSTERS** sets rating groups, the overall, an aluminum bat, the head size and the build of every player (or
  the MLB teams' only).
- **TEAM BUILDER NAMES** changes the names and cities the game's team builder offers.
- **SWAP A UNIVERSITY** renames a college and replaces its logos and uniform pictures; it keeps its short name.
- The gear tab names each item from the game's equipment list, and **RANDOM NAME** fills in a name from the game's own
  name lists.
- Changes only this manager can make (free agency, any change to a free agent, **AUTO LINEUP**, Arcade Rosters) go
  into files of their own in the mod, and the mod's description says so. A change you make to one player wins over
  Arcade Rosters.
- **OPEN ON TEXTURES** in SWAP A UNIVERSITY opens a college's uniform packs on the TEXTURES screen.
- Not here yet: the aluminum bat sound.

## The TEXTURES screen

Press **TEXTURES** at the top to see the game's textures as pictures: **UNIFORMS** (league, team and uniform),
**BATS**, **STADIUMS** (one park at a time) and **MENUS & LOADING SCREENS**. Pick a pack on the left; its pictures
fill in as the manager draws them. Normal, roughness and metal maps are hidden until you tick **Show surface maps**.

- Click a texture to see it large, with **ORIGINAL** and **IN MY MOD** views and a zoom. On **BATS**, **ON A BAT**
  shows a bat texture on the game's own bat in 3D (your picture when your mod has one); drag to turn it.
- **EXPORT PNG** saves it in `Downloads\Show Mod Manager exports` (a uniform texture also gives its mask as
  `_mask.png`); **EXPORT ALL SHOWN** and **EXPORT THE WHOLE PACK** save many at once.
- **REPLACE WITH PNG** (or drop a picture on it) puts your picture into your mod. The same size, or exactly two, four
  or eight times larger for a sharper texture; any other size is fitted. An opaque uniform picture keeps the game's
  mask. **PUT BACK THE ORIGINAL** takes your picture out again.
- A park's **Lightmaps** pack holds the light baked onto its walls and field. It is shown brightened or dimmed so you
  can see it, one layer at a time; **EXPORT EXR** saves each layer with its whole range, and **REPLACE WITH EXR** puts
  an edited one of the same size into your mod.
- When a jersey picture paints out a logo or lettering, Play also takes that logo's stitching out of the jersey's
  normal map, so no raised ghost of it stays. A mod that brings its own normal map is left alone; to keep the old
  stitching, untick "Take a removed logo's stitching out of the jersey" in the mod's **EDIT INFO** (or put
  `"keep_normals": true` in its `mod.json`). A picture that recolours a whole jersey changes it everywhere, so its
  weave and seams go flat too: untick that box for such a mod.
- Stadium signs and props use a format the manager can show and export but not replace yet; their buttons say so.
- Your changes go into a mod: by default **My Uniforms**, **My Bats**, **My Stadiums**, **My Menus** or **My Game
  Files**, made the first time you save (switched on). **CHANGE** beside "Saving to" puts everything into one mod of
  yours instead. Changes reach the game at your next Play.
- With **UNIFORMS** picked, **UNIFORM SCHEDULE** edits when each team wears which uniform, **UNIFORM LIST** edits each
  uniform's name, whether it shows in the menus and whether it gets the City Connect look, and **JERSEY BUILDER**
  changes a uniform part without an image editor: click a colour to change it everywhere, add pinstripes or logos,
  take old lettering off, and save at the game's size or two or four times larger. **BACK TO DEFAULT** takes your
  schedule or list out of your mod.
- **ON A PLAYER** shows the picked uniform on the game's own player models, with a name and number of your choice in
  the uniform's own lettering (or another team's, under "Lettering from"). **FRONT**, **BACK** and **HELMET** turn the
  view; **SAVE IMAGE** saves it as a PNG. It shows your mods' pictures for the uniform (the jersey builder's too). The
  head and the helmet are simple shapes of the manager's own.

## The GAME FILES screen

Press **GAME FILES** to browse every file of the game, or search for one by any part of its name. Pictures and text
files show on the right; a texture pack opens on the TEXTURES screen. **EXPORT** saves a copy of the game's original
file, **REPLACE IN MY MOD** puts a file you pick (or drop) into your mod in its place, **EDIT A COPY IN MY MOD**
copies a text file or picture into your mod and opens it in Notepad or Paint (other files are never
opened, so nothing in them can run), and **PUT BACK THE ORIGINAL** takes your copy out.

## The SOUNDS screen

Press **SOUNDS** to hear the game's sounds: **SOUND BANKS**, **REACTIONS**, **CROWD**, **OTHER STREAMS** and
**ARCHIVES** (commentary, public address, music, umpires, chants and more, in folders by their names, with the spoken
line shown under each). Search finds a sound by any part of its name or, in an archive, of what is said.

- **PLAY** and **STOP** play the sound in the manager. **EXPORT WAV** saves it as a WAV, **EXPORT ORIGINAL FILE** saves
  the game's own file, both in `Downloads\Show Mod Manager exports\Sounds`.
- **REPLACE WITH WAV** (or drop a WAV) puts your sound in place of a stream file (`.XVAG`): it is made to the game
  sound's rate and number of channels and saved in your "My Sounds" mod, so it goes into the game at your next Play.
  **PLAY MINE** plays your copy, **PUT BACK THE ORIGINAL** takes it out. Streams stored in ATRAC9 and sounds inside
  an archive can't be replaced yet; the screen says so.
- Sounds in ATRAC9 (most commentary and many crowd sounds) and sound banks need the vgmstream decoder; until it is in
  the manager's `tools\vgmstream` folder (or set in SETTINGS), those sounds say so and only export as original files.

## The MUSIC+ screen

Press **MUSIC+** to choose the songs home batters walk up to and home relievers come in to. The Music+ mod comes with the manager,
installed but switched off, and no music comes with it. **SWITCH ON MUSIC+** in SET UP switches it on for your next Play.
If you remove it, **PUT MUSIC+ BACK** on the MUSIC+ screen puts it back in your mods, switched off.

- **SET UP** (do it once): **DOWNLOAD THE LIST** gets each player's walk-up songs from [walkupdb.com](https://walkupdb.com);
  **OPEN SONGS FOLDER** shows the folder (`state\music\songs`) where you put your own MP3 files; **FIND START POINTS**
  looks for the part of each song the crowd knows. Songs you add later are found with **LOOK AGAIN**.
  **FIND START POINTS** asks Apple's iTunes store for a short preview of each song to line it up, and nothing is kept.
- **TEAMS**: pick a team, then a player, to see his songs and choose others from your folder (**CHOOSE SONGS**) or a
  playlist (**USE THIS PLAYLIST**). A player you pick nothing for walks up to his walkupdb song when you have its file.
- **YOUR PLAYER**: your Road to the Show player and the players you created get songs the same way.
- **PLAYLISTS**: groups of songs a player can draw from; **NEW PLAYLIST** makes one.
- **START POINT**: on any song, set where it starts by hand (**SAVE AS MY START**); your starts are never replaced
  by the automatic search.

Your songs and choices stay in `state\music`, so updating or removing the mod does not touch them.

## The 3D MODELS screen

Press **3D MODELS** to look at the game's models: **BATS**, **BALLS**, **GEAR**, **BODIES**, **PROPS** and **OTHER**,
or search them all. The picked model is drawn with its textures: drag to turn it, use the wheel to zoom, right-drag
(or Shift-drag) to move it, double-click to start again. **STANDARD** and **HIGH QUALITY** change how it is lit;
**SAVE IMAGE** saves the view as a PNG.

- Click a part's name, then **EXPORT OBJ** saves it (with an MTL and its colour texture as a PNG) in
  `Downloads\Show Mod Manager exports\Models`; **EXPORT ALL AS OBJ** saves every part. The tick box beside a part only
  shows or hides it in the view.
- On bats, balls, caps and props: **HIDE MESH** makes a part disappear in the game, **SCALE** makes it bigger or
  smaller along each direction, **REPLACE WITH OBJ** puts an OBJ of your own in its place (tick **Fit to the original
  mesh size** to make it as big as the part it replaces), **REVERT** puts the part back. Build over an exported part in
  Blender with the same axis settings so size and direction match. Changes go into your "My Models" mod and into the
  game at your next Play; **PUT BACK THE ORIGINAL** takes the model out of the mod.
- Players' bodies, gloves, shoes and clothes are tied to the skeleton: they can be looked at and exported but not
  changed; the screen says so.
- **BAT SHAPES** (on the game's bat) gives every bat in the game a new shape at once: Normal, Big Barrel, Wiffle,
  Fungo, Toothpick or Club, with a thickness setting. Skins and logos stay where they are on the bat. It replaces any
  other change you made to the bat.
- "My Models" and "My Game Files" share Mod the Show Manager's "Other" group and are told apart by their names: if you
  rename "My Models", it becomes the mod your GAME FILES changes go into, and the next model change makes a new
  "My Models".

## The 3D STADIUMS screen

Press **3D STADIUMS** and pick a park to see it in 3D with its textures (the first visit to a park takes a few seconds;
after that it opens at once). **ORBIT** turns round the park as you drag; **FLY THROUGH** lets you walk around it with
W A S D, go down and up with Q and E, look around by dragging and hurry with Shift. **HIDE ROOF** takes a closed park's
roof away, and **SAVE IMAGE** saves the view as a PNG.

- The view shows the park as your next Play will: textures your switched-on mods (and your own changes) replace are
  drawn from their pictures.
- Click a sign, a wall or the grass to see which texture it uses, then **SHOW IN TEXTURES** opens it on the TEXTURES
  screen and **REPLACE WITH PNG** puts a picture of yours in its place (into "My Stadiums", in the game at your next
  Play). A sign that glows at night gets your picture for its glow too, so the old ad does not light up after dark.
  Many of a park's textures are in a format the manager can't write yet; for those the screen says so.
- The props a park places around it (concession stands, seats, bins) and its crowd are not drawn.

## The SCOREBOARDS screen

Press **SCOREBOARDS** to see a theme's scorebug and other overlays drawn with the game's own pictures, for a pretend
moment of a game: pick the teams (with City Connect), score, inning, count, outs and runners in the **GAME** row.

- **IN PLAY** and **POP-UP** pick what is up on the overlay, a switch can be set to any of its looks, and **FOLLOW THE
  GAME** hands them back. **ANIMATION** lists the overlay's moves: step through one or **PLAY** it.
- Click a piece to change its colour, opacity, place or size, hide it, or **REPLACE PNG**; tick "Change every piece with
  this texture" to change them all. A text box also takes a game font, size, alignment and outline colour.
- **COLOURS** changes every piece painted in a colour, **ALL TEXT** every text box. Drag the red box, type X and Y, or
  pick a corner to move the whole overlay; a moved piece still animates from where you put it. **SCALE** (0.25 to 4)
  draws the whole overlay bigger or smaller on every theme: the manager resizes its pieces and text in the layout.
- **SAVE TO MY MOD** saves your changes as a layout recipe (Mod the Show Manager's format) in the mod named under
  "Saving to"; **SAVE AS STYLE…** makes a mod "Scorebug: <name>" of its own to switch on or share. They go into the game
  at your next Play.
- **STYLES** starts a scorebug design of your own: a blank one, one of the ready designs, or **Open a Design File…**
  (`.json` or `.mtsbug`, the format Mod the Show Manager writes). The design takes the place of that theme's scorebug.
  Add boxes, text, logos, team colours and your own PNGs under **LAYERS**; drag a piece to move it; **ADD LIVE DATA**
  shows the score, count and more; a **RULE** draws a piece only while something is true; **ARRIVES** sets how it comes
  in. **GRAPH VIEW** shows the data, rules and pieces joined by wires: drag data onto a piece. **SAVE DESIGN…** writes
  the file, **SAVE TO MY MOD** puts it in your mod. A text with no size or font of its own is drawn 24 pixels high
  in the theme's usual font, so a design made elsewhere may need its text sizes set.
- **SCREEN** also opens the broadcast screens (with the **Lineup Card** and **Inning Break Card** designs) and every
  ballpark's boards: click one of the park's colours to change it on all its boards, or **MATCH A SCOREBUG** (keeping
  the park's own colour if you like), or **MATCH EVERY PARK…**. **MAKE A PACKAGE…** makes one mod with your design,
  every park's boards and the broadcast screens in its colours.
- **IMPORT FONT…** (beside a text box's font, under **ALL TEXT**, or on a design's text) puts a `.ttf` or `.otf` file
  of yours in the game instead of one game font. Anything drawn in that game font, on menus too, switches to it.
  Letters are scaled to the game font's capitals so text keeps its size, and any letter the file lacks stays the
  game's. **IMPORTED FONTS** lists them; **TAKE OUT** gives the game font its own letters back. A design keeps its
  fonts and carries them into your mod and its `.mtsbug` file.

## Mods from Mod the Show Manager

If you used Mod the Show Manager before, HOME shows a line saying it has changed this game.

- **BRING IN ITS MODS** copies its mods into this manager's mods folder. Its own folders stay as they are.
- **UNDO ITS CHANGES** puts back the game files it replaced and its saved `mlb.exe`. Close the game first.

Play will not change a game file that Mod the Show Manager changed until you press **UNDO ITS CHANGES**. After you
bring its mods in, press it, then switch on the mods you want here.

## Settings

- **Text size** makes the manager's words and buttons smaller or larger, and **Animations and moving smoke** switches
  off everything that moves, the smoke behind the page included. Press **SAVE**.
- **Developer tools** shows the Developer mod (it comes with the manager, switched off) and the game's Start-up
  Switches on CODE MODS. They are for testing and modding. While it is off, your next Play leaves both out of the game.
- **OFFLINE EXTRAS** changes what Fastball adds to the game, without opening Fastball's window. Choose, then press
  **CHANGE**: the manager says what will happen and does it at once, with a progress bar. Close the game first.
  - **Road to the Show equipment**: *As the game has it*, *Everything unlocked* (every item is yours in every save) or
    *Earn it from packs* (the items start locked, and you get them from packs you earn by playing).
  - **Diamond Dynasty offline**: *Off* or *On*. The first time, it downloads about 1 GB, which takes about 40 minutes;
    **STOP** keeps what is downloaded, and the next try goes on from there. Turning it off keeps your team and the
    downloads. It works with *Everything unlocked* and with *Earn it from packs*.
- **GAME DISPLAY** sets full screen, the frame rate counter, render scale and sharpness. They are written into the
  game's `mlb.cfg` and the manager's build, and the game reads them when it starts; close the game first.
- **SAVE BACKUPS** says when the manager last copied your saves by itself, and has the switch for it (see
  [Your saves](#your-saves)).
- **FOLDERS AND HELP** opens your mods folder, the backups of the game's original files, the manager's log, the
  [guides](guides/README.md) or this page, and has **REPORT A PROBLEM** (see [Reporting a problem](#reporting-a-problem)).

## Your saves

The manager copies your saves by itself before UPDATE EVERYTHING changes Fastball or builds the game again, before you
change the **OFFLINE EXTRAS**, and at the first **PLAY** after the mods that are on, or their versions, changed. Nothing is
copied when your saves are the same as in the last copy. The copies are in the `save-backups` folder of your game folder
(**SETTINGS** > **SAVE BACKUPS** > **OPEN BACKUPS**); the newest 5 of each profile are kept. If a copy cannot be made, PLAY
says so and starts the game; an update or a change of the extras stops and asks you first.

A copy holds your saves, settings, progress and Diamond Dynasty team. It leaves out what the game makes or downloads again
(card pictures, rosters), the game's own older copies of your saves, and screen captures.

**RESTORE A BACKUP** lists these copies and the ones you made with **BACK UP PROFILE**, which the manager never deletes.
Close the game, choose one and confirm: your present saves are copied first, so you can go back to them the same way.

## Reporting a problem

**SETTINGS** > **REPORT A PROBLEM** has two steps:

1. **SAVE REPORT FILE** makes one `.zip` and shows it in its folder. It holds a summary (versions, your PC, the mods that are
   on, changed settings, the last error), the ends of the manager's, the game's and Fastball's logs, and the game's
   `mlb.cfg`. Your name in Windows, your PC's name, what you typed in the game, e-mail and network addresses, and what
   looks like a key or a password are taken out, and folders of yours are shortened to `[folder]`. It never holds saves.
   Names of mods and folders can still be in it, so read it before you post it: press a file in the list to see it.
2. **OPEN GITHUB** opens a new report in your browser with a few questions to answer; drag the file into it. You can also
   send the file on Discord.

The manager itself sends nothing.

## Roster and texture packs

A pack that is a `mod.json` plus a `romfs` folder of replacement game files (a roster pack, for example) works too: put
its folder in the manager's `mods` folder and it shows on HOME with an ON / OFF switch. Switching it on backs up the
game's own files first and puts the pack's in at your next Play; switching it off puts the originals back. Two packs
that replace the same file can't be on together, and a career you already started keeps the roster it was made with.

## Updating

The manager checks GitHub for a newer release when it starts and when you open **GET MODS**, and shows a line on
HOME when there is one. The line also shows when your mods need another version of Fastball than the one you have.

**UPDATE EVERYTHING** (on HOME and in **SETTINGS**) does what is needed, in this order:

1. **The manager**: it downloads the new release, closes, puts it in place and opens again by itself.
2. **Fastball**: it downloads the version your mods need, which is not always the newest one, and builds the game
   again with it. This can take 10 to 20 minutes.
3. **Your mods**: it downloads the new versions of the mods you have.
4. **The game with your mods**: it builds the game again when your mods change its code, which takes a few minutes.

Close the game and Fastball's window first. Before it starts, the manager lists the steps it will do; HOME then shows
each one with a progress bar. **STOP UPDATING** ends it as soon as that is safe and keeps the finished steps. If a step
fails, HOME says why, and **GO ON UPDATING** goes on from there. Your saves, settings and mod choices stay as they are.

### When Fastball is newer than the mods

Mods that change the game's code are made for one exact version of Fastball. Fastball's own window always updates to
the newest one, which may be newer than any mods there are. UPDATE EVERYTHING leaves such a Fastball alone. When a newer
release of the manager fits it, HOME offers that. When none does, HOME and **SETTINGS** show **GO BACK TO FASTBALL**
with the version your mods need:

- It asks first, then downloads that version, puts it in your Setup folder in place of the newer one, and builds the
  game again, also with your mods. It has the same progress bar as an update; **STOP GOING BACK** ends it as soon as
  that is safe, and **FINISH GOING BACK** goes on after a failure.
- Your saves, settings and mod choices stay as they are. It is not known whether an older Fastball opens every save you
  made with a newer one, so the manager copies them first; **RESTORE A BACKUP** in **SETTINGS** puts that copy back.
- If the older version is no longer on GitHub, or cannot use the game files the newer one put in, the manager says so
  and changes nothing.
- Fastball's window will offer the newer version again. Updating there undoes this.

You do not have to go back when you use no mods that change the game's code: **KEEP FASTBALL** hides the line on HOME,
also at later versions of Fastball. It comes back when you switch on a mod that changes the game's code, and the button
stays in SETTINGS.

The **All Equipment** mod is a part of the manager now, in **SETTINGS** > **OFFLINE EXTRAS**, and GET MODS no longer
lists it. If you have it, the manager moves its folder to `state\backups` the first time it starts without the game
running. If it was switched on, everything stays unlocked: when an update of Fastball locks the equipment again, your next
Play unlocks it, until you choose something else there.

### Updating an older manager, or by hand

An older manager has **UPDATE THE MANAGER** instead of UPDATE EVERYTHING. It updates the manager only:

1. Press **UPDATE THE MANAGER**, then **RESTART TO UPDATE**: the manager closes, puts the new release in place and opens
   again. If anything goes wrong the old files are put back. You can also do it by hand: close the manager
   (**SETTINGS**, **QUIT MANAGER**), download the new `ShowModManager-<version>.zip` from the Releases page
   (**OPEN DOWNLOAD PAGE** on HOME opens it), unzip it over the old manager folder, replacing the files there, and start
   the manager again.
2. If HOME now shows **UPDATE EVERYTHING**, press it: it does the rest, and you are done.
3. If not, and the manager says your mods need a newer Fastball: close the game, start `Fastball.exe` while holding
   Shift, and press **Update**.
4. Press **GET MODS**: it offers an update for each mod you have. Then press **PLAY**, which builds the game with your
   mods again when that is needed.

## Stop using the manager

To stop using the manager, remove every mod as above, close the manager (**SETTINGS**, **QUIT MANAGER**) and delete
its folder. The game Fastball installed keeps working as before.

## How a release is built

Everything a release is made from is in this repository:

- `manager/`: the manager itself (Python's standard library only), with its tests.
- `mods/`: each mod's files, as its zip holds them.
- `runtime/mods.patch`: the mods' changes to Fastball's runtime, and `runtime/sources.json`, which names the exact
  Fastball commit and the commit of every mod branch the patch was made from, and the manager's own commit.
- `tools/build_runtime.py` builds Fastball's runtime library with that patch, `tools/package.py` makes the release
  files, and `tools/check_release.py` checks that nothing published holds game files or personal information.

The runtime is built and packaged on the maintainer's PC, not by GitHub: building it needs headers made from a local
build of the game, and the game's files are never published. Each push runs the manager's tests and the content
check here on GitHub.

## Not affiliated

Show Mod Manager is a fan project. It is not made, approved or supported by the makers of MLB The Show, by MLB or by
Nintendo, and it is not part of Fastball. No game files are in this repository or its releases: the mods change the
game you built yourself from your own copy.

## Licence

MIT (see `LICENSE`). The work of others in the release files is listed in `THIRD_PARTY_NOTICES.md`.
