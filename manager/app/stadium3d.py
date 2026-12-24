"""3D STADIUMS screen: the game's parks, a park's scene (NSW/STADIUMS/<park>/SCENE.MOD + SCENE.0.MOD) as the viewer's
data, and where each part's colour texture is.

A scene is read with 8a's reader (app/models) from the original (gamefiles.original); it is never changed here. Its
parts are named by group ("PHshell (14)", "PHRoofClosed (3)", "PHgrass" ...):
  helper parts that are not surfaces (PHdepthOnly, occlusion, PHgrassShadow) are not drawn;
  roof parts (a "roof" group, or a colour texture that names a roof) are drawn unless HIDE ROOF is on;
  a part that can't be read is left out and counted, so the page says how many in one line.
A part's colour texture is its BaseColorTexture (models3d) or, for grass and dirt that have none, the first texture it
names that is not a surface map (normal, roughness ...). Textures are looked for in the park's TEXTURES_COLOR.TEX
first, then the park's other packs, NSW/STADIUMS/COMMON, and the packs models3d looks in beside a model.

A lit sign also names a glow texture ("..._Emissive"): emissive_of finds it, info lists it beside the colour, so
REPLACE WITH PNG can change both (scenesapi: the glow gets the same picture, so the new sign lights up at night
instead of the old ad).

A sign's shine texture ("..._roughness") has the old lettering in it too: it shows on a repainted sign when the light
catches it. shine_of names it, so the page can say which other texture to change. light_of names the part's corner of
the park's baked light (models/light.py).

What the game will show: mod_pictures finds the pictures switched-on mods (and the Saving-to mod) put in a pack's
textures folder, the last in library order winning as at Play (layer.texture_parts); info marks those textures
"mine" and the page draws the mod's picture instead of the game's.

The viewer's data is 8a's MDL1 blob (models3d.geometry's layout) of the drawn parts, built by a background job
(Scenes) and kept in state/cache/stadiums/<park>-<key>.bin, the key naming the originals' paths, times and sizes, so a
second visit reads the file at once and a game update builds again; a visit marks the file used, and the files used
longest ago go first.
"""
import os
import hashlib
import json
import math
import re
import struct
import threading
import time
import uuid
from array import array
from pathlib import Path

from . import gamefiles, layer, models3d, packs, textures
from .layouts import palette
from .models import iff, light, modl

UNREADABLE = "This park is stored in a way the manager can't read yet."
EMISSIVE = re.compile(r"emissive", re.I)
SHINE = re.compile(r"_roughness$", re.I)
NO_GLOW = re.compile(r"^(default|black|blank)", re.I)   # the game's shared maps for "no glow"
HELPER = re.compile(r"^(phdepthonly|occlusion|phgrassshadow)\b", re.I)
ROOF = re.compile(r"roof", re.I)
SURFACE = textures.SURFACE
NOT_COLOUR = re.compile(r"^(gray_\d+|[0-9a-f]{6}|flatnormalmap|none|defaultspecmap.*)$", re.I)
CACHE_KEEP = 12              # scenes kept in state/cache/stadiums
MAX_VIEW = 3_000_000         # corners sent to the page at most
_lock = threading.Lock()


class StadiumError(Exception):
    """A plain sentence: why a park can't be shown."""

    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


# ---- parks --------------------------------------------------------------------------------------------------------

def _scenes(settings) -> dict:
    """{park folder: (SCENE.MOD, SCENE.0.MOD) as the index spells them} for every park with both files."""
    names = {}
    for rel, _ in gamefiles.index(settings):
        parts = rel.split("/")
        if len(parts) == 4 and parts[0].upper() == "NSW" and parts[1].upper() == "STADIUMS":
            names[rel.upper()] = rel
    out = {}
    for up, rel in names.items():
        if up.endswith("/SCENE.MOD") and up[:-4] + ".0.MOD" in names:
            out[rel.split("/")[2]] = (rel, names[up[:-4] + ".0.MOD"])
    return out


# a park's club (palette.PARKS) as the uniform list spells it, where the two differ
CLUB_SPELLING = {"AZ": "ARI", "ATH": "OAK", "WAS": "WSH"}
OLD = "OLD_"   # a club's former park (OLD_NYY)
RTTS = "RTTS_"  # a Road to the Show room (RTTS_MLB_LOCKERROOM)


def park_label(park: str, by_code: dict) -> str:
    """A park's name on screen: its club's name from the uniform list (by its club in palette.PARKS, else by the
    park's code), "<club>, old park" for a former park, a Road to the Show room by its words, else "Park <code>";
    the code follows in brackets."""
    up = park.upper()
    if up.startswith(RTTS) and len(up) > len(RTTS):
        return f"Road to the Show: {up[len(RTTS):].replace('_', ' ').lower()} ({park})"
    old = up.startswith(OLD)
    code = up[len(OLD):] if old else up
    club = palette.PARKS.get(code, "").upper()
    name = (by_code.get(CLUB_SPELLING.get(club, club)) if club else None) or by_code.get(code)
    if not name:
        return f"Park {park}"
    return f"{name}, old park ({park})" if old else f"{name} ({park})"


def parks(settings) -> list:
    """[{id, label}] by label: the park folder, with the team's name when the uniform list knows it."""
    teams, _ = textures._team_names(settings)
    by_code = {}
    for where, name in teams.items():
        by_code.setdefault(where.rsplit("/", 1)[-1], name)
    out = []
    for park in _scenes(settings):
        out.append({"id": park, "label": park_label(park, by_code)})
    out.sort(key=lambda p: p["label"].upper())
    return out


def _files(settings, park) -> tuple:
    found = _scenes(settings)
    match = next((k for k in found if k.upper() == str(park or "").upper()), None)
    if match is None:
        raise StadiumError("The game has no park of that name.", 404)
    rel, geo = found[match]
    try:
        return match, rel, gamefiles.original(settings, rel), gamefiles.original(settings, geo)
    except gamefiles.GameFileError as err:
        raise StadiumError(str(err), err.code) from None


def _read(a: Path, b: Path) -> modl.Model:
    try:
        return modl.Model(a.read_bytes(), b.read_bytes())
    except OSError:
        raise StadiumError("The park's files can't be read.") from None
    except Exception:   # any shape of file the reader does not expect: a sentence, never a failed request
        raise StadiumError(UNREADABLE) from None


# ---- parts --------------------------------------------------------------------------------------------------------

def is_helper(name: str) -> bool:
    """A part the game uses for depth or shadows only: not a surface, not drawn."""
    return bool(HELPER.match(name.strip()))


def is_roof(name: str, texture: str | None) -> bool:
    return bool(ROOF.search(name) or (texture and ROOF.search(texture)))


def colour_of(model: modl.Model, i: int) -> str | None:
    """The part's colour texture: its BaseColorTexture, else the first texture it names that is a colour."""
    c = model.colour_texture(i)
    if c:
        return c
    for t in model.mesh_textures(i):
        if t and not SURFACE.search(t.lower()) and not NOT_COLOUR.match(t):
            return t
    return None


def emissive_of(model: modl.Model, i: int) -> str | None:
    """The part's own glow texture (lit signs at night), or None."""
    for t in model.mesh_textures(i):
        if t and EMISSIVE.search(t) and not NO_GLOW.match(t):
            return t
    return None


def shine_of(model: modl.Model, i: int) -> str | None:
    """The part's own shine texture (how matt or glossy each spot is), or None."""
    return next((t for t in model.mesh_textures(i) if t and SHINE.search(t)), None)


def light_of(settings, park, model: modl.Model) -> dict:
    """{part number: {"pack", "index", "texture", "box": [left, top, right, bottom] in the texture's pixels}}: where
    the park's baked light for the part is. Empty when the park has none, or none that can be read."""
    here = f"NSW/STADIUMS/{park}/FLUX_LIGHTMAPS"
    try:
        from .tex import tx12
        pack = gamefiles.spelling(settings, here + ".TEX")
        found = light.places(model, light.read(gamefiles.original(settings, here + "_BINDINGS.FBN").read_bytes()))
        atlases = {e.name.lower(): e for e in tx12.read_table(gamefiles.original(settings, pack))}
    except Exception:          # no baked light, or a file that can't be read: the part just names none
        return {}
    out = {}
    for part, (atlas, x0, y0, x1, y1) in found.items():
        e = atlases.get(f"atlas_{atlas}_a")
        if e is not None:
            box = [math.floor(x0 * e.width), math.floor(y0 * e.height),
                   math.ceil(x1 * e.width), math.ceil(y1 * e.height)]
            out[part] = {"pack": pack, "index": e.index, "texture": e.name, "box": box}
    return out


def mod_pictures(mods_in_order, pack_rels) -> dict:
    """{(pack as given, texture name lower): the picture that goes into the game} from these mods' textures folders,
    the last one in library order winning (as Play builds the pack)."""
    wanted = {packs.key(r): r for r in pack_rels}
    out = {}
    for mod in mods_in_order:
        try:
            found = layer.texture_parts(mod)
        except layer.LayerError:
            continue
        for pack, part in found:
            rel = wanted.get(packs.key(pack))
            if rel is not None and Path(part.source).suffix.lower() == ".png":
                out[(rel, part.detail)] = Path(part.source)
    return out


def _packs_for(settings, park, rel) -> list:
    """Packs to look in for a park's textures, nearest first."""
    packs = [p for p, _ in gamefiles.index(settings) if p.upper().endswith(".TEX")]
    here = f"NSW/STADIUMS/{park}/".upper()
    first = [p for p in packs if p.upper() == here + "TEXTURES_COLOR.TEX"]
    own = sorted(p for p in packs if p.upper().startswith(here) and "/" not in p[len(here):] and p not in first
                 and "LIGHTMAP" not in p.upper())
    common = sorted(p for p in packs if p.upper().startswith("NSW/STADIUMS/COMMON/"))
    out = first + own + common
    out += [p for p in models3d._nearby_packs(settings, rel) if p not in out]
    return out


def _find(settings, park, rel, names) -> dict:
    """{texture name: {"pack", "index", "writable"} or None}."""
    want = {n.lower(): n for n in names if n}
    found: dict = {n: None for n in names if n}
    for pack in _packs_for(settings, park, rel):
        if not want:
            break
        table = _pack_table(settings, pack)
        for low in [k for k in want if k in table]:
            index, writable = table[low]
            found[want.pop(low)] = {"pack": pack, "index": index, "writable": writable}
    return found


_tables: dict = {}


def _pack_table(settings, pack) -> dict:
    """{name lower: (index, writable)} of the drawable textures of a pack (cached by the original's stamp)."""
    try:
        path = gamefiles.original(settings, pack)
        st = path.stat()
    except (gamefiles.GameFileError, OSError):
        return {}
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _lock:
        held = _tables.get(key)
    if held is not None:
        return held
    try:
        from .tex import tx12
        table = {}
        for e in tx12.read_table(path):
            if textures.drawable(e):
                table.setdefault(e.name.lower(), (e.index, textures._writable(e)))
    except Exception:          # a pack that can't be read just has no textures for the park
        table = {}
    with _lock:
        if len(_tables) > 200:
            _tables.clear()
        _tables[key] = table
    return table


def forget() -> None:
    with _lock:
        _tables.clear()


def info(settings, park, mods_in_order=()) -> dict:
    """The park's parts (index, name, texture, emissive, shine, light, roof, skip, why) and where their textures are
    ({pack, index, writable, own: in the park's own folder, mine: a mod's picture goes in})."""
    park, rel, a, b = _files(settings, park)
    model = _read(a, b)
    parts, names = [], set()
    lights = light_of(settings, park, model)
    try:
        for m in model.meshes:
            tex = colour_of(model, m.index) if m.why is None else None
            glow = emissive_of(model, m.index) if m.why is None else None
            shine = shine_of(model, m.index) if m.why is None else None
            names.update(n for n in (tex, glow, shine) if n)
            parts.append({"index": m.index, "name": m.name, "texture": tex, "emissive": glow,
                          "shine": shine, "light": lights.get(m.index),
                          "roof": is_roof(m.name, tex), "skip": is_helper(m.name), "why": m.why})
    except Exception:
        raise StadiumError(UNREADABLE) from None
    found = _find(settings, park, rel, sorted(names))
    mine = mod_pictures(mods_in_order, sorted({w["pack"] for w in found.values() if w}))
    own = f"NSW/STADIUMS/{park}/".upper()
    for name, w in found.items():
        if w:
            w["own"] = w["pack"].upper().startswith(own)
            w["mine"] = (w["pack"], name.lower()) in mine
    return {"park": park, "path": rel, "parts": parts, "roof": any(p["roof"] for p in parts),
            "cant": sum(1 for p in parts if p["why"]), "textures": found}


def mine_picture(settings, mods_in_order, pack, name) -> Path | None:
    """The picture a mod puts in for texture `name` of `pack`, or None."""
    try:
        pack = gamefiles.spelling(settings, pack)
    except gamefiles.GameFileError:
        return None
    return mod_pictures(mods_in_order, [pack]).get((pack, str(name or "").lower()))


def pick_info(settings, park, index) -> dict:
    """What the page needs to open or replace the texture of part `index`."""
    data = info(settings, park)
    if type(index) is not int or not 0 <= index < len(data["parts"]):
        raise StadiumError("This park has no such part.")
    part = data["parts"][index]
    where = data["textures"].get(part["texture"]) if part["texture"] else None
    return {"part": part, "texture": part["texture"], "where": where}


# ---- the viewer's data (a job) ------------------------------------------------------------------------------------

def _cache_dir(settings) -> Path:
    return Path(settings.state) / "cache" / "stadiums"


def _cache_file(settings, park, a: Path, b: Path) -> Path:
    try:
        stamp = "|".join(f"{p}|{p.stat().st_mtime_ns}|{p.stat().st_size}" for p in (a, b))
    except OSError:
        raise StadiumError("The park's files can't be read.") from None
    key = hashlib.sha1((stamp + "|1").encode()).hexdigest()[:16]
    return _cache_dir(settings) / f"{park}-{key}.bin"


def blob(model: modl.Model, keep, on_part=None) -> tuple:
    """(MDL1 bytes of the parts `keep(mesh)` allows, parts left out because they can't be read). The head also
    counts the parts left out to stay under MAX_VIEW corners ("capped")."""
    data = bytearray()
    metas, cant, capped = [], 0, 0
    lo, hi = [float("inf")] * 3, [float("-inf")] * 3
    total = 0
    for k, m in enumerate(model.meshes):
        if on_part:
            on_part(k, len(model.meshes))
        if m.why:
            cant += 1
            continue
        if not keep(m):
            continue
        try:
            d = model.decode(m.index)
        except (modl.ModelError, struct.error, ValueError, IndexError):
            cant += 1
            continue
        if total + len(d["positions"]) > MAX_VIEW:
            capped += 1
            continue
        total += len(d["positions"])
        meta = {"index": m.index, "name": m.name, "vertices": len(d["positions"]),
                "triangles": len(d["triangles"]), "hidden": False}
        meta["pos"] = len(data)
        data += array("f", [c for p in d["positions"] for c in p]).tobytes()
        for p in d["positions"]:
            for j in range(3):
                if p[j] < lo[j]:
                    lo[j] = p[j]
                if p[j] > hi[j]:
                    hi[j] = p[j]
        meta["nrm"] = -1
        if d["normals"]:
            meta["nrm"] = len(data)
            data += array("f", [c for n in d["normals"] for c in n]).tobytes()
        meta["uv"] = -1
        if d["uvs"]:
            meta["uv"] = len(data)
            data += array("f", [c for t in d["uvs"] for c in t]).tobytes()
        meta["idx"] = len(data)
        data += array("H", [c for t in d["triangles"] for c in t]).tobytes()
        data += bytes(-len(data) % 4)
        metas.append(meta)
    head = json.dumps({"meshes": metas, "bounds": (lo + hi) if metas else [0] * 6, "cant": cant,
                       "capped": capped}).encode()
    head += b" " * (-(len(head) + 8) % 4)
    return b"MDL1" + struct.pack("<I", len(head)) + head + bytes(data), cant


def build(settings, park, on_part=None) -> Path:
    """The park's viewer data in the cache (built when missing); its path."""
    park, rel, a, b = _files(settings, park)
    out = _cache_file(settings, park, a, b)
    if out.is_file():
        try:
            os.utime(out)   # used now: _prune keeps the parks visited last
        except OSError:
            pass
        return out
    model = _read(a, b)
    data, _ = blob(model, lambda m: not is_helper(m.name), on_part)
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.name + f".{uuid.uuid4().hex}.part")
    part.write_bytes(data)
    part.replace(out)
    _prune(settings, out)
    return out


def cached(settings, park) -> Path | None:
    park, _, a, b = _files(settings, park)
    out = _cache_file(settings, park, a, b)
    return out if out.is_file() else None


def _prune(settings, keep: Path) -> None:
    try:
        files = sorted(_cache_dir(settings).glob("*.bin"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return
    for p in files[CACHE_KEEP:]:
        if p != keep:
            p.unlink(missing_ok=True)


class _Job:
    def __init__(self, job_id, park):
        self.id = job_id
        self.park = park
        self.running = True
        self.done = 0
        self.total = 0
        self.error = None
        self.finished_at = None


class Scenes:
    """The scene-building jobs of one manager (one per park at a time; a second ask joins it)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._jobs: dict = {}

    @staticmethod
    def _said(job) -> dict:
        return {"job": job.id, "park": job.park, "running": job.running, "done": job.done, "total": job.total,
                "error": job.error}

    def status(self, job_id) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise StadiumError("That job is not known (the manager may have restarted).", 404)
            return self._said(job)

    def start(self, settings, park) -> dict:
        park = _files(settings, park)[0]
        with self._lock:
            now = time.monotonic()
            for k in [k for k, j in self._jobs.items() if j.finished_at and now - j.finished_at > 600]:
                del self._jobs[k]
            for j in self._jobs.values():
                if j.park == park and j.running:
                    return self._said(j)
            job = _Job(f"stadium:{park}:{uuid.uuid4().hex[:8]}", park)
            self._jobs[job.id] = job
        threading.Thread(target=self._run, args=(settings, job), daemon=True).start()
        return self.status(job.id)

    def _run(self, settings, job):
        def on_part(k, n):
            job.done, job.total = k, n
        try:
            build(settings, job.park, on_part)
            job.done = job.total
        except StadiumError as err:
            job.error = str(err)
        except Exception as err:   # never leave a job "running" forever
            job.error = f"Reading the park stopped on an error ({type(err).__name__}: {err})."
        finally:
            job.running = False
            job.finished_at = time.monotonic()
