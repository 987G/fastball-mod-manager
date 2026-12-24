"""TEXTURES screen: the texture packs by kind, a pack's textures, pictures of them, exports, and a mod's PNGs.

Catalog (from the game's file list, nothing opened): Uniforms by league, team and uniform slot
(NSW/UNIFORMS[25]/<league>/<team>/<slot>/*.TEX), Bats (NSW/OBJECTS: skins, finishes, grips, weights), Stadiums per
park (NSW/STADIUMS/<park>/: signs and surfaces, grass, lightmaps, props, crowd), Menus and loading screens
(NSW/UI/**). A pack's table is read from its original (gamefiles.original: the layer's backup when a mod changed
it), header and table only.

Pictures are drawn by the texture worker (texworker.py "pictures" job, numpy, under the setup's Python, below
normal priority) in a background thread, one pack per run, at most WORKERS runs at once, and cached as PNGs in
state/cache/pictures/<pack key>/<kind>-<index>.png (the key names the original's path, time and size, so a new
game file draws again). The page asks for a pack's thumbnails and polls: each PNG can be fetched as soon as the
worker says "picture <index>", so a 700-texture pack fills in bit by bit. A second request for a pack already
being drawn joins that run. Exports (one texture, the shown ones, the whole pack) are the same kind of run, writing
into exports_root()/<pack path with "_">/: <name>.png (a second texture of the same name: <name>__<index>.png,
which Mod the Show Manager's rule reads back as that name), uniforms also <name>_mask.png (the alpha as grey),
a format nothing here can draw as the game's own blocks (.dds, or .astc), a stadium's lighting textures as one EXR per
layer with their whole range, each with a PNG view that is only for looking (light_files()).

A mod's pictures: textures/<pack path as the game spells it>/<texture name>.png (MTSM's layout; .exr for a lighting
texture, "__layer<k>.exr" where it has several). Replacing writes
over the mod's picture of that name that goes into the game (the last in file-name order), leaving any other
"<name>__<k>.png" alone, or makes <name>.png; putting back the original takes every picture of that name out.
"""
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from . import gamefiles, layer, procs, uniforms
from .tex import exr, png, tx12
from .tex import replace as tex_replace

THUMB = 192                 # a thumbnail's longer side
MODEL_SIZE = 1024           # a "model" picture's longer side at most (3D MODELS screen)
WORKERS = 2                 # pictures runs at once
IDLE = 180                  # seconds a run may say nothing before it is stopped
CACHE_KEEP = 40             # packs' pictures kept in state/cache/pictures
CACHE_BYTES = 2 * 1024 ** 3  # ... and at most this much in all
VERSION = "2"               # bump when the pictures change for the same pack
DRAWABLE = {0x02, 0x05, 0x0D, 0x06, 0x07, 0x13, 0x16, 0x59}
LIGHT_KIND = re.compile(r"(layer|mine)([1-9])\Z")    # one layer of a lighting texture: the game's, the mod's
TAKES_EXR = ("This is a lighting texture: it takes an EXR picture (EXPORT saves one to start from), because a PNG "
             "would cut its light off at white.")
CANT_DRAW = "The manager can't draw this texture's format; EXPORT saves the game's own copy of it."
CANT_WRITE = ("This texture is in a format the manager can't write yet, so it can't be replaced; EXPORT still "
              "works.")
SURFACE = re.compile(r"normal|rough|metal|spec|occlu|(^|[_-])(orm|ao|nm|n)$")
PACK_LABELS = {"UNIFORM.TEX": "Jersey and undershirt", "PANTS.TEX": "Pants and socks",
               "CAPHELMET.TEX": "Cap and helmet", "DECALS.TEX": "Sleeve patches", "STANCE.TEX": "Socks",
               "TEXTURES_COLOR.TEX": "Signs and surfaces", "GRASSPATTERNORTHO.TEX": "Grass pattern",
               "FLUX_LIGHTMAPS.TEX": "Lightmaps", "DYNAMICLOADINGSCREENS.TEX": "Loading screens",
               "BATSKINS.TEX": "Bat skins", "G4BATTEXTURES.TEX": "Bat finishes and grips",
               "LOADINGSCREENS.TEX": "Loading screens", "LOADINGBALL.TEX": "Loading ball",
               "SCE_PRESENTS.TEX": "Opening logo"}
KINDS = ("uniforms", "bats", "stadiums", "menus")
_BELOW_NORMAL = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class TextureError(Exception):
    """A plain sentence: why a texture can't be shown, exported or replaced."""

    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def exports_root() -> Path:
    """Where exports go: the player's Downloads folder (the page can't pick a folder)."""
    return Path.home() / "Downloads" / "Show Mod Manager exports"


# ---- catalog ------------------------------------------------------------------------------------------------------

def _team_names(settings) -> tuple[dict, dict]:
    """({"AL/NYY": team name}, {"AL/NYY/HOME": uniform name}) from the game's uniform list, when it can be read."""
    try:
        data = json.loads(gamefiles.original(settings, uniforms.LIST).read_bytes().decode("utf-8-sig"))
        unis = data["uniforms"]
    except (gamefiles.GameFileError, OSError, ValueError, KeyError, TypeError):
        return {}, {}
    teams, slots = {}, {}
    for u in unis if isinstance(unis, list) else []:
        if not isinstance(u, dict) or not isinstance(u.get("uniform_path"), str):
            continue
        where = u["uniform_path"].upper()
        if isinstance(u.get("teamname"), str):
            teams.setdefault(where, u["teamname"])
        if isinstance(u.get("assetname"), str) and isinstance(u.get("dpy_name"), str):
            slots.setdefault(f"{where}/{u['assetname'].upper()}", u["dpy_name"])
    return teams, slots


def _pack_entry(rel, label=None):
    name = rel.rsplit("/", 1)[-1]
    return {"path": rel, "name": name, "label": label or PACK_LABELS.get(name.upper(), name[:-4])}


def _packs(settings):
    return sorted(rel for rel, _ in gamefiles.index(settings) if rel.upper().endswith(".TEX"))


def catalog(settings, kind: str) -> dict:
    if kind not in KINDS:
        raise TextureError("That is not a kind of texture the manager knows.")
    rels = _packs(settings)
    if kind == "uniforms":
        team_names, slot_names = _team_names(settings)
        leagues: dict = {}
        for rel in rels:
            parts = rel.split("/")
            if len(parts) < 5 or parts[0].upper() != "NSW" or parts[1].upper() not in ("UNIFORMS", "UNIFORMS25"):
                continue
            league = parts[2] + (" 2025" if parts[1].upper() == "UNIFORMS25" else "")
            slot = "/".join(parts[4:-1]) or "(team)"
            teams = leagues.setdefault(league, {})
            teams.setdefault(parts[3], {}).setdefault(slot, []).append(_pack_entry(rel))
        groups = []
        for league in sorted(leagues):
            teams = []
            for team in sorted(leagues[league]):
                where = f"{league.split()[0]}/{team}".upper()
                slots = [{"name": s, "label": slot_names.get(f"{where}/{s}".upper(), s),
                          "packs": leagues[league][team][s]} for s in sorted(leagues[league][team])]
                teams.append({"name": team, "label": team_names.get(where, team), "slots": slots})
            groups.append({"name": league, "label": league, "teams": teams})
        return {"kind": kind, "groups": groups}
    found: dict = {}
    for rel in rels:
        parts = rel.split("/")
        up = [p.upper() for p in parts]
        if kind == "bats":
            if len(parts) < 3 or up[:2] != ["NSW", "OBJECTS"] or "BAT" not in up[-1]:
                continue
            found.setdefault("/".join(parts[2:-1]), []).append(_pack_entry(rel))
        elif kind == "stadiums":
            if len(parts) < 4 or up[:2] != ["NSW", "STADIUMS"]:
                continue
            sub = "/".join(parts[3:-1])
            label = f"{sub} / {parts[-1][:-4]}" if sub else None
            found.setdefault(parts[2], []).append((bool(sub), sub, _pack_entry(rel, label)))
        else:
            group = _menu_group(up)
            if group is None:
                continue
            found.setdefault(group if group else "/".join(parts[2:-1]), []).append(_pack_entry(rel))
    groups = []
    for name in sorted(found):
        packs = found[name]
        if kind == "stadiums":
            packs = [p for _, _, p in sorted(packs, key=lambda x: (x[0], x[1], x[2]["path"]))]
        groups.append({"name": name, "label": name or {"bats": "Bats", "menus": "Menus"}.get(kind, name),
                       "packs": packs})
    return {"kind": kind, "groups": groups}


# ---- a pack -------------------------------------------------------------------------------------------------------

def _pack_rel(settings, rel) -> str:
    try:
        rel = gamefiles.spelling(settings, rel)
    except gamefiles.GameFileError as err:
        raise TextureError(str(err), err.code) from None
    if not rel.upper().endswith(".TEX"):
        raise TextureError("That file is not a texture pack.")
    return rel


def _original(settings, rel) -> Path:
    try:
        return gamefiles.original(settings, rel)
    except gamefiles.GameFileError as err:
        raise TextureError(str(err), err.code) from None


def _table(settings, rel):
    try:
        return tx12.read_table(_original(settings, rel))
    except tx12.TexError as err:
        raise TextureError(str(err)) from None


def _menu_group(up_parts) -> str | None:
    """A menus pack's group: "" (its folder under NSW/UI), "LOADING SCREENS", "SKY", or None for no menus pack."""
    if len(up_parts) >= 3 and up_parts[:2] == ["NSW", "UI"]:
        return ""
    if len(up_parts) == 3 and up_parts[:2] == ["NSW", "LOADINGSCREENBACKGROUNDS"]:
        return "LOADING SCREENS"
    if len(up_parts) == 3 and up_parts[:2] == ["NSW", "LIGHTING"] and ("SKY" in up_parts[2] or "CLOUD" in up_parts[2]):
        return "SKY"
    return None


def kind_of_pack(rel) -> str:
    """The Saving-to kind of a pack: uniforms, bats, stadiums, menus, or files for any other."""
    up = rel.upper()
    if is_uniform(up):
        return "uniforms"
    if up.startswith("NSW/STADIUMS/"):
        return "stadiums"
    if up.startswith("NSW/OBJECTS/") and "BAT" in up.rsplit("/", 1)[-1]:
        return "bats"
    return "menus" if _menu_group(up.split("/")) is not None else "files"


def is_uniform(rel) -> bool:
    return rel.upper().startswith(("NSW/UNIFORMS/", "NSW/UNIFORMS25/"))


def drawable(e) -> bool:
    return e.fmt in DRAWABLE and len(e.levels) == e.mips or tx12.takes_light(e)


def _writable(e) -> bool:
    return tx12.writable(e.fmt) and e.depth <= 1 and e.layers <= 1


def _mod_names(textures_root, rel) -> dict:
    """{texture name: [its PNGs and EXRs]} in the mod's folder for this pack."""
    out: dict = {}
    if textures_root is None:
        return out
    folder = Path(textures_root) / rel
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return out
    for n in names:
        if n.lower().endswith((".png", ".exr")) and (folder / n).is_file():
            out.setdefault(layer.texture_name(n), []).append(folder / n)
    return out


def pack(settings, rel, textures_root) -> dict:
    """The pack's textures for the grid; in_mod: the mod textures_root has a picture of that name."""
    rel = _pack_rel(settings, rel)
    entries = _table(settings, rel)
    mine = _mod_names(textures_root, rel)
    rows = []
    for e in entries:
        f = tx12.FORMATS.get(e.fmt)
        rows.append({"index": e.index, "name": e.name, "width": e.width, "height": e.height, "mips": e.mips,
                     "format": f.name.rstrip("?") if f else f"0x{e.fmt:02x}", "writable": _writable(e),
                     "drawable": drawable(e), "surface": bool(SURFACE.search(e.name.lower())),
                     "in_mod": e.name.lower() in mine, "light": tx12.takes_light(e), "layers": max(1, e.layers),
                     "layers_in_mod": sorted({_layer_of(p) for p in mine.get(e.name.lower(), []) if _is_exr(p)})})
    return {"path": rel, "name": rel.rsplit("/", 1)[-1], "label": PACK_LABELS.get(rel.rsplit("/", 1)[-1].upper()),
            "uniform": is_uniform(rel), "changed_by_mods": gamefiles.changed_by_mods(settings, rel),
            "entries": rows}


def _is_exr(path) -> bool:
    return Path(path).suffix.lower() == ".exr"


def _layer_of(path) -> int:
    return tex_replace.slot(layer.texture_slot(Path(path).name))[1] or 1


def mine(textures_root, rel, name, which=None) -> Path | None:
    """The mod's picture for texture `name` of pack `rel` (which: its EXR for that layer), or None."""
    pics = [p for p in _mod_names(textures_root, rel).get(name.lower(), [])
            if (not _is_exr(p) if which is None else _is_exr(p) and _layer_of(p) == which)]
    return pics[-1] if pics else None


def _check_light(entries, upload: Path, which) -> tuple:
    try:
        size = exr.read_size(upload)
    except exr.ExrError as err:
        raise TextureError(TAKES_EXR if str(err) == exr.NOT_EXR else str(err)) from None
    for e in entries:
        why = tex_replace.light_problem(e, True, which if e.layers > 1 else None, size)
        if why:
            raise TextureError(f"{e.name} {why}.")
    return size


def check_replace(settings, rel, name, upload: Path, which=None) -> tuple:
    """(pack path, the entries of that name, png width, height) when replace() would take this picture;
    TextureError (one plain sentence) otherwise. which: the layer of a lighting texture. Writes nothing."""
    rel = _pack_rel(settings, rel)
    if not isinstance(name, str) or not name or "/" in name or "\\" in name:
        raise TextureError("That is not a texture name.")
    entries = [e for e in _table(settings, rel) if e.name.lower() == name.lower()]
    if not entries:
        raise TextureError(f"{rel.rsplit('/', 1)[-1]} has no texture called {name}.")
    if all(tx12.takes_light(e) for e in entries):
        return rel, entries, *_check_light(entries, upload, which)
    if not all(_writable(e) for e in entries):
        raise TextureError(CANT_WRITE)
    try:
        w, h = png.read_size(upload)
    except png.PngError as err:
        raise TextureError(str(err)) from None
    except OSError:
        raise TextureError("The picture can't be read; add it again.") from None
    return rel, entries, w, h


def replace(settings, textures_root, rel, name, upload: Path, which=None) -> dict:
    """The upload (a PNG; an EXR for the layer `which` of a lighting texture) as the mod's picture of texture `name`;
    {"saved", "note", "name"}."""
    rel, entries, w, h = check_replace(settings, rel, name, upload, which)
    real = entries[0].name.lower()
    light, layered = tx12.takes_light(entries[0]), entries[0].layers > 1
    folder = Path(textures_root) / rel
    # the picture of this name that goes into the game is the last one in file-name order (the layer's rule):
    # that one is replaced; a modder's other "<name>__<k>.png" pictures are left as they are
    have = mine(textures_root, rel, real, (which or 1) if light else None)
    dest = have or folder / (f"{real}.png" if not light else f"{real}__layer{which}.exr" if layered else f"{real}.exr")
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / f".{uuid.uuid4().hex}.part"
    shutil.copyfile(upload, part)
    os.replace(part, dest)
    return {"saved": f"textures/{rel}/{dest.name}", "note": tex_replace.describe(entries[0], w, h), "name": real}


def put_back(textures_root, rel, name, which=None) -> bool:
    """Takes every picture of texture `name` (which: only those of that layer) out of the mod's folder for this pack;
    whether there was one."""
    pics = [p for p in _mod_names(textures_root, rel).get(str(name).lower(), [])
            if which is None or _is_exr(p) and _layer_of(p) == which]
    for p in pics:
        p.unlink()
    root = Path(textures_root)
    parent = root / rel
    while pics and parent != root and parent.is_relative_to(root):
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent
    return bool(pics)


# ---- pictures -----------------------------------------------------------------------------------------------------

def _cache_root(settings) -> Path:
    return Path(settings.state) / "cache" / "pictures"


def _pack_dir(settings, rel) -> Path:
    src = _original(settings, rel)
    st = src.stat()
    key = hashlib.sha1(f"{src}|{st.st_mtime_ns}|{st.st_size}|{VERSION}".encode("utf-8")).hexdigest()[:20]
    return _cache_root(settings) / key


def _size(folder: Path) -> int:
    try:
        return sum(f.stat().st_size for f in folder.iterdir() if f.is_file())
    except OSError:
        return 0


def _prune(settings, keep: set) -> None:
    """Keeps the newest packs' pictures, at most CACHE_KEEP folders and CACHE_BYTES in all; the folders in `keep`
    (the one just asked for, the ones a run is writing into) are never removed and count first."""
    try:
        dirs = sorted((d for d in _cache_root(settings).iterdir() if d.is_dir() and d not in keep),
                      key=lambda d: d.stat().st_mtime, reverse=True)
    except OSError:
        return
    count, total = len(keep), sum(_size(d) for d in keep)
    for d in dirs:
        total += _size(d)
        count += 1
        if count > CACHE_KEEP or total > CACHE_BYTES:
            shutil.rmtree(d, ignore_errors=True)


def _start_worker(settings, job_path: Path, on_line) -> dict:
    """Runs the texture worker on one job file; its answer. on_line(line) for each line it prints."""
    argv = [layer._worker_python(settings), "-I", "-X", "utf8", "-c", procs.BOOT, str(layer.TEXWORKER),
            str(job_path)]
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace",
                                creationflags=_NO_WINDOW | _BELOW_NORMAL)
    except OSError as err:
        raise TextureError(f"The Python that draws textures, {argv[0]}, could not be started "
                           f"({err.strerror or err}).") from None
    lines: queue.Queue = queue.Queue()

    def read():
        for line in proc.stdout:
            lines.put(line.rstrip("\r\n"))
        lines.put(None)
    threading.Thread(target=read, daemon=True).start()
    output, ended = [], False
    try:
        while True:
            try:
                line = lines.get(timeout=IDLE)
            except queue.Empty:
                raise TextureError("The texture drawer said nothing for a few minutes, so it was stopped.") from None
            if line is None:
                ended = True
                break
            output.append(line)
            on_line(line)
    finally:
        if not ended:
            proc.kill()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            pass
        proc.stdout.close()
    result = layer._result_line("\n".join(output))
    if result is None:
        said = [x for x in output if x.strip() and not x.startswith(("progress", "picture"))]
        raise TextureError("The texture drawer stopped without an answer" + (f" ({said[-1]})." if said else "."))
    if result.get("ok") is not True:
        raise TextureError(str(result.get("error") or "The texture drawer gave no reason."))
    return result


class _Job:
    def __init__(self, job_id, total, folder=None):
        self.id = job_id
        self.total = total
        self.done = 0
        self.ready: set = set()
        self.failed: dict = {}
        self.error = None
        self.running = True
        self.folder = folder
        self.cache_dir = None     # the cache folder a pictures run writes into
        self.finished_at = None


def light_files(folder: Path, stem: str, layers: int) -> list[dict]:
    """A lighting texture's exported files, per layer: the EXR, named as a mod's picture is, and the view."""
    names = [f"{stem}__layer{k}" for k in range(1, layers + 1)] if layers > 1 else [stem]
    return [{"exr": str(folder / f"{n}.exr"), "png": str(folder / (f"{n}_view.png" if layers > 1 else
                                                                   f"{n}__view.png"))} for n in names]


class Pictures:
    """The pictures runs of one manager: thumbnails, single pictures and exports (see the module docstring)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._jobs: dict[str, _Job] = {}
        self._slots = threading.Semaphore(WORKERS)

    def status(self, job_id) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise TextureError("That job is not known (the manager may have restarted).", 404)
            return {"job": job.id, "running": job.running, "done": job.done, "total": job.total,
                    "ready": sorted(job.ready), "failed": dict(job.failed), "error": job.error,
                    "folder": str(job.folder) if job.folder else None}

    def _tidy(self):
        now = time.monotonic()
        for k in [k for k, j in self._jobs.items() if not j.running and j.finished_at and now - j.finished_at > 600]:
            del self._jobs[k]

    def _run(self, settings, job, rel, items, folder_ready):
        def on_line(line):
            bits = line.split()
            if len(bits) == 2 and bits[0] == "picture" and bits[1].isdigit():
                i = int(bits[1])
                with self._lock:
                    job.done += 1
                    if folder_ready(i):
                        job.ready.add(i)

        def work():
            try:
                with self._slots:
                    cache = _cache_root(settings)
                    cache.mkdir(parents=True, exist_ok=True)
                    job_path = cache / f"job-{uuid.uuid4().hex}.json"
                    job_path.write_text(json.dumps({"job": "pictures", "pack": str(_original(settings, rel)),
                                                    "items": items}), encoding="utf-8")
                    try:
                        result = _start_worker(settings, job_path, on_line)
                    finally:
                        job_path.unlink(missing_ok=True)
                with self._lock:
                    for k, why in (result.get("failed") or {}).items():
                        if str(k).isdigit():
                            job.failed[int(k)] = str(why)
                            job.ready.discard(int(k))
            except TextureError as err:
                with self._lock:
                    job.error = str(err)
            except Exception as err:   # never leave a job "running" forever
                with self._lock:
                    job.error = f"Drawing the textures stopped on an error ({type(err).__name__}: {err})."
            finally:
                with self._lock:
                    job.running = False
                    job.finished_at = time.monotonic()
        threading.Thread(target=work, daemon=True).start()

    def _drawn(self, settings, rel, kind, indices, extra):
        """A run drawing `kind` pictures of these entries into the cache (joined when one runs)."""
        rel = _pack_rel(settings, rel)
        entries = _table(settings, rel)
        folder = _pack_dir(settings, rel)
        folder.mkdir(parents=True, exist_ok=True)
        os.utime(folder)
        with self._lock:
            busy = {j.cache_dir for j in self._jobs.values() if j.running and j.cache_dir}
        _prune(settings, busy | {folder})
        wanted = [e for e in entries if indices is None or e.index in indices]
        job_id = f"{kind}:{folder.name}:" + (",".join(str(e.index) for e in wanted) if indices is not None else "all")
        with self._lock:
            self._tidy()
            running = self._jobs.get(job_id)
            if running is not None and running.running:
                return self._status_locked(running)
            job = _Job(job_id, len(wanted))
            job.cache_dir = folder
            items = []
            for e in wanted:
                out = folder / f"{kind}-{e.index}.png"
                if out.is_file():
                    job.ready.add(e.index)
                    job.done += 1
                elif not drawable(e):
                    job.failed[e.index] = CANT_DRAW
                    job.done += 1
                else:
                    item = {"index": e.index}
                    item["mask" if kind == "mask" else "rgb" if kind == "rgb" else "png"] = str(out)
                    item.update(extra)
                    items.append(item)
            self._jobs[job_id] = job
            if not items:
                job.running = False
                job.finished_at = time.monotonic()
                return self._status_locked(job)
        self._run(settings, job, rel, items, lambda i: (folder / f"{kind}-{i}.png").is_file())
        return self.status(job_id)

    @staticmethod
    def _status_locked(job):
        return {"job": job.id, "running": job.running, "done": job.done, "total": job.total,
                "ready": sorted(job.ready), "failed": dict(job.failed), "error": job.error,
                "folder": str(job.folder) if job.folder else None}

    def thumbs(self, settings, rel) -> dict:
        return self._drawn(settings, rel, "thumb", None, {"max": THUMB, "opaque": is_uniform(rel)})

    def one(self, settings, rel, kind, index, view=None) -> dict:
        """One picture. kind "layer<k>": a lighting texture's layer k; "mine<k>": the mod's EXR for it (`view`), drawn
        anew each time."""
        light = LIGHT_KIND.match(kind) if isinstance(kind, str) else None
        if light and light[1] == "mine":
            if view is None:
                raise TextureError("Your mod has no picture for this layer.", 404)
            (_pack_dir(settings, _pack_rel(settings, rel)) / f"{kind}-{index}.png").unlink(missing_ok=True)
            return self._drawn(settings, rel, kind, {index}, {"view": str(view)})
        if light:
            return self._drawn(settings, rel, kind, {index}, {"layer": int(light[2])})
        if kind not in ("full", "mask", "rgb", "model"):
            raise TextureError("That is not a kind of picture the manager draws.")
        # "model": a texture on the 3D MODELS screen's view: colour only, at most MODEL_SIZE a side
        return self._drawn(settings, rel, kind, {index}, {"max": MODEL_SIZE, "opaque": True} if kind == "model" else {})

    def many(self, settings, rel, indices) -> dict:
        """A "scene" run (3D STADIUMS): these textures of one pack, at most MODEL_SIZE a side, see-through kept."""
        return self._drawn(settings, rel, "scene", set(indices), {"max": MODEL_SIZE})

    def picture(self, settings, rel, kind, index) -> Path | None:
        if not isinstance(index, int) or not (kind in ("thumb", "full", "mask", "rgb", "model", "scene")
                                              or isinstance(kind, str) and LIGHT_KIND.match(kind)):
            return None
        path = _pack_dir(settings, _pack_rel(settings, rel)) / f"{kind}-{index}.png"
        return path if path.is_file() else None

    def export(self, settings, rel, indices) -> dict:
        """Every texture of the pack (indices None) or the given ones as PNGs in the pack's export folder."""
        rel = _pack_rel(settings, rel)
        entries = _table(settings, rel)
        wanted = [e for e in entries if indices is None or e.index in set(indices)]
        if not wanted:
            raise TextureError("There is no texture to export.")
        root = exports_root()
        root.mkdir(parents=True, exist_ok=True)
        folder = gamefiles.free_name(root, rel[:-4].replace("/", "_"))   # never over an earlier export
        folder.mkdir(parents=True)
        seen: dict = {}
        for e in entries:
            seen.setdefault(e.name.lower(), e.index)
        items = []
        for e in wanted:
            stem = e.name if seen[e.name.lower()] == e.index else f"{e.name}__{e.index}"
            if tx12.takes_light(e):
                item = {"index": e.index, "layers": light_files(folder, stem, e.layers)}
            elif drawable(e):
                item = {"index": e.index, "png": str(folder / f"{stem}.png")}
                if is_uniform(rel):
                    item["mask"] = str(folder / f"{stem}_mask.png")
            else:
                item = {"index": e.index, "raw": str(folder / (f"{stem}.astc" if e.fmt == 0x59 else f"{stem}.dds"))}
            items.append(item)
        job = _Job(f"export:{uuid.uuid4().hex}", len(items), folder)
        with self._lock:
            self._tidy()
            self._jobs[job.id] = job
        self._run(settings, job, rel, items, lambda i: True)
        return self.status(job.id)
