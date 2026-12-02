r"""SOUNDS screen: the game's sounds in groups, archives with their names and spoken lines, playing, exports, and
stream replacements in a mod.

Groups (from the game's file list, nothing written): Sound Banks (NSW/AUDIO/*.BNK), Reactions
(BANK_STREAMS/REACTION_STREAMS), Crowd (BANK_STREAMS/CROWD_STREAMS), Other Streams (every other .XVAG / .AT9) and
Archives (each .SKX with its .TBL and .KEY; audio/skx.py). A sound's id is its game path, or "<archive .SKX>#<record>"
for a sample inside an archive. Everything is read from the original (gamefiles.original: the layer's backup when a
mod changed the file); "mine" plays the Saving-to mod's copy.

Playing: a WAV is made once per sound and kept in state/cache/sounds/wav/ (named from the source's path, time, size
and place, so a new game file is decoded again), by the sound worker (soundworker.py, numpy, under the setup's
Python, below normal priority) for SADPCM, or by vgmstream-cli for ATRAC9 (.AT9, ATRAC9 .XVAG streams and archive
clips) and banks. vgmstream is never fetched here: it is found in tools/vgmstream/ beside the manager or at the
"vgmstream" setting; without it those sounds say NEEDS_VGMSTREAM. Each WAV is made in a background thread (at most
WORKERS at once); the page asks for it and polls; a second ask for the same sound joins the first.

Replacing: stream files (.XVAG) stored in SADPCM or ATRAC9; the new file is always SADPCM (the game's stream parser
takes the codec from each file: an ATRAC9 stream made SADPCM played in a test game, phase 10c). The WAV is checked here, made into a new XVAG by the worker into the cache, then
copied into the mod's romfs/<path> (gamefiles.put_in_mod), so a refused or failed WAV leaves the mod as it was.
A sample inside an .SKX archive can't be replaced (the archive would have to be rebuilt), and the screen says so.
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

from . import config, gamefiles, layer, packs, procs
from .audio import skx, wav, xvag

WORKERS = 2
IDLE = 180                       # seconds a worker may say nothing before it is stopped
VGM_TIMEOUT = 300
CACHE_FILES = 400                # WAVs kept in the cache ...
CACHE_BYTES = 1024 ** 3          # ... and at most this much
LIMIT = 300                      # rows per page
VERSION = "1"                    # bump when the made WAVs change for the same source
AUDIO = "NSW/AUDIO/"
STREAM_EXT = (".XVAG", ".AT9")
GROUPS = (("banks", "SOUND BANKS"), ("reactions", "REACTIONS"), ("crowd", "CROWD"), ("other", "OTHER STREAMS"),
          ("archives", "ARCHIVES"))
FOLDERS = {"reactions": "NSW/AUDIO/BANK_STREAMS/REACTION_STREAMS/", "crowd": "NSW/AUDIO/BANK_STREAMS/CROWD_STREAMS/"}
ARCHIVE_LABELS = {"PXP": "Commentary", "PXP_MILB": "Commentary, minor leagues", "PXP_RF": "Commentary (RF)",
                  "PGPXP": "Tutorials", "PA": "Public address", "PA_BEN": "Public address (BEN)", "MUSIC": "Music",
                  "CHANTS": "Chants", "UMPIRE": "Umpire", "YELLS": "Yells", "STADIUMSFX": "Stadium sounds",
                  "PITCHCOM": "PitchCom", "CROWD_REACTIONS": "Crowd reactions"}
NEEDS_VGMSTREAM = "This sound needs the vgmstream decoder, which isn't installed yet."
VGM_HINT = ("Sounds in ATRAC9 and sound banks play once the vgmstream decoder is in the manager's tools\\vgmstream "
            "folder.")
ONLY_STREAMS = "Only stream files (.XVAG) can be replaced with a WAV."
IN_THE_LIST = "This bank holds many sounds: pick one in the list below to replace it with a WAV."
NOT_IN_ARCHIVE = "Sounds inside an archive can't be replaced yet; only stream files (.XVAG) can."
CANT_WRITE = "This sound is stored in a format the manager can't write yet, so it can't be replaced."
WRITABLE = ("SADPCM", "ATRAC9")   # streams REPLACE WITH WAV takes (both written as SADPCM)
_BELOW_NORMAL = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WORKER = Path(__file__).with_name("soundworker.py")

_lock = threading.Lock()
_streams: dict = {}              # rel -> (stamp, info dict) of stream headers
_archives: dict = {}             # archive rel -> (stamp, index); a few kept
_KEEP_ARCHIVES = 3


class SoundError(Exception):
    """A plain sentence: why a sound can't be listed, played, exported or replaced."""

    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def forget() -> None:
    """Drop what is kept in memory (tests; a new game folder)."""
    with _lock:
        _streams.clear()
        _archives.clear()
        _banks.clear()


def exports_root() -> Path:
    from . import textures
    return textures.exports_root() / "Sounds"


# ---- vgmstream ----------------------------------------------------------------------------------------------------

def _tools_vgmstream() -> Path:
    return config.MANAGER / "tools" / "vgmstream" / "vgmstream-cli.exe"


def vgmstream(settings) -> Path | None:
    """vgmstream-cli.exe: the "vgmstream" setting (the exe or its folder), else tools/vgmstream/ beside the manager."""
    chosen = getattr(settings, "vgmstream", None)
    for path in ([Path(chosen), Path(chosen) / "vgmstream-cli.exe"] if chosen else []) + [_tools_vgmstream()]:
        try:
            if path.is_file() and path.suffix.lower() == ".exe":
                return path
        except OSError:
            continue
    return None


def _run_vgmstream(exe: Path, src: Path, out: Path, subsong: int | None = None) -> None:
    argv = [str(exe), "-i", "-o", str(out)] + (["-s", str(subsong)] if subsong else []) + [str(src)]
    try:
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                              timeout=VGM_TIMEOUT, creationflags=_NO_WINDOW | _BELOW_NORMAL)
    except subprocess.TimeoutExpired:
        raise SoundError("The vgmstream decoder took too long, so it was stopped.") from None
    except OSError as err:
        raise SoundError(f"The vgmstream decoder could not be started ({err.strerror or err}).") from None
    if done.returncode != 0 or not wav.is_wav(out):
        said = [x for x in (done.stderr or done.stdout or "").splitlines() if x.strip()]
        raise SoundError("The vgmstream decoder could not play this sound" + (f" ({said[-1].strip()})." if said
                                                                               else "."))


_banks: dict = {}                # (bank path, mtime, size) -> sound count, or None while being counted


def bank_sounds(settings, rel) -> int | None:
    """How many sounds a bank holds (vgmstream's "stream count"); None without vgmstream, when it can't say, or while
    it is still being counted (in the background, once per bank file, so the inspector never waits on it)."""
    exe = vgmstream(settings)
    if exe is None:
        return None
    try:
        path = gamefiles.original(settings, rel)
        stamp = _stamp(path)
    except (OSError, gamefiles.GameFileError):
        return None
    with _lock:
        if stamp in _banks:
            return _banks[stamp]
        _banks[stamp] = None

    def count():
        try:
            done = subprocess.run([str(exe), "-m", str(path)], stdin=subprocess.DEVNULL, capture_output=True,
                                  text=True, errors="replace", timeout=60, creationflags=_NO_WINDOW | _BELOW_NORMAL)
            m = re.search(r"stream count:\s*(\d+)", done.stdout or "")
        except Exception:     # any trouble: no count, never a stuck "counting"
            m = None
        with _lock:
            _banks[stamp] = int(m.group(1)) if m else None
    threading.Thread(target=count, daemon=True).start()
    return None


# ---- what there is ------------------------------------------------------------------------------------------------

def _group_of(rel: str) -> str | None:
    up = rel.upper()
    if not up.startswith(AUDIO):
        return None
    if up.endswith(".BNK"):
        return "banks"
    if not up.endswith(STREAM_EXT):
        return None
    for group, folder in FOLDERS.items():
        if up.startswith(folder):
            return group
    return "other"


def _archives_in(settings) -> list:
    keys = {packs.key(rel): rel for rel, _ in gamefiles.index(settings)}
    out = []
    for rel, _ in gamefiles.index(settings):
        up = rel.upper()
        if up.startswith(AUDIO) and up.endswith(".SKX"):
            stem = rel[:-4]
            if packs.key(stem + ".TBL") in keys and packs.key(stem + ".KEY") in keys:
                out.append(rel)
    return out


def _stamp(path: Path):
    st = path.stat()
    return str(path), st.st_mtime_ns, st.st_size


def _stream_info(settings, rel) -> dict:
    """{"codec", "channels", "rate", "seconds"} of a stream or AT9 file (headers only, kept in memory)."""
    path = gamefiles.original(settings, rel)
    try:
        stamp = _stamp(path)
    except OSError:
        raise SoundError("This sound's file can't be read.") from None
    with _lock:
        held = _streams.get(rel)
        if held and held[0] == stamp:
            return held[1]
    try:
        if rel.upper().endswith(".AT9"):
            info = wav.at9_info(path)
        else:
            info = xvag.info(xvag.read(path))
    except (xvag.XvagError, wav.WavError, OSError):
        info = {"codec": "unknown", "channels": 0, "rate": 0, "seconds": 0}
    info = {k: info.get(k) for k in ("codec", "channels", "rate", "seconds")}
    with _lock:
        _streams[rel] = (stamp, info)
    return info


def _needs_vgm(codec: str) -> bool:
    return codec != "SADPCM"


def _short(rel: str) -> str:
    name = rel.rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[0] if "." in name else name


def archive_label(name: str) -> str:
    return ARCHIVE_LABELS.get(name.upper(), name.replace("_", " ").title())


def _record_count(settings, skx_rel) -> int:
    try:
        with open(gamefiles.original(settings, skx_rel[:-4] + ".TBL"), "rb") as f:
            head = f.read(12)
        return int.from_bytes(head[8:12], "little") if head[:4] == b"STBL" else 0
    except (OSError, gamefiles.GameFileError):
        return 0


def catalog(settings) -> dict:
    counts = {g: 0 for g, _ in GROUPS}
    for rel, _ in gamefiles.index(settings):
        g = _group_of(rel)
        if g:
            counts[g] += 1
    archives = []
    for rel in _archives_in(settings):
        name = _short(rel)
        archives.append({"id": rel, "name": name, "label": archive_label(name), "count": _record_count(settings, rel)})
    counts["archives"] = len(archives)
    exe = vgmstream(settings)
    return {"groups": [{"id": g, "label": label, "count": counts[g]} for g, label in GROUPS], "archives": archives,
            "vgmstream": {"found": exe is not None, "path": str(exe) if exe else None,
                          "hint": None if exe else VGM_HINT}}


def _words(q) -> list:
    return [w.upper() for w in str(q or "").replace("\\", "/").split()]


def listing(settings, group: str, q, offset: int, limit: int = LIMIT) -> dict:
    """The files of a group (not "archives"), with their codec; `q` keeps the ones whose path holds every word."""
    if group not in dict(GROUPS) or group == "archives":
        raise SoundError("That is not a group of sounds the manager knows.")
    words = _words(q)
    rows = []
    for rel, size in gamefiles.index(settings):
        if _group_of(rel) != group:
            continue
        if words and not all(w in rel.upper() for w in words):
            continue
        rows.append((rel, size))
    rows.sort(key=lambda r: r[0].upper())
    page = rows[offset:offset + limit]
    out = []
    root = FOLDERS.get(group) or (AUDIO + "BANK_STREAMS/" if group == "other" else AUDIO)
    for rel, size in page:
        folder = rel.rsplit("/", 1)[0] + "/"
        folder = folder[len(root):] if folder.upper().startswith(root.upper()) else folder[len(AUDIO):]
        row = {"id": rel, "name": _short(rel), "folder": folder.rstrip("/"), "size": size}
        if group == "banks":
            row.update(codec="bank", needs_vgmstream=True, label=skx.bank_name(gamefiles.original(settings, rel)))
        else:
            info = _stream_info(settings, rel)
            row.update(info, needs_vgmstream=_needs_vgm(info["codec"]))
        out.append(row)
    return {"group": group, "rows": out, "total": len(rows), "offset": offset, "more": offset + limit < len(rows)}


# ---- archives -----------------------------------------------------------------------------------------------------

def _cache_root(settings) -> Path:
    return Path(settings.state) / "cache" / "sounds"


def _archive_rel(settings, rel) -> str:
    rel = gamefiles.spelling(settings, rel)
    if not (rel.upper().startswith(AUDIO) and rel.upper().endswith(".SKX")) or rel not in _archives_in(settings):
        raise SoundError("That is not one of the game's sound archives.")
    return rel


def _archive_index(settings, rel) -> dict:
    """{"samples": [...], "problem"} of an archive, from memory, the disk cache, or read now (walking the .SKX)."""
    stem = rel[:-4]
    paths = [gamefiles.original(settings, stem + ext) for ext in (".SKX", ".TBL", ".KEY")]
    stamp = tuple(_stamp(p) for p in paths)
    with _lock:
        held = _archives.get(rel)
        if held and held[0] == stamp:
            return held[1]
    key = hashlib.sha1(f"{stamp}|{VERSION}".encode("utf-8")).hexdigest()[:20]
    cached = _cache_root(settings) / "index" / f"{key}.json"
    index = None
    try:
        index = json.loads(cached.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if not isinstance(index, dict) or not isinstance(index.get("samples"), list):
        try:
            table = skx.read_tbl(paths[1].read_bytes())
            names = skx.read_key(paths[2].read_bytes())
            clips = skx.walk_clips(paths[0], table.sector) if any(
                skx.kind_of(k) == "clip" for _, k in table.records) else []
        except skx.SkxError as err:
            raise SoundError(str(err)) from None
        except OSError:
            raise SoundError("This archive can't be read.") from None
        samples, problem = skx.archive_samples(table, names, clips)
        index = {"samples": samples, "problem": problem}
        try:
            config.write_json_atomic(cached, index)
        except OSError:
            pass
    with _lock:
        _archives[rel] = (stamp, index)
        while len(_archives) > _KEEP_ARCHIVES:
            _archives.pop(next(iter(_archives)))
    return index


def _sample_row(rel, s) -> dict:
    row = {"id": f"{rel}#{s['index']}", "index": s["index"], "name": s["name"], "folder": s["folder"],
           "script": s.get("script"), "kind": s["kind"]}
    clip = s.get("clip")
    if clip:
        row.update(codec=clip["codec"], channels=clip["channels"], rate=clip["rate"], seconds=clip["seconds"],
                   needs_vgmstream=_needs_vgm(clip["codec"]))
    elif s["kind"] == "pause":
        row["seconds"] = s.get("pause_ms", 0) / 1000
    return row


def archive(settings, rel, folder, q, offset: int, limit: int = LIMIT) -> dict:
    """One folder of an archive: its sub-folders (with how many samples each holds) and its own samples; with `q`, the
    samples of the whole archive whose folder, name or spoken line holds every word."""
    rel = _archive_rel(settings, rel)
    index = _archive_index(settings, rel)
    folder = str(folder or "").strip("/")
    words = _words(q)
    subs: dict = {}
    rows = []
    for s in index["samples"]:
        f = s["folder"]
        if words:
            text = f"{f}/{s['name']} {s.get('script') or ''}".upper()
            if all(w in text for w in words):
                rows.append(s)
            continue
        if f == folder:
            rows.append(s)
        elif not folder or f.startswith(folder + "/"):
            rest = f[len(folder) + 1:] if folder else f
            first = rest.split("/", 1)[0]
            subs[first] = subs.get(first, 0) + 1
    page = rows[offset:offset + limit]
    name = _short(rel)
    return {"archive": rel, "name": name, "label": archive_label(name), "folder": folder,
            "folders": [{"name": k, "count": v} for k, v in sorted(subs.items(), key=lambda x: x[0].upper())],
            "rows": [_sample_row(rel, s) for s in page], "total": len(rows), "offset": offset,
            "more": offset + limit < len(rows), "problem": index.get("problem")}


# ---- one sound ----------------------------------------------------------------------------------------------------

class Source:
    """Where a sound's bytes are: kind "stream" (an .XVAG file), "at9", "bank", or "clip" (inside an archive),
    with the record's own kind for archive samples (clip, pause, empty, script)."""

    def __init__(self, sid, rel, kind, sample=None):
        self.id, self.rel, self.kind, self.sample = sid, rel, kind, sample


def resolve(settings, sid) -> Source:
    if not isinstance(sid, str) or not sid:
        raise SoundError("That is not a sound the manager knows.")
    if "#" in sid:
        rel, _, rec = sid.partition("#")
        rel = _archive_rel(settings, rel)
        if not rec.isdigit():
            raise SoundError("That is not a sound the manager knows.")
        samples = _archive_index(settings, rel)["samples"]
        n = int(rec)
        if n >= len(samples):
            raise SoundError("That archive has no such sample.", 404)
        return Source(f"{rel}#{n}", rel, "clip", samples[n])
    rel = gamefiles.spelling(settings, sid)
    group = _group_of(rel)
    if group is None:
        raise SoundError("That file is not a sound.")
    kind = "bank" if group == "banks" else "at9" if rel.upper().endswith(".AT9") else "stream"
    return Source(rel, rel, kind)


def _why_not(src, codec, exe) -> str | None:
    if src.kind == "clip":
        s = src.sample
        if s["kind"] == "pause":
            return f"This line is a pause of {s.get('pause_ms', 0)} ms, not a sound."
        if s["kind"] == "empty":
            return "This sample has no sound in the game's files."
        if s["kind"] == "script":
            return "This is a crowd reaction script, not a sound."
        if "clip" not in s:
            return "This sample's sound could not be found in the archive."
    if (src.kind in ("bank", "at9") or codec != "SADPCM") and exe is None:
        return NEEDS_VGMSTREAM
    return None


def info(settings, sid, romfs_root) -> dict:
    """What the inspector shows: name, folder, codec, channels, rate, length, spoken line; whether it plays (why
    not), whether it can be replaced (why not), whether the Saving-to mod has its own copy."""
    src = resolve(settings, sid)
    exe = vgmstream(settings)
    out = {"id": src.id, "file": src.rel, "kind": src.kind, "script": None, "channels": None, "rate": None,
           "seconds": None}
    if src.kind == "clip":
        s = src.sample
        out.update(name=s["name"], folder=s["folder"], script=s.get("script"), sample=s["kind"],
                   archive=archive_label(_short(src.rel)))
        clip = s.get("clip") or {}
        out.update({k: clip.get(k) for k in ("channels", "rate", "seconds")}, codec=clip.get("codec"))
        if s["kind"] == "pause":
            out["seconds"] = s.get("pause_ms", 0) / 1000
    elif src.kind == "bank":
        out.update(name=_short(src.rel), folder="", codec="bank",
                   label=skx.bank_name(gamefiles.original(settings, src.rel)), sounds=bank_sounds(settings, src.rel))
    else:
        out.update(_stream_info(settings, src.rel), name=_short(src.rel),
                   folder=src.rel.rsplit("/", 1)[0][len(AUDIO):])
    why = _why_not(src, out.get("codec"), exe)
    out["playable"], out["why"] = why is None, why
    if src.kind == "stream" and out.get("codec") in WRITABLE:
        out["can_replace"], out["replace_why"] = True, None
    elif src.kind == "stream":
        out["can_replace"], out["replace_why"] = False, CANT_WRITE
    else:
        out["can_replace"] = False
        out["replace_why"] = (NOT_IN_ARCHIVE if src.kind == "clip" else IN_THE_LIST if src.kind == "bank"
                              else ONLY_STREAMS)
    out["size"] = dict(gamefiles.index(settings)).get(src.rel, 0)
    out["in_mod"] = src.kind == "stream" and gamefiles.in_mod(romfs_root, src.rel)
    out["changed_by_mods"] = gamefiles.changed_by_mods(settings, src.rel)
    out["vgmstream"] = exe is not None
    return out


# ---- making WAVs --------------------------------------------------------------------------------------------------

def _run_worker(settings, job: dict) -> dict:
    """Runs the sound worker on one job; its answer (SoundError with its sentence when it says no)."""
    root = _cache_root(settings)
    root.mkdir(parents=True, exist_ok=True)
    job_path = root / f"job-{uuid.uuid4().hex}.json"
    job_path.write_text(json.dumps(job), encoding="utf-8")
    argv = [layer._worker_python(settings), "-I", "-X", "utf8", "-c", procs.BOOT, str(WORKER), str(job_path)]
    try:
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, encoding="utf-8", errors="replace",
                                    creationflags=_NO_WINDOW | _BELOW_NORMAL)
        except OSError as err:
            raise SoundError(f"The Python that handles sounds, {argv[0]}, could not be started "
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
                    raise SoundError("The sound worker said nothing for a few minutes, so it was stopped.") from None
                if line is None:
                    ended = True
                    break
                output.append(line)
        finally:
            if not ended:
                proc.kill()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                pass
            proc.stdout.close()
    finally:
        job_path.unlink(missing_ok=True)
    result = layer._result_line("\n".join(output))
    if result is None:
        said = [x for x in output if x.strip() and not x.startswith("progress")]
        raise SoundError("The sound worker stopped without an answer" + (f" ({said[-1]})." if said else "."))
    if result.get("ok") is not True:
        raise SoundError(str(result.get("error") or "The sound worker gave no reason."))
    return result


def _plan(settings, sid, mine_root=None) -> dict:
    """How to make the sound's WAV: {"src", "path", "offset", "length", "codec", "subsong", "key", "name"}."""
    src = resolve(settings, sid)
    if mine_root is not None:
        if src.kind != "stream" or not gamefiles.in_mod(mine_root, src.rel):
            raise SoundError("Your mod has no copy of this sound.", 404)
        path = Path(mine_root) / src.rel
        try:
            codec = xvag.read(path).codec_name
        except (xvag.XvagError, OSError):
            raise SoundError("Your mod's copy of this sound can't be read.") from None
        plan = {"path": path, "offset": 0, "length": None, "codec": codec, "subsong": None}
    else:
        path = gamefiles.original(settings, src.rel)
        if src.kind == "clip":
            why = _why_not(src, "SADPCM", True)
            if why:
                raise SoundError(why)
            clip = src.sample["clip"]
            plan = {"path": path, "offset": clip["offset"], "length": clip["length"], "codec": clip["codec"],
                    "subsong": None}
        elif src.kind == "bank":
            plan = {"path": path, "offset": 0, "length": None, "codec": "bank", "subsong": 1}
        else:
            plan = {"path": path, "offset": 0, "length": None, "codec": _stream_info(settings, src.rel)["codec"],
                    "subsong": None}
    try:
        st = plan["path"].stat()
    except OSError:
        raise SoundError("This sound's file can't be read.") from None
    plan["key"] = hashlib.sha1(f"{plan['path']}|{st.st_mtime_ns}|{st.st_size}|{plan['offset']}|{plan['subsong']}|"
                               f"{VERSION}".encode("utf-8")).hexdigest()[:24]
    plan["src"] = src
    plan["name"] = src.sample["name"] if src.kind == "clip" else _short(src.rel)
    return plan


def _prune(settings, keep: set) -> None:
    folder = _cache_root(settings) / "wav"
    try:
        files = sorted((f for f in folder.glob("*.wav") if f not in keep), key=lambda f: f.stat().st_mtime,
                       reverse=True)
    except OSError:
        return
    count, total = len(keep), 0
    for f in files:
        try:
            total += f.stat().st_size
        except OSError:
            continue
        count += 1
        if count > CACHE_FILES or total > CACHE_BYTES:
            f.unlink(missing_ok=True)


class _Job:
    def __init__(self, job_id):
        self.id = job_id
        self.running = True
        self.error = None
        self.finished_at = None
        self.seconds = None


class Decoder:
    """The WAV-making runs of one manager (see the module docstring)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._jobs: dict[str, _Job] = {}
        self._slots = threading.Semaphore(WORKERS)

    @staticmethod
    def _out(settings, key) -> Path:
        return _cache_root(settings) / "wav" / f"{key}.wav"

    def _status(self, job) -> dict:
        return {"job": job.id, "running": job.running, "ready": not job.running and job.error is None,
                "error": job.error}

    def status(self, job_id) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise SoundError("That job is not known (the manager may have restarted).", 404)
            return self._status(job)

    def wav_path(self, settings, sid, mine_root=None) -> Path | None:
        out = self._out(settings, _plan(settings, sid, mine_root)["key"])
        return out if out.is_file() else None

    def play(self, settings, sid, mine_root=None) -> dict:
        """Starts (or joins) making the sound's WAV; the job's status. SoundError at once when it can't be made."""
        plan = _plan(settings, sid, mine_root)
        exe = None
        if plan["codec"] != "SADPCM":
            exe = vgmstream(settings)
            if exe is None:
                raise SoundError(NEEDS_VGMSTREAM)
        out = self._out(settings, plan["key"])
        with self._lock:
            now = time.monotonic()
            for k in [k for k, j in self._jobs.items() if not j.running and now - (j.finished_at or now) > 600]:
                del self._jobs[k]
            job = self._jobs.get(plan["key"])
            if job is not None and job.running:
                return self._status(job)
            job = _Job(plan["key"])
            self._jobs[job.id] = job
            if out.is_file():
                job.running = False
                job.finished_at = now
                os.utime(out)
                return self._status(job)
        threading.Thread(target=self._make, args=(settings, plan, exe, out, job), daemon=True).start()
        return self.status(job.id)

    def _make(self, settings, plan, exe, out, job):
        try:
            with self._slots:
                out.parent.mkdir(parents=True, exist_ok=True)
                _prune(settings, {out})
                part = out.with_name(out.name[:-4] + ".part.wav")
                if exe is None:
                    _run_worker(settings, {"job": "wav", "source": str(plan["path"]), "offset": plan["offset"],
                                           "out": str(part)})
                else:
                    src, temp = plan["path"], None
                    if plan["length"]:      # an archive clip: vgmstream reads it from a file of its own
                        temp = out.with_name(out.name[:-4] + ".xvag")
                        with open(plan["path"], "rb") as f:
                            f.seek(plan["offset"])
                            temp.write_bytes(f.read(plan["length"]))
                        src = temp
                    try:
                        _run_vgmstream(exe, src, part, plan["subsong"])
                    finally:
                        if temp is not None:
                            temp.unlink(missing_ok=True)
                os.replace(part, out)
        except SoundError as err:
            job.error = str(err)
        except OSError as err:
            job.error = f"The sound could not be made ready ({err.strerror or err})."
        except Exception as err:   # never leave a job running forever
            job.error = f"Making the sound ready stopped on an error ({type(err).__name__}: {err})."
        finally:
            with self._lock:
                job.running = False
                job.finished_at = time.monotonic()


# ---- exports ------------------------------------------------------------------------------------------------------

def _safe_name(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "sound"


def export_wav(settings, decoder: Decoder, sid, mine_root=None) -> dict:
    """The sound's WAV copied into the exports folder ({"saved_to", "folder"}), or {"job": status} while it is
    still being made (the page asks again when the job is done)."""
    path = decoder.wav_path(settings, sid, mine_root)
    if path is None:
        return {"job": decoder.play(settings, sid, mine_root)}
    plan = _plan(settings, sid, mine_root)
    dest = exports_root()
    dest.mkdir(parents=True, exist_ok=True)
    out = gamefiles.free_name(dest, _safe_name(plan["name"] + (" (mine)" if mine_root is not None else "")) + ".wav")
    shutil.copyfile(path, out)
    return {"saved_to": str(out), "folder": str(dest)}


def export_original(settings, sid) -> Path:
    """The game's own file of the sound in the exports folder (a sample of an archive as its own .xvag)."""
    src = resolve(settings, sid)
    dest = exports_root()
    if src.kind != "clip":
        return gamefiles.export(settings, src.rel, dest)
    why = _why_not(src, "SADPCM", True)
    if why:
        raise SoundError(why)
    clip = src.sample["clip"]
    path = gamefiles.original(settings, src.rel)
    length = max(0, min(clip["length"], path.stat().st_size - clip["offset"]))
    with open(path, "rb") as f:
        f.seek(clip["offset"])
        data = f.read(length)
    dest.mkdir(parents=True, exist_ok=True)
    out = gamefiles.free_name(dest, _safe_name(src.sample["name"]) + ".xvag")
    part = out.with_name(out.name + ".part")
    part.write_bytes(data)
    os.replace(part, out)
    return out


# ---- replacing ----------------------------------------------------------------------------------------------------

def _stream(settings, sid) -> Source:
    src = resolve(settings, sid)
    if src.kind == "clip":
        raise SoundError(NOT_IN_ARCHIVE)
    if src.kind != "stream":
        raise SoundError(ONLY_STREAMS)
    return src


def check_replace(settings, sid, upload: Path) -> Source:
    """Every check that needs no mod: a stream file, an original that reads, a WAV the worker takes."""
    src = _stream(settings, sid)
    try:
        original = xvag.read(gamefiles.original(settings, src.rel))
    except (xvag.XvagError, OSError):
        raise SoundError("The game's own copy of this sound can't be read, so it can't be replaced.") from None
    if xvag.CODECS.get(original.codec) not in WRITABLE:
        raise SoundError(CANT_WRITE)
    try:
        head = wav.read_header(upload)
    except wav.WavError as err:
        raise SoundError(str(err)) from None
    if head.seconds > 15 * 60:
        raise SoundError("That WAV is longer than 15 minutes; use a shorter one.")
    return src


def make_replacement(settings, sid, upload: Path) -> dict:
    """The new XVAG made from the WAV, in the cache: {"file", "note", "seconds"} (nothing in any mod yet)."""
    src = check_replace(settings, sid, upload)
    out = _cache_root(settings) / f"replace-{uuid.uuid4().hex}.xvag"
    try:
        result = _run_worker(settings, {"job": "replace", "original": str(gamefiles.original(settings, src.rel)),
                                        "offset": 0, "wav": str(upload), "out": str(out)})
    except BaseException:
        out.unlink(missing_ok=True)
        raise
    return {"file": str(out), "note": result.get("note") or "", "seconds": result.get("seconds")}


def put_replacement(settings, romfs_root: Path, sid, made_file) -> Path:
    """The made XVAG as the mod's romfs/<path> (the cache copy is taken away)."""
    src = _stream(settings, sid)
    made = Path(made_file)
    try:
        return gamefiles.put_in_mod(settings, romfs_root, src.rel, made)
    finally:
        made.unlink(missing_ok=True)


def put_back(settings, romfs_root: Path, sid) -> bool:
    """Takes the mod's copy of a stream out; whether it had one."""
    src = _stream(settings, sid)
    return gamefiles.remove_from_mod(romfs_root, src.rel)


# ---- sounds inside sound banks (phase 10c) ------------------------------------------------------------------------
# A bank's sound is replaced through the layer: the mod's sounds/<bank path>/<sound name>.wav (16-bit PCM at 48000 Hz
# with the sound's channel count, made here by the sound worker from the player's WAV) goes into the bank at Play
# (layer.sound_parts, audio/bnk.py). "#<n>.wav" names the bank's n-th waveform: used when the sound's name can't be a
# file name. Only sounds stored as ATRAC9 or PCM that don't loop can be replaced; the new one is always PCM.

NOT_A_BANK = "That is not a sound bank."
_UNSAFE = re.compile(r'[<>:"/\|?*\x00-\x1f]')


def _bank(settings, rel):
    """(the bank's game path, bnk.Bank of the game's own copy)."""
    from .audio import bnk
    try:
        rel = gamefiles.spelling(settings, rel)
    except gamefiles.GameFileError:
        raise SoundError(NOT_A_BANK) from None
    if _group_of(rel) != "banks":
        raise SoundError(NOT_A_BANK)
    try:
        return rel, bnk.read(gamefiles.original(settings, rel).read_bytes())
    except (bnk.BnkError, OSError, gamefiles.GameFileError):
        raise SoundError("This sound bank can't be read.") from None


def bank_file_name(wave, bank=None) -> str:
    """The file a sound's replacement has in a mod's sounds/<bank>/ folder: its own name (".wav" added when it
    doesn't end so), or "#<n>.wav" when the name can't be a file name, or (with the `bank`) when another sound of the
    same name can't be replaced or has another channel count, so the name would mean more than this sound can take.
    The layer finds the sound again by the same name rule (bnk.plain_name)."""
    from .audio import bnk
    name = wave.name
    plain = bnk.plain_name(name)
    if not plain or _UNSAFE.search(name) or name.rstrip().endswith(".") or plain.startswith("#"):
        return f"#{wave.index}.wav"
    if bank is not None:
        same = bank.find(name)
        if any(_why_not_bank(w) for w in same) or len({w.channels for w in same}) > 1:
            return f"#{wave.index}.wav"
    file = name if name.lower().endswith(".wav") else name + ".wav"
    return file if file.rstrip() == file else f"#{wave.index}.wav"


def _why_not_bank(wave) -> str | None:
    from .audio import bnk
    try:
        bnk.check_new(wave, wave.channels, bnk.RATE, 1)
    except bnk.BnkError as err:
        return str(err)
    return None


def bank_waves(settings, rel, sounds_root: Path | None = None) -> dict:
    """{"bank", "label", "sounds": [{index, name, codec, channels, rate, seconds, loops, can_replace, replace_why,
    file, key, mine}]} of a bank's own copy; "key" ("#<index>") names exactly that one sound, which is what the
    screen sends; "mine" is the file the mod whose sounds folder is `sounds_root` has for it ("#<n>.wav" or the
    name's), or None."""
    rel, bank = _bank(settings, rel)
    have = set()
    folder = Path(sounds_root) / rel if sounds_root is not None else None
    if folder is not None and folder.is_dir():
        have = {p.name.lower(): p.name for p in folder.iterdir() if p.is_file()}
    rows = []
    for w in bank.waves:
        why = _why_not_bank(w)
        file = bank_file_name(w, bank)
        mine = next((have[n.lower()] for n in (f"#{w.index}.wav", file) if n.lower() in have), None) if have \
            else None
        rows.append(dict(w.as_dict(), can_replace=why is None, replace_why=why, file=file, key=f"#{w.index}",
                         mine=mine))
    return {"bank": rel, "label": skx.bank_name(gamefiles.original(settings, rel)), "sounds": rows}


def _bank_target(settings, rel, key):
    """(bank path, the waveforms `key` means, the file name the replacement gets); SoundError when it can't be."""
    rel, bank = _bank(settings, rel)
    found = bank.find(key) if isinstance(key, (str, int)) and not isinstance(key, bool) else []
    if not found:
        raise SoundError(f"This sound bank has no sound called {key}.")
    for w in found:
        why = _why_not_bank(w)
        if why:
            raise SoundError(why)
    if len({w.channels for w in found}) > 1:
        raise SoundError(f"The sounds called {key} in this bank differ in channels; replace them one at a time.")
    by_index = isinstance(key, int) or str(key).startswith("#")
    files = {f"#{found[0].index}.wav"} if by_index else {bank_file_name(w, bank) for w in found}
    if len(files) > 1:
        raise SoundError(f"The sounds called {key} can't share one file; replace them one at a time.")
    return rel, found, files.pop()


def make_bank_replacement(settings, rel, key, upload: Path) -> dict:
    """The WAV made into the sound the bank takes, in the cache: {"file", "bank", "name", "note", "seconds"} (nothing
    in any mod yet). Every refusal happens before the worker runs, or in it."""
    rel, found, name = _bank_target(settings, rel, key)
    try:
        head = wav.read_header(upload)
    except wav.WavError as err:
        raise SoundError(str(err)) from None
    if head.seconds > 60:
        raise SoundError("That WAV is longer than 60 seconds; a sound in a bank must be shorter.")
    out = _cache_root(settings) / f"bank-{uuid.uuid4().hex}.wav"
    try:
        result = _run_worker(settings, {"job": "bankpcm", "wav": str(upload), "channels": found[0].channels,
                                        "out": str(out)})
    except BaseException:
        out.unlink(missing_ok=True)
        raise
    return {"file": str(out), "bank": rel, "name": name, "note": result.get("note") or "",
            "seconds": result.get("seconds")}


def put_bank_replacement(sounds_root: Path, made: dict) -> Path:
    """The made sound as the mod's sounds/<bank>/<name> (the cache copy is taken away)."""
    src = Path(made["file"])
    dest = Path(sounds_root) / made["bank"] / made["name"]
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        shutil.copyfile(src, part)
        os.replace(part, dest)
    finally:
        src.unlink(missing_ok=True)
    return dest


def replace_bank_sound(settings, sounds_root: Path, rel, key, upload: Path) -> dict:
    """The sound `key` (a name, any case, ".wav" or not, or "#<n>") of bank `rel` replaced by the WAV `upload` in the
    mod whose sounds folder is `sounds_root`: {"saved": "sounds/<bank>/<file>", "note", "seconds"}. Nothing is written
    when it is refused."""
    made = make_bank_replacement(settings, rel, key, upload)
    put_bank_replacement(sounds_root, made)
    return {"saved": f"sounds/{made['bank']}/{made['name']}", "note": made["note"], "seconds": made["seconds"]}


def put_back_bank_sound(settings, sounds_root: Path, rel, key) -> bool:
    """Takes the mod's replacement of sound `key` of bank `rel` out: for "#<n>" its "#<n>.wav" only (a file of the
    name may cover other sounds), for a name the name's own file only; whether there was one."""
    rel, bank = _bank(settings, rel)
    found = bank.find(key) if isinstance(key, (str, int)) and not isinstance(key, bool) else []
    if isinstance(key, int) or str(key).startswith("#"):
        names = {f"#{w.index}.wav" for w in found}
    else:   # the name's own file only: a "#n.wav" of one copy is that copy's own replacement
        names = {bank_file_name(w, bank) for w in found} - {f"#{w.index}.wav" for w in found}
    removed = False
    for name in names:
        removed |= gamefiles.remove_from_mod(Path(sounds_root), f"{rel}/{name}")
    return removed
