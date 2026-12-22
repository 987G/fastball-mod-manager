"""Mod manifests: MODS/<id>/mod.json -> Mod, and placeholder expansion."""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import features as feature_list
from .config import Settings


class ManifestError(Exception):
    """A mod.json that cannot be used; the message names the mod folder."""


@dataclass
class Mod:
    id: str
    name: str
    description: str
    folder: Path
    art: str
    files: dict | None
    runtime: dict | None
    server: dict | None
    profile: str | None
    order: int
    patches: Path | None = None  # code patch file (absolute), read by recomp/gen.py --patches
    art_file: Path | None = None  # the mod's own picture, when "art" names an image file in its folder
    card: Path | None = None      # its title card picture ("card": an image file in its folder)
    features: list | None = None  # its feature list ("features": a Markdown file in its folder), parsed
    card_text: dict | None = None  # its title card text ("card": a .json file in its folder), validated
    ship: list | None = None      # globs of the only files ever published ("ship"), relative to its folder
    version: str | None = None    # its own version ("version": short text like "6" or "1.2")
    needs: list[str] = field(default_factory=list)  # ids of mods that must be on whenever this one is
    folders: dict[str, Path] = field(default_factory=dict)  # name -> folder inside the mod folder (UI opens it)
    romfs: Path | None = None  # a game-file pack: replacement game files laid out as under <game>/game/romfs
    author: str = ""              # who made it ("author")
    preview: Path | None = None   # its picture: "preview", else preview.png, else a colour PNG under textures/
    textures: Path | None = None  # texture files (textures/ or "textures"), laid out like the game's
    rosters: Path | None = None   # roster files (rosters/ or "rosters")
    layouts: Path | None = None   # screen layout files (layouts/ or "layouts")
    code: Path | None = None      # code mod files (code/ or "code")
    sounds: Path | None = None    # sounds put inside sound banks (sounds/ or "sounds"): <bank path>/<sound name>.wav
    workspace: str | None = None  # the other manager's tab for it ("workspace")
    shared_id: str | None = None  # the other manager's id for it ("shared_id")
    touches: list[str] = field(default_factory=list)  # romfs paths its scripts or code change ("touches")
    set_defaults: bool = False    # its own code sets start as their `set` line says ("set_defaults")
    keep_normals: bool = False    # its jersey pictures leave the normal maps alone: no stitching fix ("keep_normals")

    @property
    def has_files(self) -> bool:
        """Whether switching it on or off changes game files: file steps, or game-file parts."""
        return bool(self.files) or has_layer_parts(self)

    @property
    def always_off(self) -> bool:
        """A folder whose name starts with "_" is never switched on."""
        return self.folder.name.startswith("_")


_JERSEYS: dict = {}   # textures folder -> (its folders' times, the answer)


def has_jerseys(mod: Mod) -> bool:
    """Whether the mod has a picture in a uniform pack: a PNG anywhere under a UNIFORM.TEX folder of its textures (the
    packs layer.texture_parts gives it; subfolders count, as Play takes them), the pictures whose jersey stitching
    Play takes out unless the mod says "keep_normals". Cached on the folders' change times."""
    if mod.textures is None or not Path(mod.textures).is_dir():
        return False
    root = Path(mod.textures)
    stamp, folders = [], []
    for dirpath, dirnames, _files in os.walk(root):
        dirnames.sort()
        try:
            stamp.append((dirpath, os.stat(dirpath).st_mtime_ns))
        except OSError:
            pass
        if any(part.upper() == "UNIFORM.TEX" for part in Path(dirpath).relative_to(root).parts):
            folders.append(dirpath)
    key = str(root)
    held = _JERSEYS.get(key)
    if held is not None and held[0] == stamp:
        return held[1]
    found = any(name.lower().endswith(".png") for d in folders for name in os.listdir(d)
                if os.path.isfile(os.path.join(d, name)))
    _JERSEYS[key] = (stamp, found)
    return found


def has_layer_parts(mod: Mod) -> bool:
    return any(p is not None for p in (mod.romfs, mod.textures, mod.rosters, mod.layouts, mod.sounds))


def is_layer_mod(mod: Mod) -> bool:
    """A mod whose game files the layer builds (game-file parts and no "files" steps)."""
    return not mod.files and has_layer_parts(mod)


ART_FILE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
FEATURE_SUFFIXES = (".md", ".txt")
CARD_TEXT_SUFFIX = ".json"
CARD_TEXT_KEYS = ("tagline", "highlights", "note")
MAX_HIGHLIGHTS = 3
VERSION_MAX = 16  # characters in a mod's "version"


def clean_version(value) -> str:
    """A mod's version as the page draws it: text of 1 to VERSION_MAX characters, trimmed;
    ValueError saying what is wrong otherwise."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("version must be short text, like \"6\" or \"1.2\"")
    value = value.strip()
    if len(value) > VERSION_MAX:
        raise ValueError(f"version must be at most {VERSION_MAX} characters, not {len(value)}")
    return value


def _own_file(folder: Path, value: str, what: str) -> Path:
    """`value` as a file inside the mod's folder; ManifestError naming `what` when outside or missing."""
    root = folder.resolve()
    path = (root / value).resolve()
    if not path.is_relative_to(root):
        raise ManifestError(f"mod {folder.name!r}: its {what} {value} is outside the mod folder")
    if not path.is_file():
        raise ManifestError(f"mod {folder.name!r}: its {what} {path} is missing")
    return path


def _art_file(folder: Path, art) -> Path | None:
    """`art` is either a game art name (CROSS/LIVE/<name>.WEBP) or an image file in the mod's folder."""
    if not isinstance(art, str) or not art.lower().endswith(ART_FILE_SUFFIXES):
        return None
    return _own_file(folder, art, "art file")


def _card(folder: Path, card) -> Path | None:
    if card is None or (isinstance(card, str) and card.lower().endswith(CARD_TEXT_SUFFIX)):
        return None  # no card, or card text (_card_text)
    if not isinstance(card, str) or not card.lower().endswith(ART_FILE_SUFFIXES):
        raise ManifestError(f"mod {folder.name!r}: card must be an image file in the mod folder "
                            f"({', '.join(ART_FILE_SUFFIXES)}) or its card text ({CARD_TEXT_SUFFIX})")
    return _own_file(folder, card, "title card")


def _card_text(folder: Path, card) -> dict | None:
    """`card` naming a .json file: {"tagline": str, "highlights": up to 3 [head, rest], "note": str}."""
    if not isinstance(card, str) or not card.lower().endswith(CARD_TEXT_SUFFIX):
        return None
    path = _own_file(folder, card, "title card text")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError) as e:
        raise ManifestError(f"mod {folder.name!r}: cannot read its title card text {path}: {e}") from e

    try:
        return clean_card_text(data)
    except ValueError as e:
        raise ManifestError(f"mod {folder.name!r}: its title card text {path}: {e}") from None


def clean_card_text(data) -> dict:
    """Title card text as the page draws it: {"tagline": str, "highlights": up to 3 [head, rest],
    "note": str}; ValueError saying what is wrong otherwise."""
    if not isinstance(data, dict):
        raise ValueError("must hold a JSON object")
    unknown = sorted(set(data) - set(CARD_TEXT_KEYS))
    if unknown:
        raise ValueError(f"unknown key {unknown[0]!r} (keys: {', '.join(CARD_TEXT_KEYS)})")
    tagline, highlights, note = data.get("tagline"), data.get("highlights"), data.get("note", "")
    if not isinstance(tagline, str):
        raise ValueError("tagline must be text")
    if not isinstance(highlights, list) or len(highlights) > MAX_HIGHLIGHTS:
        raise ValueError(f"highlights must be a list of up to {MAX_HIGHLIGHTS} [head, rest] pairs")
    for item in highlights:
        if not (isinstance(item, list) and len(item) == 2 and all(isinstance(s, str) for s in item)):
            raise ValueError(f"each highlight must be [head, rest] text, not {item!r}")
    if note is None:
        note = ""
    if not isinstance(note, str):
        raise ValueError("note must be text")
    return {"tagline": tagline, "highlights": [list(h) for h in highlights], "note": note}


def _ship_glob(folder: Path, glob) -> str:
    """One "ship" glob: relative to the mod folder, forward slashes, never leaving the folder."""
    if not isinstance(glob, str) or not glob.strip():
        raise ManifestError(f"mod {folder.name!r}: each ship entry must be a file pattern, not {glob!r}")
    if "\\" in glob:
        raise ManifestError(f"mod {folder.name!r}: ship pattern {glob!r} must use forward slashes")
    if glob.startswith("/") or ":" in glob or ".." in PurePosixPath(glob).parts:
        raise ManifestError(f"mod {folder.name!r}: ship pattern {glob!r} reaches outside the mod folder")
    if glob != glob.strip():
        raise ManifestError(f"mod {folder.name!r}: ship pattern {glob!r} starts or ends with a space")
    if any(part in ("", ".") for part in glob.split("/")):
        raise ManifestError(f"mod {folder.name!r}: ship pattern {glob!r} has an empty or \".\" part "
                            f"or ends with \"/\"; name files relative to the mod folder, like release/*.md")
    return glob


def _ship(folder: Path, value) -> list | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise ManifestError(f"mod {folder.name!r}: ship must be a list of file patterns")
    return [_ship_glob(folder, g) for g in value]


def shipped_files(mod: Mod) -> list[Path]:
    """The only files of `mod` that may be published: mod.json plus every regular file its "ship"
    globs match, resolved, sorted, no duplicates. ManifestError naming the mod when it has no ship
    list, a pattern leaves the folder, or a match resolves outside it (a link or junction)."""
    folder = mod.folder
    if mod.ship is None:
        raise ManifestError(f"mod {folder.name!r}: has no ship list, so nothing of it may be published")
    root = folder.resolve()

    def inside(path: Path) -> Path:
        real = path.resolve()
        if not real.is_relative_to(root):
            raise ManifestError(f"mod {folder.name!r}: shipped file {path} leads outside the mod folder "
                                f"(to {real})")
        return real

    found = {inside(root / "mod.json")}
    for glob in mod.ship:
        for path in root.glob(_ship_glob(folder, glob)):
            if path.is_file():
                found.add(inside(path))
    return sorted(found)


def _features(folder: Path, value) -> list | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.lower().endswith(FEATURE_SUFFIXES):
        raise ManifestError(f"mod {folder.name!r}: features must be a Markdown file in the mod folder (.md)")
    path = _own_file(folder, value, "feature list")
    try:
        data = path.read_bytes()
        if len(data) > feature_list.MAX_BYTES:
            raise ManifestError(f"mod {folder.name!r}: its feature list {path} is over "
                                f"{feature_list.MAX_BYTES // 1024} KB")
        return feature_list.parse(data.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError) as e:
        raise ManifestError(f"mod {folder.name!r}: cannot read its feature list {path}: {e}") from e


def _needs(folder: Path, needs) -> list[str]:
    if needs is None:
        return []
    if not isinstance(needs, list) or not all(isinstance(n, str) and n.strip() for n in needs):
        raise ManifestError(f"mod {folder.name!r}: needs must be a list of mod ids")
    return list(needs)


def _folders(folder: Path, folders) -> dict[str, Path]:
    """"folders": {name: path in the mod folder}; the UI offers to open each one."""
    if folders is None:
        return {}
    if not isinstance(folders, dict):
        raise ManifestError(f"mod {folder.name!r}: folders must map names to folders in the mod folder")
    root = folder.resolve()
    out = {}
    for name, rel in folders.items():
        if not name or ":" in name or not isinstance(rel, str) or not rel.strip():
            raise ManifestError(f"mod {folder.name!r}: folders entry {name!r} must name a folder "
                                "in the mod folder")
        path = (root / rel).resolve()
        if not path.is_relative_to(root):
            raise ManifestError(f"mod {folder.name!r}: its folder {rel} is outside the mod folder")
        out[name] = path
    return out


PACK_FOLDER = "romfs"  # a mod folder with this subfolder and no "files" steps is a game-file pack


def _romfs(folder: Path, data: dict) -> Path | None:
    """The folder of a game-file pack's replacement files: "romfs" names it, else a romfs folder
    beside mod.json makes the mod a pack when it has no "files" steps; None for any other mod."""
    if "romfs" not in data:
        path = folder / PACK_FOLDER
        return path if not data.get("files") and path.is_dir() else None
    value = data["romfs"]
    if data.get("files"):
        raise ManifestError(f"mod {folder.name!r}: has both \"romfs\" and \"files\"; a game-file pack "
                            "has only its romfs folder")
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(f"mod {folder.name!r}: romfs must name a folder in the mod folder")
    root = folder.resolve()
    path = (root / value).resolve()
    if not path.is_relative_to(root) or path == root:
        raise ManifestError(f"mod {folder.name!r}: its romfs folder {value} is outside the mod folder")
    if not path.is_dir():
        raise ManifestError(f"mod {folder.name!r}: its romfs folder {path} is missing")
    return folder / value


def _part_folder(folder: Path, data: dict, key: str) -> Path | None:
    """A part folder (textures, rosters, layouts, code): the key may name one inside the mod folder,
    else a folder of that name beside mod.json; None when there is none. A mod with "files", "runtime",
    "server" or "patches" never picks a folder up by name (only game-file mods laid out like Mod the Show
    Manager's do), so a script mod with a code/ folder beside it stays usable; a code folder is still picked
    up beside a "patches" file (both hold code patch files)."""
    if key not in data:
        others = ("files", "runtime", "server") if key == "code" else ("files", "runtime", "server", "patches")
        if any(k in data for k in others):
            return None
        path = folder / key
        return path if path.is_dir() else None
    value = data[key]
    if not isinstance(value, str) or not value.strip():
        raise ManifestError(f"mod {folder.name!r}: {key} must name a folder in the mod folder")
    root = folder.resolve()
    path = (root / value).resolve()
    if not path.is_relative_to(root) or path == root:
        raise ManifestError(f"mod {folder.name!r}: its {key} folder {value} is outside the mod folder")
    if not path.is_dir():
        raise ManifestError(f"mod {folder.name!r}: its {key} folder {path} is missing")
    return folder / value


NOT_COLOUR = ("normal", "emissive", "rough", "metal", "_mask")


def _preview(folder: Path, data: dict, textures: Path | None) -> Path | None:
    """"preview" names an image in the mod folder, else preview.png, else the first colour PNG
    (no normal, emissive, rough, metal or mask map) under the textures folder."""
    value = data.get("preview")
    if value is not None:
        if not isinstance(value, str) or not value.strip():
            raise ManifestError(f"mod {folder.name!r}: preview must be an image file in the mod folder")
        return _own_file(folder, value, "preview picture")
    if (folder / "preview.png").is_file():
        return folder / "preview.png"
    if textures is not None:
        for path in sorted(textures.rglob("*.png")):
            if path.is_file() and not any(w in path.name.lower() for w in NOT_COLOUR):
                return path
    return None


def _text(folder: Path, data: dict, key: str, default):
    value = data.get(key, default)
    if value is not None and not isinstance(value, str):
        raise ManifestError(f"mod {folder.name!r}: {key} must be text")
    return value


KINDS = ["Gameplay", "Code", "Rosters", "Uniforms", "Stadiums", "Scoreboards", "Bats & Gear",
         "Sounds", "Fonts", "Menus", "Card Art", "Other"]
LAYER_PARTS = ("textures", "rosters", "layouts", "sounds")
SUPPORTED_LAYER_PARTS: set[str] = {"textures", "rosters", "layouts", "code", "sounds"}  # parts this version of the manager can put in the game
PART_WORDS = {"textures": "textures", "rosters": "roster files", "layouts": "screen layouts",
              "code": "code mods", "sounds": "sounds for sound banks"}


def _path_kind(rel: str) -> str:
    """The kind of one game file, from its path under romfs or textures."""
    up = rel.upper().replace("\\", "/")
    for prefixes, kind in ((("FRONTEND/STATS/",), "Rosters"),
                           (("NSW/UNIFORMS/", "FRONTEND/UNIFORMS/"), "Uniforms"),
                           (("NSW/STADIUMS/",), "Stadiums"),
                           (("NSW/UI/GAME/",), "Scoreboards"),
                           (("NSW/OBJECTS/", "NSW/CHARACTERS/", "FRONTEND/EQUIPMENT/"), "Bats & Gear"),
                           (("NSW/AUDIO/",), "Sounds")):
        if up.startswith(prefixes):
            return kind
    if "FONTS" in up:
        return "Fonts"
    if up.startswith("NSW/UI/ART/") or "CREATEUNIFORM" in up:
        return "Menus"
    if up.startswith("CROSS/LIVE/"):
        return "Card Art"
    return "Other"


def kinds(mod: Mod) -> list[str]:
    """What a mod changes, as tab names, in KINDS order."""
    found = set()
    if mod.runtime or mod.server or mod.files:
        found.add("Gameplay")
    if mod.patches is not None or mod.code is not None or (mod.folder / "patches").exists():
        found.add("Code")
    for root in (mod.romfs, mod.textures):
        if root is not None:
            found.update(_path_kind(p.relative_to(root).as_posix())
                         for p in root.rglob("*") if p.is_file())
    if mod.rosters is not None:
        found.add("Rosters")
    if mod.layouts is not None:
        found.add("Scoreboards")
    if mod.sounds is not None:
        found.add("Sounds")
    return [k for k in KINDS if k in found]


def blocked_reason(mod: Mod) -> str | None:
    """Why the mod cannot be switched on in this version, or None. Layout recipes are looked into (only
    their JSON): an entry the manager can't carry out blocks the mod (layouts.recipe.blocked)."""
    words = [PART_WORDS[p] for p in ("textures", "rosters", "layouts", "code", "sounds")
             if getattr(mod, p) is not None and p not in SUPPORTED_LAYER_PARTS]
    if not words:
        if mod.layouts is not None and "layouts" in SUPPORTED_LAYER_PARTS:
            from .layouts import recipe
            try:
                return recipe.blocked(mod.layouts)
            except OSError:   # the folder can't be listed (permissions, a drive gone)
                return "The manager can't open this mod's layouts folder; check that it is still there and not locked."
        return None
    text = words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]
    return f"This mod has {text}, which a later version of the manager puts in the game."


def unavailable_reason(mod: Mod) -> str | None:
    """Why the mod cannot be switched on (blocked parts, or a folder starting with "_"), or None."""
    if mod.always_off:
        return (f"{mod.name} is in a folder whose name starts with \"_\", so it is never "
                "switched on. Rename the folder to use it.")
    return blocked_reason(mod)


def _touches(folder: Path, value) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ManifestError(f"mod {folder.name!r}: touches must be a list of game file paths")
    return [v.strip() for v in value]


def _flag(folder: Path, data: dict, key: str) -> bool:
    """A true/false manifest key (absent: false)."""
    value = data.get(key, False)
    if not isinstance(value, bool):
        raise ManifestError(f"mod {folder.name!r}: {key} must be true or false")
    return value


def _load(folder: Path) -> Mod:
    path = folder / "mod.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        raise ManifestError(f"mod {folder.name!r}: cannot read {path}: {e}") from e
    if not isinstance(data, dict):
        raise ManifestError(f"mod {folder.name!r}: {path} must hold a JSON object")
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ManifestError(f"mod {folder.name!r}: {path} has no name")
    patches = data.get("patches")
    if patches is not None:
        if not isinstance(patches, str) or not patches.strip():
            raise ManifestError(f"mod {folder.name!r}: {path}: patches must be a file path")
        patches = (folder / patches).absolute()
        if not patches.is_file():
            raise ManifestError(f"mod {folder.name!r}: its patch file {patches} is missing")
    version = None
    if "version" in data:
        try:
            version = clean_version(data["version"])
        except ValueError as e:
            raise ManifestError(f"mod {folder.name!r}: {path}: {e}") from None
    textures = _part_folder(folder, data, "textures")
    return Mod(id=folder.name, name=name, description=data.get("description", ""),
               folder=folder, art=data.get("art", ""), files=data.get("files"),
               runtime=data.get("runtime"), server=data.get("server"),
               profile=data.get("profile"), order=data.get("order", 100), patches=patches,
               art_file=_art_file(folder, data.get("art")), card=_card(folder, data.get("card")),
               features=_features(folder, data.get("features")),
               card_text=_card_text(folder, data.get("card")), ship=_ship(folder, data.get("ship")),
               version=version, needs=_needs(folder, data.get("needs")),
               folders=_folders(folder, data.get("folders")), romfs=_romfs(folder, data),
               author=_text(folder, data, "author", "") or "", preview=_preview(folder, data, textures),
               textures=textures, rosters=_part_folder(folder, data, "rosters"),
               layouts=_part_folder(folder, data, "layouts"), code=_part_folder(folder, data, "code"),
               sounds=_part_folder(folder, data, "sounds"),
               workspace=_text(folder, data, "workspace", None),
               shared_id=_text(folder, data, "shared_id", None),
               touches=_touches(folder, data.get("touches")),
               set_defaults=_flag(folder, data, "set_defaults"),
               keep_normals=_flag(folder, data, "keep_normals"))


def load_all(settings: Settings) -> list[Mod]:
    """Every MODS/*/mod.json, sorted by order then name; none while the mods folder does not
    exist yet (a new manager, before its first download)."""
    root = Path(settings.mods)
    if not root.exists():
        return []
    folders = [p for p in root.iterdir() if p.is_dir() and (p / "mod.json").is_file()]
    return sorted((_load(f) for f in folders), key=lambda m: (m.order, m.name))


# mod id -> where the manager does its work now. Such a mod is no longer offered, listed or run, nor updated for a
# player that still has it (extras.take_over puts the old folder away)
RETIRED = {"all-equipment": "SETTINGS > OFFLINE EXTRAS"}
DEVELOPER_ID = "developer"   # the Developer mod: shown and used only with SETTINGS' Developer tools on


def hidden_ids(settings: Settings) -> set[str]:
    """The mods the manager keeps out of sight and out of the game: the Developer mod while Developer tools is off.
    Its line in selection.json is kept, so it comes back as it was when the setting is turned on again."""
    return set() if getattr(settings, "developer_tools", False) else {DEVELOPER_ID}


def visible(all_mods: list, settings: Settings) -> list:
    """all_mods without the hidden ones (hidden_ids) and those that are a part of the manager now (RETIRED)."""
    hidden = hidden_ids(settings) | RETIRED.keys()
    return [m for m in all_mods if m.id not in hidden]


def expand(value, mod: Mod, settings: Settings, extra: dict | None = None):
    """Replace {mod} {mods} {game} {state} {port} (+ extra keys, e.g. {profile})
    in strings, recursively through lists and dict values. Unknown {..} stay."""
    subs = {"mod": mod.folder, "mods": settings.mods, "game": settings.game,
            "state": settings.state, "port": settings.packages_port}
    subs.update(extra or {})
    subs = {k: str(v) for k, v in subs.items()}
    return _expand(value, subs)


def _expand(value, subs: dict):
    if isinstance(value, str):
        for key, text in subs.items():
            value = value.replace("{" + key + "}", text)
        return value
    if isinstance(value, list):
        return [_expand(v, subs) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v, subs) for k, v in value.items()}
    return value
