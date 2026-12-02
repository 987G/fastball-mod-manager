"""Imported fonts for the SCOREBOARDS screen (phase 7c), manager side.

IMPORT FONT… puts a .ttf/.otf into the Saving-to mod as layouts/fonts/<file> and names it in layouts/fonts.json
({"file": FONTS.NSW, "fonts": {"<game font>": "<file name without .ttf/.otf>"}}, recipe.py's fonts entry); the layer
draws it into the game's font sheet at Play. A design's own fonts (its "fonts" key) live in the design's workspace
while it is edited and go into layouts/fonts/ when it is saved. Every import is planned on the game's own FONTS.NSW
first (layouts/fontsheet.plan, with the mod's other fonts), so a font that can't be read or doesn't fit is refused
before anything is written. Nothing here writes the game.
"""
from __future__ import annotations

import base64
import re
from pathlib import Path

from . import config, gamefiles
from .layouts import fontfile, fontsheet, recipe
from .scoreboards import ScoreboardError, _bytes, _cached

ENTRY_FILE = "fonts.json"
MAX_FONT = 16 * 1024 * 1024
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _table(settings) -> bytes:
    try:
        return _cached(gamefiles.original(settings, fontsheet.FONTS_NSW), _bytes)
    except gamefiles.GameFileError:
        raise ScoreboardError("The game has no font file, so fonts can't be imported.") from None


def _sheet(settings) -> fontsheet.Sheet:
    try:
        return fontsheet.read(_table(settings))
    except fontsheet.SheetError as err:
        raise ScoreboardError(str(err)) from None


def safe_stem(name: str) -> str:
    """A file name (no extension) that is safe on disk and still readable: any letters kept, path and reserved
    characters taken out."""
    stem = " ".join(_BAD.sub(" ", recipe.font_key(str(name or ""))).split()).strip(" .")
    return stem[:80].rstrip(" .") or "font"


def free_name(where: Path, stem: str, suffix: str, data: bytes) -> tuple[str, bool]:
    """(file name, already there) for a font in `where`: the file already holding these bytes under this name (any
    extension), else the name with "-2", "-3"... added until no font file of that name is there."""
    where = Path(where)
    found = {}
    if where.is_dir():
        for f in where.iterdir():
            if f.is_file() and f.suffix.lower() in recipe.FONT_TYPES:
                found.setdefault(f.stem.lower(), []).append(f)
    k, candidate = 1, stem
    while True:
        same = found.get(candidate.lower(), [])
        for f in same:
            try:
                if f.read_bytes() == data:
                    return f.name, True
            except OSError:
                pass
        if not same:
            return candidate + suffix, False
        k += 1
        candidate = f"{stem}-{k}"


def imports_of(mod_list) -> list[tuple[int, fontfile.Font, str]]:
    """The fonts other mods import ((game font, font, name), in their order), for counting the room left."""
    from . import layer
    out = []
    for m in mod_list:
        try:
            parts = [p for rel, p in layer.font_parts(m) if rel == fontsheet.FONTS_NSW]
        except layer.LayerError:
            continue
        for p in parts:
            try:
                out.append((json_font(p.detail), fontfile.read(Path(p.source).read_bytes()), m.name))
            except (OSError, fontfile.FontError):
                continue
    return out


def json_font(detail: str) -> int:
    import json
    return json.loads(detail)["font"]


# ---- what a mod imports -------------------------------------------------------------------------------------------

def mapping(folder: Path | None) -> dict[int, str]:
    """{game font: font name} of the mod's layouts/fonts.json (its fonts entries, later ones winning)."""
    out: dict[int, str] = {}
    if folder is None:
        return out
    path = Path(folder) / "layouts" / ENTRY_FILE
    if not path.is_file():
        return out
    try:
        entries = recipe.read(path)
    except recipe.RecipeError:
        return out
    for e in entries:
        if recipe.kind(e) == "fonts":
            out.update(recipe.font_names(e))
    return out


def _loaded(folder: Path, names: dict[int, str]) -> list[tuple[int, fontfile.Font, str]]:
    out = []
    for n, name in sorted(names.items()):
        path = recipe.find_font(Path(folder) / "layouts", name)
        if path is None:
            continue
        try:
            out.append((n, fontfile.read(path.read_bytes()), name))
        except (OSError, fontfile.FontError):
            continue
    return out


def listing(settings, folder: Path | None) -> dict:
    """The game fonts an imported font can replace (number, capital height, capitals only) and the fonts the
    Saving-to mod imports ({"font", "name", "family"})."""
    sheet = _sheet(settings)
    recs = {f.number: f for f in sheet.fonts}
    game = [{"font": n, "cap": fontsheet.cap_px(recs[n]), "caps": fontsheet.caps_only(recs[n])}
            for n in fontsheet.replaceable(sheet)]
    mine = []
    for n, name in sorted(mapping(folder).items()):
        path = recipe.find_font(Path(folder) / "layouts", name)
        family = ""
        if path is not None:
            try:
                family = fontfile.read(path.read_bytes()).family
            except (OSError, fontfile.FontError):
                family = ""
        stamp = ""
        if path is not None:
            st = path.stat()
            stamp = f"{st.st_mtime_ns:x}-{st.st_size:x}"
        mine.append({"font": n, "name": name, "family": family or name, "missing": path is None, "stamp": stamp})
    return {"fonts": game, "imported": mine}


# ---- importing ----------------------------------------------------------------------------------------------------

def read_upload(name: str, data_b64: str) -> tuple[bytes, fontfile.Font, str]:
    """(bytes, font, file name to keep it under) of an uploaded font; ScoreboardError when it can't be used."""
    if not (isinstance(name, str) and name.lower().endswith(recipe.FONT_TYPES)):
        raise ScoreboardError("Pick a .ttf or .otf font file.")
    try:
        data = base64.b64decode(data_b64 or "", validate=True)
    except ValueError:
        raise ScoreboardError("That font file can't be read.") from None
    if len(data) > MAX_FONT:
        raise ScoreboardError("That font file is too big.")
    try:
        font = fontfile.read(data)
    except fontfile.FontError as err:
        raise ScoreboardError(str(err)) from None
    return data, font, safe_stem(name) + Path(name).suffix.lower()


def _number(settings, font_no) -> int:
    if not (isinstance(font_no, int) and not isinstance(font_no, bool)
            and font_no in fontsheet.replaceable(_sheet(settings))):
        raise ScoreboardError("Pick one of the game's fonts for it to replace.")
    return font_no


def check_import(settings, folder: Path | None, font_no, name: str, data_b64: str, extra=()) -> dict:
    """Everything an import needs, worked out before anything is written: {"font", "file", "data", "stem", "reuse",
    "notes", "room", "family"}. Refused (ScoreboardError) when the file can't be used or doesn't fit beside the
    mod's other fonts and `extra` (the fonts other switched-on mods import, imports_of)."""
    n = _number(settings, font_no)
    data, font, file = read_upload(name, data_b64)
    where = Path(folder) / "layouts" / recipe.FONT_FOLDER if folder else None
    file, reuse = free_name(where, Path(file).stem, Path(file).suffix, data) if where else (file, False)
    stem = Path(file).stem
    others = list(extra) + (_loaded(folder, {k: v for k, v in mapping(folder).items() if k != n}) if folder else [])
    table = _table(settings)
    try:
        plan = fontsheet.plan(table, others + [(n, font, font.family or stem)])
        room = fontsheet.room(table, others + [(n, font, stem)], n, font)
    except fontsheet.SheetError as err:
        raise ScoreboardError(str(err)) from None
    placed = sum(1 for p in plan.placed if p.number == n)
    if not placed:
        raise ScoreboardError(f"{font.family or stem} has none of the letters game font {n} uses.")
    return {"font": n, "file": file, "data": data, "stem": stem, "reuse": reuse, "notes": plan.notes,
            "room": room, "family": font.family or stem}


def write_import(folder: Path, checked: dict) -> dict:
    """Writes a checked import into a mod folder: the font file and the fonts entry (files no entry names any more
    are taken out)."""
    folder = Path(folder)
    where = folder / "layouts" / recipe.FONT_FOLDER
    where.mkdir(parents=True, exist_ok=True)
    file, reuse = free_name(where, checked["stem"] if not checked.get("reuse") else Path(checked["file"]).stem,
                            Path(checked["file"]).suffix, checked["data"])   # again: the folder may have changed
    if not reuse:
        (where / file).write_bytes(checked["data"])
    checked = dict(checked, stem=Path(file).stem)
    names = mapping(folder)
    names[checked["font"]] = checked["stem"]
    _write_entry(folder, names)
    return {"saved": f"layouts/{ENTRY_FILE}", "font": checked["font"], "name": checked["stem"],
            "family": checked["family"], "notes": checked["notes"], "room": checked["room"]}


def remove(folder: Path, font_no) -> dict:
    """Takes one imported font out of the mod (the game font goes back to its own letters at the next Play)."""
    names = mapping(folder)
    if font_no not in names:
        raise ScoreboardError("That game font has no imported font in this mod.")
    del names[font_no]
    _write_entry(Path(folder), names)
    return {"saved": f"layouts/{ENTRY_FILE}"}


def _write_entry(folder: Path, names: dict[int, str]) -> None:
    path = folder / "layouts" / ENTRY_FILE
    if names:
        config.write_json_atomic(path, [{"file": fontsheet.FONTS_NSW,
                                         "fonts": {str(k): v for k, v in sorted(names.items())}}])
    else:
        _unlink(path)
    _tidy(folder)


def _unlink(path: Path) -> None:
    config.remove_file(path)   # the state poll may be reading it this moment


def _tidy(folder: Path) -> None:
    """Deletes font files in layouts/fonts that no recipe of the mod names."""
    where = folder / "layouts" / recipe.FONT_FOLDER
    if not where.is_dir():
        return
    used = set()
    for path in recipe.files(folder / "layouts"):
        try:
            for e in recipe.read(path):
                for name in recipe.font_names(e).values():
                    f = recipe.find_font(folder / "layouts", name)
                    if f is not None:
                        used.add(f.name.lower())
        except recipe.RecipeError:
            return   # a recipe that can't be read: keep everything
    for f in where.iterdir():
        if f.is_file() and f.suffix.lower() in recipe.FONT_TYPES and f.name.lower() not in used:
            _unlink(f)


def font_path(folder: Path | None, name: str) -> Path:
    """An imported font's file in the mod, for the preview."""
    path = recipe.find_font(Path(folder) / "layouts", str(name or "")) if folder else None
    if path is None:
        raise ScoreboardError("No such font.", 404)
    return path


# ---- a design's fonts -----------------------------------------------------------------------------------------------

def design_font(settings, workspace: Path, font_no, name: str, data_b64: str) -> dict:
    """Keeps an uploaded font with a design (its workspace); {"font", "name", "family", "notes"} for the page to put
    in the design's "fonts"."""
    n = _number(settings, font_no)
    data, font, file = read_upload(name, data_b64)
    try:
        plan = fontsheet.plan(_table(settings), [(n, font, font.family or Path(file).stem)])
    except fontsheet.SheetError as err:
        raise ScoreboardError(str(err)) from None
    if not any(p.number == n for p in plan.placed):
        raise ScoreboardError(f"{font.family or Path(file).stem} has none of the letters game font {n} uses.")
    file, reuse = free_name(workspace, Path(file).stem, Path(file).suffix, data)
    Path(workspace).mkdir(parents=True, exist_ok=True)
    if not reuse:
        (Path(workspace) / file).write_bytes(data)
    return {"font": n, "name": Path(file).stem, "family": font.family or Path(file).stem, "notes": plan.notes}


def design_fonts(settings, workspace: Path, d: dict) -> dict[str, Path]:
    """{file name: path} of a design's fonts in its workspace; ScoreboardError when one is missing or they don't
    fit together."""
    out, imports = {}, []
    numbered = [(recipe.font_number(k), v) for k, v in (d.get("fonts") or {}).items()]
    if any(n is None or not isinstance(v, str) for n, v in numbered):
        raise ScoreboardError("The design names a game font an imported font can't replace.")
    for n, name in sorted(numbered):
        path = find_design_font(workspace, name)
        if path is None:
            raise ScoreboardError(f"The design uses the font {name}, which isn't with it; import it again.")
        try:
            imports.append((n, fontfile.read(path.read_bytes()), name))
        except (OSError, fontfile.FontError) as err:
            raise ScoreboardError(f"The design's font {name} can't be used. {err}") from None
        out[path.name] = path
    if imports:
        try:
            fontsheet.plan(_table(settings), imports)
        except fontsheet.SheetError as err:
            raise ScoreboardError(str(err)) from None
    return out


def find_design_font(workspace: Path, name: str) -> Path | None:
    """A design's font in its workspace: at the path it names (a .mtsbug keeps files at their paths beside the
    design), else by name there or in a fonts/ folder there (how Mod the Show Manager's .mtsbug files keep them)."""
    from .layouts import design as dz
    rel = str(name or "").replace("\\", "/").strip()
    exact = Path(workspace) / rel if "/" in rel and dz.path_ok(rel) else None   # a path beside the design .json
    if exact is not None and exact.is_file() and exact.suffix.lower() in recipe.FONT_TYPES:
        return exact
    return (recipe.find_font_in(Path(workspace), name)
            or recipe.find_font_in(Path(workspace) / recipe.FONT_FOLDER, name))


def copy_design_fonts(settings, workspace: Path, d: dict, folder: Path) -> dict:
    """Copies a design's fonts into a mod's layouts/fonts (a font already there with these bytes is shared, another
    one of the same name gets "-2"...); the design's "fonts" naming the copies."""
    where = Path(folder) / "layouts" / recipe.FONT_FOLDER
    renamed = dict(d.get("fonts") or {})
    for k, name in (d.get("fonts") or {}).items():
        source = find_design_font(workspace, name)
        if source is None:
            continue
        data = source.read_bytes()
        file, reuse = free_name(where, safe_stem(source.stem), source.suffix.lower(), data)
        if not reuse:
            where.mkdir(parents=True, exist_ok=True)
            (where / file).write_bytes(data)
        renamed[k] = Path(file).stem
    return dict(d, fonts=renamed) if renamed else d


def design_font_path(workspace: Path, name: str) -> Path:
    path = find_design_font(workspace, str(name or ""))
    if path is None:
        raise ScoreboardError("No such font.", 404)
    return path
