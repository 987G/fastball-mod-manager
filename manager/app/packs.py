"""Game-file packs: mods that are only replacement game files (rosters, textures).

A pack's romfs folder mirrors <game>/game/romfs. Packs only replace files the game already has.
Switching one on backs up every original once into <game>/mod-backups/<mod id>/romfs/<path>, with
record.json (each path, its original's sha256 and the pack's), then copies the pack's files in.
Switching it off puts every original back from that backup, checked against its sha256, and removes
the backup. Either way the install's file index (game/romfs_list.tsv) gets the files' sizes, its
original kept once as romfs_list.tsv.orig, as mods/rtts-equipment/romfs_index.py `sync` does.

A game file that is neither the pack's nor the recorded original was changed by something else:
status, switching on and switching off all stop with a plain error naming it, and nothing is
overwritten. Steps can be run again after an interruption (applier's journal redoes them).
"""
import hashlib
import json
import os
import shutil
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path

BACKUPS = "mod-backups"   # <game>/mod-backups/<mod id>/: one pack's originals and its record
RECORD = "record.json"
JUNK = {"thumbs.db", "desktop.ini", ".ds_store"}  # files Explorer or a Mac leave in folders: never game files
CHUNK = 1 << 20
REPLACE_TRIES = 5   # os.replace fails on Windows while another handle has the target open
REPLACE_WAIT = 0.05  # seconds between tries


class PackError(Exception):
    """A pack's step or status that cannot go on; the message says why in plain words."""


class PackPending(PackError):
    """Status: the pack is part-way between on and off, and the next Play finishes the job.
    `kind` is "older" (an older version of the pack is in the game) or "partly" (some of its
    files are in, some are the originals)."""

    def __init__(self, message: str, kind: str):
        super().__init__(message)
        self.kind = kind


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


def _key(rel: str) -> str:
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


def _write_record(settings, mod, entries: list[dict]) -> None:
    """record.json through a temp file flushed to disk first: a crash leaves the old record or the
    new one, never a half-written one."""
    path = backup_folder(settings, mod.id) / RECORD
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(RECORD + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"mod": mod.id, "name": mod.name, "files": entries}, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        _replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


# what is in the game ------------------------------------------------------------------------
@dataclass
class _Row:
    rel: str             # romfs-relative path
    game: Path           # the game's file
    pack: str | None     # sha256 of the pack's file; None when the pack no longer has it (record only)
    entry: dict | None   # its record entry; None when it was never backed up
    now: str | None = None  # sha256 of the game's file now

    @property
    def original(self) -> str | None:
        return self.entry["original"] if self.entry else None

    @property
    def ours(self) -> set:
        """Versions the pack put there: its file now, and the one it recorded (an older pack)."""
        return {h for h in (self.pack, self.entry and self.entry["pack"]) if h}

    @property
    def on(self) -> bool:
        return self.now == (self.pack if self.pack else self.original)

    @property
    def off(self) -> bool:
        return self.entry is None or self.now == self.original

    @property
    def missing(self) -> bool:
        """A path the pack gained since its last install that the game does not have."""
        return self.entry is None and self.now is None

    @property
    def foreign(self) -> bool:
        """Changed by something else: neither the original nor a version of the pack's file."""
        return self.entry is not None and self.now != self.original and self.now not in self.ours


def _inside(root: Path, rel: str) -> Path:
    path = root / rel
    if not path.resolve().is_relative_to(root.resolve()):
        raise PackError(f"{rel} leads outside {root}, so the manager will not touch it.")
    return path


def _rows(mod, settings, files: dict[str, Path], record: dict | None, fresh: bool) -> list[_Row]:
    romfs = romfs_root(settings)
    entries = {_key(e["path"]): e for e in (record or {}).get("files", [])}
    rows = [_Row(rel, romfs / rel, file_hash(src, fresh), entries.pop(_key(rel), None))
            for rel, src in files.items()]
    rows += [_Row(e["path"], _inside(romfs, e["path"]), None, e) for e in entries.values()]
    for row in rows:
        row.now = file_hash(row.game, fresh)
    return rows


def _missing_text(mod, rel: str) -> str:
    return (f"{mod.name} cannot go on: the game has no file {rel}. A game-file pack can only "
            "replace files the game already has; it cannot add new ones.")


def _check_game_has(mod, settings, files: dict[str, Path]) -> None:
    romfs = romfs_root(settings)
    for rel in files:
        if not (romfs / rel).is_file():
            raise PackError(_missing_text(mod, rel))


def _check_foreign(mod, settings, rows: list[_Row]) -> None:
    for row in rows:
        if row.foreign:
            raise PackError(f"{row.rel} in the game was changed by something else after {mod.name} "
                            "put its file there, so the manager leaves it alone. Put back the pack's "
                            f"file or the original (kept in {backup_folder(settings, mod.id)}), "
                            "then try again.")


def _check_backups(mod, settings, files: dict[str, Path]) -> None:
    """Another pack's backup already holds one of these paths: that pack replaced it first."""
    root = Path(settings.game) / BACKUPS
    if not root.is_dir():
        return
    keys = {_key(rel): rel for rel in files}
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or os.path.normcase(folder.name) == os.path.normcase(mod.id):
            continue
        record = _read_record_at(folder / RECORD)
        for entry in (record or {}).get("files", []):
            if _key(entry["path"]) in keys:
                other = record.get("name") if isinstance(record.get("name"), str) else folder.name
                raise PackError(f"{mod.name} cannot go on: {other} already replaced "
                                f"{keys[_key(entry['path'])]} (its original is kept in {folder}). "
                                f"Switch {other} off first, then press Play again.")


def _backup_path(mod, settings, row: _Row) -> Path:
    return _inside(backup_folder(settings, mod.id) / "romfs", row.entry["path"])


def _check_backup_file(mod, settings, row: _Row) -> Path:
    path = _backup_path(mod, settings, row)
    if file_hash(path, fresh=True) != row.original:
        raise PackError(f"The backup of {row.rel} in {backup_folder(settings, mod.id)} is missing or "
                        f"damaged, so {mod.name} could not be sure of putting the original back. "
                        "Nothing in the game was changed.")
    return path


@dataclass
class Look:
    """What a pack has in the game. state: "off" (no record: whatever the game has is its own),
    "on" (every file the pack's), "leftover" (a record, but every original is back), "older" (an
    older version of the pack is in: files it changed, gained or dropped since), "partly" (some
    of its files are in, some are back to the originals). missing: a path the pack gained since
    and the game lacks."""
    state: str
    missing: str | None = None


def look(mod, settings, fresh: bool = False) -> Look:
    """The pack's Look. PackError when something else changed a file it replaced, or, for a pack
    that is not in the game, when the game lacks one of its paths. A pack that is in the game is
    looked at through its record, so it can always be taken out."""
    files = pack_files(mod)
    record = read_record(settings, mod.id)
    if record is None:   # never put in, or fully taken out: nothing to hash
        _check_game_has(mod, settings, files)
        return Look("off")
    rows = _rows(mod, settings, files, record, fresh)
    _check_foreign(mod, settings, rows)
    missing = next((row.rel for row in rows if row.missing), None)
    rows = [row for row in rows if not row.missing]
    if missing is None and all(row.on for row in rows):
        return Look("on")
    if all(row.off for row in rows):
        return Look("leftover", missing)
    # an older version: no file this version replaces is back to its original
    if not any(row.entry and not row.on and row.now == row.original for row in rows):
        return Look("older", missing)
    return Look("partly", missing)


def is_installed(mod, settings) -> bool:
    """Whether every game file is the pack's. PackError (plain) when that cannot be said;
    PackPending when it is part-way and the next Play finishes the job (kind "missing": it is in
    the game and has gained a file the game lacks, so it can only be taken out)."""
    seen = look(mod, settings)
    if seen.missing:
        raise PackPending(_missing_text(mod, seen.missing), "missing")
    if seen.state == "older":
        raise PackPending(f"An older version of {mod.name} is in the game; the next Play updates it "
                          "(or takes it out if it is switched off).", "older")
    if seen.state == "partly":
        raise PackPending(f"Only part of {mod.name} is in the game; the next Play finishes it (or "
                          "takes it out if it is switched off).", "partly")
    return seen.state == "on"


def needs_step(mod, settings, want: bool) -> bool:
    """Whether Play must install (want) or uninstall (not want) the pack. A switched-off pack with
    no backup record has nothing in the game and is never looked at."""
    if not want and read_record(settings, mod.id) is None:
        return False
    seen = look(mod, settings)
    if want and seen.missing:
        raise PackError(_missing_text(mod, seen.missing))
    if seen.state == "on":
        return not want
    if seen.state == "off":
        return want
    return True   # part-way, an older version, or a record left after the originals came back


def clash(selected, all_mods) -> str | None:
    """Why Play cannot start: two selected packs replace the same game file (named, with both
    packs), as one sentence; None when no two do."""
    seen = {}
    for mod in all_mods:
        if mod.id not in selected or mod.romfs is None:
            continue
        try:
            files = pack_files(mod)
        except OSError:
            continue
        for rel in files:
            first = seen.setdefault(_key(rel), (mod, rel))
            if first[0] is not mod:
                return (f"{first[0].name} and {mod.name} both replace {first[1]}; "
                        "switch one of them off.")
    return None


# the steps ------------------------------------------------------------------------------------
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
    want = {"/" + _key(r): (romfs / r).stat().st_size for r in rels if (romfs / r).is_file()}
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


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'s' * (count != 1)}"


def install(mod, settings, log) -> None:
    """Back up each original once, then copy the pack's files in; files an older version of the
    pack replaced and this one no longer has get their originals back. Checks everything (every
    existing backup included) before it changes anything; run again after an interruption it
    finishes the job."""
    files = pack_files(mod)
    _check_game_has(mod, settings, files)
    _check_backups(mod, settings, files)
    record = read_record(settings, mod.id)
    rows = _rows(mod, settings, files, record, fresh=True)
    _check_foreign(mod, settings, rows)
    folder = backup_folder(settings, mod.id)
    for row in rows:   # the only good copy of an original is never overwritten
        if row.entry is not None:
            _check_backup_file(mod, settings, row)
    new = [row for row in rows if row.entry is None]
    for row in new:   # a backup with no record of it (record.json lost) may be the only original
        old = folder / "romfs" / row.rel
        if old.exists() and file_hash(old, fresh=True) != row.now:
            fix = (f"Put the original in the game yourself, then delete {folder}." if record is None
                   else f"If the game's file is the original, delete the stray backup {old}; "
                        "otherwise put the original in the game first. Then press Play again.")
            raise PackError(f"{mod.name} cannot go on: {folder} holds a backup of {row.rel} that "
                            "differs from the game's file but has no record of it, so the manager "
                            f"cannot tell which one is the original. Nothing was changed. {fix}")

    for row in new:   # the originals first, recorded before any game file changes
        _put(row.game, folder / "romfs" / row.rel, durable=True)
        if file_hash(folder / "romfs" / row.rel, fresh=True) != row.now:
            raise PackError(f"{mod.name} cannot go on: the backup of {row.rel} in {folder} does not "
                            "match the game's file. Nothing in the game was changed.")
        row.entry = {"path": row.rel, "original": row.now, "pack": row.pack}
    if new:
        _write_record(settings, mod, [row.entry for row in rows])
        log(f"{mod.name}: backed up {_plural(len(new), 'original game file')} in {folder}")

    dropped = [row for row in rows if row.pack is None]
    put_back = [row for row in dropped if not row.on]
    for row in put_back:   # files an older version replaced and this one does not have
        _put(_backup_path(mod, settings, row), row.game)
    copied = 0
    for row in rows:
        if row.pack is not None and row.now != row.pack:
            _put(files[row.rel], row.game)
            copied += 1
    # the index first, dropped files included: once the record leaves them out, nothing would fix it
    sync_index(settings, [row.rel for row in rows])
    _write_record(settings, mod, [dict(row.entry, pack=row.pack) for row in rows if row.pack])
    for row in dropped:
        _backup_path(mod, settings, row).unlink(missing_ok=True)
    log(f"{mod.name}: {_plural(copied, 'game file')} replaced"
        + (f", {_plural(len(put_back), 'original')} put back" if put_back else "")
        + f"; {_plural(len(files), 'file')} in the pack.")


def _unrecorded_backups(mod, settings, log) -> None:
    """Uninstall with no record: the backups an install made before it wrote its record go, but
    only when each equals the game's file (so the game still has its originals); otherwise
    PackError and nothing is deleted."""
    folder = backup_folder(settings, mod.id)
    backups, romfs = folder / "romfs", romfs_root(settings)
    for path in sorted(backups.rglob("*")) if backups.is_dir() else []:
        if not path.is_file() or path.name.endswith(".modtmp"):
            continue
        rel = path.relative_to(backups).as_posix()
        if file_hash(path, fresh=True) != file_hash(romfs / rel, fresh=True):
            raise PackError(f"{folder} holds a backup of {rel} that differs from the game's file but "
                            "has no record.json, so the manager cannot tell which one is the original "
                            "and changed nothing. Put the original in the game yourself, then delete "
                            "that folder.")
    if folder.exists():
        shutil.rmtree(folder)
    log(f"{mod.name}: none of its files are in the game.")


def uninstall(mod, settings, log) -> None:
    """Put every original back from the backup (each checked against its recorded sha256), fix the
    index sizes, then remove the pack's backup. Needs only the record's paths, so a pack that
    gained files since is taken out all the same. Checks everything before it changes anything."""
    folder = backup_folder(settings, mod.id)
    record = read_record(settings, mod.id)
    if record is None:
        _unrecorded_backups(mod, settings, log)
        return
    files = pack_files(mod) if mod.romfs is not None and Path(mod.romfs).is_dir() else {}
    rows = [row for row in _rows(mod, settings, files, record, fresh=True) if row.entry]
    _check_foreign(mod, settings, rows)
    restore = [(row, _check_backup_file(mod, settings, row)) for row in rows if not row.off]
    for row, backup in restore:
        _put(backup, row.game)
    sync_index(settings, [row.rel for row in rows])
    (folder / RECORD).unlink()
    shutil.rmtree(folder)
    log(f"{mod.name}: {_plural(len(restore), 'original game file')} put back.")
