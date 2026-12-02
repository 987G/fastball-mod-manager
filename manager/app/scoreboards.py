"""The SCOREBOARDS screen's manager side: themes, overlays drawn for a pretend game, and saving edits as MTSM recipes.

The sandbox keeps the player's edits as one "state" for one overlay of one theme:

  {"move": {"x", "y", "scale"}, "pieces": [rules], "colours": [rules], "text": {...}, "nodes": [single-piece edits]}

entries() turns it into recipe entries (MTSM's layouts/*.json): the single-piece edits become a style (`of` + `runs`,
the bytes they change in the game's own layout), everything else one entry {"file", "asset", x, y, scale, pieces,
colours, text}. The preview is drawn from exactly what recipe.Build makes of those entries, so what the page shows is
what Play writes. SAVE TO MY MOD writes the entries to `layouts/<theme>-<overlay>.json` of the Saving-to mod; SAVE AS
STYLE makes a mod "Scorebug: <name>" holding one style of the whole result plus the repainted pictures of the theme's
pack. Nothing here writes the game.
"""
from __future__ import annotations

import json
import re
import shutil
import struct
import threading
from pathlib import Path

from . import config, gamefiles, saving, textures
from .layouts import assh, edits, lang, query, recipe, scene
from .tex import tx12

THEMES = [("THEME1", "Theme 1"), ("THEME2", "Theme 2"), ("THEME3", "Theme 3"), ("THEME4", "Theme 4"),
          ("THEMEMOMENTS", "Moments")]
FOLDER = "NSW/UI/GAME/"
LOGO2 = "NSW/UI/ART/TEXTURES/LOGO2.TEX"
STATE_KEYS = {"move", "pieces", "colours", "text", "nodes"}
MAX_NAME = 40
# The pretend game's team colours: the clubs' published brand colours (not read from the game); any club not here
# takes its tile logo's average from the game's LOGO4 pack.
CLUB_COLOURS = {
    "bal": ("#df4601", "#000000"), "bos": ("#bd3039", "#0c2340"), "nyy": ("#0c2340", "#c4ced3"),
    "tb": ("#092c5c", "#8fbce6"), "tor": ("#134a8e", "#1d2d5c"), "cws": ("#27251f", "#c4ced4"),
    "cle": ("#00385d", "#e50022"), "det": ("#0c2340", "#fa4616"), "kc": ("#004687", "#bd9b60"),
    "min": ("#002b5c", "#d31145"), "hou": ("#002d62", "#eb6e1f"), "laa": ("#ba0021", "#003263"),
    "ath": ("#003831", "#efb21e"), "sea": ("#0c2c56", "#005c5c"), "tex": ("#003278", "#c0111f"),
    "atl": ("#13274f", "#ce1141"), "mia": ("#00a3e0", "#ef3340"), "nym": ("#002d72", "#ff5910"),
    "phi": ("#e81828", "#002d72"), "was": ("#ab0003", "#14225a"), "chc": ("#0e3386", "#cc3433"),
    "cin": ("#c6011f", "#000000"), "mil": ("#12284b", "#ffc52f"), "pit": ("#27251f", "#fdb827"),
    "stl": ("#c41e3a", "#0c2340"), "az": ("#a71930", "#e3d4ad"), "col": ("#33006f", "#c4ced4"),
    "lad": ("#005a9c", "#ef3e42"), "sd": ("#2f241d", "#ffc425"), "sf": ("#fd5a1e", "#27251f"),
}


class ScoreboardError(Exception):
    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


# ---- reading the game's files (cached by path, size and time) ---------------------------------------------------

_CACHE: dict = {}
_LOCK = threading.Lock()


def _cached(path: Path, make):
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns, make.__name__)
    with _LOCK:
        hit = _CACHE.get(key)
    if hit is None:
        hit = make(path)
        with _LOCK:
            if len(_CACHE) > 40:
                _CACHE.clear()
            _CACHE[key] = hit
    return hit


def _bytes(path: Path) -> bytes:
    return path.read_bytes()


def _lang(path: Path) -> lang.Text:
    return lang.read(path.read_bytes())


def _table(path: Path) -> dict:
    """{name hash: {"index", "name", "width", "height", "drawable"}} of a texture pack (first of each name)."""
    out: dict = {}
    for e in tx12.read_table(path):
        out.setdefault(assh.name_hash(e.name), {"index": e.index, "name": e.name, "width": e.width,
                                                "height": e.height, "drawable": textures.drawable(e)})
    return out


BROADCAST = [("PRESOSDS1", "Broadcast 1"), ("PRESOSDS2", "Broadcast 2"), ("PRESOSDS3", "Broadcast 3"),
             ("PRESOSDS4", "Broadcast 4"), ("PRESOSDSMOMENTS", "Broadcast Moments")]
_BOARD = re.compile(r"BOARD:([A-Z0-9_]{1,40})/([A-Z0-9_]{1,60})")


def _theme_rel(theme) -> str:
    """The layout file a screen id names: a theme ("THEME1"), a broadcast pack ("PRESOSDS1") or a park's board
    ("BOARD:ARZ/ARZ_HRD" -> NSW/STADIUMS/ARZ/SCOREBOARD/ARZ_HRD.NSW)."""
    names = [t for t, _ in THEMES]
    if theme in names:
        return FOLDER + theme + ".NSW"
    if theme in [t for t, _ in BROADCAST]:
        return FOLDER + "PRES/" + theme + ".NSW"
    m = _BOARD.fullmatch(theme) if isinstance(theme, str) else None
    if m:
        return f"NSW/STADIUMS/{m.group(1)}/SCOREBOARD/{m.group(2)}.NSW"
    raise ScoreboardError("That is not one of the game's scorebug themes.")


def _original(settings, rel) -> Path:
    try:
        return gamefiles.original(settings, rel)
    except gamefiles.GameFileError as err:
        raise ScoreboardError(str(err), err.code) from None


def original_layout(settings, theme) -> tuple[str, bytes]:
    rel = _theme_rel(theme)
    return rel, _cached(_original(settings, rel), _bytes)


def _words(settings) -> query.Words:
    module = Path(settings.game) / "game" / "exefs" / "main"
    try:
        return _cached(module, lambda p: query.Words.from_module(p, Path(settings.state) / "cache"))
    except (OSError, ValueError):
        return query.Words({})


def _text(settings, theme) -> lang.Text:
    try:
        return _cached(_original(settings, _theme_rel(theme)[:-4] + ".LANG_EN"), _lang)
    except (ScoreboardError, OSError):
        return lang.Text()


def _pack_table(settings, rel) -> dict:
    try:
        return _cached(_original(settings, rel), _table)
    except (ScoreboardError, OSError, tx12.TexError):
        return {}


# ---- themes and teams --------------------------------------------------------------------------------------------

def themes(settings) -> dict:
    out = []
    for theme, label in THEMES:
        try:
            gamefiles.spelling(settings, FOLDER + theme + ".NSW")
            ok = True
        except gamefiles.GameFileError:
            ok = False
        out.append({"id": theme, "label": label, "ok": ok})
    return {"themes": out}


def theme(settings, theme_id) -> dict:
    rel, data = original_layout(settings, theme_id)
    try:
        lay = assh.Layout(data)
    except assh.LayoutError as err:
        raise ScoreboardError(str(err)) from None
    overlays = scene.overlays(lay)
    if not overlays:    # a park's board: its screens are drawn at their own size, not on a 1920 x 1080 screen
        from .layouts import palette
        for a in palette.screens(lay):
            nodes = lay.nodes(a)
            if nodes:
                overlays.append({"name": a.seen, "hash": f"{a.hash:08x}", "x": 0, "y": 0, "w": nodes[0].w,
                                 "h": nodes[0].h, "pieces": len(nodes), "board": True})
    return {"theme": theme_id, "file": rel, "pack": rel[:-4] + ".TEX", "overlays": overlays}


def teams(settings) -> dict:
    """The clubs of the pretend game: [{"abbr", "id", "colour", "colour2"}] in the game's club order (the order of
    the flat logos), plus every other club with a logo."""
    table = _pack_table(settings, LOGO2)
    tiles = _tile_averages(settings)
    names = sorted(((v["index"], v["name"]) for v in table.values()), key=lambda x: x[0])
    out, seen = [], set()
    for _i, name in names:
        m = re.fullmatch(r"logo2_([a-z0-9]+)", name.lower())
        if not m or m.group(1) in seen or m.group(1) in ("al", "nl"):
            continue
        abbr = m.group(1)
        seen.add(abbr)
        colour, colour2 = CLUB_COLOURS.get(abbr, (None, "#ffffff"))
        if colour is None:
            colour = tiles.get(f"logo4_{abbr}", "#808080")
        out.append({"abbr": abbr.upper(), "id": len(out), "colour": colour, "colour2": colour2,
                    "cc": assh.name_hash(f"logo2_{abbr}_cc") in table})
    return {"teams": out}


def _averages(path: Path) -> dict:
    return {e.name.lower(): "#" + "".join(f"{max(0, min(255, round(v * 255))):02x}" for v in e.average[:3])
            for e in tx12.read_table(path) if e.average}


def _tile_averages(settings) -> dict:
    """{texture name: average colour} of the tile logos (LOGO4), the pack's table read once (and cached)."""
    try:
        return _cached(_original(settings, LOGO2.replace("LOGO2", "LOGO4")), _averages)
    except (ScoreboardError, OSError, tx12.TexError):
        return {}


# ---- the sandbox's state -> recipe entries -> bytes ----------------------------------------------------------------

def _check_state(state) -> dict:
    if state is None:
        return {}
    if not isinstance(state, dict) or not set(state) <= STATE_KEYS:
        raise ScoreboardError("The scorebug edits can't be read.")
    return state


def _runs(a: bytes, b: bytes) -> list:
    """The bytes b changes in a, as [offset, hex] runs (changes up to 8 bytes apart joined)."""
    runs, i, n = [], 0, min(len(a), len(b))
    while i < n:
        if a[i] == b[i]:
            i += 1
            continue
        start = end = i
        while i < n:
            if a[i] != b[i]:
                end = i
                i += 1
            elif i - end <= 8:
                i += 1
            else:
                break
        runs.append([start, b[start:end + 1].hex()])
    return runs


def _scaling(rel: str, asset: str, original: bytes, move) -> tuple[float, dict, set, int | None]:
    """With SCALE set (assh.Layout.resize_overlay): (the factor, {copy hash: the asset it was copied from}, the body
    offsets of the overlay's pieces under its frame, the overlay's hash); (1, {}, set(), None) without."""
    s = move.get("scale") if isinstance(move, dict) else None
    if not isinstance(s, (int, float)) or isinstance(s, bool) or s == 1 or not recipe._in_range("scale", s):
        return 1, {}, set(), None
    b = _build(rel, original, [{"file": rel, "asset": asset, "scale": s}])
    back = {assh.name_hash(name): src for src, name in b.lay.copies}
    lay = assh.Layout(original)
    top = lay.find(asset)
    frame = lay.frame(top) if top is not None else None
    inside = {n.off - top.body for n in lay._subtree(top, frame)[1:]} if frame is not None else set()
    return s, back, inside, (top.hash if top is not None else None)


def _game_terms(out: dict, scaling) -> None:
    """Each drawn piece's key in the game's own terms ("edit": a piece shown from a scaled copy is keyed by the asset
    it was copied from, same offset) and, for a resized piece, the factor it is drawn at ("scaled"). The page keeps
    its edits under "edit" and in unscaled values, so they hold whatever SCALE is set to later."""
    s, back, inside, top = scaling
    for n in out["nodes"]:
        h, off = n["key"].split(":")
        h = int(h, 16)
        n["edit"] = f"{back.get(h, h):08x}:{off}"
        if s != 1 and (h in back or (h == top and int(off) in inside)):
            n["scaled"] = s


def _unscaled(rel: str, asset: str, original: bytes, move: dict, nodes: list) -> list:
    """Single-piece edits put in terms of the game's own layout: a key that names a scaled copy (as the screen once
    drew it) goes back to the asset it was copied from. Values are kept as given: the page stores them unscaled."""
    s, back, _inside, _top = _scaling(rel, asset, original, move)
    if not back:
        return nodes
    out = []
    for e in nodes:
        try:
            h = int(e["asset"], 16)
        except (TypeError, KeyError, ValueError):
            out.append(e)
            continue
        out.append(dict(e, asset=f"{back.get(h, h):08x}") if h in back else e)
    return out


def entries(rel: str, asset: str, original: bytes, state) -> list[dict]:
    """The recipe entries the sandbox's state stands for (checked; ScoreboardError with a plain sentence)."""
    state = _check_state(state)
    out = []
    move = state.get("move") or {}
    if isinstance(move, dict) and "scale" in move and move["scale"] is not None and (
            isinstance(move["scale"], bool) or not recipe._in_range("scale", move["scale"])):
        raise ScoreboardError("SCALE must be a number from 0.25 to 4.")
    if state.get("nodes"):
        try:
            nodes = _unscaled(rel, asset, original, move, state["nodes"])
            lay = edits.apply_nodes(assh.Layout(original), nodes)
        except (edits.EditError, assh.LayoutError) as err:
            raise ScoreboardError(str(err)) from None
        runs = _runs(original, lay.bytes())
        if runs:
            out.append({"file": rel, "of": recipe.sha1(original), "runs": runs})
    e: dict = {"file": rel, "asset": asset}
    if not isinstance(move, dict) or not set(move) <= {"x", "y", "scale"}:
        raise ScoreboardError("The overlay's place can't be read.")
    for k in ("x", "y", "scale"):
        if move.get(k) is not None:
            e[k] = move[k]
    for k in ("pieces", "colours", "text"):
        if state.get(k):
            e[k] = state[k]
    if len(e) > 2:
        out.append(e)
    for entry in out:
        why = recipe.problem(entry)
        if why:
            raise ScoreboardError("These edits can't be saved: one of them is outside what a scorebug recipe can "
                                  "hold.")
    return out


def _build(rel: str, original: bytes, items: list[dict]) -> recipe.Build:
    b = recipe.Build(original, original, rel)
    try:
        for entry in items:
            b.apply(entry, "These edits")
    except recipe.RecipeError as err:
        raise ScoreboardError(str(err)) from None
    return b


def built(rel: str, original: bytes, items: list[dict]) -> bytes:
    return _build(rel, original, items).bytes()


def _game(body) -> query.Game:
    return query.Game.from_dict(body.get("game") if isinstance(body, dict) else None)


def _overlay(lay: assh.Layout, name) -> assh.Asset:
    if not isinstance(name, str) or not name:
        raise ScoreboardError("Pick an overlay to draw.")
    a = lay.find(name)
    if a is None:
        raise ScoreboardError(f"This theme has no overlay called {name}.")
    return a


_UNDRAWABLE = "This screen layout can't be drawn: the manager can't read part of it."


def draw(settings, body: dict, mine_root: Path | None = None, saved: list | None = None) -> dict:
    """`saved`: recipe entries already in the Saving-to mod for this file (a park's board colours), drawn first."""
    try:
        return _draw(settings, body, mine_root, saved)
    except (assh.LayoutError, struct.error, OverflowError) as err:
        raise ScoreboardError(str(err) if isinstance(err, assh.LayoutError) else _UNDRAWABLE) from None


def _draw(settings, body: dict, mine_root: Path | None = None, saved: list | None = None) -> dict:
    """The draw list of one overlay with the state's edits, for a pretend game; with texture and logo indices."""
    theme_id = body.get("theme")
    rel, original = original_layout(settings, theme_id)
    asset_name = body.get("asset")
    items = entries(rel, asset_name, original, body.get("state"))
    try:
        lay = assh.Layout(built(rel, original, [e for e in saved or [] if recipe.target(e) == rel.upper()
                                                and not recipe.problem(e)] + items),
                          aliases=assh.Layout(original).aliases)   # old names: from the game's own file
    except assh.LayoutError as err:
        raise ScoreboardError(str(err)) from None
    a = _overlay(lay, asset_name)
    forced = body.get("forced") if isinstance(body.get("forced"), dict) else {}
    out = scene.build(lay, a, _game(body), _words(settings), _text(settings, theme_id), forced)
    _game_terms(out, _scaling(rel, asset_name, original, (body.get("state") or {}).get("move")
                              if isinstance(body.get("state"), dict) else None))
    decorate(settings, out, rel, lay, a, mine_root)
    out["entries"] = items
    return out


def decorate(settings, out: dict, rel: str, lay: assh.Layout, a: assh.Asset, mine_root: Path | None) -> None:
    """Adds to a draw list what the page needs to paint it: texture and logo pictures, animations, the frame."""
    pack = rel[:-4] + ".TEX"
    table = _pack_table(settings, pack)
    mine = set(textures._mod_names(mine_root, pack)) if mine_root else set()
    out["pack"] = pack
    out["textures"] = {h: dict(table.get(int(h, 16)) or {"index": None, "name": None},
                               mine=(table.get(int(h, 16)) or {}).get("name", "").lower() in mine)
                       for h in out["textures"]}
    logos = []
    for lg in out["logos"]:
        table = _pack_table(settings, lg["pack"])
        use = lg["name"]
        t = table.get(assh.name_hash(use))
        if t is None and use.endswith("_cc"):     # a club without a City Connect logo shows its usual one
            use = use[:-3]
            t = table.get(assh.name_hash(use))
        logos.append(dict(lg, use=use, index=t["index"] if t else None))
    out["logos"] = logos
    out["animations"] = scene.animations(lay, a, _words(settings))
    out["scene"] = scene.default_scene(lay, a)
    out["frame"] = None
    f = lay.frame(a)
    if f is not None:
        out["frame"] = {"key": scene.key(a, f), "x": f.x, "y": f.y, "w": f.w, "h": f.h}


def tracks(settings, body: dict) -> dict:
    try:
        return _tracks(settings, body)
    except (assh.LayoutError, struct.error, OverflowError) as err:
        raise ScoreboardError(str(err) if isinstance(err, assh.LayoutError) else _UNDRAWABLE) from None


def _tracks(settings, body: dict) -> dict:
    theme_id = body.get("theme")
    rel, original = original_layout(settings, theme_id)
    lay = assh.Layout(built(rel, original, entries(rel, body.get("asset"), original, body.get("state"))),
                      aliases=assh.Layout(original).aliases)
    a = _overlay(lay, body.get("asset"))
    index = body.get("index")
    out = scene.tracks(lay, a, index) if isinstance(index, int) else None
    if out is None:
        raise ScoreboardError("That animation is not in this overlay.")
    return out


# ---- saving ----------------------------------------------------------------------------------------------------

def recipe_name(theme_id: str, asset: str) -> str:
    return f"{theme_id.lower()}-{re.sub(r'[^a-z0-9]+', '-', asset.lower()).strip('-') or 'overlay'}.json"


def check_save(settings, body) -> tuple[str, str, list]:
    """(theme, recipe file name, entries) a save would write; refused before any mod is made."""
    theme_id = body.get("theme")
    rel, original = original_layout(settings, theme_id)
    asset = body.get("asset")
    lay = assh.Layout(original)
    _overlay(lay, asset)
    items = entries(rel, asset, original, body.get("state"))
    built(rel, original, items)      # refuses here, not at Play
    return theme_id, recipe_name(theme_id, asset), items


def save_recipe(folder: Path, name: str, items: list, state) -> dict:
    """The entries as the mod's layouts/<name> and the sandbox's own state beside it (<name minus .json>.sandbox,
    which recipe readers skip), so the sandbox opens on it again; both taken out when there are no entries."""
    path = Path(folder) / "layouts" / name
    side = path.with_suffix(".sandbox")
    if not items:
        path.unlink(missing_ok=True)
        side.unlink(missing_ok=True)
        return {"saved": None}
    path.parent.mkdir(parents=True, exist_ok=True)
    config.write_json_atomic(path, items)
    config.write_json_atomic(side, _check_state(state))
    return {"saved": f"layouts/{name}"}


def check_style(settings, body) -> tuple[str, dict, list]:
    """(the new mod's folder name, its mod.json, its one style entry); refused before anything is made."""
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ScoreboardError("Give the style a name.")
    name = " ".join(name.split())[:MAX_NAME].rstrip(". ")   # Windows drops trailing dots and spaces
    if not name:
        raise ScoreboardError("Give the style a name.")
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        raise ScoreboardError("A style's name can't hold any of these: < > : \" / \\ | ? *")
    theme_id = body.get("theme")
    rel, original = original_layout(settings, theme_id)
    asset = body.get("asset")
    _overlay(assh.Layout(original), asset)
    b = _build(rel, original, entries(rel, asset, original, body.get("state")))
    final = b.bytes()
    # SCALE copies the instanced pieces (assh.Layout.resize_overlay): the style lists them, made before its bytes
    copies = [[f"{src & 0xFFFFFFFF:08x}", name] for src, name in b.lay.copies]
    start = assh.Layout(original)
    for src, name in copies:
        start.clone(int(src, 16), name)
    runs = _runs(start.bytes(), final)
    if not runs:
        raise ScoreboardError("Nothing is changed yet, so there is no style to save.")
    folder = "Scorebug - " + name
    if (Path(settings.mods) / folder).exists():
        raise ScoreboardError(f"There is already a style called {name}; pick another name.")
    meta = {"name": f"Scorebug: {name}", "author": "", "version": "1",
            "description": f"A scorebug style for {dict(THEMES + BROADCAST).get(theme_id, theme_id)} made in the manager's Scoreboards screen."}
    style = {"file": rel, "of": recipe.sha1(original), "runs": runs, **({"clones": copies} if copies else {})}
    why = recipe.problem(style)   # checked as Play checks it, so a saved style is never one Play blocks
    if why:
        raise ScoreboardError(why)
    return folder, meta, [style]


def make_style(settings, folder: str, meta: dict, items: list, pictures: Path | None, pack: str) -> Path:
    """The style mod's folder: mod.json, layouts/style.json and the repainted pictures of `pack` (from the Saving-to
    mod's textures folder). Removed again if anything fails."""
    root = Path(settings.mods) / folder
    root.mkdir(parents=True)
    try:
        config.write_json_atomic(root / "mod.json", meta)
        (root / "layouts").mkdir()
        config.write_json_atomic(root / "layouts" / "style.json", items)
        src = Path(pictures) / pack if pictures else None
        if src is not None and src.is_dir():
            dest = root / "textures" / pack
            for png in sorted(src.iterdir()):
                if png.is_file() and png.suffix.lower() == ".png":
                    dest.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(png, dest / png.name)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return root


def others_touching(settings, all_mods: list, on_ids, target_id: str, rel: str) -> list[str]:
    """Names of the switched-on mods before `target_id` in the library (all of them when it is not in the library
    yet) that change layout `rel` (a whole file or a recipe): a style in `target_id` starts from the game's own file,
    so their changes don't show."""
    from . import library
    order = [m for m in library.ordered(all_mods, settings) if m.id in set(on_ids)]
    ids = [m.id for m in order]
    before = order[:ids.index(target_id)] if target_id in ids else order
    out = []
    for m in before:
        if m.id == target_id:
            continue
        try:   # a mod folder that can't be read is left out: the save itself already worked
            hit = bool(m.romfs) and (Path(m.romfs) / rel).is_file()
            if not hit and m.layouts is not None:
                for path in recipe.files(m.layouts):
                    try:
                        hit = any(recipe.target(e) == rel.upper() for e in recipe.read(path))
                    except recipe.RecipeError:
                        continue
                    if hit:
                        break
        except OSError:
            continue
        if hit:
            out.append(m.name)
    return out


def style_warning(names: list[str]) -> str | None:
    if not names:
        return None
    who = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return (f"This replaces the game's whole scorebug file, so {who}'s scorebug changes won't show while this mod "
            f"comes after it.")


def saving_kind(settings, theme_id) -> str:
    return textures.kind_of_pack(_theme_rel(theme_id)[:-4] + ".TEX")


def overlay_alias(settings, theme_id, asset) -> str:
    """The overlay's old name (assh.Layout.aliases), "" when it has none or isn't found."""
    try:
        a = assh.Layout(original_layout(settings, theme_id)[1]).find(asset) if isinstance(asset, str) and asset else None
    except (ScoreboardError, assh.LayoutError):
        return ""
    return a.alias if a is not None else ""


def saved_name(folder: Path | None, theme_id: str, asset: str, alias: str = "") -> str:
    """The recipe file this overlay's saves go to: the one named after its old name when the mod has that one and
    not one under its name (a save made before names were read from the text section), else its own."""
    own = recipe_name(theme_id, asset)
    if folder is None or not alias:
        return own
    old = recipe_name(theme_id, alias)
    layouts = Path(folder) / "layouts"
    return old if (layouts / old).is_file() and not (layouts / own).is_file() else own


def read_saved(folder: Path | None, theme_id: str, asset: str, alias: str = "") -> dict:
    """The sandbox state last saved into the Saving-to mod for this overlay ({} when none)."""
    if folder is None:
        return {}
    side = (Path(folder) / "layouts" / saved_name(folder, theme_id, asset, alias)).with_suffix(".sandbox")
    try:
        return _check_state(json.loads(side.read_text(encoding="utf-8")))
    except (OSError, ValueError, ScoreboardError):
        return {}
