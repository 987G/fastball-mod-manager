"""Layout recipes: a mod's layouts/*.json (MTSM's format), each a JSON list of entries naming a layout file ("file").

The manager carries out two kinds of entry (MTSM's docs "Scorebug layout" and "Recipes"):

  a saved style  {"file", "of": <SHA-1 of the original layout>, "runs": [[offset, "hex"]...], "clones": [[<hash of
                 an asset, hex>, <name of its copy>]...]}: carried out on the game's own layout (not on what other
                 mods made of it), the copies first, then the bytes; refused when the original's SHA-1 is not "of".
  a move         {"file", "asset", "x", "y", "scale"} (any of the three): the asset's frame (assh.Layout.frame) put at
                 x, y with its animation keys, and scaled (the overlay's own sizes: assh.Layout.resize_overlay).

  restyles      {"file", "asset", "pieces": [...], "colours": [...], "text": {...}} (edits.py: every piece of a texture,
                every piece of a colour, every text box), run after the move.

  a design      {"file", "design": {...}, "pictures": {"own.png": "<texture>"}, "clubs": {"HOU": 10}} (the manager's
                own entry, compile.py): the design built into the layout in place of the overlay it replaces (its
                "replaces", else the scorebug), on the file as it is; its words go into the .LANG_EN beside the
                layout (lang_build). Nothing else may share the entry. Its "fonts" are imported fonts, as below.

  fonts         {"file": "NSW/UI/ART/FONTS/FONTS.NSW", "fonts": {"25": "Bebas Neue"}} (the manager's own entry, phase
                7c): each named font drawn into the game's font sheet in place of that game font (0-37) at Play by
                the layer (layouts/fontsheet.py), not by Build. A name is a font file in the layouts folder's
                fonts/ folder (.ttf or .otf), found by its file name, else by its family name (find_font).

One entry may be several (a style, then a move, then pieces, colours, text, in that order). Anything that needs
MTSM's design compiler or board palettes (non-empty "match" or "designs"), a restyle without "asset" or with a rule
edits.py can't read, a style without "of", an entry that would do nothing ("asset" without x, y
or scale; "clones" without "runs"), a number out of range (|x|, |y| above 10000; scale not above 0 or above 8) or
more than 64 copies in one entry keeps the mod blocked (blocked()). Keys MTSM itself ignores ("keep" without
"match", "carriers" without "designs", any other) are ignored. Styles never write words, so the .LANG_EN beside a
layout is left alone (only designs add words).

Files are read in name order (MTSM's), only *.json directly in the folder; entries in file order.
"""
import hashlib
import json
import math
import re
import struct
from pathlib import Path

from . import compile as design_compile
from . import edits
from . import lang as lang_mod
from .assh import Layout, LayoutError, TooBig, TooManyCopies

UNSUPPORTED = "This mod's screen layouts restyle the scorebug in ways the manager can't do yet."
TOO_MANY = ("This mod's scorebug style makes more than 64 copies of scorebug pieces, more than the manager can "
            "handle.")
MAX_CLONES = 64        # copies in one entry
MAX_PLACE = 10000.0    # |x| and |y|: inside the reader's coordinate limit, so a moved piece is found again
MIN_SCALE, MAX_SCALE = 0.25, 4.0   # SCALE's range: past it pieces leave what the reader takes, or text outgrows its box
ENGINE = ("match", "designs")      # MTSM's board palettes and designs compiled from nothing (phase 7b)
RESTYLES = ("pieces", "colours", "text")
DESIGN_KEYS = {"file", "design", "pictures", "clubs"}
FONTS_KEYS = {"file", "fonts"}
FONTS_FILE = "NSW/UI/ART/FONTS/FONTS.NSW"
FONT_FOLDER = "fonts"            # inside the layouts folder
FONT_TYPES = (".ttf", ".otf")
MAX_FONT_NUMBER = 37             # 0-37 draw from the "english" sheet; 38 is the symbols
BAD_FONTS = "This mod's imported fonts can't be read."
BAD_SCALE = "This mod's scorebug SCALE must be a number from 0.25 to 4."
MTSM_ENGINE = ("This mod was made with Mod the Show Manager's scorebug designer or board matching, which the manager "
               "can't read yet.")
_SHA1 = re.compile(r"[0-9a-fA-F]{40}")
_HASH = re.compile(r"[0-9a-fA-F]{1,8}")


class RecipeError(ValueError):
    """A recipe that can't be read or carried out: a plain sentence."""


def unreadable(name: str) -> str:
    return f"This mod has a screen layout file the manager can't read: layouts/{name}."


def files(folder: Path) -> list[Path]:
    """The recipe files: *.json (any case) directly in the folder, in name order."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if p.is_file() and p.name.lower().endswith(".json")),
                  key=lambda p: p.name)


def read(path: Path) -> list[dict]:
    """The file's entries; RecipeError when it is not a JSON list of objects."""
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        value = None
    if not isinstance(value, list) or not all(isinstance(e, dict) for e in value):
        raise RecipeError(unreadable(Path(path).name))
    return value


def target(entry: dict) -> str:
    """The layout file an entry changes, the way the game's index spells it (upper case, no leading "/")."""
    return str(entry.get("file", "")).strip("/").upper()


def _safe_layout(value) -> bool:
    if not isinstance(value, str):
        return False
    rel = value.strip("/").upper()
    parts = rel.split("/")
    return (rel.endswith(".NSW") and "\\" not in rel and ":" not in rel
            and all(p not in ("", ".", "..") for p in parts))


def _off_to_play(who: str) -> str:
    return f"Switch {who} off to play."


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _in_range(key: str, value) -> bool:
    if not _number(value):
        return False
    return MIN_SCALE <= value <= MAX_SCALE if key == "scale" else abs(value) <= MAX_PLACE


def _runs_ok(runs) -> bool:
    return isinstance(runs, list) and all(
        isinstance(r, list) and len(r) == 2 and isinstance(r[0], int) and not isinstance(r[0], bool)
        and r[0] >= 0 and isinstance(r[1], str) and len(r[1]) % 2 == 0 and _is_hex(r[1]) for r in runs)


def _is_hex(text: str) -> bool:
    try:
        bytes.fromhex(text)
    except ValueError:
        return False
    return " " not in text


def _clones_ok(clones) -> bool:
    return clones is None or (isinstance(clones, list) and all(
        isinstance(c, list) and len(c) == 2 and isinstance(c[0], str) and _HASH.fullmatch(c[0])
        and isinstance(c[1], str) and c[1] for c in clones))


def kind(entry: dict) -> str | None:
    """The parts an entry has, joined by "+" in the order they are carried out ("style", "move", "style+move",
    "move+pieces", "colours+text"...); None when the manager can't carry the entry out."""
    if not isinstance(entry, dict) or not _safe_layout(entry.get("file")):
        return None
    if any(entry.get(key) for key in ENGINE):
        return None
    if "design" in entry:
        return "design" if design_ok(entry) else None
    if "fonts" in entry:
        return ("fonts" if set(entry) <= FONTS_KEYS and target(entry) == FONTS_FILE and entry["fonts"]
                and fonts_ok(entry["fonts"]) else None)
    style = bool(entry.get("runs"))
    if entry.get("clones") and not style:   # copies that nothing uses: a style's runs are what show them
        return None
    if style and not (isinstance(entry.get("of"), str) and _SHA1.fullmatch(entry["of"])
                      and _runs_ok(entry["runs"]) and _clones_ok(entry.get("clones"))):
        return None
    parts = ["style"] if style else []
    restyles = [k for k in RESTYLES if k in entry and entry[k] not in (None, [], {})]
    if "asset" in entry:
        if not (isinstance(entry["asset"], str) and entry["asset"]):
            return None
        moves = [k for k in ("x", "y", "scale") if k in entry]
        if not moves and not restyles:
            return None
        if not all(_in_range(k, entry[k]) for k in moves):
            return None
        if moves:
            parts.append("move")
    elif restyles:
        return None
    checks = {"pieces": edits.pieces_ok, "colours": edits.colours_ok, "text": edits.text_ok}
    for k in restyles:
        if not checks[k](entry[k]):
            return None
        parts.append(k)
    return "+".join(parts) or None


def design_ok(entry: dict) -> bool:
    """A design entry the manager can build: only its own keys, a design compile.check accepts, pictures and clubs
    of the right shape."""
    if not set(entry) <= DESIGN_KEYS:
        return False
    pictures, clubs = entry.get("pictures", {}), entry.get("clubs", {})
    if not (isinstance(pictures, dict) and len(pictures) <= 64
            and all(isinstance(k, str) and isinstance(v, str) and 0 < len(v) <= 128 for k, v in pictures.items())):
        return False
    if not (isinstance(clubs, dict) and all(isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)
                                            and 0 <= v <= 999 for k, v in clubs.items())):
        return False
    try:
        design_compile.check(entry["design"])
    except design_compile.CompileError:
        return False
    return fonts_ok(entry["design"].get("fonts", {}))


def font_number(key) -> int | None:
    """A game font number written as "0".."37" (ASCII digits only), else None."""
    if not (isinstance(key, str) and re.fullmatch(r"[0-9]{1,2}", key)):
        return None
    n = int(key)
    return n if n <= MAX_FONT_NUMBER else None


def font_key(name: str) -> str:
    """What a font name stands for: the file name without its folder or .ttf/.otf ("fonts/My Font.ttf" -> "My Font",
    as Mod the Show Manager's design files write it)."""
    base = str(name).replace("\\", "/").rsplit("/", 1)[-1].strip()
    if base.lower().endswith(FONT_TYPES):
        base = base[:-4].rstrip()
    return base


def _font_name_ok(v) -> bool:
    if not (isinstance(v, str) and 0 < len(v.strip()) <= 128):
        return False
    parts = v.strip().split("/")
    key = font_key(v)
    return (bool(key) and not key.startswith(".") and "\\" not in v and ".." not in parts
            and not any(c in v for c in ':*?"<>|') and all(p.strip() for p in parts))


def fonts_ok(fonts) -> bool:
    """{"<game font 0-37>": "<font name>"}: a name is a font file's name, maybe in a folder ("fonts/X.ttf"), at most
    128 characters."""
    return isinstance(fonts, dict) and len(fonts) <= MAX_FONT_NUMBER + 1 and all(
        font_number(k) is not None and _font_name_ok(v) for k, v in fonts.items())


def font_names(entry: dict) -> dict[int, str]:
    """{game font: font name} an entry imports (a fonts entry, or a design's "fonts"); {} for any other."""
    k = kind(entry)
    fonts = entry.get("fonts") if k == "fonts" else entry["design"].get("fonts") if k == "design" else None
    return {int(n): name.strip() for n, name in (fonts or {}).items()}


def find_font(folder: Path, name: str) -> Path | None:
    """The font file `name` stands for in a layouts folder: fonts/<name>.ttf or .otf (any case), else the font
    there whose family is `name`; None when there is none."""
    return find_font_in(Path(folder) / FONT_FOLDER, name)


def find_font_in(where: Path, name: str) -> Path | None:
    """A .ttf/.otf directly in `where` whose file name (no extension) is `name` (font_key), else whose family is
    `name` (only the name table is read)."""
    where = Path(where)
    if not where.is_dir():
        return None
    found = sorted((p for p in where.iterdir() if p.is_file() and p.suffix.lower() in FONT_TYPES),
                   key=lambda p: (p.stat().st_mtime_ns * -1, p.name))   # newest first: a re-import wins
    low = font_key(name).lower()
    for p in found:
        if p.stem.lower() == low:
            return p
    from . import fontfile
    for p in found:
        try:
            if fontfile.family_of(p.read_bytes()).lower() == low:
                return p
        except OSError:
            continue
    return None


def lang_rel(rel: str) -> str:
    """The words file beside a layout: NSW/UI/GAME/THEME1.NSW -> NSW/UI/GAME/THEME1.LANG_EN."""
    return rel[:-4] + ".LANG_EN"


def problem(entry) -> str | None:
    """Why the manager won't carry an entry out (one sentence), or None."""
    clones = entry.get("clones") if isinstance(entry, dict) else None
    if isinstance(clones, list) and len(clones) > MAX_CLONES:
        return TOO_MANY
    if isinstance(entry, dict) and any(entry.get(key) for key in ENGINE):
        return MTSM_ENGINE
    if isinstance(entry, dict) and "design" in entry and kind(entry) is None:
        try:
            design_compile.check(entry.get("design"))
        except design_compile.CompileError as err:
            return f"This mod's scorebug design can't be built: {err}"
        return UNSUPPORTED
    if isinstance(entry, dict) and "fonts" in entry and "design" not in entry and kind(entry) is None:
        return BAD_FONTS
    if (isinstance(entry, dict) and "asset" in entry and "scale" in entry and not isinstance(entry["scale"], bool)
            and not _in_range("scale", entry["scale"])):
        return BAD_SCALE
    return UNSUPPORTED if kind(entry) is None else None


def blocked(folder: Path) -> str | None:
    """Why a mod's layouts keep it from being switched on (one sentence), or None. Reads the JSON, and looks for the
    font files its entries name (find_font)."""
    for path in files(folder):
        try:
            entries = read(path)
        except RecipeError as err:
            return str(err)
        for entry in entries:
            why = problem(entry)
            if why:
                return why
            for name in font_names(entry).values():
                if find_font(folder, name) is None:
                    return missing_font(name)
    return None


def missing_font(name: str) -> str:
    return f"This mod uses the font {name}, which isn't in its layouts/fonts folder."


def describe(entry: dict) -> list[str]:
    """What an entry does, for SHOW CHANGES: "style", "moved <asset>", "scaled <asset>"."""
    out = []
    if kind(entry) == "fonts":
        return [f"game font {int(n)}: {name}" for n, name in sorted(entry["fonts"].items(), key=lambda x: int(x[0]))]
    if isinstance(entry.get("design"), dict):
        out.append(f"design {entry['design'].get('name', '')}".strip())
    if entry.get("runs"):
        out.append("style")
    if "asset" in entry:
        if "x" in entry or "y" in entry:
            out.append(f"moved {entry['asset']}")
        if "scale" in entry:
            out.append(f"scaled {entry['asset']}")
        if entry.get("pieces"):
            out.append(f"restyled pieces of {entry['asset']}")
        if entry.get("colours"):
            out.append(f"recoloured {entry['asset']}")
        if entry.get("text"):
            out.append(f"restyled the text of {entry['asset']}")
    return out


def sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


class Build:
    """One layout file built from `start` (the last whole-file replacement, or the original) by recipe entries in
    order. `original` is the game's own file, which a style starts from."""

    words = None   # the game's word list: a design's queries are checked against it when set (check_layout_plan)

    def __init__(self, start: bytes, original: bytes, rel: str):
        self.rel, self.original = rel, bytes(original)
        self.notes: list[str] = []     # what was skipped, for the Play log (one sentence each)
        self.designs: set[str] = set()      # the names designs went into this file under, so far
        self.before_designs: bytes | None = None   # the file as it was before the first design: where the carrier
                                                   # is (a whole-file replacement's offsets can differ the game's)
        self.skipped: list[int] = []   # the entries (numbered from 0 in apply order) whose rest was skipped
        self._count = 0
        try:   # the old names (assh.Layout.aliases) come from the game's own file, so edits never change them
            self.aliases = Layout(self.original).aliases
        except (LayoutError, struct.error, OverflowError, ValueError):
            self.aliases = None
        try:
            self.lay = Layout(start, aliases=self.aliases)
        except (LayoutError, struct.error, OverflowError, ValueError):
            raise RecipeError(f"{rel} is not a screen layout the manager can read, so nothing was changed.") from None

    def apply(self, entry: dict, who: str) -> None:
        """Carry out one entry (problem() must allow it); RecipeError naming `who` when it doesn't fit this file."""
        self._count += 1
        why = problem(entry)
        if why:
            raise RecipeError(f"{who}: {why}")
        if kind(entry) == "design":
            return self._design(entry, who)
        if kind(entry) == "fonts":      # drawn by the layer into FONTS.NSW/TEX (layer.font_parts), not here
            return
        if kind(entry).split("+")[0] == "style":
            if sha1(self.original) != entry["of"].lower():
                raise RecipeError(f"{who}'s scorebug style was made for another version of the game's {self.rel}, "
                                  f"so nothing was changed. {_off_to_play(who)}")
            try:
                lay = Layout(self.original, aliases=self.aliases)
                lay.work = self.lay.work   # one budget for every edit of this file
                for src, name in entry.get("clones") or []:
                    lay.clone(int(src, 16), name)
                lay.apply_runs(entry["runs"])
            except (LayoutError, struct.error, OverflowError, ValueError):
                raise RecipeError(f"{who}'s scorebug style doesn't fit the game's {self.rel}, so nothing was "
                                  f"changed. {_off_to_play(who)}") from None
            self.lay = lay
            if self.designs:     # never a silent wipe: say that the style undid the design before it
                self.notes.append(f"{who}'s saved style starts from the game's own {self.rel}, so the scorebug "
                                  f"design before it doesn't show.")
        if "asset" in entry:
            try:
                self._move(entry, who)
            except RecipeError:
                raise
            except (LayoutError, struct.error, OverflowError, ValueError):
                raise RecipeError(f"{who}'s move of {entry['asset']} doesn't fit the game's {self.rel}, so nothing "
                                  f"was changed. {_off_to_play(who)}") from None

    def _move(self, entry: dict, who: str) -> None:
        name = entry["asset"]
        asset = self.lay.find(name)
        node = self.lay.frame(asset) if asset is not None else None
        if node is None:
            verb = "moves" if any(k in entry for k in ("x", "y", "scale")) else "restyles"
            raise RecipeError(f"{who} {verb} {name}, which the game's {self.rel} does not have, so nothing was "
                              f"changed. {_off_to_play(who)}")
        if "x" in entry or "y" in entry:
            self.lay.move(asset, node, entry.get("x"), entry.get("y"))
        if "scale" in entry and entry["scale"] != 1:
            # the overlay's own sizes (assh.resize_overlay): the game ignores a frame's scale field
            try:
                self.lay.resize_overlay(asset, node, entry["scale"])
            except TooBig:
                raise RecipeError(f"{who}'s SCALE of {entry['scale']:g} makes {name} too big for the game's "
                                  f"{self.rel}, so nothing was changed. {_off_to_play(who)}") from None
            except TooManyCopies:
                raise RecipeError(f"{who}'s SCALE would copy more shared scorebug pieces than the manager allows in "
                                  f"{self.rel}, so nothing was changed. {_off_to_play(who)}") from None
            asset = self.lay.find(name)
            node = self.lay.frame(asset)
        # pieces, text, colours; a pieces or colours list that changes nothing ends the entry there (MTSM's rule)
        if entry.get("pieces") and not edits.apply_pieces(self.lay, asset, entry["pieces"]):
            return self._skip(who, name, "piece")
        if entry.get("text"):
            edits.apply_text(self.lay, asset, entry["text"])
        if entry.get("colours") and not edits.apply_colours(self.lay, asset, entry["colours"]):
            return self._skip(who, name, "colour")

    def _design(self, entry: dict, who: str) -> None:
        d = entry["design"]
        name = design_compile.free_name(str(d.get("name")), self.designs)
        if self.before_designs is None:
            self.before_designs = self.lay.bytes()
        try:
            r = design_compile.build(self.lay.bytes(), d, design_compile.find_overlay(d), self.words,
                                     entry.get("pictures"), entry.get("clubs"), self.before_designs, name,
                                     aliases=self.aliases)
            lay = Layout(r.nsw, aliases=self.aliases)
            lay.copies = list(self.lay.copies)   # the scaled copies already in the file count against the cap
        except (design_compile.CompileError, LayoutError) as err:
            raise RecipeError(f"{who}'s scorebug design doesn't fit the game's {self.rel}, so nothing was changed. "
                              f"{err} {_off_to_play(who)}") from None
        except Exception:      # anything unexpected is refused the same way, never a crash at Play
            raise RecipeError(f"{who}'s scorebug design doesn't fit the game's {self.rel}, so nothing was "
                              f"changed. {_off_to_play(who)}") from None
        self.designs.add(name)
        lay.work = self.lay.work
        self.lay = lay

    def _skip(self, who: str, name: str, what: str) -> None:
        self.skipped.append(self._count - 1)
        self.notes.append(f"{who}: its {what} rules for {name} match nothing in the game's {self.rel}, so the rest "
                          f"of that change was skipped.")

    def bytes(self) -> bytes:
        return self.lay.bytes()


def lang_build(start: bytes, entries: list[tuple[dict, str]], rel: str, words=None) -> bytes:
    """The .LANG_EN beside a layout with the words of every design entry [(entry, who)] added in order (a name
    seen before numbered as Build numbers it); RecipeError naming who when they don't fit."""
    data = bytes(start)
    seen: set[str] = set()
    for entry, who in entries:
        if kind(entry) != "design":
            continue
        name = design_compile.free_name(str(entry["design"].get("name")), seen)
        try:
            data = design_compile.lang_bytes(data, entry["design"], words, name)
        except (lang_mod.LangError, design_compile.CompileError) as err:
            raise RecipeError(f"{who}: {err} {_off_to_play(who)}") from None
        except Exception:
            raise RecipeError(f"{who}: its scorebug design's words don't fit {rel}, so nothing was changed. "
                              f"{_off_to_play(who)}") from None
        seen.add(name)
    return data
