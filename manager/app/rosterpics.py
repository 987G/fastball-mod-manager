"""Pictures on the ROSTERS screen: a player's face, a college's logos and uniforms.

A picture is one texture of a texture pack (*.TEX). The screen shows it as the player will see it: the picture a
switched-on mod brings for it (the last one in library order), else the game's own, which app/picworker.py turns
into a PNG under the setup's Python (it needs numpy) and keeps in state/cache/pictures. A replacement is saved in
the roster mod as textures/<pack path>/<texture name>.png, the layout app/layer.py (and Mod the Show Manager) puts
into the pack at Play; nothing is written into the game here.

Faces: NSW/CHARACTERS/HEADS/<LAST_FIRST, maybe a letter more>/<folder>-COLOR.TEX holds the face texture
<folder>-color. Colleges: MLBUNIS.JSON points a college's team number at NSW/UNIFORMS/NCAA/<short>/{HOME,AWAY};
its logos are logo<k>uni_<short> in NSW/UI/ART/TEXTURES/LOGO<k>.TEX.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from . import layer, packs, procs
from .tex import png, tx12

HEADS = "NSW/CHARACTERS/HEADS/"
LOGO_PACK = "NSW/UI/ART/TEXTURES/LOGO{k}.TEX"
UNIFORM_LIST = "FRONTEND/UNIFORMS/MLBUNIS.JSON"
WORKER = Path(__file__).with_name("picworker.py")
MAX_PICTURE = 16 * 1024 * 1024
WORKER_TIMEOUT = 120
VERSION = "2"                    # bump when picworker.py makes other pictures of the same texture


class PictureError(ValueError):
    """One plain sentence; nothing was changed."""


# ---- the game's index ----------------------------------------------------------------------------------------------
_INDEX: dict = {}


def _paths(settings) -> list[str]:
    """Every file in the game's index (romfs_list.tsv), upper-case, without the leading "/"; cached by its time."""
    path = packs.index_path(settings)
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return []
    if _INDEX.get("path") != str(path) or _INDEX.get("stamp") != stamp:
        out = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            bits = line.split("\t")
            if len(bits) == 3:
                out.append(bits[2].strip().lstrip("/").upper())
        _INDEX.update(path=str(path), stamp=stamp, files=out)
    return _INDEX["files"]


def _key(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def face_folders(settings, first: str, last: str) -> list[str]:
    """The head folders that may be this player's: LAST_FIRST itself first, then those with a letter more."""
    key = f"{_key(last)}_{_key(first)}"
    found = {p[len(HEADS):].split("/", 1)[0] for p in _paths(settings) if p.startswith(HEADS + key)}
    return sorted(found, key=lambda f: (f != key, len(f), f))


def face_pack(folder: str) -> tuple[str, str]:
    """(the face's pack, its texture name)."""
    return f"{HEADS}{folder}/{folder}-COLOR.TEX", f"{folder.lower()}-color"


# ---- packs ---------------------------------------------------------------------------------------------------------
def _original(settings, rel: str) -> Path:
    """The game's own copy of a file: the layer's backup when the layer holds one, else the game's file."""
    k = packs.key(rel)
    try:
        return Path(layer._roster_sources(settings, {k: layer.Target(rel)})[k])
    except layer.LayerError as err:
        raise PictureError(str(err)) from None


def _rel(rel: str) -> str:
    rel = str(rel).replace("\\", "/").lstrip("/")
    if not rel.upper().endswith(".TEX") or ".." in rel.split("/") or not packs._safe_rel(rel):
        raise PictureError("That is not a texture pack of the game.")
    return rel.upper()


_NAMES: dict = {}


def names_in(settings, rel: str) -> list[dict]:
    """The pack's textures (each name once, in the pack's order) with their size."""
    rel = _rel(rel)
    path = _original(settings, rel)
    try:
        st = path.stat()
    except OSError:
        raise PictureError(f"The game has no {rel}.") from None
    stamp = (str(path), st.st_size, st.st_mtime_ns)
    if _NAMES.get(rel, (None,))[0] != stamp:
        try:
            entries = tx12.read_table(path)
        except tx12.TexError as err:
            raise PictureError(str(err)) from None
        seen, out = set(), []
        for e in entries:
            if e.name.lower() not in seen:
                seen.add(e.name.lower())
                w, h = (e.levels[0].width, e.levels[0].height) if e.levels else (0, 0)
                out.append({"name": e.name, "width": w, "height": h, "format": tx12.FORMATS[e.fmt].name
                            if e.fmt in tx12.FORMATS else str(e.fmt), "can_change": tx12.writable(e.fmt)})
        _NAMES[rel] = (stamp, out)
    return _NAMES[rel][1]


def _has(settings, rel: str, name: str) -> dict:
    found = next((e for e in names_in(settings, rel) if e["name"].lower() == name.lower()), None)
    if found is None:
        raise PictureError(f"{rel.rsplit('/', 1)[-1]} has no picture called {name}.")
    return found


# ---- what the player sees ------------------------------------------------------------------------------------------
def _mod_pictures(mod, rel: str) -> list[Path]:
    """The PNGs in the mod's folder for that pack (its folders may be spelled in any case)."""
    if mod.textures is None:
        return []
    here = Path(mod.textures)
    for part in rel.split("/"):
        if not here.is_dir():
            return []
        here = next((c for c in here.iterdir() if c.name.upper() == part.upper()), None)
        if here is None:
            return []
    if not here.is_dir():
        return []
    return sorted(p for p in here.iterdir() if p.is_file() and p.name.lower().endswith(".png"))


def shown_all(mods_in_order: list, rel: str) -> dict[str, tuple[str, Path]]:
    """{texture name: (the mod's name, its picture)} for one pack: the last switched-on mod's picture of each
    texture (each mod's folder read once)."""
    rel, out = _rel(rel), {}
    for mod in mods_in_order:
        for path in _mod_pictures(mod, rel):
            out[layer.texture_name(path.name)] = (mod.name, path)
    return out


def shown(mods_in_order: list, rel: str, name: str) -> tuple[str, Path] | None:
    """(the mod's name, its picture) of the last switched-on mod that brings one for this texture, else None."""
    return shown_all(mods_in_order, rel).get(name.lower())


def _cache(settings) -> Path:
    return Path(settings.state) / "cache" / "pictures"


def export(settings, rel: str, name: str, run=None) -> Path:
    """The game's own picture as a PNG (made once, then kept in the cache)."""
    rel = _rel(rel)
    info = _has(settings, rel, name)
    if not info["can_change"] and info["format"].startswith("ASTC"):
        raise PictureError("This picture is in a format the manager can't show.")
    source = _original(settings, rel)
    st = source.stat()
    digest = hashlib.sha256(f"{source}|{st.st_size}|{st.st_mtime_ns}|{name.lower()}|{VERSION}".encode()).hexdigest()[:32]
    out = _cache(settings) / f"{digest}.png"
    if out.is_file():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, job_path = tempfile.mkstemp(prefix="picture.", suffix=".json", dir=out.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"pack": str(source), "name": name, "out": str(out)}, f)
    try:
        answer = (run or _run_worker)(settings, Path(job_path))
    finally:
        Path(job_path).unlink(missing_ok=True)
    if not answer.get("ok") or not out.is_file():
        raise PictureError(answer.get("error") or "The picture could not be made.")
    return out


def _run_worker(settings, job: Path) -> dict:
    argv = [layer._worker_python(settings), "-I", "-X", "utf8", "-c", procs.BOOT, str(WORKER), str(job)]
    try:
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=WORKER_TIMEOUT,
                              creationflags=layer._NO_WINDOW | layer._BELOW_NORMAL)
    except (OSError, subprocess.TimeoutExpired) as err:
        return {"ok": False, "error": f"The picture could not be made ({_why(err)})."}
    return layer._result_line(done.stdout) or {"ok": False, "error": "The picture maker gave no answer."}


def _why(err) -> str:
    return getattr(err, "strerror", None) or str(err) or type(err).__name__


# ---- replacing -----------------------------------------------------------------------------------------------------
def _pack_folder(folder: Path, rel: str) -> Path:
    return Path(folder) / "textures" / rel


def replace(settings, target, rel: str, name: str, data: bytes) -> Path:
    """The PNG saved into the target mod (rostereditor.Target: made only once everything is checked) as
    textures/<pack>/<name>.png (any picture it had for that texture goes)."""
    rel = _rel(rel)
    info = _has(settings, rel, name)
    if not info["can_change"]:
        raise PictureError("This picture is in a format the manager can't change.")
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_PICTURE:
        raise PictureError("The picture is missing or over 16 MB.")
    try:
        w, h, _depth, _ctype, inter = png._header(bytes(data[:33]))
    except png.PngError as err:
        raise PictureError(str(err)) from None
    if inter:
        raise PictureError(png.INTERLACED)
    target.make()
    folder = _pack_folder(target.mod.folder, rel)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{info['name']}.png"
    fd, tmp = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(bytes(data))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    for other in folder.iterdir():
        if other != path and other.name.lower().endswith(".png") and layer.texture_name(other.name) == name.lower():
            other.unlink()
    return path


def forget(folder: Path, rel: str, name: str) -> bool:
    """The mod's picture for that texture taken out (empty folders too); whether there was one."""
    rel = _rel(rel)
    target = _pack_folder(folder, rel)
    gone = False
    if target.is_dir():
        for other in target.iterdir():
            if other.name.lower().endswith(".png") and layer.texture_name(other.name) == name.lower():
                other.unlink()
                gone = True
        here, top = target, Path(folder) / "textures"
        while here != top and here.is_dir() and not any(here.iterdir()):
            here.rmdir()
            here = here.parent
        if top.is_dir() and not any(top.iterdir()):
            top.rmdir()
    return gone


# ---- colleges ------------------------------------------------------------------------------------------------------
def colleges(settings, uniform_list: bytes, teams: list) -> list[dict]:
    """Each college the uniform list has: its team, short name, logos [(pack, name)] and uniform packs."""
    try:
        data = json.loads(uniform_list.decode("utf-8-sig"))
        rows = data["uniforms"]
    except (ValueError, KeyError, TypeError):
        raise PictureError("The game's uniform list can't be read.") from None
    files = set(_paths(settings))
    out: dict[int, dict] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        path, t = str(row.get("uniform_path") or ""), row.get("gameid")
        if not path.upper().startswith("NCAA/") or not isinstance(t, int) or not 0 <= t < len(teams):
            continue
        college = out.setdefault(t, {"t": t, "short": teams[t].short, "full": teams[t].full,
                                     "city": teams[t].city, "name": teams[t].name, "logos": [], "uniforms": []})
        slot = str(row.get("assetname") or "").upper()
        base = f"NSW/UNIFORMS/{path.upper()}/{slot}/"
        for f in sorted(files):
            if f.startswith(base) and f.endswith(".TEX") and f.count("/") == base.count("/"):
                if f not in college["uniforms"]:
                    college["uniforms"].append(f)
    for college in out.values():
        for k in range(1, 6):
            pack = LOGO_PACK.format(k=k)
            name = f"logo{k}uni_{college['short'].lower()}"
            try:
                if any(e["name"].lower() == name for e in names_in(settings, pack)):
                    college["logos"].append([pack, name])
            except PictureError:
                continue
    return [out[t] for t in sorted(out)]
