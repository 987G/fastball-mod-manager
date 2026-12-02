"""Helpers for game-file mods (romfs folders that mirror <game>/game/romfs): listing a mod's files,
hashing with a cache, safe paths, writing a file in place, and keeping the install's file index
(game/romfs_list.tsv, its original kept once as romfs_list.tsv.orig) in step with the files.

layer.py decides what every game file holds and syncs it (one backup per file in
<game>/mod-backups/_layer). The one-pack-at-a-time backups an older manager made
(<game>/mod-backups/<mod id>/record.json) are only read here, so layer.migrate_pack_backups can
take them over."""
import hashlib
import json
import os
import shutil
import stat
import threading
import time
from pathlib import Path

BACKUPS = "mod-backups"   # <game>/mod-backups/<mod id>/: one pack's originals and its record
RECORD = "record.json"
JUNK = {"thumbs.db", "desktop.ini", ".ds_store"}  # files Explorer or a Mac leave in folders: never game files
CHUNK = 1 << 20
REPLACE_TRIES = 5   # os.replace fails on Windows while another handle has the target open
REPLACE_WAIT = 0.05  # seconds between tries


class PackError(Exception):
    """A pack's step or status that cannot go on; the message says why in plain words."""


def romfs_root(settings) -> Path:
    return Path(settings.game) / "game" / "romfs"


def index_path(settings) -> Path:
    return Path(settings.game) / "game" / "romfs_list.tsv"


def backup_folder(settings, mod_id: str) -> Path:
    return Path(settings.game) / BACKUPS / mod_id


def pack_files(mod) -> dict[str, Path]:
    """The pack's files: romfs-relative path (forward slashes, spelled as in the pack) -> its file."""
    root = Path(mod.romfs)
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            if name.lower() not in JUNK:
                path = Path(dirpath) / name
                out[path.relative_to(root).as_posix()] = path
    return out


def key(rel: str) -> str:
    """One spelling per game path (Windows file names ignore case; the index is in capitals)."""
    return rel.replace("\\", "/").upper()


# hashes ----------------------------------------------------------------------------------
_hashes: dict[str, tuple] = {}  # normalised path -> (size, mtime_ns, file id, sha256)
_hash_lock = threading.Lock()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def file_hash(path: Path, fresh: bool = False) -> str | None:
    """The file's sha256, None when it is not there. Cached by size, modification time and file id,
    so the status refresh reads a file again only after it changed; `fresh` reads it anyway (the
    steps do, before they overwrite anything)."""
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if not os.path.isfile(path):
        return None
    key = os.path.normcase(os.path.abspath(path))
    stamp = (st.st_size, st.st_mtime_ns, st.st_ino)
    if not fresh:
        with _hash_lock:
            hit = _hashes.get(key)
        if hit and hit[:3] == stamp:
            return hit[3]
    digest = _hash_file(path)
    with _hash_lock:
        _hashes[key] = stamp + (digest,)
    return digest


def forget_hashes() -> None:
    with _hash_lock:
        _hashes.clear()


# the backup record -------------------------------------------------------------------------
def _safe_rel(rel) -> bool:
    """A romfs-relative path that stays inside the folder it is joined to: no drive, no leading
    slash, no "." or ".." part."""
    if not isinstance(rel, str) or not rel or ":" in rel or rel[0] in "/\\":
        return False
    return not any(part in ("", ".", "..") for part in rel.replace("\\", "/").split("/"))


def _read_record_at(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as err:
        raise PackError(f"Cannot read the backup record {path} ({err}).") from None
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, list) or not all(
            isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("path", "original", "pack"))
            for e in files):
        raise PackError(f"The backup record {path} is damaged: it has no list of files with their "
                        "path, original and pack.")
    for entry in files:
        if not _safe_rel(entry["path"]):
            raise PackError(f"The backup record {path} is damaged: its path {entry['path']!r} leads "
                            "outside the game's romfs folder, so the manager will not use it.")
    return data


def read_record(settings, mod_id: str) -> dict | None:
    """The pack's backup record, None when it has none (it is not in the game)."""
    return _read_record_at(backup_folder(settings, mod_id) / RECORD)


# paths ----------------------------------------------------------------------------------------


def _inside(root: Path, rel: str) -> Path:
    path = root / rel
    if not path.resolve().is_relative_to(root.resolve()):
        raise PackError(f"{rel} leads outside {root}, so the manager will not touch it.")
    return path


# writing --------------------------------------------------------------------------------------
def _replace(tmp: Path, dest: Path) -> None:
    for attempt in range(REPLACE_TRIES):
        try:
            os.replace(tmp, dest)
            return
        except PermissionError:   # briefly open elsewhere (a status check, an antivirus scan)
            if attempt == REPLACE_TRIES - 1:
                raise
            time.sleep(REPLACE_WAIT)


def _put(src: Path, dest: Path, durable: bool = False) -> None:
    """Copy `src` over `dest` through a temp file beside it: `dest` is the old file or the new one,
    never half of one. `durable` (backups) flushes the copy to disk before it takes dest's place.
    A dest that is locked or read-only is a PackError naming it, with dest unchanged."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".modtmp")
    try:
        shutil.copy2(src, tmp)
        os.chmod(tmp, stat.S_IREAD | stat.S_IWRITE)   # a read-only source's copy stays writable (and removable)
        if durable:
            with open(tmp, "r+b") as f:
                os.fsync(f.fileno())
        _replace(tmp, dest)
    except PermissionError as err:
        _drop(tmp)
        raise PackError(f"{dest} is open in another program or read-only, so it was not changed "
                        f"({err.strerror}). Close that program, or clear the file's Read-only box, "
                        "then press Play again.") from None
    except BaseException:
        _drop(tmp)
        raise


def _drop(tmp: Path) -> None:
    """Remove a temp file of _put's, quietly (the error that stopped _put is the one to report)."""
    try:
        if tmp.exists():
            os.chmod(tmp, stat.S_IREAD | stat.S_IWRITE)
        tmp.unlink(missing_ok=True)
    except OSError:
        pass


def sync_index(settings, rels) -> int:
    """Set the listed size of each romfs-relative path in `rels` to its file's size in the game
    (romfs_list.tsv lines are size<TAB>offset<TAB>/PATH, LF or CRLF, kept as they are); the index's
    original is kept once as romfs_list.tsv.orig. Returns the number of lines changed; 0 without
    an index. PackError when the index is not text."""
    tsv = index_path(settings)
    if not tsv.exists():
        return 0
    try:
        lines = tsv.read_bytes().decode("utf-8").split("\n")
    except UnicodeDecodeError as err:
        raise PackError(f"The game's file index {tsv} is not readable text ({err.reason} at byte "
                        f"{err.start}), so its sizes were not updated. The game files themselves are "
                        "in place; restore the index (from romfs_list.tsv.orig, if there is one) and "
                        "press Play again.") from None
    orig = tsv.with_name(tsv.name + ".orig")
    if not orig.exists():
        _put(tsv, orig, durable=True)
    romfs = romfs_root(settings)
    want = {"/" + key(r): (romfs / r).stat().st_size for r in rels if (romfs / r).is_file()}
    changed = 0
    for i, line in enumerate(lines):
        parts = line.split("\t")
        if len(parts) == 3 and parts[2].rstrip("\r").upper() in want:
            size = str(want[parts[2].rstrip("\r").upper()])
            if parts[0] != size:
                parts[0] = size
                lines[i] = "\t".join(parts)
                changed += 1
    if changed:
        tmp = tsv.with_name(tsv.name + ".tmp")
        tmp.write_bytes("\n".join(lines).encode("utf-8"))
        _replace(tmp, tsv)
    return changed


