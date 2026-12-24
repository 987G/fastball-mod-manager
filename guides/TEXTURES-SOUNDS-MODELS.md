# Textures, sounds and models

## Textures

The game keeps its pictures in texture packs (`.TEX` files): a uniform slot's `UNIFORM.TEX`, a park's
`TEXTURES_COLOR.TEX`, the ball's `NSW/OBJECTS/BALLTEXTURES.TEX` and many more. A mod replaces one picture inside a
pack with a PNG (a park's lighting with an EXR, below):

```
textures/<pack path as the game spells it>/<texture name>.png
textures/NSW/OBJECTS/BALLTEXTURES.TEX/ball-color.png
```

- The PNG is the texture's own size, or exactly 2, 4 or 8 times larger (up to 8192) for a sharper picture.
- `<name>__anything.png` counts as `<name>.png` (the part after two underscores is ignored), and every texture of
  that name in the pack is replaced.
- An opaque picture for a uniform keeps the game's own mask (its see-through parts).
- Pictures in some formats (most stadium signs, props) can be shown and exported but not written yet; the TEXTURES
  screen says so.

On **TEXTURES**, **EXPORT PNG** gives you the game's picture to start from (a uniform also gives `_mask.png`), and
**REPLACE WITH PNG** puts yours into the "Saving to" mod. The **JERSEY BUILDER** recolours, adds pinstripes or logos
and takes lettering off without an image editor; **ON A PLAYER** shows a uniform on the game's player models.
**3D STADIUMS** opens a park in 3D: click a sign to find its texture.

### A park's lighting

The light that is baked onto a park's walls, seats and grass is in `NSW/STADIUMS/<park>/FLUX_LIGHTMAPS.TEX`: the
`atlas_..._a` textures and `toplighting` hold two layers each, the `atlas_..._b` ones hold one. When you repaint a sign,
the old one can stay faintly visible because its light is still there. These textures are far brighter than a PNG can
hold, so they come and go as EXR pictures, one per layer:

```
textures/NSW/STADIUMS/OLD_SEA/FLUX_LIGHTMAPS.TEX/atlas_0_a__layer2.exr
textures/NSW/STADIUMS/OLD_SEA/FLUX_LIGHTMAPS.TEX/atlas_0_b.exr
```

- **EXPORT EXR** saves each layer under the name a mod needs, and a PNG with `_view` in its name that is only for
  looking: it is brightened or dimmed so you can see something.
- Edit the EXR in a program that keeps its full range (GIMP, Krita, Photoshop, Affinity Photo), save it at the same size
  with red, green and blue and ZIP compression (or none), and put it back with **REPLACE WITH EXR**.
- What you leave as it was stays exactly the game's; only the 4x4 blocks you change are made again.
- Layer 2 is the light itself. What the game reads from layer 1 is not known yet, so leave it alone unless you want to
  find out.

**SAMPLE MODS → Fireball Ball** writes one PNG per ball texture, at each one's size.

## Whole game files

`romfs/<path>` replaces a whole game file, laid out as under `game\romfs`. The game must already have that file (a
mod can't add new ones). **GAME FILES** lets you search every file, export one, put your own copy into a mod, or edit a
copy of a text file or picture. **SAMPLE MODS → Old-Time Look** copies a club's oldest uniforms over its home and
road slots this way.

## Sounds

Sounds are in `NSW/AUDIO`: stream files (`.XVAG`), sound banks and archives of spoken lines (`.SKX` with a `.KEY`).
On **SOUNDS** you can play and export any of them. **REPLACE WITH WAV** puts your sound in place of a stream file
stored as SADPCM: the manager makes it the game sound's rate and number of channels and saves it as
`romfs/NSW/AUDIO/.../<NAME>.XVAG` in "My Sounds". Streams stored in ATRAC9 and sounds inside archives or banks can't
be replaced yet (the bat's crack is in a bank); the screen says so. ATRAC9 sounds and banks play and export through
the vgmstream decoder in the manager's `tools\vgmstream` folder.

## 3D models

Models (`.MOD` with a `.0.MOD` beside it) are bats, balls, gear, props, bodies and parks. On **3D MODELS**:

- **EXPORT OBJ** saves a part (with its material and colour texture) to edit in Blender; build over the exported part
  with the same axis settings so size and direction match.
- On bats, balls, caps and props: **REPLACE WITH OBJ** (tick "Fit to the original mesh size" to keep its size),
  **SCALE**, **HIDE MESH** and **REVERT**. Changes go into "My Models" as the model's whole file.
- Players' bodies, gloves, shoes and clothes move with the skeleton: they can be looked at and exported, not changed.
- **BAT SHAPES** reshapes every bat in the game at once (Big Barrel, Wiffle, Fungo, Toothpick, Club) with a
  thickness setting.
