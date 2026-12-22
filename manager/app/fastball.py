"""The Fastball step of UPDATE EVERYTHING: bring the Setup folder and the game to the Fastball the mods need.

get() downloads the setup a release's index names (releases.fastball_setup: one pinned version, never "the newest"),
checked against its size and sha256, into <setup>/.update, where Fastball's own updater keeps its downloads too.
swap() has the new release's own Python call its installer.update.apply, which moves the old files to
.update/old-<time>, puts the new ones in place and puts everything back on a failure; not that module's main, which
opens Fastball's window. rebuild() runs `python -m installer --dest <game>`, as that window does, and reads its JSON
events (installer/events.py). An existing game needs only --dest, so an update leaves the player's Packages, Diamond
Dynasty and equipment as they are; rebuild's `options` turn those on or off.

Each step can be run again. A swap that was cut short (the PC restarted) leaves an unpacked setup with parts missing,
which get() replaces with a whole one for the next swap; whole() tells such a setup from a finished one. The old files
stay in .update until a rebuild went well. A job calls begin() first, and stop() then counts until the next begin()."""
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Sequence

from . import launcher, procs, releases, toolkit, updater
from .config import Settings, write_json_atomic
from .progress import megabytes

UPDATE = ".update"              # in the setup folder (installer/layout.py UPDATE_DIR)
STAGE = ".new"                  # in it, while a download is unpacked
ZIP = "download.zip"            # in it, while it is downloaded
MARK = ".unpacked.json"         # in an unpacked setup, written last: {"sha256" of its zip, "files": {path: size}},
                                # without bytecode, which Python writes again; not that when _distrust() wrote it
OLD = re.compile(r"old-\d{8}-\d{6}\Z")   # what apply() names the folder of the replaced files
LEGACY = {"mlbts-setup.exe"}    # what older setups had and newer ones do not (installer/layout.py LEGACY_ENTRIES)
RECORDS = ("fastball-install.json", "mlbts-install.json")   # in an installed game; the second up to Fastball 0.1.5
OPTIONS = ("--equipment", "--no-equipment", "--packages", "--no-packages", "--diamond-dynasty",
           "--no-diamond-dynasty")   # the only installer flags rebuild() passes on (installer/cli.py)
NEEDED = (*toolkit.NEEDED, "Fastball.exe", "installer/__main__.py", "installer/update.py")
GB = 1 << 30                    # as Fastball's setup and Windows count
SETUP_ROOM = 1 * GB             # on the setup's drive beside twice the download: the unpacked setup and its Python twice
BUILD_ROOM = 2 * GB             # on the setup's drive: Fastball's setup refuses to build with less (<setup>/temp)
GAME_ROOM = 3 * GB              # on the game's drive; on one drive it covers BUILD_ROOM too
REMOVE_TRIES, REMOVE_WAIT = 20, 0.25   # seconds between the tries of _remove
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BELOW_NORMAL = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
PLAIN_ERROR = "error: "         # APPLY's last line in its log when it failed
USAGE = 2                       # the installer's exit code for a flag it does not know: it did start
STOPPED = "The Fastball update was stopped; what is done so far is kept."

# Run by the new release's Python (its ._pth finds the installer package beside it) as: APPLY <new> <setup> <log file>.
# The log is a file, and a line that can't be written is dropped: apply() logs before it puts the old files back, so a
# log that fails (the manager closed, a full disk) must never raise in it.
APPLY = """import sys
from installer.update import apply
def log(text):
    try:
        with open(sys.argv[3], "a", encoding="utf-8", errors="replace") as f:
            f.write(str(text) + "\\n")
    except OSError:
        pass
try:
    apply(sys.argv[1], sys.argv[2], log)
except BaseException as err:
    log("error: " + (" ".join(str(err).split()) or type(err).__name__))
    sys.exit(1)
"""

Log = Callable[[str], None]
Progress = Callable[[str, int | None, int | None], None]   # (what is being done, done, total); None: no count
_lock = threading.Lock()
_current: procs.Job | None = None   # the installer rebuild() is running
_cancelled = False                  # stop() was called since the last begin()
_looked: dict = {}                  # _mark's arguments -> (_times then, its answer), for quick=True


class FastballError(Exception):
    """The Fastball step stopped; the text is shown to the player."""


class Stopped(FastballError):
    """stop() ended the installer."""


def _setup(settings: Settings) -> Path:
    if settings.setup is None:
        raise FastballError(toolkit.SETUP_UNSET)
    setup = Path(os.path.abspath(settings.setup))
    if (setup / ".git").exists():
        raise FastballError(f"The Setup folder {setup} is a copy of Fastball's source code, so it is not updated here.")
    return setup


def begin() -> None:
    """A new job starts: a stop() before now was for an earlier one."""
    global _cancelled
    with _lock:
        _cancelled = False


def _version(folder: Path) -> str:
    """The VERSION of a setup folder ("0.2.2+4bb5a02"), "" when it has none (a swap that was cut short)."""
    try:
        return (folder / "VERSION").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return ""


# --- may it start ------------------------------------------------------------------------------
def _inside(exe: str, folder: Path) -> bool:
    try:
        path, root = (Path(os.path.normcase(os.path.realpath(p))) for p in (exe, folder))
    except (OSError, ValueError):
        return False
    return path.is_relative_to(root)


def running(settings: Settings) -> str | None:
    """What the player has to close first, as a sentence: the game of the Game folder or of the manager's build (or
    one whose path is unknown, as PLAY judges it; test copies elsewhere do not count), Fastball's window, or a tool of
    the Setup folder. Fastball.exe itself ends at once: its window is <setup>/python/pythonw.exe. Only Fastball's own
    Pythons count: this manager, with a Python of its own, may sit in the setup folder too (config.setup_bases)."""
    own = (Path(settings.game) / "mlb.exe", Path(settings.build_out) / "mlb.exe")
    if any(not g["exe"] or any(launcher._same_file(g["exe"], exe) for exe in own) for g in procs.running_games()):
        return "MLB The Show 26 is running; close the game, then try again."
    if settings.setup is None:
        return None
    setup, tool = Path(settings.setup), None
    for program in procs.running_programs({"fastball.exe", "pythonw.exe", "python.exe"}):
        name, exe = program["name"], program["exe"]
        where = [setup] if name == "fastball.exe" else [setup / "python", setup / UPDATE]
        if not (any(_inside(exe, folder) for folder in where) if exe else name == "fastball.exe"):
            continue
        if name != "python.exe":
            return "Fastball is open; close Fastball's window, then try again."
        tool = exe
    if tool:
        return f"A program in the Setup folder is still working ({tool}); wait until it is done, then try again."
    return None


def _drive(path: Path) -> tuple[str, int]:
    """(the drive `path` is on, its free bytes), also for a folder that is not made yet."""
    path = Path(os.path.abspath(path))
    while not path.exists() and path != path.parent:
        path = path.parent
    return path.drive or str(path), shutil.disk_usage(path).free


def gigabytes(size: int, up: bool = False) -> float:
    """With one decimal: what is needed rounded up and what is free down, so the two never look the same."""
    return (-(-size * 10 // GB) if up else size * 10 // GB) / 10


def room(settings: Settings, entry: dict, quick: bool = False, copies: int = 0) -> str | None:
    """What is missing to update Fastball to `entry`, as a sentence naming the drive and the amount; None when there
    is room on the setup's drive and the game's. What is already downloaded or in place is not asked for again.
    `quick` as in whole(). `copies`: bytes that are copied on the game's drive first (extras.copies_ahead)."""
    if settings.setup is None:
        return toolkit.SETUP_UNSET
    try:
        setup, game = _drive(Path(settings.setup)), _drive(Path(settings.game))
    except OSError as err:
        return f"Cannot tell how much room there is for the Fastball update ({err}); check the folders in SETTINGS."
    unpacked = _mark(_download(settings, entry["version"]), quick=quick)
    if whole(settings, entry["version"], quick):
        download = 0
    elif unpacked and unpacked.get("sha256") == entry["sha256"]:   # its Python is copied, the rest is moved
        download = sum(size for rel, size in unpacked["files"].items() if rel.startswith("python/"))
    else:
        download = SETUP_ROOM + 2 * entry["size"]
    if setup[0].casefold() == game[0].casefold():
        needs = [(*setup, download + GAME_ROOM + copies)]
    else:
        needs = [(*setup, download + BUILD_ROOM), (*game, GAME_ROOM + copies)]
    for drive, free, need in needs:
        if free < need:
            return (f"Updating Fastball needs {gigabytes(need, up=True)} GB free on drive {drive}, and it has "
                    f"{gigabytes(free)} GB; free some space there, then try again.")
    return None


# --- the download ------------------------------------------------------------------------------
def _bytecode(rel: str) -> bool:
    """A file Python writes again by itself, with another size: on the first import after a release is unpacked, say."""
    return rel.endswith(".pyc") or "__pycache__" in rel.split("/")


def _files(folder: Path) -> dict:
    """{relative path: size} of every file under `folder` but Python's bytecode."""
    files = ((path.relative_to(folder).as_posix(), path) for path in folder.rglob("*"))
    return {rel: path.stat().st_size for rel, path in files if not _bytecode(rel) and path.is_file()}


def _missing(folder: Path, files: dict) -> str | None:
    """The first of `files` that is not in `folder` with its size, or None. Bytecode does not count."""
    for rel, size in files.items():
        if _bytecode(rel):
            continue
        try:
            if (folder / rel).stat().st_size == size:
                continue
        except OSError:
            pass
        return rel
    return None


def _times(*paths: Path) -> list:
    out = []
    for path in paths:
        try:
            found = path.stat()
            out.append((found.st_mtime_ns, found.st_size))
        except OSError:
            out.append(None)
    return out


def _mark(folder: Path, inside: Path | None = None, quick: bool = False) -> dict | None:
    """An unpacked setup's MARK when all its files are there (in `inside` when given), else None. That looks at some
    6,000 files, which takes over half a second; `quick` gives the last answer again while the MARK and the VERSION
    beside the files are as they were then."""
    key, times = (folder, inside), _times(folder / MARK, (inside or folder) / "VERSION")
    last = _looked.get(key) if quick else None
    if last is not None and last[0] == times:
        return last[1]
    try:
        mark = json.loads((folder / MARK).read_text(encoding="utf-8"))
        mark = mark if mark["files"] and _missing(inside or folder, mark["files"]) is None else None
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        mark = None
    _looked[key] = (times, mark)
    return mark


def _download(settings: Settings, version: str) -> Path:
    """Where get() unpacks the setup of `version` ("0.2.2", or with its "+4bb5a02")."""
    return Path(os.path.abspath(settings.setup)) / UPDATE / f"Fastball-{version.split('+')[0]}"


def whole(settings: Settings, version: str, quick: bool = False) -> bool:
    """Whether the Setup folder is a complete Fastball `version` ("0.2.2+4bb5a02", or "0.2.2" for any build of it).
    Its VERSION alone does not tell: a swap that was cut short may leave it with other parts missing. The list of the
    release's files stays in .update until the game is rebuilt (swap() moves only the files) and is checked when
    there; after that the parts the build needs must be there. `quick` (for the page, which asks every few seconds)
    takes the last full look at that list while nothing was swapped since; a job never uses it."""
    if settings.setup is None:
        return False
    setup = Path(settings.setup)
    have = _version(setup)
    if (have if "+" in version else have.split("+")[0]) != version:
        return False
    if any(not (setup / rel).exists() for rel in NEEDED):
        return False
    new = _download(settings, version)
    return not (new / MARK).is_file() or _mark(new, setup, quick) is not None


def _distrust(settings: Settings, log: Log) -> None:
    """The setup's installer did not even start. With no list of the release's files to check the setup against, it may
    be damaged: whole() is False from now on, and the next get() downloads it again. Ends with that, or with a good
    rebuild (_tidy). A setup that is as its checked download was stays trusted: something on this PC is in the way (an
    antivirus, a locked file), and another download would be the same."""
    setup = _setup(settings)
    folder = _download(settings, _version(setup))
    if _mark(folder, setup) is not None:
        log("Fastball's setup did not start, though all its files are in place.")
        return
    try:
        folder.mkdir(parents=True, exist_ok=True)
        write_json_atomic(folder / MARK, {"damaged": True})
        log("Fastball's setup did not start; updating again downloads it again.")
    except OSError as err:
        log(f"Could not note in {folder} that Fastball's setup did not start ({err}).")


def _remove(path: Path) -> None:
    """Delete a file or a folder (none there is fine), again for a few seconds while Windows or a virus scanner still
    holds a file in it: a program that has just ended, say."""
    for attempt in range(REMOVE_TRIES):
        try:
            if path.is_dir():
                releases._rmtree(path)
            else:
                path.unlink(missing_ok=True)
            return
        except PermissionError:
            if attempt == REMOVE_TRIES - 1:
                raise
            time.sleep(REMOVE_WAIT)


def _remove_empty(folder: Path) -> None:
    try:
        folder.rmdir()
    except OSError:
        pass   # not there, or it holds something


def get(settings: Settings, entry: dict, log: Log, progress: Progress | None = None) -> Path:
    """The setup `entry` names (releases.fastball_setup), downloaded, checked and unpacked: <setup>/.update/
    Fastball-<version>. A complete one is used again; an incomplete one is replaced once the new download is checked.
    On a failure nothing new stays and the setup is untouched; also when `progress`, which follows the download in
    bytes, raises to stop it."""
    update = _setup(settings) / UPDATE
    folder, name = _download(settings, entry["version"]), entry["file"]
    tell = progress or (lambda *_args: None)
    mark = _mark(folder)
    if mark and mark.get("sha256") == entry["sha256"]:
        log(f"Fastball {entry['version']} is already downloaded ({folder}).")
        return folder
    stage, zip_path = update / STAGE, update / ZIP
    try:
        try:
            update.mkdir(parents=True, exist_ok=True)
            _remove(stage)
            releases._fetch(entry["url"].rsplit("/", 1)[0], name, zip_path, entry["sha256"], entry["size"], log,
                            lambda done, total: tell(f"Downloading Fastball {entry['version']}", done, total))
            log(f"Unpacking {name}")
            tell(f"Unpacking Fastball {entry['version']}", None, None)
            releases._unpack(zip_path, stage, name)
            tops = list(stage.iterdir())
            new = tops[0] if len(tops) == 1 and tops[0].is_dir() else stage   # the zip holds one Fastball-<version>/
            lacks = next((rel for rel in NEEDED if not (new / rel).exists()), None)
            if lacks or _version(new).split("+")[0] != entry["version"]:
                raise FastballError(f"{name} is not the setup of Fastball {entry['version']} ("
                                    + (f"it has no {lacks}" if lacks else f"it is {_version(new)}") + ").")
            write_json_atomic(new / MARK, {"sha256": entry["sha256"], "files": _files(new)})
            _remove(folder)
            updater._move(new, folder)
        finally:
            for leftover in (stage, zip_path):
                try:
                    _remove(leftover)
                except OSError as err:
                    log(f"Could not delete {leftover} ({err}).")
            _remove_empty(update)
    except releases.ReleaseError as err:
        raise FastballError(str(err)) from None
    except OSError as err:
        raise FastballError(f"Could not get Fastball {entry['version']} ready in {update} ({err}); free some disk "
                            "space or close anything using that folder, then try again.") from None
    return folder


# --- the swap ----------------------------------------------------------------------------------
def _old_folders(update: Path) -> list[Path]:
    try:
        return sorted(p for p in update.iterdir() if OLD.match(p.name) and p.is_dir() and not p.is_junction()
                      and not p.is_symlink())
    except OSError:
        return []


def _only_copies(setup: Path, folder: Path) -> list[str]:
    """The names in one of _old_folders or an unpacked setup that the Setup folder does not have: that folder may
    hold the only copy of them."""
    return sorted(p.name for p in folder.iterdir()
                  if p.name != MARK and p.name.casefold() not in LEGACY and not (setup / p.name).exists())


def _lacks(setup: Path) -> set:
    return {rel for rel in NEEDED if not (setup / rel).exists()}


def _after_failure(setup: Path, said: str, lacked: set) -> str:
    """What to tell the player when apply() failed: apply() puts everything back, but a file in use can stop that, in
    this swap or in an earlier one, and then the old-<time> folder still holds what did not go back. `lacked` is _lacks
    before the swap: an old setup never had some of it (Fastball.exe up to 0.1.5)."""
    for folder in _old_folders(setup / UPDATE):
        _remove_empty(folder)   # everything went back out of it
    left = _old_folders(setup / UPDATE)
    alone = [folder for folder in left if _only_copies(setup, folder)]
    if alone:
        return (f"Fastball could not be updated ({said}), and some of its files are now only in "
                f"{' and '.join(map(str, alone))}; try again to finish the update.")
    if left:
        return (f"Fastball could not be updated ({said}), and {setup} may now hold a mix of old and new files (the "
                f"replaced ones are in {' and '.join(map(str, left))}); try again to finish the update.")
    if not _version(setup) or _lacks(setup) - lacked:
        return f"Fastball could not be updated ({said}), and {setup} is not complete; try again to finish the update."
    return (f"Fastball could not be updated ({said}); the old version is still in place. Close anything using "
            f"{setup}, then try again.")


def swap(settings: Settings, new: Path, log: Log) -> None:
    """Put the setup get() returned in place of the one in the Setup folder. FastballError when it could not be: the
    old one is back in place then, or the message says where its files are. stop() does not cut it short (it takes
    seconds, and half a setup would be left), and it goes on when the manager closes."""
    setup, new = _setup(settings), Path(new)
    mark = _mark(new)
    if mark is None:
        raise FastballError(f"The downloaded Fastball in {new} is not complete; try again to download it once more.")
    why = running(settings)
    if why:
        raise FastballError(why)
    have, want = _version(setup), _version(new)
    mine, theirs = toolkit._version(have), toolkit._version(want)
    if mine and theirs and mine > theirs:
        raise FastballError(f"The Setup folder has Fastball {have}, which is newer than {want}, so it was not changed.")
    path = setup / "logs" / time.strftime("update-%Y%m%d-%H%M%S.log")   # where Fastball's own updater logs
    lacked = _lacks(setup)
    log(f"Putting Fastball {want} in place of {have or 'an unfinished update'} in {setup}")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        code = subprocess.run([str(new / "python" / "python.exe"), "-I", "-c", APPLY, str(new), str(setup), str(path)],
                              cwd=str(new), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, creationflags=FLAGS).returncode
    except OSError as err:
        raise FastballError(_after_failure(setup, f"it could not be started: {err}", lacked)) from None
    finally:
        _looked.clear()   # files were moved
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    for line in lines:
        log(line)
    if code == 0:
        lost = _missing(setup, mark["files"])
        if lost is None:
            log(f"Fastball {want} is in place.")
            return
        raise FastballError(f"The Fastball update is not complete ({setup / lost} is missing); try again.")
    said = lines[-1].removeprefix(PLAIN_ERROR) if lines and lines[-1].startswith(PLAIN_ERROR) else f"exit code {code}"
    raise FastballError(_after_failure(setup, said, lacked))


# --- the rebuild -------------------------------------------------------------------------------
def _amount(value) -> int | float | None:
    return value if type(value) in (int, float) else None


def _event(line: str) -> dict | None:
    try:
        event = json.loads(line)
    except ValueError:
        return None
    return event if isinstance(event, dict) and isinstance(event.get("type"), str) else None


def _follow(lines, log: Log, progress: Progress, on_start) -> tuple[bool, str | None, str | None, list[str]]:
    """Read the installer's output to its end: (its last "end" said ok, the last error's text, the last line that is
    not an event, every warning's text); on_start(the log it names, or None) at its "start". It waits however long a
    line takes: Diamond Dynasty's downloads run for half an hour and can be silent for minutes; stop() ends them."""
    titles, ok, error, stray, warnings = {}, False, None, None, []
    for line in lines:
        line = line.rstrip("\r\n")
        event = _event(line)
        if event is None:
            if line.strip():
                stray = line.strip()
                log(line)
            continue
        kind, text = event["type"], event.get("text")
        text = text if isinstance(text, str) and text.strip() else None
        if kind == "start":
            steps = event.get("steps")
            titles = {s["id"]: s["title"] for s in steps if isinstance(s, dict) and isinstance(s.get("id"), str)
                      and isinstance(s.get("title"), str)} if isinstance(steps, list) else {}
            log(f"Fastball's setup writes its log to {event.get('log')}")
            on_start(Path(event["log"]) if isinstance(event.get("log"), str) and event["log"] else None)
        elif kind == "step":
            title = titles.get(str(event.get("step")), str(event.get("step")))
            log(f"{title}: {event.get('state')}")
            if event.get("state") == "started":
                progress(title, None, None)
        elif kind == "progress" and text:
            done, total = _amount(event.get("done")), _amount(event.get("total"))
            if done is None or not total:
                done = total = None
            progress(*(megabytes(text, done, total) if event.get("unit") == "bytes" else (text, done, total)))
        elif kind == "warning" and text:
            warnings.append(text.strip())
            log(f"Warning: {text}")
        elif kind == "error" and text:
            error = text.strip()
            log(f"Error: {error}")
        elif kind == "end":
            ok = event.get("result") == "ok"
    return ok, error, stray, warnings


def _failure(error: str | None, stray: str | None, code: int, path: Path | None, setup: Path) -> str:
    """One sentence for a run that did not end well. A tool's failure is its name and exit code with its last lines
    under it (installer/steps.py): those are in the log, so the message says where that is instead."""
    where = f"its log is in {setup / 'logs'}" if path is None else f"the details are in {path}"
    if error is None:
        return f"Fastball's setup did not finish (exit code {code}" + (f": {stray}" if stray else "") + f"); {where}."
    first, *more = error.splitlines()
    return f"{first.rstrip(' :.')}; {where}." if more else error


def rebuild(settings: Settings, log: Log, progress: Progress, options: Sequence[str] = (),
            on_log: Callable[[Path], None] | None = None) -> list[str]:
    """Run the setup's installer on the Game folder: it builds the game again for this Fastball and skips what is
    already done. progress(text, done, total) follows it; done and total are None when the amount is not known.
    `options` (only OPTIONS, else ValueError) turn Fastball's optional parts on or off; an update passes none. The
    answer is the installer's warnings: what went wrong in a run that ended well, such as a card download that failed.
    on_log(path) names the installer's log file as soon as it is known; the counts of Diamond Dynasty's downloads are
    only in there. FastballError with the installer's own error unless it ended well and the setup and the game are
    the same Fastball after it; Stopped when stop() ended it, or was called since begin() and before it started.
    After a good one the update's leftovers are deleted; after one that did not even start, the next get() may
    download the setup again (_distrust)."""
    global _current
    options = list(options)
    unknown = [flag for flag in options if flag not in OPTIONS]
    if unknown:
        raise ValueError(f"not an option of Fastball's setup that is passed on: {unknown[0]!r}")
    setup, game = _setup(settings), Path(os.path.abspath(settings.game))
    if not any((game / name).is_file() for name in RECORDS):
        raise FastballError(f"Fastball's setup did not install the game in {game}; choose the Game folder in "
                            "SETTINGS, or install the game with Fastball.exe first.")
    why = running(settings)
    if why:
        raise FastballError(why)
    argv = [str(setup / "python" / "python.exe"), "-I", "-X", "utf8", "-m", "installer", "--dest", str(game),
            *options]
    with _lock:
        if _current is not None:
            raise FastballError("Fastball's setup is already working on the game; wait for it to finish.")
        if _cancelled:   # under the lock: a stop() either comes before this or finds the installer in _current
            raise Stopped(STOPPED)
        job = None
        try:
            job = procs.Job()
            proc = job.popen(argv, cwd=str(setup), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                             creationflags=FLAGS | BELOW_NORMAL)
        except OSError as err:
            if job:
                job.close()
            _distrust(settings, log)
            raise FastballError(f"Could not start Fastball's setup ({argv[0]}: {err}); if your antivirus blocked it, "
                                "allow that file, then try again.") from None
        _current = job
    started, path = False, None

    def on_start(found: Path | None) -> None:
        nonlocal started, path
        started, path = True, found
        if on_log and found:
            on_log(found)
    try:
        ok, error, stray, warnings = _follow(proc.stdout, log, progress, on_start)
        code = proc.wait()
    finally:   # also when log or progress raised: the installer never goes on unseen
        with _lock:
            _current = None
            job.close()
        proc.wait()
        proc.stdout.close()
    if not (ok and code == 0):
        if job.ended:
            raise Stopped(STOPPED)
        if not started and code != USAGE:
            _distrust(settings, log)
        raise FastballError(_failure(error, stray, code, path, setup))
    try:
        toolkit.check_versions(settings, {"fastball": _version(setup)})
    except toolkit.ToolkitError as err:
        raise FastballError(str(err)) from None
    _tidy(setup, log)
    return warnings


def stop() -> None:
    """End the installer rebuild() started, with every tool it runs, or keep it from starting until the next begin().
    What it finished is recorded in the game folder, so the next run goes on from there."""
    global _cancelled
    with _lock:
        _cancelled = True
        if _current is not None:
            _current.end()


def _tidy(setup: Path, log: Log) -> None:
    """Delete what the update left in .update, as Fastball's window does at its next start: the replaced files and
    this version's unpacked download. A folder holding an item the Setup folder does not have stays whole: it may be
    the only copy. Anything else in .update is not ours. Best effort: the game is ready either way."""
    update = setup / UPDATE
    for folder in [*_old_folders(update), update / f"Fastball-{_version(setup).split('+')[0]}"]:
        try:
            if not folder.is_dir():
                continue
            only = _only_copies(setup, folder)
            if only:
                log(f"Kept {folder}: the Setup folder has no {', '.join(only)}.")
                continue
            _remove(folder)
        except OSError as err:
            log(f"Could not delete {folder} ({err}); Fastball deletes it when it is next opened.")
    _remove_empty(update)
