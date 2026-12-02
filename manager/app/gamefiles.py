"""GAME FILES: every file under the game's romfs as a tree (from game/romfs_list.tsv), search, previews, export,
and whole-file copies in a mod's romfs folder.

Nothing here writes into the game: a file put in a mod goes into the game at the next Play, through the layer.
The original of a file is the layer's backup when the layer has changed it (layer.json lists it), else the game's
own file, so previews and exports always show what the game shipped. Only paths the index lists are served or
copied; a path with a drive, "..", or not in the index is refused.
"""
import os
import shutil
import subprocess
import threading
from pathlib import Path

from . import layer, packs

TEXT_MAX = 256 * 1024     # bytes of a text file the preview shows
TEXT_TYPES = {".JSON", ".XML", ".TXT", ".CSV", ".EN_SRT", ".SRT", ".LST", ".INI", ".CFG", ".SIT", ".MD",
              ".SCR", ".H", ".TBL"}   # .SCR: the game's scripts (to Windows a screensaver, so never "opened")
IMAGE_TYPES = {".PNG": "image/png", ".JPG": "image/jpeg", ".JPEG": "image/jpeg", ".WEBP": "image/webp",
               ".GIF": "image/gif", ".BMP": "image/bmp"}
EDIT_IMAGES = {".PNG", ".JPG", ".JPEG", ".BMP"}   # pictures Windows has an "edit" action for (Paint)
CANT_EDIT = ("The manager can't open this kind of file for editing; EXPORT saves a copy you can open in a program "
             "you choose.")

_lock = threading.Lock()
_cache: dict = {}         # "index": (stamp, list), "tree": (stamp, dict)


class GameFileError(Exception):
    """A plain sentence: why a game file can't be shown, exported or copied."""

    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def forget() -> None:
    """Drop the cached index (tests; a new game folder)."""
    with _lock:
        _cache.clear()


def _stamp(settings):
    path = packs.index_path(settings)
    try:
        st = path.stat()
    except OSError:
        raise GameFileError("The game's file list (game\\romfs_list.tsv) can't be read; check the Game folder "
                            "in SETTINGS.", 404) from None
    return str(path), st.st_mtime_ns, st.st_size


def _load(settings):
    stamp = _stamp(settings)
    with _lock:
        held = _cache.get("index")
        if held and held[0] == stamp:
            return held[1], _cache["tree"]
    try:
        text = packs.index_path(settings).read_bytes().decode("utf-8", errors="replace")
    except OSError:
        raise GameFileError("The game's file list can't be read.", 404) from None
    files = []
    for line in text.split("\n"):
        bits = line.rstrip("\r").split("\t")
        if len(bits) != 3 or not bits[2].strip("/"):
            continue
        rel = bits[2].lstrip("/")
        if not packs._safe_rel(rel):
            continue
        try:
            size = int(bits[0])
        except ValueError:
            size = 0
        files.append((rel, size))
    tree: dict = {}
    for rel, size in files:
        parts = rel.split("/")
        for depth in range(len(parts) - 1):
            folder = "/".join(parts[:depth]).upper()
            node = tree.setdefault(folder, ({}, []))
            node[0][parts[depth]] = node[0].get(parts[depth], 0) + 1
        node = tree.setdefault("/".join(parts[:-1]).upper(), ({}, []))
        node[1].append((parts[-1], rel, size))
    keys = {packs.key(rel): rel for rel, _ in files}
    with _lock:
        _cache["index"] = (stamp, files)
        _cache["tree"] = tree
        _cache["keys"] = keys
    return files, tree


def index(settings) -> list:
    """[(romfs path as the index spells it, size)], cached until the file list changes."""
    return _load(settings)[0]


def kind_of(rel: str) -> str:
    """ "texture", "image", "text" or "other", by the file's extension."""
    suffix = Path(rel).suffix.upper()
    if suffix == ".TEX":
        return "texture"
    if suffix in IMAGE_TYPES:
        return "image"
    return "text" if suffix in TEXT_TYPES else "other"


def _file(name, rel, size):
    return {"name": name, "path": rel, "size": size, "kind": kind_of(rel)}


def listing(settings, folder: str) -> dict:
    """The folders (with how many files each holds) and files directly in `folder` ("" = romfs itself)."""
    _, tree = _load(settings)
    key = folder.strip("/").replace("\\", "/").upper()
    node = tree.get(key)
    if node is None:
        raise GameFileError("The game has no folder called that.", 404)
    return {"folder": key,
            "dirs": [{"name": n, "count": c} for n, c in sorted(node[0].items(), key=lambda x: x[0].upper())],
            "files": [_file(n, rel, size) for n, rel, size in sorted(node[1], key=lambda x: x[0].upper())]}


def search(settings, text: str, limit: int = 400) -> dict:
    """Files whose path holds every word of `text` (any case), in index order; "more" when there were more."""
    words = [w.upper() for w in str(text).replace("\\", "/").split()]
    results, more = [], False
    if words:
        for rel, size in index(settings):
            up = rel.upper()
            if all(w in up for w in words):
                if len(results) >= limit:
                    more = True
                    break
                results.append(_file(rel.rsplit("/", 1)[-1], rel, size))
    return {"results": results, "more": more}


def spelling(settings, rel) -> str:
    """The index's spelling of a game path; GameFileError when the game has no such file."""
    if not isinstance(rel, str) or not packs._safe_rel(rel.strip()):
        raise GameFileError("That is not a path inside the game's files.")
    _load(settings)
    with _lock:
        found = _cache["keys"].get(packs.key(rel.strip()))
    if found is None:
        raise GameFileError("The game has no file called that.", 404)
    return found


def _record(settings) -> dict:
    try:
        return layer._read_layer(settings)
    except layer.LayerError:
        return {}


def changed_by_mods(settings, rel: str) -> bool:
    """Whether the layer has changed this file in the game (its original is then in the layer's backup)."""
    return packs.key(rel) in _record(settings)


def original(settings, rel: str) -> Path:
    """The file as the game shipped it: the layer's backup when the layer changed it, else the game's file."""
    rel = spelling(settings, rel)
    entry = _record(settings).get(packs.key(rel))
    if entry is not None and entry.get("original") != layer.ABSENT:
        try:
            path = layer._inside(layer._layer_folder(settings) / "romfs", entry["path"])
        except layer.LayerError as err:
            raise GameFileError(str(err)) from None
        if path.is_file():
            return path
    path = packs.romfs_root(settings) / rel
    if not path.is_file():
        raise GameFileError(f"{rel} is in the game's file list but not in its folder.", 404)
    return path


def text_preview(settings, rel: str) -> dict:
    """The start of a text file: {"text", "cut": whether there is more, "size"}."""
    if kind_of(rel) != "text":
        raise GameFileError("Only text files can be shown as text.")
    path = original(settings, rel)
    size = path.stat().st_size
    with open(path, "rb") as f:
        raw = f.read(TEXT_MAX)
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = raw.decode("utf-16", errors="replace")
    else:
        text = raw.decode("utf-8-sig", errors="replace")
    return {"text": text, "cut": size > TEXT_MAX, "size": size}


def how_to_edit(rel: str) -> str | None:
    """ "text" (opened in Notepad), "image" (Windows' "edit" action), or None: EDIT A COPY never opens any other
    file, so a mod's .BAT, .EXE or .SCR is never run."""
    suffix = Path(rel).suffix.upper()
    if suffix in TEXT_TYPES:
        return "text"
    return "image" if suffix in EDIT_IMAGES else None


def notepad() -> str:
    return os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "notepad.exe")


def open_to_edit(path: Path, how: str) -> None:
    """Opens a copy for editing as how_to_edit says; never with the file's own "open" action."""
    if how == "text":
        subprocess.Popen([notepad(), str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    elif how == "image":
        os.startfile(str(path), "edit")
    else:
        raise GameFileError(CANT_EDIT)


def free_name(folder: Path, name: str) -> Path:
    """`folder/name`, or "<stem> (2)<suffix>" and so on when that is taken."""
    path = folder / name
    n = 1
    stem, suffix = Path(name).stem, Path(name).suffix
    while path.exists():
        n += 1
        path = folder / f"{stem} ({n}){suffix}"
    return path


def export(settings, rel: str, dest: Path) -> Path:
    """A copy of the original in `dest`, never over another file; its path."""
    src = original(settings, rel)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    out = free_name(dest, src.name)
    part = out.with_name(out.name + ".part")
    shutil.copyfile(src, part)
    os.replace(part, out)
    return out


def _mod_path(romfs_root: Path, rel: str) -> Path:
    try:
        return packs._inside(Path(romfs_root), rel)
    except packs.PackError as err:
        raise GameFileError(str(err)) from None


def put_in_mod(settings, romfs_root: Path, rel: str, source: Path) -> Path:
    """`source` as the mod's whole-file replacement of game file `rel` (romfs_root/<rel as the game spells it>)."""
    rel = spelling(settings, rel)
    dest = _mod_path(romfs_root, rel)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    shutil.copyfile(source, part)
    os.replace(part, dest)
    return dest


def in_mod(romfs_root: Path | None, rel: str) -> bool:
    return romfs_root is not None and packs._safe_rel(rel) and (Path(romfs_root) / rel).is_file()


def copy_to_mod(settings, romfs_root: Path, rel: str) -> Path:
    """The mod's copy of `rel`: made from the original when the mod has none yet (an existing copy is kept)."""
    rel = spelling(settings, rel)
    dest = _mod_path(romfs_root, rel)
    if dest.is_file():
        return dest
    return put_in_mod(settings, romfs_root, rel, original(settings, rel))


def remove_from_mod(romfs_root: Path, rel: str) -> bool:
    """Takes the mod's copy of `rel` out (and folders left empty, up to romfs_root); whether there was one."""
    if not packs._safe_rel(rel):
        raise GameFileError("That is not a path inside the game's files.")
    root = Path(romfs_root)
    path = _mod_path(root, rel)
    if not path.is_file():
        return False
    path.unlink()
    parent = path.parent
    while parent != root and parent.is_relative_to(root):
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent
    return True
