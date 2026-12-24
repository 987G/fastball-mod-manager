"""Automatic backups of the saves, and putting a backup back.

A backup is a plain copy of the profile's own files in GAME/save-backups/<profile name>-auto-<time>, with MARK in it: a
small JSON that says which profile it is of, when and why it was made and what it holds. Only a folder with such a name
and such a marker is ever deleted (the oldest, past KEEP for each profile). The markers count up ("number"), and that is
the order: a PC's clock may be wrong for a while. LOCK lets one manager at a time write here. BACK UP PROFILE's copies
(<profile>-backup-<time>, beside the profile, actions.backup_profile) are the player's: they are listed and can be put
back, and are never deleted.

What a profile holds (Fastball runtime/core/fs_host.c and tools/packages/server.py): save/ (the saves), save-tx/ (work:
the game's working copy, dropped at the next start; ready-<n>: a finished save not swapped in yet, which then is the
newest one), save-backup/ (the game's own last three saves), save-before-import/, cache/ (downloaded card pictures and
rosters, which can be hundreds of MB, beside small files with progress), offline-packages/ (progress of the packages
and Diamond Dynasty, this PC's certificate), temp/, profile.lock, the pictures of a frame capture (shot-*.png), and
small files. leave_out() names what is not copied; anything it does not know is copied.

RESTORE never writes into the profile. It makes the whole new profile beside it (<profile>.restoring: the backup's
files, and the present profile's files that backups leave out), then renames the profile to <profile>.before-restore and
the new one into its place. NOTE says how far it is; finish(), at the manager's start and before every PLAY, ends one
that was cut short: before the first rename the old saves are untouched, after it the new ones are whole. The new folder
carries a marker of its own until all is done, so that a profile the game began by itself meanwhile is never taken for
it."""
import contextlib
import json
import os
import re
import shutil
import stat
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from .config import Settings

FOLDER = "save-backups"              # in the game folder
MARK = "mod-manager-backup.json"     # in each automatic backup
NOTE = "restore.json"                # in FOLDER while a restore is not finished
LOCK = "lock"                        # in FOLDER, held by the manager that is writing there
MET = "saves-met.json"               # in state: the mods each profile was last played with
KEEP = 5                             # automatic backups kept for each profile
SPARE = 50_000_000                   # bytes left free on the drive
STAGED, ASIDE, PARTIAL = ".restoring", ".before-restore", ".partial"
_AUTO = re.compile(r".+-auto-\d{8}-\d{6}(-\d+)?")
_LEFT = (r"profile\.lock", r"temp/.*", r"save-tx/work/.*", r"save-backup/.*", r"save-before-import/.*",
         r"shot-\d[^/]*\.png", r"cache/[^/]+/ui_download/.*", r"cache/[^/]+/[^/]*_rosters\.zip",
         r"cache/[^/]+/texture_cache\.xml", r"cache/[^/]+/fs_debug(/.*)?", r"offline-packages/(cert|key)\.pem",
         r"offline-packages/dd-trace/.*")
_LEAVE = re.compile("|".join(_LEFT), re.IGNORECASE)
_DROP = re.compile(r"profile\.lock|temp/.*|save-tx/.*", re.IGNORECASE)   # of the present profile: not in the restored one
PATIENCE = 30.0          # seconds to wait for another manager
_TRIES, _WAIT = 5, 0.1   # a rename while a virus scanner or Explorer looks at the folder

Log = Callable[[str], None]


class BackupError(Exception):
    """A plain sentence: why there is no backup, or why it was not put back."""


# --- small steps, each a name of its own so that tests can cut a restore short at every one --------------------------
def _rename(src: Path, dst: Path) -> None:
    for left in reversed(range(_TRIES)):
        try:
            os.rename(src, dst)
            return
        except PermissionError:
            if not left:
                raise
            time.sleep(_WAIT)


def _copy(src: Path, dst: Path, sync: bool = True) -> None:
    """The file and its time; with `sync` it is on the disk when this returns, which takes a hard disk 0.1 s a file."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(src, "rb") as f, open(dst, "xb") as out:
        shutil.copyfileobj(f, out, 1 << 20)
        if sync:
            out.flush()
            os.fsync(out.fileno())
    st = src.stat()
    os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))


def _link(src: Path, dst: Path) -> None:
    """The same file under a second name; a copy on a drive that has no such links."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)
    except OSError:
        _copy(src, dst)


def _writable(call, path, _err=None) -> None:
    """Do `call(path)` after all: Windows does not delete what is marked read-only."""
    os.chmod(path, stat.S_IWRITE)
    call(path)


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        _writable(os.unlink, path)


def _remove(folder: Path) -> None:
    """Delete a folder that is known to be the manager's; its marker goes last, so that a rest is still known."""
    for child in folder.iterdir():
        if child.name != MARK:
            if child.is_dir() and not _is_link(child):
                shutil.rmtree(child, onexc=_writable)
            else:
                _unlink(child)
    _unlink(folder / MARK)
    try:
        folder.rmdir()
    except PermissionError:
        _writable(os.rmdir, folder)


def _write(path: Path, data) -> None:
    """The JSON at `path`, on the disk when this returns: after a power cut it is the old one or the new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    for left in reversed(range(_TRIES)):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:   # briefly open elsewhere
            if not left:
                raise
            time.sleep(_WAIT)


class _Lock:
    """One manager at a time makes, deletes and puts back backups of a game; Windows lets go of it when a manager ends in
    any way. BackupError after PATIENCE seconds."""

    def __init__(self, settings: Settings):
        self._path = folder(settings) / LOCK

    def __enter__(self):
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._file = open(self._path, "a+b")
        until = time.monotonic() + PATIENCE
        try:
            while not self._take():
                if time.monotonic() >= until:
                    raise BackupError("another copy of the manager is working on the backups; close it, then try again.")
                time.sleep(0.1)
        except BaseException:
            self._file.close()
            raise
        return self

    def _take(self) -> bool:
        try:
            import msvcrt
        except ImportError:   # not Windows: only tests run there
            return True
        self._file.seek(0)
        try:
            msvcrt.locking(self._file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def __exit__(self, *_err):
        with contextlib.suppress(ImportError, OSError):
            import msvcrt
            self._file.seek(0)
            msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
        self._file.close()


# --- what a profile holds ----------------------------------------------------------------------------------------------
def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def leave_out(rel: str) -> bool:
    """Whether a backup leaves out the file `rel` (with "/") of a profile: the module's docstring says why."""
    return rel == MARK or _LEAVE.fullmatch(rel) is not None


def _walk(folder: Path):
    """(rel, DirEntry) of every file under `folder`; a folder that is a link is followed once."""
    todo, seen = [(str(folder), "")], set()
    while todo:
        path, head = todo.pop()
        real = os.path.normcase(os.path.realpath(path))
        if real in seen:
            continue
        seen.add(real)
        with os.scandir(path) as entries:
            for e in entries:
                if e.is_dir():
                    todo.append((e.path, head + e.name + "/"))
                else:
                    yield head + e.name, e


def scan(folder: Path) -> list[list]:
    """[[rel, size, mtime_ns]] of what a backup of `folder` holds, sorted. OSError when it cannot be read."""
    out = []
    for rel, e in _walk(folder):
        if not leave_out(rel):
            st = os.stat(e.path)
            out.append([rel, st.st_size, st.st_mtime_ns])
    return sorted(out)


def _in_use(profile: Path) -> bool:
    """Whether a game runs on this profile: it holds profile.lock open for itself alone (fs_host.c)."""
    lock = profile / "profile.lock"
    try:
        with open(lock, "rb"):
            return False
    except PermissionError:
        return True
    except OSError:
        return False


# --- the backups there are ---------------------------------------------------------------------------------------------
def folder(settings: Settings) -> Path:
    return Path(settings.game) / FOLDER


def _key(settings: Settings, profile: Path) -> str:
    """The profile as markers name it: inside the game folder by its name, so that a moved game keeps its backups."""
    path = os.path.normcase(os.path.abspath(profile))
    game = os.path.normcase(os.path.abspath(settings.game))
    return os.path.relpath(path, game) if path.startswith(game + os.sep) else path


def _mark(path: Path) -> dict | None:
    """The marker of one of our own backups; None for anything else (a link included)."""
    try:
        if _is_link(path) or not path.is_dir():
            return None
        doc = json.loads((path / MARK).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ok = isinstance(doc, dict) and doc.get("kind") == "auto" and isinstance(doc.get("profile"), str)
    return doc if ok else None


def _ours(settings: Settings, profile: Path) -> list[tuple[int, Path, dict]]:
    """(number, folder, marker) of the finished automatic backups of `profile`, the newest first."""
    want, out = _key(settings, profile), []
    try:
        found = list(folder(settings).iterdir())
    except OSError:
        return []
    for path in found:
        doc = _mark(path) if _AUTO.fullmatch(path.name) else None
        if doc and doc["profile"] == want and isinstance(doc.get("files"), list):
            number = doc.get("number")
            out.append((number if type(number) is int else 0, path, doc))
    return sorted(out, key=lambda b: (b[0], _when(b[2]), b[1].name), reverse=True)


def _when(doc: dict) -> float:
    when = doc.get("when")
    return when if isinstance(when, (int, float)) else 0


def _whole(path: Path, doc: dict) -> bool:
    """Whether the backup still holds every file it was made with, by name and size."""
    try:
        return [f[:2] for f in scan(path)] == [f[:2] for f in doc["files"]]
    except (OSError, TypeError):
        return False


def _delete(path: Path, log: Log) -> None:
    """Take one of our own backups away (its name and marker were checked); a held one waits for the next time."""
    gone = path
    try:
        if not path.name.endswith(PARTIAL):   # half a backup must never be listed as one
            gone = path.with_name(path.name + PARTIAL)
            os.rename(path, gone)
        _remove(gone)
    except OSError as err:
        log(f"Could not delete the old save backup {gone} ({err}).")


def _prune(settings: Settings, profile: Path, log: Log, keep=()) -> None:
    kept = {Path(p) for p in keep}
    ours = [b for b in _ours(settings, profile) if b[1] not in kept]
    for _number, path, _doc in ours[max(0, KEEP - len(kept)):]:
        _delete(path, log)


def _clear(settings: Settings, log: Log) -> None:
    """Delete what a copy or a delete that was cut short left. Under _Lock: nobody is writing one now."""
    for path in folder(settings).glob("*" + PARTIAL):
        if _AUTO.fullmatch(path.name.removesuffix(PARTIAL)):
            if _mark(path):
                _delete(path, log)
            else:
                with contextlib.suppress(OSError):   # stopped before its marker was written: empty, or not ours
                    (path / (MARK + ".tmp")).unlink(missing_ok=True)
                    path.rmdir()


def _yours(profile: Path) -> list[Path]:
    """BACK UP PROFILE's copies of `profile`."""
    name = re.compile(re.escape(profile.name) + r"-backup-\d{8}-\d{6}(-\d+)?", re.IGNORECASE)
    try:
        return [p for p in profile.parent.iterdir() if name.fullmatch(p.name) and p.is_dir()]
    except OSError:
        return []


def listing(settings: Settings, profile: Path) -> list[dict]:
    """The backups of `profile`, the newest first: {"id", "when" (seconds), "why" or None, "yours", "files", "size"}."""
    out = [{"id": "auto:" + path.name, "when": _when(doc), "why": doc.get("why"), "yours": False,
            "files": len(doc["files"]), "size": sum(f[1] for f in doc["files"])}
           for _number, path, doc in _ours(settings, profile)]
    for path in _yours(Path(profile)):
        try:
            stamp = re.search(r"-backup-(\d{8}-\d{6})", path.name[len(Path(profile).name):])[1]
            when, files = datetime.strptime(stamp, "%Y%m%d-%H%M%S").timestamp(), scan(path)
        except (OSError, ValueError, OverflowError):
            continue
        at = next((i for i, b in enumerate(out) if b["when"] < when), len(out))   # by its date among the others
        out.insert(at, {"id": "yours:" + path.name, "when": when, "why": None, "yours": True, "files": len(files),
                        "size": sum(f[1] for f in files)})
    return out


def last(settings: Settings, profile: Path) -> dict | None:
    """{"when", "why"} of the newest automatic backup of `profile`, for /api/state."""
    ours = _ours(settings, profile)
    return {"when": _when(ours[0][2]), "why": ours[0][2].get("why")} if ours else None


# --- making one --------------------------------------------------------------------------------------------------------
def _megabytes(size: int) -> str:
    return f"{max(1, round(size / 1e6)):,} MB" if size else "0 MB"


def _room(where: Path, need: int) -> None:
    free = shutil.disk_usage(where).free
    if free < need + SPARE:
        raise BackupError(f"the drive {where.anchor or where} has {_megabytes(free)} free and it needs "
                          f"{_megabytes(need + SPARE)}.")


def make(settings: Settings, profile: Path, why: str, log: Log) -> Path | None:
    """Back up `profile`; None when it has nothing to back up, or nothing changed since its last automatic backup.
    BackupError (the end of a sentence that begins with "Your saves ... : ") when that cannot be done."""
    profile = Path(profile)
    try:
        if not profile.is_dir() or not scan(profile):
            return None
        with _Lock(settings):
            made = _make(settings, profile, why, log)
            if made:
                _prune(settings, profile, log, keep=(made,))
        return made
    except OSError as err:
        raise BackupError(f"{' '.join(str(err).split())}.") from err


def _make(settings: Settings, profile: Path, why: str, log: Log, sync: bool = False) -> Path | None:
    """make() under the lock, without deleting older ones. `sync`: every file is on the disk when it returns; PLAY does
    not wait for that."""
    if _in_use(profile):
        raise BackupError("a game is using them.")
    _clear(settings, log)
    files, ours = scan(profile), _ours(settings, profile)
    if not files or ours and ours[0][2]["files"] == files and _whole(ours[0][1], ours[0][2]):
        return None
    root = folder(settings)
    size = sum(f[1] for f in files)
    _room(root, size)
    base = root / f"{profile.name}-auto-{datetime.now():%Y%m%d-%H%M%S}"
    target, n = base, 1
    while target.exists() or Path(f"{target}{PARTIAL}").exists():
        n += 1
        target = Path(f"{base}-{n}")
    partial = Path(f"{target}{PARTIAL}")
    began = time.monotonic()
    doc = {"kind": "auto", "profile": _key(settings, profile), "number": ours[0][0] + 1 if ours else 1,
           "when": time.time(), "why": why, "files": files}
    partial.mkdir()
    try:
        _write(partial / MARK, doc)
        for rel, _size, _time in files:
            _copy(profile / rel, partial / rel, sync=sync)
        if scan(profile) != files:
            raise BackupError("they changed while they were copied.")
        if not _whole(partial, doc) or _mark(partial) != doc:
            raise BackupError("the copy did not come out whole.")
        _rename(partial, target)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)   # made here, a moment ago
        raise
    log(f"Backed up the saves in {profile} to {target} ({len(files)} files, {_megabytes(size)}, "
        f"{time.monotonic() - began:.1f} s): {why}.")
    return target


def before_change(settings: Settings, all_mods: list, why: str, log: Log) -> None:
    """Before the game itself is changed (Fastball, the build, the offline extras): every profile it is played with, the
    normal one, each mod's own and the player's choice in SETTINGS. BackupError when one could not be made."""
    if not settings.auto_save_backups:
        return
    finish(settings, log)   # a profile that a cut restore left without its folder would count as one with no saves
    game = Path(settings.game)
    found = [game / "profile", *(game / f"profile-{m.id}" for m in all_mods if m.profile == "own")]
    if settings.profile_override is not None:
        found.append(Path(settings.profile_override))
    for profile in {_key(settings, p): p for p in found}.values():
        make(settings, profile, why, log)


def before_play(settings: Settings, all_mods: list, selected, profile: Path, log: Log,
                tell: Callable[[], None] = lambda: None) -> tuple[str, Callable]:
    """PLAY, before any file changes: a backup when the mods that are on, or their versions, are not the ones this
    profile was last played with. (a line for the player when that failed, else ""; what to call when the game is
    started: from then on these mods count as met). `tell()` is called before a backup is made. Never raises: PLAY goes
    on."""
    nothing = lambda: None  # noqa: E731
    if not settings.auto_save_backups:
        return "", nothing
    try:
        path, key = Path(settings.state) / MET, _key(settings, profile)
        now = sorted(f"{m.id} {m.version or ''}".strip() for m in all_mods if m.id in selected)

        def known() -> dict:
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return {}
            return doc if isinstance(doc, dict) else {}
        if known().get(key) == now:
            return "", nothing
        tell()
        make(settings, profile, "before the game was started with other mods", log)

        def started() -> None:
            try:
                _write(path, {**known(), key: now})
            except OSError as err:
                log(f"Could not note the mods the saves were played with ({err}).")
        return "", started
    except Exception as err:  # noqa: BLE001 - a backup never stops the game from starting
        text = str(err) if isinstance(err, BackupError) else f"{type(err).__name__}: {err}."
        line = f"Your saves were not backed up this time: {text}"
        log(line)
        return line, nothing


# --- putting one back --------------------------------------------------------------------------------------------------
def _find(settings: Settings, profile: Path, backup_id) -> Path:
    """The folder of a backup listing() gave; BackupError for any other id and for a backup that lacks a file."""
    kind, _, name = backup_id.partition(":") if isinstance(backup_id, str) else ("", "", "")
    if kind == "auto":
        for _when, path, doc in _ours(settings, profile):
            if path.name == name:
                if not _whole(path, doc):
                    raise BackupError("That backup is not whole any more, so it was not put back.")
                return path
    if kind == "yours":
        for path in _yours(profile):
            if path.name == name:
                return path
    raise BackupError("That backup is not there any more.")


def restore(settings: Settings, profile: Path, backup_id, log: Log) -> str:
    """Put a backup back as the profile's saves; the line for the player. The present saves are backed up first, whatever
    SETTINGS says. BackupError, with the saves as they were (or with finish() left to do), when it cannot be done. The
    caller made sure that no game runs."""
    try:
        with _Lock(settings):
            _finish(settings, log)
            backup = _restore(settings, Path(profile), backup_id, log)
    except OSError as err:
        raise BackupError(f"The backup was not put back, because a file or folder of your saves cannot be changed "
                          f"({' '.join(str(err).split())}); close what is using it, then try again.") from err
    log(f"Put the saves of {backup} back into {profile}.")
    return "The backup is back in place; the saves you had before it are in a backup of their own."


def _restore(settings: Settings, named: Path, backup_id, log: Log) -> Path:
    backup = _find(settings, named, backup_id)
    profile = Path(os.path.realpath(named))   # a profile folder that is a link: the folder it leads to is replaced
    staged, aside = _beside(profile)
    note = folder(settings) / NOTE
    files = scan(backup)
    if not files:
        raise BackupError("That backup holds no saves.")
    for path in (staged, aside):
        if path.exists():
            raise BackupError(f"The folder {path} is in the way; move it somewhere else, then try again.")
    there, kept, keep = profile.is_dir(), [], [backup]
    if there:
        linked = next((p for p in profile.rglob("*") if _is_link(p)), None)
        if linked is not None:   # the restored folder would no longer lead where the player's link does
            raise BackupError(f"{linked} is a link to another folder, so this backup has to be copied back by hand.")
        try:
            made = _make(settings, named, "before a backup was put back", log, sync=True)
        except (BackupError, OSError) as err:
            raise BackupError(f"Nothing was put back, because your present saves could not be backed up: {err}") from err
        # the one that holds the present saves: this one, or the newest when nothing changed since
        keep += [made] if made else [path for _number, path, _doc in _ours(settings, named)[:1]]
        kept = [rel for rel, _e in _walk(profile) if leave_out(rel) and not _DROP.fullmatch(rel)]
    try:
        _room(profile.parent, sum(f[1] for f in files))
    except BackupError as err:
        raise BackupError(f"Nothing was put back: {err}") from None
    doc = {"profile": str(profile), "there": there, "phase": "copying"}
    _write(note, doc)
    try:
        staged.mkdir(parents=True)
        _write(staged / MARK, {"kind": "restored"})
        for rel, _size, _time in files:
            _copy(backup / rel, staged / rel)
        for rel in kept:
            _link(profile / rel, staged / rel)
        if [f[:2] for f in scan(staged)] != [f[:2] for f in files]:
            raise BackupError("The copy of the backup did not come out whole, so your saves were left as they were.")
        _write(note, {**doc, "phase": "ready"})
        if there:
            _rename(profile, aside)
        try:
            _rename(staged, profile)
        except OSError:
            if there:
                _rename(aside, profile)
            raise
    except (OSError, BackupError):
        if not aside.exists():   # the old saves are in their place, so nothing of this is needed; else finish() does it
            _write(note, doc)
            _settle(settings, log)
        raise
    _settle(settings, log)
    _prune(settings, named, log, keep={p for p in keep if p.parent == folder(settings)})
    return backup


def _beside(profile: Path) -> tuple[Path, Path]:
    return Path(f"{profile}{STAGED}"), Path(f"{profile}{ASIDE}")


def _restored(path: Path) -> bool:
    """Whether a folder is one that _restore made: it carries that marker until all is done."""
    try:
        return json.loads((path / MARK).read_text(encoding="utf-8")) == {"kind": "restored"}
    except (OSError, ValueError):
        return False


def finish(settings: Settings, log: Log, playing: Path | None = None) -> None:
    """End a restore that was cut short: the old saves are whole, or the new ones are. BackupError when a profile folder is
    missing and cannot be put in its place now: nothing may play on it then. `playing`: only that profile counts; the
    one of a drive that is not connected waits."""
    if not (folder(settings) / NOTE).exists():
        return
    try:
        with _Lock(settings):
            _finish(settings, log)
    except BackupError as err:
        if playing is None or not Path(playing).is_dir():
            raise
        log(str(err))
    except OSError as err:   # the lock or a folder that something else holds: never a reason not to start
        raise BackupError(f"A restore of your saves is not finished ({err}); close what may hold {folder(settings)}, then "
                          "start the manager again.") from err


def _finish(settings: Settings, log: Log) -> None:
    if not (folder(settings) / NOTE).exists():
        return
    try:
        _settle(settings, log)
    except OSError as err:
        raise BackupError(f"Putting back a backup of your saves is not finished ({' '.join(str(err).split())}); close "
                          "what is using the profile folder, then try again.") from err


def _settle(settings: Settings, log: Log) -> None:
    note = folder(settings) / NOTE
    try:
        doc = json.loads(note.read_text(encoding="utf-8"))
        profile, phase, there = Path(doc["profile"]), doc["phase"], doc["there"]
        known = phase in ("copying", "ready") and profile.is_absolute()
    except (ValueError, TypeError, KeyError):
        known = False
    if known:
        found, ready, there = [profile], phase == "ready", there is not False
    else:
        log(f"{note} is damaged; looking for what a restore left beside the profiles.")
        found, ready, there = _profiles(settings), False, True
    done = [_settle_one(profile, ready, known, log) for profile in found]
    lost = [p for p in found if not p.is_dir()]
    if known and not there and lost and profile.parent.is_dir():
        lost = []   # there was no profile before that restore either
    if lost or not found:
        raise BackupError(f"Putting back a backup of your saves is not finished, and the folder {lost[0] if lost else 'profile'} "
                          f"is not there: connect its drive, then try again. If you deleted that folder yourself, delete {note}.")
    if all(done):
        note.unlink(missing_ok=True)


def _profiles(settings: Settings) -> list[Path]:
    """Every profile a damaged note may be about: those in the game folder, whole or set aside, and the player's choice."""
    out = [Path(settings.profile_override)] if settings.profile_override is not None else []
    for path in Path(settings.game).glob("profile*"):
        name = path.name
        for ending in (STAGED, ASIDE):
            name = name.removesuffix(ending)
        if path.is_dir() and not re.search(r"-backup-\d{8}-\d{6}", name):
            out.append(path.with_name(name))
    return list(dict.fromkeys(Path(os.path.realpath(p)) for p in out))


def _settle_one(profile: Path, ready: bool, noted: bool, log: Log) -> bool:
    """Put `profile` in its place and delete what the restore left; whether nothing is left to do. `ready`: the new
    folder is whole; `noted`: the note names this profile, so the folders beside it are the restore's, marker or not."""
    staged, aside = _beside(profile)
    new, old = staged.is_dir() and (noted or _restored(staged)), aside.is_dir()
    if ready and new and (old or not profile.exists()):
        _out_of_the_way(profile, log)
        _rename(staged, profile)
        log(f"Finished putting a backup back into {profile}.")
    elif old and not _restored(profile):   # the new one is not in its place, nor known to be whole
        if ready or not profile.exists():
            _out_of_the_way(profile, log)
            _rename(aside, profile)
        else:
            log(f"{aside} holds older saves of {profile}; it was left as it is.")
            old = False
    if not profile.is_dir():   # there was none before, and the new one is not whole; or its drive is away
        if new:
            _remove(staged)
        return True
    try:
        if new and staged.is_dir():
            _remove(staged)
        if old and aside.is_dir():
            _remove(aside)
        if _restored(profile):
            _unlink(profile / MARK)
    except OSError as err:   # the saves are settled; the rest is deleted another time
        log(f"Could not delete what is left beside {profile} ({err}); it is deleted later.")
        return False
    return True


def _out_of_the_way(profile: Path, log: Log) -> None:
    """A game that was started without the manager began a new profile here: it becomes a backup of the player's."""
    if profile.exists():
        base, n = f"{profile}-backup-{datetime.now():%Y%m%d-%H%M%S}", 1
        while Path(base if n == 1 else f"{base}-{n}").exists():
            n += 1
        kept = Path(base if n == 1 else f"{base}-{n}")
        _rename(profile, kept)
        log(f"The game had begun new saves in {profile}; they are in {kept}.")
