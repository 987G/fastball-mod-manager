"""3D MODELS screen: the game's models by group, a model's meshes and textures, the viewer's data, OBJ exports, and
changed models in a mod.

Catalog (from the game's file index, nothing opened): every NSW model (NAME.MOD with its NAME.0.MOD; stadium scenes
are left to the stadium view) in Bats (NSW/OBJECTS bats), Balls, Gear (accessories, caps, masks, gloves), Bodies
(bodies and clothes), Props (stadium models) and Other. A model is read with app/models (plain Python: the bat in
about 0.1 s) from the Saving-to mod's copy when it has one ("mine"), else from the original (gamefiles.original).

Textures: a mesh names its colour texture; the pack holding it is looked for beside the model (the pack of the same
name first, then every pack in its folder, then the folders above, up to NSW/<area>), and drawn by the texture worker
as a "model" picture (textures.Pictures). Exports (a background job): NAME.obj + NAME.mtl + the colour textures as
PNGs in exports_root()/Models/<name>/.

Edits (static models only; app/models says why not otherwise) are worked out in memory first from the mod's copy (or
the original), so a refusal changes nothing and makes no mod; then both files are written into the mod's romfs
folder (NAME.MOD and NAME.0.MOD, each through a .part file). An edit that leaves the model as the game has it takes
the mod's copy out instead. Bat Shapes always starts from the game's bat.
"""
import json
import os
import shutil
import struct
import threading
import time
import uuid
from array import array
from pathlib import Path

from . import gamefiles, textures
from .models import batshapes, iff, modl, obj

GROUPS = (("bats", "Bats"), ("balls", "Balls"), ("gear", "Gear"), ("bodies", "Bodies"), ("props", "Props"),
          ("other", "Other"))
LIMIT = 200
BAT = "NSW/OBJECTS/G4GAMEBAT.MOD"
MAX_VIEW = 2_000_000          # corners the viewer is sent at most
MAX_OBJ = obj.MAX_BYTES
TEX_PACKS = 60                # packs looked through for a model's textures
WAIT_PICTURES = 300           # seconds an export waits for its textures

_lock = threading.Lock()
_models: dict = {}            # id(index list) -> [(rel, group)]
_tables: dict = {}            # (pack rel, path, mtime, size) -> {name lower: index}
_blobs: dict = {}             # (paths, stamps) -> bytes; a few kept
_KEEP_BLOBS = 4


class ModelsError(Exception):
    """A plain sentence: why a model can't be shown, exported or changed."""

    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def forget() -> None:
    with _lock:
        _models.clear()
        _tables.clear()
        _blobs.clear()


def exports_root() -> Path:
    return textures.exports_root() / "Models"


# ---- catalog ------------------------------------------------------------------------------------------------------

def group_of(rel: str) -> str | None:
    up = rel.upper()
    parts = up.split("/")
    name = parts[-1]
    if not up.startswith("NSW/") or not name.endswith(".MOD"):
        return None
    stem = name[:-4]
    if "." in stem and stem.rsplit(".", 1)[-1].isdigit():
        return None
    if up.startswith("NSW/OBJECTS/"):
        return "bats" if "BAT" in name else "other"
    if up.startswith("NSW/STADIUMS/"):
        if name == "SCENE.MOD":
            return None
        return "balls" if "BALL" in name and "/PROPS/" in up else "props"
    if up.startswith("NSW/CHARACTERS/MASTERFILES/BODIES/"):
        return "gear" if "GLOVE" in name or "HAND" in name else "bodies"
    if up.startswith("NSW/CHARACTERS/MASTERFILES/CLOTH/"):
        return "bodies"
    if up.startswith(("NSW/CHARACTERS/ACCESSORIES/", "NSW/CHARACTERS/MASTERFILES/")):
        return "gear"
    return "other"


def _all(settings) -> list:
    idx = gamefiles.index(settings)
    with _lock:
        held = _models.get(id(idx))
        if held is not None and held[0] is idx:
            return held[1]
    names = {rel.upper() for rel, _ in idx}
    out = []
    for rel, _ in idx:
        g = group_of(rel)
        if g and (rel[:-4] + ".0.MOD").upper() in names:
            out.append((rel, g))
    out.sort(key=lambda x: x[0].upper())
    with _lock:
        _models.clear()
        _models[id(idx)] = (idx, out)
    return out


def _row(rel, group) -> dict:
    parts = rel.split("/")
    return {"path": rel, "name": parts[-1][:-4], "folder": "/".join(parts[1:-1]), "group": group}


def catalog(settings) -> dict:
    counts = {g: 0 for g, _ in GROUPS}
    for _, g in _all(settings):
        counts[g] += 1
    return {"groups": [{"id": g, "label": label, "count": counts[g]} for g, label in GROUPS], "bat": BAT}


def listing(settings, group: str, q, offset: int, limit: int = LIMIT) -> dict:
    """A group's models, or with `q` every model whose path holds every word (any group)."""
    words = [w.upper() for w in str(q or "").replace("\\", "/").split()]
    if not words and group not in dict(GROUPS):
        raise ModelsError("That is not a group of models the manager knows.")
    rows = [(rel, g) for rel, g in _all(settings)
            if (all(w in rel.upper() for w in words) if words else g == group)]
    return {"total": len(rows), "offset": offset, "models": [_row(rel, g) for rel, g in rows[offset:offset + limit]],
            "more": offset + limit < len(rows)}


# ---- reading a model ----------------------------------------------------------------------------------------------

def spelling(settings, rel) -> tuple:
    """(NAME.MOD, NAME.0.MOD) as the index spells them; ModelsError when it is not a model of the catalog."""
    try:
        rel = gamefiles.spelling(settings, rel)
        geo = gamefiles.spelling(settings, rel[:-4] + ".0.MOD") if rel.upper().endswith(".MOD") else None
    except gamefiles.GameFileError as err:
        raise ModelsError(str(err), err.code) from None
    if geo is None or group_of(rel) is None:
        raise ModelsError("That file is not a model the 3D MODELS screen shows.")
    return rel, geo


def _files(settings, rel, romfs_root=None, mine=False) -> tuple:
    """The two files to read: the mod's when `mine` and it has both, else the originals."""
    rel, geo = spelling(settings, rel)
    if mine and gamefiles.in_mod(romfs_root, rel) and gamefiles.in_mod(romfs_root, geo):
        return Path(romfs_root) / rel, Path(romfs_root) / geo, True
    try:
        return gamefiles.original(settings, rel), gamefiles.original(settings, geo), False
    except gamefiles.GameFileError as err:
        raise ModelsError(str(err), err.code) from None


def _read(paths) -> modl.Model:
    try:
        return modl.Model(paths[0].read_bytes(), paths[1].read_bytes())
    except OSError:
        raise ModelsError("The model's files can't be read.") from None
    except (modl.ModelError, iff.IffError, struct.error, ValueError) as err:
        raise ModelsError(str(err) if not isinstance(err, (struct.error, ValueError))
                          else "This model is stored in a way the manager can't read yet.") from None


def load(settings, rel, romfs_root=None, mine=False) -> tuple:
    """(Model, from_mod)."""
    a, b, from_mod = _files(settings, rel, romfs_root, mine)
    return _read((a, b)), from_mod


def in_mod(settings, rel, romfs_root) -> bool:
    rel, geo = spelling(settings, rel)
    return gamefiles.in_mod(romfs_root, rel) and gamefiles.in_mod(romfs_root, geo)


def info(settings, rel, romfs_root) -> dict:
    """What the inspector shows: meshes, textures, whether (and why not) it can be changed, the mod's copy."""
    rel, _ = spelling(settings, rel)
    mine = in_mod(settings, rel, romfs_root)
    model, _ = load(settings, rel, romfs_root, mine=mine)
    names = set()
    meshes = []
    for m in model.meshes:
        colour = model.colour_texture(m.index) if m.why is None else None
        if colour:
            names.add(colour)
        tris = 0 if m.why else (m.lods[0][0] // 3 if m.lods else 0)
        meshes.append({"index": m.index, "name": m.name, "vertices": m.vertices, "triangles": tris,
                       "hidden": m.why is None and model.hidden(m.index), "colour": colour,
                       "textures": model.mesh_textures(m.index), "why": m.why})
    why = model.why_not_editable()
    return {"path": rel, "name": rel.rsplit("/", 1)[-1][:-4], "group": group_of(rel), "meshes": meshes,
            "editable": why is None, "why": why, "in_mod": mine, "bat": rel.upper() == BAT,
            "textures": find_textures(settings, rel, sorted(names))}


# ---- textures -----------------------------------------------------------------------------------------------------

def _table(settings, pack) -> dict:
    try:
        path = gamefiles.original(settings, pack)
        st = path.stat()
    except (gamefiles.GameFileError, OSError):
        return {}
    key = (pack, str(path), st.st_mtime_ns, st.st_size)
    with _lock:
        held = _tables.get(key)
    if held is not None:
        return held
    try:
        from .tex import tx12
        table = {}
        for e in tx12.read_table(path):
            if textures.drawable(e):
                table.setdefault(e.name.lower(), e.index)
    except Exception:          # a pack that can't be read just has no textures for a model
        table = {}
    with _lock:
        if len(_tables) > 200:
            _tables.clear()
        _tables[key] = table
    return table


def _nearby_packs(settings, rel) -> list:
    """Packs to look in for a model's textures, nearest first."""
    packs = [p for p, _ in gamefiles.index(settings) if p.upper().endswith(".TEX")]
    parts = rel.split("/")
    stem = parts[-1][:-4].upper()
    out = []
    for depth in range(len(parts) - 1, 1, -1):
        folder = "/".join(parts[:depth]).upper() + "/"
        here = [p for p in packs if p.upper().startswith(folder) and "/" not in p[len(folder):]]
        here.sort(key=lambda p: (p.rsplit("/", 1)[-1][:-4].upper() != stem, p.upper()))
        out += [p for p in here if p not in out]
        if len(out) >= TEX_PACKS:
            break
    return out[:TEX_PACKS]


def find_textures(settings, rel, names) -> dict:
    """{texture name: {"pack", "index"} or None} for the textures a model names."""
    want = {n.lower(): n for n in names if n}
    found: dict = {n: None for n in names if n}
    if not want:
        return found
    for pack in _nearby_packs(settings, rel):
        table = _table(settings, pack)
        for low in [k for k in want if k in table]:
            found[want.pop(low)] = {"pack": pack, "index": table[low]}
        if not want:
            break
    return found


# ---- the viewer's data --------------------------------------------------------------------------------------------

def geometry(settings, rel, romfs_root=None, mine=False) -> bytes:
    """b"MDL1", u32 JSON length, JSON {"meshes": [{index, name, vertices, triangles, hidden, pos, nrm, uv, idx}],
    "bounds": [min xyz, max xyz]}, padding to 4, then per mesh float32 positions (x, y, z), normals, UVs and uint16
    triangle corners at the byte offsets the JSON gives (from the start of the data; nrm/uv -1 when it has none)."""
    a, b, _ = _files(settings, rel, romfs_root, mine)
    try:
        stamp = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in (a, b))
    except OSError:
        raise ModelsError("The model's files can't be read.") from None
    with _lock:
        held = _blobs.get(stamp)
    if held is not None:
        return held
    model = _read((a, b))
    if sum(m.vertices for m in model.meshes) > MAX_VIEW:
        raise ModelsError("This model is too big to show here.")
    data = bytearray()
    metas = []
    lo, hi = [float("inf")] * 3, [float("-inf")] * 3
    for m in model.meshes:
        if m.why:
            continue
        d = model.decode(m.index)
        meta = {"index": m.index, "name": m.name, "vertices": len(d["positions"]),
                "triangles": len(d["triangles"]), "hidden": model.hidden(m.index)}
        meta["pos"] = len(data)
        data += array("f", [c for p in d["positions"] for c in p]).tobytes()
        for p in d["positions"]:
            for k in range(3):
                lo[k] = min(lo[k], p[k])
                hi[k] = max(hi[k], p[k])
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
    head = json.dumps({"meshes": metas, "bounds": (lo + hi) if metas else [0] * 6}).encode()
    head += b" " * (-(len(head) + 8) % 4)
    blob = b"MDL1" + struct.pack("<I", len(head)) + head + bytes(data)
    with _lock:
        if len(_blobs) >= _KEEP_BLOBS:
            _blobs.pop(next(iter(_blobs)))
        _blobs[stamp] = blob
    return blob


# ---- exports ------------------------------------------------------------------------------------------------------

def _safe(name) -> str:
    """A name usable as a file name: letters, digits, - _ . and spaces; anything else becomes _."""
    out = "".join(c if c.isalnum() or c in "-_ ." else "_" for c in str(name)).strip(" .")
    return out or "texture"


class _FileNames:
    """File-safe names that stay apart: a name that becomes the same as an earlier one (any case) gets _2, _3 ..."""

    def __init__(self):
        self._given: dict = {}
        self._taken: set = set()

    def of(self, name) -> str:
        if name not in self._given:
            base = out = _safe(name)
            k = 2
            while out.lower() in self._taken:
                out = f"{base}_{k}"
                k += 1
            self._taken.add(out.lower())
            self._given[name] = out
        return self._given[name]


class _Job:
    def __init__(self, job_id, folder):
        self.id = job_id
        self.folder = folder
        self.running = True
        self.error = None
        self.notes: list = []
        self.saved_to = None
        self.finished_at = None


class Exports:
    """OBJ export jobs of one manager."""

    def __init__(self):
        self._lock = threading.Lock()
        self._jobs: dict = {}

    def status(self, job_id) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise ModelsError("That job is not known (the manager may have restarted).", 404)
            return {"job": job.id, "running": job.running, "error": job.error, "notes": list(job.notes),
                    "folder": str(job.folder), "saved_to": job.saved_to}

    def start(self, settings, pictures, rel, mesh, romfs_root=None, mine=False) -> dict:
        rel, _ = spelling(settings, rel)
        model, _ = load(settings, rel, romfs_root, mine=mine)
        readable = [m for m in model.meshes if m.why is None]
        if mesh is not None:
            if not isinstance(mesh, int) or not 0 <= mesh < len(model.meshes):
                raise ModelsError("This model has no such mesh.")
            if model.meshes[mesh].why:
                raise ModelsError(model.meshes[mesh].why)
            readable = [model.meshes[mesh]]
        if not readable:
            raise ModelsError("This model has nothing the manager can export.")
        stem = rel.rsplit("/", 1)[-1][:-4]
        name = stem if mesh is None else f"{stem}_{model.meshes[mesh].name}"
        name = _safe(name)
        root = exports_root()
        root.mkdir(parents=True, exist_ok=True)
        folder = gamefiles.free_name(root, name)
        folder.mkdir(parents=True)
        job = _Job(f"objexport:{uuid.uuid4().hex}", folder)
        with self._lock:
            now = time.monotonic()
            for k in [k for k, j in self._jobs.items() if j.finished_at and now - j.finished_at > 600]:
                del self._jobs[k]
            self._jobs[job.id] = job
        threading.Thread(target=self._run, args=(settings, pictures, rel, model, readable, name, job),
                         daemon=True).start()
        return self.status(job.id)

    def _run(self, settings, pictures, rel, model, meshes, name, job):
        try:
            parts, materials, colours, names = [], {}, [], _FileNames()
            for m in meshes:
                d = model.decode(m.index)
                colour = model.colour_texture(m.index)
                mat = names.of(colour or m.name)
                materials.setdefault(mat, f"{names.of(colour)}.png" if colour else None)
                if colour and colour not in colours:
                    colours.append(colour)
                parts.append(dict(d, name=m.name, material=mat))
            for colour, where in find_textures(settings, rel, colours).items():
                png = self._picture(settings, pictures, where) if where else None
                if png is None:
                    materials[names.of(colour)] = None
                    job.notes.append(f"{colour}: the texture could not be drawn, so the material has none.")
                    continue
                shutil.copyfile(png, job.folder / f"{names.of(colour)}.png")
            (job.folder / f"{name}.mtl").write_text(obj.write_mtl(materials), encoding="utf-8")
            out = job.folder / f"{name}.obj"
            out.write_text(obj.write(parts, f"{name}.mtl"), encoding="utf-8")
            job.saved_to = str(out)
        except (ModelsError, modl.ModelError, OSError) as err:
            job.error = str(err) if not isinstance(err, OSError) else "The export could not be written."
        except Exception as err:   # never leave a job "running" forever
            job.error = f"The export stopped on an error ({type(err).__name__}: {err})."
        finally:
            if job.error:              # a failed export leaves no half-filled folder behind
                shutil.rmtree(job.folder, ignore_errors=True)
            job.running = False
            job.finished_at = time.monotonic()

    @staticmethod
    def _picture(settings, pictures, where) -> Path | None:
        """The texture's colour drawn as a PNG (its alpha is often a paint mask, not see-through; the texture worker,
        joined when it runs), or None."""
        try:
            st = pictures.one(settings, where["pack"], "rgb", where["index"])
            end = time.monotonic() + WAIT_PICTURES
            while st["running"] and time.monotonic() < end:
                time.sleep(0.2)
                st = pictures.status(st["job"])
            return pictures.picture(settings, where["pack"], "rgb", where["index"])
        except (textures.TextureError, KeyError):
            return None


# ---- edits --------------------------------------------------------------------------------------------------------

def _mesh(body, model) -> int:
    i = body.get("mesh")
    if type(i) is not int or not 0 <= i < len(model.meshes):
        raise ModelsError("This model has no such mesh.")
    return i


def _number(body, key) -> float:
    v = body.get(key)
    if type(v) not in (int, float):
        raise ModelsError("Each scale must be a number.")
    return float(v)


def _read_obj(upload: Path) -> dict:
    try:
        if upload.stat().st_size > MAX_OBJ:
            raise ModelsError("That OBJ is too big (the limit is 64 MB).")
        raw = upload.read_bytes()
    except OSError:
        raise ModelsError("The OBJ could not be read.") from None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    try:
        return obj.read(text)
    except obj.ObjError as err:
        raise ModelsError(str(err)) from None


def check_edit(settings, romfs_root, rel, op, body, upload: Path | None = None):
    """Works the edit out in memory: (NAME.MOD, NAME.0.MOD, desc bytes, geo bytes), the bytes None when the model
    ends up as the game has it. Every refusal happens here, before anything is written."""
    rel, geo = spelling(settings, rel)
    original = load(settings, rel)[0]
    if op == "bat-shape":
        if rel.upper() != BAT:
            raise ModelsError("Bat Shapes only changes the game's bat.")
        model = load(settings, rel)[0]
    else:
        model = load(settings, rel, romfs_root, mine=in_mod(settings, rel, romfs_root))[0]
    try:
        if op == "hide":
            model.hide(_mesh(body, model))
        elif op == "scale":
            model.scale(_mesh(body, model), _number(body, "x"), _number(body, "y"), _number(body, "z"))
        elif op == "replace":
            i = _mesh(body, model)
            model._editable(i)                      # a skinned model says so before the OBJ is read
            if upload is None:
                raise ModelsError("Pick an OBJ file first.")
            new = _read_obj(upload)
            model.replace(i, new["positions"], new["normals"], new["uvs"], new["triangles"],
                          fit=bool(body.get("fit")))
        elif op == "revert":
            model.put_back(_mesh(body, model), original)
        elif op == "bat-shape":
            batshapes.reshape(model, body.get("preset"), body.get("thickness", 1.0))
        else:
            raise ModelsError("That is not a change the manager can make to a model.")
        desc_bytes, geo_bytes = model.to_bytes()
    except (modl.ModelError, batshapes.ShapeError, iff.IffError) as err:
        raise ModelsError(str(err)) from None
    a, b, _ = _files(settings, rel)
    if desc_bytes == a.read_bytes() and geo_bytes == b.read_bytes():
        return rel, geo, None, None
    return rel, geo, desc_bytes, geo_bytes


def put_edit(romfs_root, made) -> bool:
    """Writes an edit check_edit made into the mod (both files), or takes the mod's copy out when the model is the
    game's again; True when the mod now has a copy."""
    rel, geo, desc_bytes, geo_bytes = made
    if desc_bytes is None:
        put_back(romfs_root, rel)
        return False
    # NAME.0.MOD first, NAME.MOD last, each through a .part; the mod's earlier pair is kept as .bak until both are
    # in place, so a failure puts that pair back and a mismatched pair never stays in the mod
    pairs = [(gamefiles._mod_path(Path(romfs_root), r), data) for r, data in ((geo, geo_bytes), (rel, desc_bytes))]
    made, done = [], []
    for dest, _ in pairs:          # a .bak left by an earlier crash must never be put back later
        dest.with_name(dest.name + ".bak").unlink(missing_ok=True)
    try:
        for dest, data in pairs:
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_name(dest.name + ".part")
            part.write_bytes(data)
            made.append(part)
        for (dest, _), part in zip(pairs, made):
            bak = dest.with_name(dest.name + ".bak")
            if dest.is_file():
                os.replace(dest, bak)
            done.append((dest, bak))
            _replace(part, dest)
    except BaseException:
        for dest, bak in reversed(done):
            dest.unlink(missing_ok=True)
            if bak.is_file():
                os.replace(bak, dest)
        raise
    finally:
        for part in made:
            part.unlink(missing_ok=True)
    for _, bak in done:
        bak.unlink(missing_ok=True)
    return True


def _replace(src, dest):
    os.replace(src, dest)


def put_back(romfs_root, rel) -> bool:
    """Takes the mod's copy of the model (both files) out; whether it had one."""
    if romfs_root is None:
        return False
    removed = False
    for r in (rel, rel[:-4] + ".0.MOD"):
        try:
            removed = gamefiles.remove_from_mod(Path(romfs_root), r) or removed
        except gamefiles.GameFileError as err:
            raise ModelsError(str(err)) from None
    return removed


def bat_shapes() -> dict:
    return {"presets": [{"id": k, "label": v["label"], "about": v["about"]} for k, v in batshapes.PRESETS.items()],
            "thickness": list(batshapes.THICKNESS), "bat": BAT}
