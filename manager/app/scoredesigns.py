"""The SCOREBOARDS screen's designs, boards and packages (phase 7b), manager side.

Designs (layouts/design.py) are drawn by compiling them into the game's own layout in memory (layouts/compile.py)
and drawing the overlay they replace (layouts/scene.py), so the preview is what Play writes. A design's own pictures
live in the manager's state (`state/designs/<name>/`) while it is edited; SAVE TO MY MOD writes into the Saving-to
mod:

  layouts/design-<screen>.json   [{"file", "design", "pictures", "clubs"}]   (recipe.py's design entry)
  designs/<name>.json            the design file itself
  textures/<pack>/<texture>.png  each picture of its own, in a texture the hidden scorebug no longer needs
  layouts/fonts/<font file>      each font of its own (its "fonts"; scorefonts.py, phase 7c)

Boards: a park's boards (NSW/STADIUMS/<PARK>/SCOREBOARD/*.NSW) and the broadcast packs are recoloured with MTSM's
documented `colours` entries (layouts/palette.py), saved as layouts/board-<park>.json and
layouts/broadcast-<pack>.json. A package is one new mod holding a design, every park's boards and the theme's
broadcast pack matched to the design's palette, the two cards in its colours, and the design file. Nothing here
writes the game.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import threading
from pathlib import Path

from . import config, gamefiles, scoreboards, scorefonts
from .layouts import assh, compile as cp, design as dz, lang, palette, query, recipe, scene
from .tex import png, tx12
from .scoreboards import ScoreboardError

MAX_PICTURE = 16 * 1024 * 1024
BROADCAST_OF = {"THEME1": "PRESOSDS1", "THEME2": "PRESOSDS2", "THEME3": "PRESOSDS3", "THEME4": "PRESOSDS4",
                "THEMEMOMENTS": "PRESOSDSMOMENTS"}


def _err(err) -> ScoreboardError:
    return ScoreboardError(str(err))


def _words(settings):
    """The game's words to check a design's queries against; None when the game's code can't be read (nothing is
    checked then, as at Play)."""
    w = scoreboards._words(settings)
    return w if len(w.table) > len(query._SYMBOLS) else None


# ---- screens -----------------------------------------------------------------------------------------------------

def parks(settings) -> list[dict]:
    """[{"park", "club", "files": [{"id", "name"}]}] of every ballpark with board layouts, MLB clubs' parks first."""
    found: dict[str, list] = {}
    for rel, _size in gamefiles.index(settings):
        m = re.fullmatch(r"NSW/STADIUMS/([A-Z0-9_]+)/SCOREBOARD/([A-Z0-9_]+)\.NSW", rel.upper())
        if m:
            found.setdefault(m.group(1), []).append({"id": f"BOARD:{m.group(1)}/{m.group(2)}", "name": m.group(2)})
    out = [{"park": p, "club": palette.PARKS.get(p), "files": sorted(f, key=lambda x: (x["name"] != p, x["name"]))}
           for p, f in found.items()]
    out.sort(key=lambda x: (x["club"] is None, x["park"]))
    return out


def screens(settings) -> dict:
    out = scoreboards.themes(settings)
    bc = []
    for pid, label in scoreboards.BROADCAST:
        try:
            gamefiles.spelling(settings, scoreboards.FOLDER + "PRES/" + pid + ".NSW")
            ok = True
        except gamefiles.GameFileError:
            ok = False
        bc.append({"id": pid, "label": label, "ok": ok})
    out["broadcast"] = bc
    out["parks"] = parks(settings)
    return out


def starters() -> dict:
    return {"designs": [{"name": n, "design": d} for n, d in dz.STARTERS.items()],
            "cards": [{"name": n, "design": d} for n, d in dz.CARDS.items()],
            "blank": dz.blank(),
            "data": [{"name": n, "query": q, "proven": p} for n, q, p in dz.DATA]}


# ---- a design's own pictures ----------------------------------------------------------------------------------------

def workspace(settings, d: dict) -> Path:
    return Path(settings.state) / "designs" / dz.safe_name(d.get("name", "design"))


def keep_files(settings, d: dict, files: dict[str, bytes]) -> list[str]:
    """Puts a design's pictures and fonts into its workspace; the names kept."""
    folder = workspace(settings, d)
    kept = []
    for name, data in files.items():
        if not dz.path_ok(name) or len(data) > MAX_PICTURE:
            continue
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
        kept.append(name)
    return kept


def add_picture(settings, d: dict, name: str, data_b64: str) -> dict:
    try:
        data = base64.b64decode(data_b64 or "", validate=True)
    except ValueError:
        raise ScoreboardError("That picture can't be read.") from None
    if not (isinstance(name, str) and name.lower().endswith(".png") and dz.file_ok(name)):
        raise ScoreboardError("A design's picture must be a .png file.")
    if not data.startswith(b"\x89PNG") or len(data) > MAX_PICTURE:
        raise ScoreboardError("That file is not a PNG picture the manager can use.")
    if not isinstance(d, dict):
        raise ScoreboardError("Open or start a design first.")
    keep_files(settings, d, {name: data})
    return {"picture": name}


def picture(settings, design_name: str, file: str) -> Path:
    if not dz.path_ok(file):
        raise ScoreboardError("No such picture.", 404)
    path = Path(settings.state) / "designs" / dz.safe_name(design_name or "") / file
    if not path.is_file():
        raise ScoreboardError("No such picture.", 404)
    return path


def open_file(settings, name: str, data_b64: str) -> dict:
    try:
        data = base64.b64decode(data_b64 or "", validate=True)
    except ValueError:
        raise ScoreboardError("That design file can't be read.") from None
    try:
        d, files = dz.read_file(str(name or ""), data)
    except dz.DesignError as err:
        raise _err(err) from None
    kept = keep_files(settings, d, files)
    missing = [p for p in dz.pictures(d) if p not in kept and not (workspace(settings, d) / p).is_file()]
    note = None
    if missing:
        note = (f"The design draws {missing[0]}, which isn't in the file; put it beside the design and open it "
                f"again, or pick the piece and choose another picture.")
    return {"design": d, "files": kept, "note": note}


def bundle(settings, d: dict) -> dict:
    """A .mtsbug of the design with its pictures, as base64 for the page to hand over."""
    try:
        d = dz.check(d)
    except dz.DesignError as err:
        raise _err(err) from None
    folder = workspace(settings, d)
    files = {p: (folder / p).read_bytes() for p in dz.pictures(d) if (folder / p).is_file()}
    files.update({n: p.read_bytes() for n, p in scorefonts.design_fonts(settings, folder, d).items()})
    return {"name": dz.safe_name(d["name"]) + ".mtsbug", "data": base64.b64encode(dz.bundle(d, files)).decode()}


# ---- compiling for the sandbox and for saving ----------------------------------------------------------------------

def clubs(settings) -> dict[str, int]:
    return {t["abbr"]: t["id"] for t in scoreboards.teams(settings)["teams"]}


def _pictures(settings, rel: str, lay: assh.Layout, d: dict) -> dict[str, str]:
    """{own picture: texture name it rides in} (the largest free textures first); ScoreboardError when there is not
    enough room."""
    own = dz.pictures(d)
    if not own:
        return {}
    over = lay.find(cp.find_overlay(d))
    if over is None:
        return {}
    keep = cp.bar_nodes(lay, over, _words(settings)) if d.get("bars") else set()
    free = cp.free_textures(lay, over, keep)
    pack = rel[:-4] + ".TEX"
    table = scoreboards._pack_table(settings, pack)
    # The game finds a texture by its name in whatever pack is loaded: a name another pack also has (the broadcast
    # pack's copy of a logo, seen in a game 2026-12-01) draws that pack's picture, so it is no room.
    counts = shared_counts(settings)
    room = sorted((table[h] for h in free if h in table and table[h]["drawable"] and counts.get(h, 0) <= 1),
                  key=lambda t: (-t["width"] * t["height"], t["name"]))
    if len(own) > len(room):
        raise ScoreboardError(f"This design has {len(own)} pictures of its own; this screen has room for "
                              f"{len(room)}.")
    return {p: room[i]["name"] for i, p in enumerate(own)}


_BOARD_PACK = re.compile(r"NSW/STADIUMS/[^/]+/SCOREBOARD/[^/]+\.TEX")
_SHARED: dict = {}          # (game folder, file list stamp, packs' sizes and times) -> {name hash: packs with it}
_SHARED_LOCK = threading.Lock()


def forget_shared() -> None:
    with _SHARED_LOCK:
        _SHARED.clear()


def _screen_packs(settings) -> list[str]:
    """The texture packs loaded with the game's screens: every pack under NSW/UI and every park's board packs."""
    return [rel for rel, _size in gamefiles.index(settings)
            if rel.upper().endswith(".TEX") and (rel.upper().startswith("NSW/UI/") or _BOARD_PACK.fullmatch(rel.upper()))]


def _pack_path(settings, rel: str) -> Path:
    return gamefiles.original(settings, rel)


def _stamp(path: Path) -> str:
    try:
        st = path.stat()
    except OSError:
        return "-"
    return f"{st.st_size}:{st.st_mtime_ns}"


def shared_counts(settings) -> dict[int, int]:
    """{texture name hash: how many screen packs have that name}. Read once per install: kept in memory and in the
    manager's cache folder, apart from the screen's own cache, keyed by the game folder and the stamps (size and
    time) of its file list and of the layer's record: Play rewrites one of the two whenever a pack changes, so a
    redraw checks two files and does no work per pack."""
    from . import layer, packs as packs_mod
    key = (str(settings.game), _stamp(packs_mod.index_path(settings)),
           _stamp(layer._layer_folder(settings) / layer.LAYER_RECORD))
    with _SHARED_LOCK:
        hit = _SHARED.get(key)
    if hit is not None:
        return hit
    disk = Path(settings.state) / "cache" / f"texture-names-{hashlib.sha1('|'.join(key).encode()).hexdigest()}.json"
    packs = _screen_packs(settings)
    try:
        counts = {int(k): v for k, v in json.loads(disk.read_text(encoding="utf-8")).items()}
    except (OSError, ValueError, AttributeError):
        counts = {}
        for rel in packs:
            try:
                names = {assh.name_hash(e.name) for e in tx12.read_table(_pack_path(settings, rel))}
            except (OSError, ValueError, gamefiles.GameFileError, tx12.TexError):
                continue
            for h in names:
                counts[h] = counts.get(h, 0) + 1
        try:
            disk.parent.mkdir(parents=True, exist_ok=True)
            tmp = disk.with_suffix(".tmp")
            tmp.write_text(json.dumps({str(k): v for k, v in counts.items()}), encoding="utf-8")
            tmp.replace(disk)
        except OSError:
            pass
    with _SHARED_LOCK:
        _SHARED.clear()        # one install at a time
        _SHARED[key] = counts
    return counts


def compiled(settings, theme_id: str, d) -> tuple[str, bytes, cp.Result, dict, dict]:
    """(layout path, original bytes, the compile, pictures, clubs) of a design on a screen; ScoreboardError."""
    rel, original = scoreboards.original_layout(settings, theme_id)
    try:
        d = cp.check(d)
        lay = assh.Layout(original)
        pics = _pictures(settings, rel, lay, d)
        used = {k.split(" ")[0].upper() for k in (d.get("team_colors") or {})}
        cl = {k: v for k, v in clubs(settings).items() if k in used}
        table = scoreboards._pack_table(settings, rel[:-4] + ".TEX")
        r = cp.build(original, d, cp.find_overlay(d), _words(settings), pics, cl, textures=set(table) or None)
    except (cp.CompileError, assh.LayoutError) as err:
        raise _err(err) from None
    return rel, original, r, pics, cl


def _lang_original(settings, rel: str) -> bytes:
    try:
        return scoreboards._original(settings, rel[:-4] + ".LANG_EN").read_bytes()
    except (ScoreboardError, OSError):
        raise ScoreboardError("This screen has no words file beside it, so a design can't go on it.") from None


def draw(settings, body: dict, mine_root: Path | None = None) -> dict:
    theme_id = body.get("theme")
    d = body.get("design")
    rel, original, r, pics, _cl = compiled(settings, theme_id, d)
    try:
        words = cp.lang_bytes(_lang_original(settings, rel), d, _words(settings))
    except (cp.CompileError, lang.LangError) as err:
        raise _err(err) from None
    lay = assh.Layout(r.nsw, aliases=assh.Layout(original).aliases)   # old names from the game's own file
    a = lay.find(cp.find_overlay(d))
    forced = body.get("forced") if isinstance(body.get("forced"), dict) else {}
    out = scene.build(lay, a, scoreboards._game(body), scoreboards._words(settings), lang.read(words), forced)
    scoreboards.decorate(settings, out, rel, lay, a, mine_root)
    prefix = f"{r.asset:08x}:"
    out["design_pieces"] = {f"{prefix}{off}": path for off, path in r.where.items()}
    own = {}
    for n in out["nodes"]:
        path = out["design_pieces"].get(n["key"])
        if path is None:
            continue
        p = _piece(d, path)
        if p is not None and dz.kind_of(p) == "image" and p["image"] in pics:
            own[n["key"]] = p["image"]
    out["own_pictures"] = own
    out["design_asset"] = f"{r.asset:08x}"
    carrier = next((n for n in lay.nodes(a) if n.off - a.body == r.carrier), None)
    if carrier is not None:   # where the design sits on screen: what dragging the background moves
        ax, ay = cp.absolute(lay, a, carrier.off)
        out["frame"] = {"key": scene.key(a, carrier), "x": ax + carrier.x, "y": ay + carrier.y, "w": carrier.w,
                        "h": carrier.h}
    out["room"] = len(pics)
    return out


def _piece(d: dict, path: list):
    items, p = d.get("pieces", []), None
    i = 0
    while i < len(path):
        if not isinstance(items, list) or path[i] >= len(items):
            return None
        p = items[path[i]]
        i += 1
        if i < len(path):
            inner = dz.children(p)
            if path[i] >= len(inner):
                return None
            items = inner[path[i]]
            i += 1
    return p


def design_entry(settings, theme_id: str, d) -> tuple[str, dict, dict]:
    """(layout path, the recipe entry, pictures) a save would write; refused before anything is written."""
    rel, original, _r, pics, cl = compiled(settings, theme_id, d)
    try:
        cp.lang_bytes(_lang_original(settings, rel), d, _words(settings))
    except (cp.CompileError, lang.LangError) as err:
        raise _err(err) from None
    entry = {"file": rel, "design": dz.check(d)}
    scorefonts.design_fonts(settings, workspace(settings, entry["design"]), entry["design"])   # refused when missing
    if pics:
        entry["pictures"] = pics
    if cl:
        entry["clubs"] = cl
    if recipe.kind(entry) != "design":
        raise ScoreboardError("This design can't be saved as it is.")
    return rel, entry, pics


def design_file(theme_id: str, d: dict) -> str:
    """The recipe file of a design: one per screen file and screen it replaces (the scorebug's keeps the plain name),
    so the two cards of a broadcast pack sit side by side."""
    screen = theme_id.lower().replace(':', '-').replace('/', '-')
    replaces = re.sub(r"[^a-z0-9]+", "-", str(d.get("replaces") or "").lower()).strip("-")
    return f"design-{screen}-{replaces}.json" if replaces else f"design-{screen}.json"


def missing_pictures(settings, d: dict) -> None:
    """ScoreboardError when a picture of the design's own is not in its folder (it would draw the stock art) or
    can't be read (its alpha couldn't be set: own_alpha)."""
    for p in dz.pictures(d):
        path = workspace(settings, d) / p
        if not path.is_file():
            raise ScoreboardError(f"The design draws {p}, which isn't in its folder; add the picture again.")
        try:
            png.read(path)
        except (png.PngError, OSError):
            raise ScoreboardError(f"The manager can't read the picture {p}; save it again as a normal PNG.") from None


def clash(folder: Path | None, rel: str, adding: str) -> str | None:
    """Why a design and a saved whole-file style of the same layout can't share a mod (the style starts again
    from the game's own file, so it would undo the design), or None."""
    if folder is None:
        return None
    for path in recipe.files(Path(folder) / "layouts"):
        try:
            entries = recipe.read(path)
        except recipe.RecipeError:
            continue
        for e in entries:
            if recipe.target(e) != rel.upper():
                continue
            if adding == "design" and e.get("runs"):
                return ("This mod already holds a saved style of the whole layout, which would undo the design; save "
                        "the design into another mod, or take the style out first.")
            if adding == "style" and recipe.kind(e) == "design":
                return ("This mod holds a scorebug design for this layout, which a saved style of the whole layout "
                        "would undo; save these changes into another mod.")
    return None


def save_design(settings, folder: Path, theme_id: str, entry: dict, pics: dict, src: Path) -> dict:
    """Writes a checked design entry into a mod folder (layouts/, designs/, textures/); pictures an earlier save of
    this design file put in and no longer uses are taken out."""
    rel = entry["file"]
    folder = Path(folder)
    name = design_file(theme_id, entry["design"])
    old = read_recipe(folder, name)
    (folder / "layouts").mkdir(parents=True, exist_ok=True)
    if entry["design"].get("fonts"):   # its fonts first, under names no other font of the mod has
        entry = dict(entry, design=scorefonts.copy_design_fonts(settings, Path(src), entry["design"], folder))
    config.write_json_atomic(folder / "layouts" / name, [entry])
    (folder / "designs").mkdir(parents=True, exist_ok=True)
    config.write_json_atomic(folder / "designs" / (dz.safe_name(entry["design"]["name"]) + ".json"),
                             entry["design"])
    pack = folder / "textures" / (rel[:-4] + ".TEX")
    for e in old:
        for tex in (e.get("pictures") or {}).values() if isinstance(e, dict) else ():
            if isinstance(tex, str) and tex not in pics.values() and dz.file_ok(tex + ".png"):
                (pack / f"{tex}.png").unlink(missing_ok=True)
    for picture, tex in pics.items():
        source = Path(src) / picture
        if source.is_file():
            pack.mkdir(parents=True, exist_ok=True)
            own_alpha(source, pack / f"{tex}.png")
    return {"saved": f"layouts/{name}"}


def own_alpha(source: Path, dest: Path) -> None:
    """Copies a design's picture into the mod so that it brings its own alpha: the texture layer keeps the stock
    texture's alpha for a picture that is opaque everywhere (its rule for masks), so an opaque picture riding in a
    mostly clear texture showed nothing in a game (2026-12-01). One corner pixel at 254 of 255 is enough."""
    try:
        w, h, rgba = png.read(source)
    except (png.PngError, OSError):
        raise ScoreboardError(f"The manager can't read the picture {source.name}; save it again as a normal "
                              f"PNG.") from None
    data = bytearray(rgba)
    if all(data[i] == 255 for i in range(3, len(data), 4)) and data:
        data[3] = 254
    png.write(dest, w, h, bytes(data))


# ---- boards and broadcast packs -------------------------------------------------------------------------------------

def _park_rels(settings, park: str) -> list[str]:
    for p in parks(settings):
        if p["park"] == park:
            return [scoreboards._theme_rel(f["id"]) for f in p["files"]]
    raise ScoreboardError("The game has no ballpark boards called that.")


def _layout(settings, rel: str) -> assh.Layout:
    try:
        return assh.Layout(scoreboards._cached(scoreboards._original(settings, rel), scoreboards._bytes))
    except assh.LayoutError as err:
        raise _err(err) from None


def _counts_of(settings, rels: list[str]) -> dict[str, int]:
    total: dict[str, int] = {}
    for rel in rels:
        lay = _layout(settings, rel)
        for c, k in palette.counts(lay, palette.screens(lay)).items():
            total[c] = total.get(c, 0) + k
    return total


def board_colours(settings, park: str, saved: list | None = None) -> dict:
    """The park's most used colours as its boards show now: with the colour rules already saved carried out."""
    total: dict[str, int] = {}
    for rel in _park_rels(settings, park):
        lay = _built(settings, rel, saved)
        for c, k in palette.counts(lay, palette.screens(lay)).items():
            total[c] = total.get(c, 0) + k
    return {"park": park, "colours": palette.top(total)}


def _built(settings, rel: str, saved: list | None) -> assh.Layout:
    lay = _layout(settings, rel)
    mine = [e for e in saved or [] if recipe.target(e) == rel.upper() and not recipe.problem(e)]
    if not mine:
        return lay
    b = recipe.Build(lay.bytes(), lay.bytes(), rel)
    try:
        for e in mine:
            b.apply(e, "Your board colours")
    except recipe.RecipeError:
        return lay
    return assh.Layout(b.bytes(), aliases=b.aliases)


def source_palette(settings, source) -> tuple[dict, int | None]:
    """(palette, main font) of a scorebug: {"design": {...}} or {"theme": "THEME1"} (its stock scorebug)."""
    if not isinstance(source, dict):
        raise ScoreboardError("Pick a scorebug to match.")
    if "design" in source:
        try:
            d = dz.check(source["design"])
        except dz.DesignError as err:
            raise _err(err) from None
        counts = {c["colour"]: max(1, c["count"]) for c in dz.colours(d)}
        fonts = [p["font"] for _path, p in dz.walk(d["pieces"]) if dz.kind_of(p) == "text" and "font" in p]
        return palette.palette(counts or {"#101010": 1, "#f0f0f0": 1}), (max(set(fonts), key=fonts.count)
                                                                        if fonts else None)
    rel, original = scoreboards.original_layout(settings, source.get("theme"))
    lay = assh.Layout(original)
    bug = lay.find(cp.SCOREBUG)
    if bug is None:
        raise ScoreboardError("That theme has no scorebug to match.")
    counts = palette.counts(lay, [bug])
    fonts = [lay.detail(a, n)["font"] for a in palette.reach(lay, bug) for n in lay.nodes(a) if n.kind == 0x22]
    return palette.palette(counts), (max(set(fonts), key=fonts.count) if fonts else None)


def matched(settings, rels: list[str], pal: dict, keep_colours: list[str], font: int | None) -> list[dict]:
    """MTSM colours entries repainting every screen of these layouts in the palette."""
    counts = _counts_of(settings, rels)
    rules = palette.match(counts, pal, keep_colours)
    out = []
    for rel in rels:
        out.extend(palette.recolour_rules(_layout(settings, rel), rel, rules, font))
    return out


def club_colours(park: str) -> list[str]:
    club = palette.PARKS.get(park)
    return list(scoreboards.CLUB_COLOURS.get(club, ())) if club else []


def match_park(settings, park: str, source, keep: bool, font: bool) -> list[dict]:
    pal, main_font = source_palette(settings, source)
    return matched(settings, _park_rels(settings, park), pal, club_colours(park) if keep else [],
                   main_font if font else None)


def match_broadcast(settings, pack: str, source, font: bool) -> list[dict]:
    pal, main_font = source_palette(settings, source)
    return matched(settings, [scoreboards._theme_rel(pack)], pal, [], main_font if font else None)


def board_file(park: str) -> str:
    return f"board-{park.lower()}.json"


def recolour(entries: list[dict], screens_rel: list[tuple], old: str, new: str) -> list[dict]:
    """Colours of the board: what shows as `old` now (after the rules) shows as `new`, everywhere in the park.
    screens_rel: (file, screen, colours that screen paints in the game's own file). A rule that already makes a
    colour `old` now makes it `new`; a screen painting `old` itself with no rule for it gets one; screens that
    don't paint it get none."""
    old, new = old.lower(), new.lower()
    out = [dict(e, colours=[dict(r) for r in e.get("colours", [])]) for e in entries]
    have = {(e["file"], e["asset"]) for e in out}
    paints = {(item[0], item[1]): set(item[2]) if len(item) > 2 else None for item in screens_rel}
    for rel, asset in paints:
        if (rel, asset) not in have:
            out.append({"file": rel, "asset": asset, "colours": []})
    for e in out:
        rules = e["colours"]
        for r in rules:
            if r.get("to", "").lower() == old:
                r["to"] = new
        stock = paints.get((e["file"], e["asset"]))
        ruled = any(r.get("from", "").lower() == old for r in rules)
        if not ruled and (stock is None or old in stock):
            rules.append({"from": old, "to": new})
        e["colours"] = [r for r in rules if r["from"].lower() != r["to"].lower()]
    return [e for e in out if e.get("colours") or e.get("text")]


def screens_of(settings, rels: list[str]) -> list[tuple[str, str, set]]:
    """(file, screen, the colours it paints in the game's own file) for each screen a recipe can name."""
    out, seen = [], set()
    for rel in rels:
        lay = _layout(settings, rel)
        for a in palette.screens(lay):
            if (rel, a.seen) not in seen:
                seen.add((rel, a.seen))
                out.append((rel, a.seen, set(palette.counts(lay, [a]))))
    return out


def read_recipe(folder: Path | None, name: str) -> list[dict]:
    if folder is None:
        return []
    try:
        value = json.loads((Path(folder) / "layouts" / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return value if isinstance(value, list) else []


def saved_colours(folder: Path | None, theme_id) -> list[dict]:
    """The board or broadcast colours already saved in the Saving-to mod for a screen (the sandbox draws them)."""
    if not isinstance(theme_id, str):
        return []
    if theme_id.startswith("BOARD:"):
        return read_recipe(folder, board_file(theme_id[6:].split("/")[0]))
    if theme_id in dict(scoreboards.BROADCAST):
        return read_recipe(folder, f"broadcast-{theme_id.lower()}.json")
    return []


def write_recipe(folder: Path, name: str, items: list[dict]) -> dict:
    for e in items:
        if recipe.problem(e):
            raise ScoreboardError("These colours can't be saved: one of them is outside what a recipe can hold.")
    path = Path(folder) / "layouts" / name
    if not items:
        config.remove_file(path)   # the state poll may be reading it this moment
        return {"saved": None}
    path.parent.mkdir(parents=True, exist_ok=True)
    config.write_json_atomic(path, items)
    return {"saved": f"layouts/{name}"}


# ---- cards and packages -------------------------------------------------------------------------------------------

def card_in(d: dict, pal: dict) -> dict:
    """A card design repainted in a palette (its dark, light and accent colours)."""
    counts = {c["colour"]: max(1, c["count"]) for c in dz.colours(d)}
    mapping = {r["from"]: r["to"] for r in palette.match(counts, pal)}
    out = json.loads(json.dumps(d))
    for _path, p in dz.walk(out["pieces"]):
        if p.get("color", "").lower() in mapping:
            p["color"] = mapping[p["color"].lower()]
    return out


def check_package(settings, body) -> tuple[str, dict, dict, list[str]]:
    """(the new mod's folder name, mod.json, {layouts file: entries} plus "designs/..." files, notes); refused
    before anything is made."""
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ScoreboardError("Give the package a name.")
    name = " ".join(name.split())[:scoreboards.MAX_NAME].rstrip(". ")
    if not name or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        raise ScoreboardError("A package's name can't hold any of these: < > : \" / \\ | ? *")
    theme_id = body.get("theme")
    if theme_id not in dict(scoreboards.THEMES):
        raise ScoreboardError("A package starts from a scorebug design on one of the four themes.")
    d = body.get("design")
    _rel, entry, pics = design_entry(settings, theme_id, d)
    files: dict[str, object] = {"layouts/design.json": [entry]}
    notes = []
    if pics:
        raise ScoreboardError("A package can't carry pictures of a design's own yet; take them out first.")
    for font_file, source in scorefonts.design_fonts(settings, workspace(settings, entry["design"]),
                                                     entry["design"]).items():
        files["layouts/fonts/" + font_file] = source.read_bytes()
    keep = bool(body.get("keep", True))
    font = bool(body.get("font", False))
    src = {"design": entry["design"]}
    for p in parks(settings):
        if p["club"] is None:
            continue
        items = match_park(settings, p["park"], src, keep, font)
        if items:
            files["layouts/" + board_file(p["park"])] = items
    pres = BROADCAST_OF.get(theme_id)
    if pres:
        try:
            gamefiles.spelling(settings, scoreboards._theme_rel(pres))
            items = match_broadcast(settings, pres, src, font)
            if items:
                files[f"layouts/broadcast-{pres.lower()}.json"] = items
            pal, _f = source_palette(settings, src)
            cards = []
            for card_name, card in dz.CARDS.items():
                try:
                    _r, ce, _p = design_entry(settings, pres, card_in(card, pal))
                    cards.append(ce)
                except ScoreboardError as err:
                    notes.append(f"{card_name} was left out: {err}")
            if cards:
                files[f"layouts/cards-{pres.lower()}.json"] = cards
        except gamefiles.GameFileError:
            notes.append("The broadcast screens were left out: the game has no broadcast pack for this theme.")
    files["designs/" + dz.safe_name(entry["design"]["name"]) + ".json"] = entry["design"]
    folder = "Scorebug Package - " + name
    if (Path(settings.mods) / folder).exists():
        raise ScoreboardError(f"There is already a package called {name}; pick another name.")
    meta = {"name": f"Scorebug Package: {name}", "author": "", "version": "1",
            "description": "A scorebug design with every ballpark's boards and the broadcast screens in its colours, "
                           "made in the manager's Scoreboards screen."}
    return folder, meta, files, notes


def make_package(settings, folder: str, meta: dict, files: dict) -> Path:
    root = Path(settings.mods) / folder
    root.mkdir(parents=True)
    try:
        config.write_json_atomic(root / "mod.json", meta)
        for rel, value in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(value, bytes):   # a font file
                path.write_bytes(value)
            else:
                config.write_json_atomic(path, value)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
    return root
