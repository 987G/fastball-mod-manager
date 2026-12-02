"""SAMPLE MODS: ready-made mods built from the player's own game files with the manager's own editors.

Each sample is an ordinary mod folder in the mods folder (mod.json plus parts in Mod the Show Manager's layout, or
our own `patches` file), made switched off and put last in the library, so the player can switch it on, change it on
the editor screens or remove it like any other mod. Making one never touches the game: Play puts it in.

  aluminum-bats   rosters/: Arcade Rosters' bat setting, the game's own aluminum bat for every player
  big-heads       rosters/: the face builder's head size slider at its top for every player with a built face
                  (a scanned face has no slider: it keeps its head)
  old-time        romfs/: a club's oldest home and road throwbacks over its HOME and AWAY uniform slots (whole files
                  the game has); rosters/: the gear whose "none" the equipment list says has no model (elbow
                  guard, sleeve) taken off its players. One mod per club.
  moonshot        a preset (mod.json "code_settings"): while it is on, the Arcade mod's own hit speed, air, gravity
                  and unbreakable-bat sets are on with Moonshot's dials (codemods.load_state); no code of its own
  juiced          a preset like Moonshot League, milder: Arcade's hit speed, air and bounce sets at Juiced Ball's dials
  bottom-left     layouts/: every theme's scorebug moved to the bottom left corner (move entries)
  style-midnight, style-ballpark   layouts/: every theme's scorebug repainted (colours entries)
  design-slate    layouts/ + designs/: the built-in "Slate Bar" design compiled for every theme
  fireball        textures/: our own fire laid over each game ball picture's light and dark, so its seams show

A sample is built in a work folder inside the mods folder (`.samples-work/<name>`, not a mod itself), read back as the manager will read it
(mods._load and mods.blocked_reason), and only then renamed into place; any refusal or failure removes the work
folder, so nothing is left behind. Refusals are one plain sentence (SampleError).
"""
from __future__ import annotations

import json
import math
import re
import shutil
import threading
import time
from pathlib import Path

from . import config, gamefiles, mods, rosters, transfer
from .tex import png, tx12

AUTHOR = "Show Mod Manager"
WORK = ".samples-work"       # in the mods folder: a sample is built here, then moved into place (no mod.json at its top)
THEMES = ("THEME1", "THEME2", "THEME3", "THEME4")   # the scorebug themes a player picks in the game's settings
SCOREBUG = "Scorebar"
MARGIN = 40                  # px from the screen's edges (the SCOREBOARDS screen's corner buttons use the same)
SCREEN_H = 1080
ALUMINUM_BAT = 22            # "Generic Metal" (rostereditor.ALUMINUM_BATS)
BIG_HEAD_SLIDER = 100        # the face builder's head size slider (0-100, 33 usual)
# gear an old-time player goes without: cleared (0) only where the equipment list's style 0 has no model
OLD_TIME_GEAR = ("batting_gloves", "elbow_guard", "wrist_guard", "sleeve", "eyewear")
GEAR_WORDS = {"batting_gloves": "batting gloves", "elbow_guard": "elbow guards", "wrist_guard": "wrist guards",
              "sleeve": "sleeves", "eyewear": "glasses"}
EQUIPMENT = "FRONTEND/EQUIPMENT/MLBEQUIPMENT.JSON"
GEAR_TYPES = {"batting_gloves": 1, "eyewear": 7, "elbow_guard": 9, "sleeve": 13, "wrist_guard": 14}
ARCADE = "arcade"
UNIFORM_LIST = "FRONTEND/UNIFORMS/MLBUNIS.JSON"
UNIFORM_PACKS = ("UNIFORM.TEX", "PANTS.TEX", "CAPHELMET.TEX", "DECALS.TEX")
BALLS = "NSW/OBJECTS/BALLTEXTURES.TEX"
BALL_NAME = re.compile(r"^ball[a-z_]*-color$", re.IGNORECASE)
MOONSHOT = {"bat_speed": 1.3, "ball_air": 0.6, "ball_gravity": 0.8, "solid_bats": None}   # Arcade set -> its dial
# Juiced Ball turns three Arcade dials a little: hits come off the bat a tenth faster, the air holds them back a fifth less and
# they keep more speed on a bounce
JUICED = {"bat_speed": 1.1, "ball_air": 0.8, "ball_bounce": 1.2}
PRESETS = {"moonshot": MOONSHOT, "juiced": JUICED}   # sample id -> its Arcade sets and dials
FIRE_SEED = 1931
STYLES = {
    "style-midnight": ("Scorebug Style: Midnight",
                       {"dark": "#0b1d3a", "light": "#f4f1e8", "accents": ["#c9a227", "#2f6db5", "#8a1c2b"]}),
    "style-ballpark": ("Scorebug Style: Ballpark",
                       {"dark": "#123d2a", "light": "#fbf6e6", "accents": ["#b5462f", "#e0c67a", "#5c8a4a"]}),
}
DESIGN = "Slate Bar"

# id -> (name, what it does, what the description says it needs)
SAMPLES = {
    "aluminum-bats": ("Aluminum Bats", "Every player swings the game's own aluminum bat."),
    "big-heads": ("Big Heads", "Every player whose face was made in the game gets a big head; scanned stars keep "
                  "their own heads, which the game can't resize."),
    "old-time": ("Old-Time Look", "A club of your choice wears its oldest home and road uniforms; make one for each "
                 "club you want."),
    "moonshot": ("Moonshot League", "While it is on, the Arcade mod's faster hits, thinner air, lighter gravity and "
                 "unbreakable bats are on at Moonshot's settings."),
    "juiced": ("Juiced Ball", "While it is on, hit balls come off the bat a little faster, carry farther and bounce "
               "higher, through the Arcade mod at Juiced Ball's settings."),
    "bottom-left": ("Scorebug Bottom Left", "The scorebug sits in the bottom left corner of the screen."),
    "style-midnight": (STYLES["style-midnight"][0], "The scorebug is painted navy, cream and gold."),
    "style-ballpark": (STYLES["style-ballpark"][0], "The scorebug is painted green, cream and brick red."),
    "design-slate": ("Scorebug Design: Slate Bar", "A scorebug of the manager's own design takes the place of the "
                     "game's."),
    "fireball": ("Fireball Ball", "The baseball looks like a ball of fire."),
}
NOTE = {   # a second sentence a sample's description gets
    "aluminum-bats": "Careers already under way keep their own rosters.",
    "big-heads": "Careers already under way keep their own rosters.",
    "old-time": "Careers already under way keep their own rosters.",
    "moonshot": "It needs the Arcade mod switched on too.",
    "juiced": "It needs the Arcade mod switched on too.",
}
MANAGER_ONLY = "Its roster changes work only in Show Mod Manager."
# Built and tested, but not working in a game: listed with this sentence and not made (unchecked=True makes them for
# tests and game checks). Big Heads (phase 10b, 2026-12-01): in a test game the roster's head sizes changed no head.
# What the code shows (not proven in a game): the body sizes (D_PLAYER_APP HEAD_SCALE, byte +0x13 of the looks record) go through
# f_7001731150: the byte maps to -1..1 (f_70017c2bfc), then onto the head's range in the table at 0x70028e9110
# (f_7001777324 / f_70017772ec; head -0.9..0.9), and for players listed in a PlayerTune.bin (the romfs holds
# PS4/CHARACTERS/MASTERFILES/PLAYERTUNE.BIN: 5,941 records of 0x4C bytes, id u16 at +0x48, head float at +0x18 in
# -1..1; whether the port reads it was not checked) that file's values replace the roster's. The face builder's head size,
# width and height sliders (APPEAR_VALUES 34-36) are blend-shape weights of at most 0.25 (GlobalScale, HeadScaleX/Y).
# Seen in a test game: the Blue Jays' built faces at the largest values the code reads (sliders 127, HEAD_SCALE 255)
# and the Dodgers' at the smallest (1, 0) had ordinary heads in close-ups (McAdoo, Yamamoto); both may have
# PlayerTune records, so "capped" and "overridden" weren't told apart. Next step (a code mod): the audit's gap 7.
UNCHECKED = {"big-heads": "Not ready yet: the game keeps head sizes the same, so this sample isn't offered."}


def folder_of(name: str) -> str:
    """A sample's folder name: its name without the colon Windows can't take ("Scorebug Style - Midnight")."""
    return name.replace(": ", " - ").replace(":", "-")


class SampleError(Exception):
    """A plain sentence: why the sample can't be made. Nothing was made."""


# ---- what is there ------------------------------------------------------------------------------------------------

def _has(settings, rel: str) -> bool:
    try:
        gamefiles.spelling(settings, rel)
        return True
    except gamefiles.GameFileError:
        return False


def _original(settings, rel: str) -> Path:
    try:
        return gamefiles.original(settings, rel)
    except gamefiles.GameFileError as err:
        raise SampleError(str(err)) from None


def _arcade(all_mods: list):
    """The Arcade mod in the mods folder (id "arcade", with its patch file), else None."""
    for m in all_mods:
        if m.id == ARCADE and m.patches is not None:
            return m
    return None


def _needs(settings, all_mods: list, sample_id: str, unchecked: bool = False) -> str | None:
    """Why the sample can't be made from this game (one sentence), or None."""
    if sample_id in UNCHECKED and not unchecked:
        return UNCHECKED[sample_id]
    if sample_id in ("aluminum-bats", "big-heads"):
        if not (_has(settings, rosters.ROSTERS) and _has(settings, rosters.PLAYERS)):
            return "The game's roster files (ROSTERS.BIN and PLAYERS.BIN) aren't there, so this can't be made."
        return None
    if sample_id == "old-time":
        if not (_has(settings, rosters.ROSTERS) and _has(settings, rosters.PLAYERS)):
            return "The game's roster files (ROSTERS.BIN and PLAYERS.BIN) aren't there, so this can't be made."
        if not _has(settings, UNIFORM_LIST):
            return "The game's uniform list (MLBUNIS.JSON) isn't there, so this can't be made."
        return None
    if sample_id in PRESETS:
        if _arcade(all_mods) is None:
            return f"{SAMPLES[sample_id][0]} needs the Arcade mod; add Arcade from GET MODS first."
        return None
    if sample_id in ("bottom-left", "design-slate") or sample_id in STYLES:
        if not any(_has(settings, f"NSW/UI/GAME/{t}.NSW") for t in THEMES):
            return "The game's scorebug files (NSW/UI/GAME/THEME1.NSW and the other themes) aren't there."
        return None
    if sample_id == "fireball":
        if not _has(settings, BALLS):
            return "The game's ball pictures (NSW/OBJECTS/BALLTEXTURES.TEX) aren't there, so this can't be made."
        return None
    raise SampleError("There is no sample mod by that name.")


def listing(settings, all_mods: list) -> dict:
    """Every sample: {id, name, text, made (its folder is there), why (None when it can be made), clubs (Old-Time)}.
    The Arcade presets (Moonshot League, Juiced Ball) are listed only when the Arcade mod is in the mods folder (Arcade
    is held back from releases)."""
    root = Path(settings.mods)
    out = []
    for sid, (name, text) in SAMPLES.items():
        if sid in PRESETS and _arcade(all_mods) is None:   # Arcade isn't released: no player is sent after it
            continue
        row = {"id": sid, "name": name, "text": text, "note": NOTE.get(sid),
               "made": sid != "old-time" and (root / folder_of(name)).exists(),
               "why": _needs(settings, all_mods, sid)}
        if sid == "old-time" and row["why"] is None:
            try:
                row["clubs"] = clubs(settings)
            except SampleError as err:
                row["why"] = str(err)
        out.append(row)
    return {"samples": out}


# ---- making ------------------------------------------------------------------------------------------------------

_MAKING = threading.Lock()   # one sample at a time: the work folder is cleared at the start of each


def make(settings, all_mods: list, sample_id: str, options: dict | None = None, pictures=None,
         unchecked: bool = False) -> str:
    """Build the sample into the mods folder; its mod id (the folder name, folder_of). SampleError: nothing was made
    (no folder, no selection file). `pictures`: a textures.Pictures to draw the game's ball pictures (Fireball)."""
    if sample_id not in SAMPLES:
        raise SampleError("There is no sample mod by that name.")
    with _MAKING:
        return _make(settings, all_mods, sample_id, options or {}, pictures, unchecked)


def _make(settings, all_mods: list, sample_id: str, options: dict, pictures, unchecked: bool) -> str:
    name, text = SAMPLES[sample_id]
    why = _needs(settings, all_mods, sample_id, unchecked)
    if why:
        raise SampleError(why)
    if sample_id == "old-time":
        name = f"{name}: {_club(settings, options)[1]}"
    root = Path(settings.mods)
    final = root / folder_of(name)
    if final.exists():
        raise SampleError(f"You have {name} already; remove it on MODS to make it again.")
    work = root / WORK
    shutil.rmtree(work, ignore_errors=True)        # what a make the manager was closed in left behind
    part = work / final.name
    part.mkdir(parents=True)
    try:
        description = " ".join(x for x in (text, NOTE.get(sample_id)) if x)
        meta = {"name": name, "author": AUTHOR, "version": "1", "description": description}
        extra = BUILDERS[sample_id](settings, all_mods, part, dict(options, pictures=pictures)) or {}
        meta.update(extra.get("meta", {}))
        if extra.get("manager_only"):
            meta["description"] += " " + MANAGER_ONLY
        config.write_json_atomic(part / "mod.json", meta)
        blocked = mods.blocked_reason(mods._load(part))
        if blocked:
            raise SampleError(f"{name} came out in a form the manager can't use ({blocked})")
        transfer.keep_selection(settings)    # without a selection file every mod counts as on: written first
        part.rename(final)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return final.name


def _json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    config.write_json_atomic(path, data)


def _league(settings) -> rosters.League:
    try:
        return rosters.League(_original(settings, rosters.ROSTERS).read_bytes(),
                              _original(settings, rosters.PLAYERS).read_bytes())
    except (OSError, ValueError) as err:
        raise SampleError(f"The game's roster files can't be read ({err}).") from None


def _roster_file(settings, folder: Path, file_name: str, doc: dict) -> None:
    """Writes a roster file once it carries out on the game's own league without a note."""
    notes = rosters.check_doc(doc)
    if not notes:
        lg = _league(settings)
        lg.apply_doc(doc, file_name)
        notes = lg.notes
    if notes:
        raise SampleError(f"The sample's roster file doesn't fit this game: {notes[0]}")
    _json(folder / "rosters" / file_name, doc)


# ---- rosters -----------------------------------------------------------------------------------------------------

def _aluminum_bats(settings, _all, folder: Path, _opts) -> dict:
    _roster_file(settings, folder, "aluminum-bats.json",
                 {"format": rosters.FORMAT, "teams": [], "arcade": {"teams": "all", "bat": ALUMINUM_BAT}})
    return {"manager_only": True}


def _big_heads(settings, _all, folder: Path, _opts) -> dict:
    _roster_file(settings, folder, "big-heads.json",
                 {"format": rosters.FORMAT, "teams": [], "arcade": {"teams": "all", "head_size": BIG_HEAD_SLIDER}})
    return {"manager_only": True}


# ---- Old-Time Look -----------------------------------------------------------------------------------------------

_YEAR = re.compile(r"(\d{4})")


def _uniform_list(settings) -> list:
    try:
        data = json.loads(_original(settings, UNIFORM_LIST).read_bytes().decode("utf-8-sig"))
        unis = data["uniforms"]
    except (OSError, ValueError, KeyError, TypeError):
        raise SampleError("The game's uniform list (MLBUNIS.JSON) can't be read.") from None
    return [u for u in unis if isinstance(u, dict)] if isinstance(unis, list) else []


def _oldest(unis: list, path: str, side: str) -> str | None:
    """The slot (upper case) of the club's oldest throwback for that side ("h" home, "a" road), or None."""
    best = None
    for u in unis:
        slot, label = u.get("assetname"), u.get("dpy_name")
        if u.get("uniform_path", "").upper() != path or not isinstance(slot, str) or not isinstance(label, str):
            continue
        if not re.fullmatch(r"tb\d+" + side, slot.lower()):
            continue
        m = _YEAR.search(label)
        if m and (best is None or int(m.group(1)) < best[0]):
            best = (int(m.group(1)), slot.upper())
    return best[1] if best else None


def clubs(settings) -> list[dict]:
    """The MLB clubs whose oldest throwbacks can be worn: [{"id": "AL/NYY", "name": "New York Yankees", "years"}]."""
    unis = _uniform_list(settings)
    names: dict[str, str] = {}
    for u in unis:
        path, team = u.get("uniform_path"), u.get("teamname")
        if isinstance(path, str) and isinstance(team, str) and path.upper().split("/")[0] in ("AL", "NL"):
            names.setdefault(path.upper(), team)
    out = []
    for path, team in sorted(names.items(), key=lambda kv: kv[1]):
        if _oldest(unis, path, "h") or _oldest(unis, path, "a"):
            out.append({"id": path, "name": team})
    return out


def _club_team(lg: rosters.League, path: str, team_name: str) -> int | None:
    for t in lg.teams[:rosters.MLB_TEAMS]:
        if t.full.lower() == team_name.lower():
            return t.index
    short = path.split("/")[-1].upper()
    for t in lg.teams[:rosters.MLB_TEAMS]:
        if t.short.upper() == short:
            return t.index
    return None


def _club(settings, opts) -> tuple[str, str]:
    """(uniform folder "AL/NYY", club name) of the club the player picked; SampleError when it is not in the list."""
    path = opts.get("club")
    choices = {c["id"]: c["name"] for c in clubs(settings)}
    if not isinstance(path, str) or path.upper() not in choices:
        raise SampleError("Pick one of the clubs in the list.")
    return path.upper(), choices[path.upper()]


def bare_gear(settings) -> list[str]:
    """The OLD_TIME_GEAR slots whose item 0 the game's equipment list draws as nothing (no model): only those can be
    taken off by setting them to 0. Elbow guard and sleeve in 1.0.20; gloves, glasses and wrist guards have a model."""
    try:
        items = json.loads(_original(settings, EQUIPMENT).read_bytes().decode("utf-8-sig"))["eqlist"]
    except (SampleError, OSError, ValueError, KeyError, TypeError):
        return []
    bare = set()
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and item.get("style") == 0 and not str(item.get("modelname") or "").strip():
            bare.add(item.get("type"))
    return [k for k in OLD_TIME_GEAR if GEAR_TYPES[k] in bare]


def _old_time(settings, _all, folder: Path, opts) -> dict:
    path, club = _club(settings, opts)
    unis = _uniform_list(settings)
    copied = 0
    for side, slot in (("h", "HOME"), ("a", "AWAY")):
        old = _oldest(unis, path, side)
        if old is None:
            continue
        for pack in UNIFORM_PACKS:
            src, dest = f"NSW/UNIFORMS/{path}/{old}/{pack}", f"NSW/UNIFORMS/{path}/{slot}/{pack}"
            if not (_has(settings, src) and _has(settings, dest)):
                continue
            target = folder / "romfs" / gamefiles.spelling(settings, dest)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(_original(settings, src), target)
            copied += 1
    if not copied:
        raise SampleError(f"The game has no old uniforms for {club} that fit its home and road slots.")
    text = f"{club} wear their oldest home and road uniforms"
    gear = bare_gear(settings)
    if gear:
        lg = _league(settings)
        team = _club_team(lg, path, club)
        if team is None:
            raise SampleError(f"{club} isn't in the game's rosters, so this can't be made.")
        ids = [lg.players[n - 1].id for n in lg.roster_of(team).slots if n]
        once = {i for i in ids if ids.count(i) == 1 and i != 65535}
        players = [{"id": i, "gear": {k: 0 for k in gear}} for i in ids if i in once]
        _roster_file(settings, folder, "old-time.json",
                     {"format": rosters.FORMAT, "teams": [{"team": lg.teams[team].full, "players": players}]})
        words = [GEAR_WORDS[k] for k in gear]
        text += ", and their players' " + (" and ".join(words) if len(words) < 3
                                           else ", ".join(words[:-1]) + " and " + words[-1]) + " come off"
    return {"meta": {"description": text + ". " + NOTE["old-time"]}}


# ---- Moonshot League, Juiced Ball --------------------------------------------------------------------------------

def _preset(sample_id: str):
    return lambda settings, all_mods, folder, opts: _arcade_preset(settings, all_mods, sample_id)


def _arcade_preset(settings, all_mods, sample_id: str) -> dict:
    """A preset over the Arcade mod: while this mod is on, its Arcade sets are on and their dials at the preset's
    values (codemods.load_state reads "code_settings"); it has no code of its own, so it needs no build."""
    from . import patchsets
    arcade = _arcade(all_mods)
    try:
        text = Path(arcade.patches).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise SampleError("The Arcade mod's patch file can't be read.") from None
    names = {n for n, _env, _default in patchsets.read_sets(text)}
    dials = patchsets.declared_dials(text)
    sets, values = {}, {}
    title = SAMPLES[sample_id][0]
    for name, value in PRESETS[sample_id].items():
        if name not in names:
            raise SampleError(f"The Arcade mod in your mods folder doesn't have all the switches {title} uses; "
                              "update Arcade first.")
        sets[f"{arcade.id}/{name}"] = True
        if value is not None:
            f = dials.get(name)
            if f is None or not float(f[2]) <= value <= float(f[3]):
                raise SampleError(f"The Arcade mod's dials don't reach {title}'s settings; update Arcade first.")
            values[f"{arcade.id}/{name}"] = value
    return {"meta": {"needs": [arcade.id], "code_settings": {"sets": sets, "dials": values}}}


# ---- scorebug ----------------------------------------------------------------------------------------------------

def _themes(settings) -> list[tuple[str, str, bytes]]:
    """(theme, layout path, original bytes) of every scorebug theme the game has whose scorebug can be read."""
    from . import scoreboards
    from .layouts import assh
    out = []
    for t in THEMES:
        if not _has(settings, f"NSW/UI/GAME/{t}.NSW"):
            continue
        try:
            rel, data = scoreboards.original_layout(settings, t)
            if assh.Layout(data).find(SCOREBUG) is None:
                continue
        except (scoreboards.ScoreboardError, assh.LayoutError, OSError):
            continue
        out.append((t, rel, data))
    if not out:
        raise SampleError("None of the game's scorebug files can be read, so this can't be made.")
    return out


def _check_entries(rel: str, original: bytes, items: list) -> None:
    from . import scoreboards
    from .layouts import recipe
    for e in items:
        why = recipe.problem(e)
        if why:
            raise SampleError("The sample's scorebug change doesn't fit this game.")
    try:
        scoreboards.built(rel, original, items)
    except scoreboards.ScoreboardError as err:
        raise SampleError(f"The sample's scorebug change doesn't fit this game: {err}") from None


def _bottom_left(settings, _all, folder: Path, _opts) -> dict:
    from .layouts import assh, scene
    items = []
    for _t, rel, data in _themes(settings):
        lay = assh.Layout(data)
        frame = next((o for o in scene.overlays(lay) if o["name"].lower() == SCOREBUG.lower()), None)
        if frame is None:
            continue
        e = {"file": rel, "asset": SCOREBUG, "x": MARGIN, "y": round(SCREEN_H - frame["h"] - MARGIN)}
        _check_entries(rel, data, [e])
        items.append(e)
    if not items:
        raise SampleError("None of the game's scorebugs can be moved, so this can't be made.")
    _json(folder / "layouts" / "bottom-left.json", items)
    return {}


def _style(sample_id: str):
    def build(settings, _all, folder: Path, _opts) -> dict:
        from .layouts import assh, palette
        _name, pal = STYLES[sample_id]
        items = []
        for _t, rel, data in _themes(settings):
            lay = assh.Layout(data)
            rules = palette.match(palette.counts(lay, [lay.find(SCOREBUG)]), pal)
            if not rules:
                continue
            e = {"file": rel, "asset": SCOREBUG, "colours": rules}
            _check_entries(rel, data, [e])
            items.append(e)
        if not items:
            raise SampleError("The game's scorebugs have no colours this style can repaint.")
        _json(folder / "layouts" / f"{sample_id}.json", items)
        return {}
    return build


def _design(settings, _all, folder: Path, _opts) -> dict:
    from . import scoredesigns
    from .layouts import design as dz
    from .scoreboards import ScoreboardError
    d = dz.STARTERS[DESIGN]
    saved = 0
    for t, _rel, _data in _themes(settings):
        try:
            _r, entry, pics = scoredesigns.design_entry(settings, t, d)
            scoredesigns.save_design(settings, folder, t, entry, pics, folder)
        except ScoreboardError as err:
            raise SampleError(f"The design doesn't fit this game's scorebug: {err}") from None
        saved += 1
    if not saved:
        raise SampleError("The design doesn't fit any of the game's scorebugs.")
    return {}


# ---- Fireball Ball -----------------------------------------------------------------------------------------------

def _hash(x: int, y: int, seed: int) -> float:
    n = (x * 374761393 + y * 668265263 + seed * 2147483647) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    return ((n ^ (n >> 16)) & 0xFFFF) / 65535.0


def _noise(u: float, v: float, cells: int, seed: int) -> float:
    """Value noise that wraps around in u and v (the ball's picture wraps), 0..1."""
    x, y = u * cells, v * cells
    x0, y0 = int(math.floor(x)), int(math.floor(y))
    fx, fy = x - x0, y - y0
    sx, sy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    a, b = _hash(x0 % cells, y0 % cells, seed), _hash((x0 + 1) % cells, y0 % cells, seed)
    c, d = _hash(x0 % cells, (y0 + 1) % cells, seed), _hash((x0 + 1) % cells, (y0 + 1) % cells, seed)
    return (a + (b - a) * sx) + ((c + (d - c) * sx) - (a + (b - a) * sx)) * sy


FIRE = ((0.0, (60, 4, 0)), (0.35, (170, 20, 0)), (0.6, (240, 90, 0)), (0.8, (255, 170, 20)), (1.0, (255, 245, 170)))


def _fire_colour(t: float) -> tuple[int, int, int]:
    t = min(max(t, 0.0), 1.0)
    for (t0, c0), (t1, c1) in zip(FIRE, FIRE[1:]):
        if t <= t1:
            k = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
            return tuple(round(a + (b - a) * k) for a, b in zip(c0, c1))
    return FIRE[-1][1]


_FIRE_CACHE: dict = {}


def fire_picture(w: int, h: int, seed: int = FIRE_SEED) -> bytes:
    """RGBA bytes of a w x h fire picture: flames rising in v, made of four octaves of wrapping value noise."""
    if (w, h, seed) in _FIRE_CACHE:
        return _FIRE_CACHE[(w, h, seed)]
    out = bytearray(w * h * 4)
    i = 0
    for y in range(h):
        v = y / h
        for x in range(w):
            u = x / w
            n = (_noise(u, v, 4, seed) * 0.5 + _noise(u, v, 8, seed + 1) * 0.25
                 + _noise(u, v, 16, seed + 2) * 0.15 + _noise(u, v, 32, seed + 3) * 0.1)
            heat = n * 1.4 - 0.15 + 0.25 * math.sin(2 * math.pi * (u * 3 + n))
            r, g, b = _fire_colour(heat)
            out[i:i + 4] = bytes((r, g, b, 255))
            i += 4
    _FIRE_CACHE.clear()      # one size kept: the ball pictures share one
    _FIRE_CACHE[(w, h, seed)] = bytes(out)
    return _FIRE_CACHE[(w, h, seed)]


BALL_WAIT = 120     # seconds the texture worker may take to draw a ball picture


def _ball_picture(settings, pictures, rel: str, index: int) -> tuple[int, int, bytes] | None:
    """The game's ball picture drawn by the texture worker (textures.Pictures "full"), or None when it can't be."""
    try:
        st = pictures.one(settings, rel, "full", index)
        end = time.monotonic() + BALL_WAIT
        while st.get("running") and time.monotonic() < end:
            time.sleep(0.2)
            st = pictures.status(st["job"])
        path = pictures.picture(settings, rel, "full", index)
        return png.read(path) if path is not None else None
    except Exception:   # the worker or the picture: either way there is nothing to lay the fire on
        return None


def fire_over(w: int, h: int, rgba: bytes) -> bytes:
    """Our fire laid over a picture's light and dark: each pixel's fire colour times its lightness against the
    picture's light leather (its 90th percentile), so seams and stitching stay darker lines in the fire."""
    fire = fire_picture(w, h)
    lum = [(rgba[i] * 299 + rgba[i + 1] * 587 + rgba[i + 2] * 114) // 1000 for i in range(0, len(rgba), 4)]
    top = max(1, sorted(lum)[int(len(lum) * 0.9) - 1 if len(lum) > 1 else 0])
    out = bytearray(len(fire))
    for k, y in enumerate(lum):
        f = min(1.0, y / top) ** 1.5
        f = 0.2 + 0.8 * f
        i = k * 4
        out[i:i + 4] = bytes((round(fire[i] * f), round(fire[i + 1] * f), round(fire[i + 2] * f), 255))
    return bytes(out)


def _fireball(settings, _all, folder: Path, opts) -> dict:
    rel = gamefiles.spelling(settings, BALLS)
    try:
        table = tx12.read_table(_original(settings, rel))
    except tx12.TexError as err:
        raise SampleError(f"The game's ball pictures can't be read ({err}).") from None
    pictures = opts.get("pictures")
    if pictures is None:
        from . import textures
        pictures = textures.Pictures()
    made = {}
    for e in table:
        if not BALL_NAME.match(e.name) or not tx12.writable(e.fmt) or e.name in made:
            continue
        drawn = _ball_picture(settings, pictures, rel, e.index)
        if drawn is None or drawn[:2] != (e.width, e.height):
            raise SampleError("The manager can't draw the game's ball picture (the texture worker needs the Fastball "
                              "setup folder), so Fireball Ball can't be made.")
        dest = folder / "textures" / rel / f"{e.name}.png"
        dest.parent.mkdir(parents=True, exist_ok=True)
        png.write(dest, e.width, e.height, fire_over(*drawn))
        made[e.name] = (e.width, e.height)
    if not made:
        raise SampleError("The game's ball pictures are in a form the manager can't write.")
    return {}


BUILDERS = {"aluminum-bats": _aluminum_bats, "big-heads": _big_heads, "old-time": _old_time, "moonshot": _preset("moonshot"),
            "juiced": _preset("juiced"),
            "bottom-left": _bottom_left, "style-midnight": _style("style-midnight"),
            "style-ballpark": _style("style-ballpark"), "design-slate": _design, "fireball": _fireball}
