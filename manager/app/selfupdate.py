"""UPDATE THE MANAGER: get a newer release of the manager and put it in place of this one.

download() fetches the new release's ShowModManager zip from its GitHub release, checked against the sha256
and size its index.json lists in its "manager" entry (a release without one is refused: it is updated by hand),
unpacks it with the release downloads' member checks
into <manager>/.update-new and records it as ready. start_updater() copies app/updater.py and the bundled
Python into state/updater and starts it there; the manager then quits, and updater.py swaps the files and
starts the manager again (see its docstring). A developer copy (no release.json, a Fastball source clone in
Settings, or a git checkout) never updates itself."""
import dataclasses
import json
import os
import shutil
import subprocess
from pathlib import Path

from . import config, releases, updater
from .config import Settings

READY = "manager-update-ready.json"  # in state: {"release"} once .update-new holds a checked release
UPDATER_DIR = "updater"              # in state: the updater's own copy of the script and the Python
UPDATER_PID = "updater.pid"          # in UPDATER_DIR: the updater's process id, so a start never tidies under it
PART = ".update-new.part"
MANAGER_ZIP = "ShowModManager-{tag}.zip"
UNDO_FAILED = "The last update could not be undone by itself"
STILL_UPDATING = ("The manager's update is still being put in place; wait a minute, then close the manager and "
                  "start it again.")
NO_CHECKED_ZIP = "This release has no checked manager download; use OPEN DOWNLOAD PAGE to update by hand."


def can_update(settings: Settings, manager: Path | None = None) -> str | None:
    """Why this manager cannot update itself, or None when it can."""
    manager = Path(manager or config.MANAGER)
    if (Path(settings.state) / updater.JOURNAL).exists():   # a roll back still needs .update-new: never replace it
        if _updater_running(Path(settings.state)):
            return STILL_UPDATING
        return f"{UNDO_FAILED}; your old files are in {manager / updater.OLD}."
    try:
        info = releases.release_info(manager)
    except releases.ReleaseError as err:
        return str(err)
    if info is None or config.mode(settings) == "dev" or (manager / ".git").exists():
        return "This is a developer copy of the manager, so it never updates itself."
    if not (manager / "python" / "pythonw.exe").is_file():
        return ("This manager has no Python of its own, so it cannot update itself; download the new release "
                "from its page instead.")
    return None


def download(settings: Settings, newer: dict, log, manager: Path | None = None, progress=None) -> str:
    """Download and unpack release `newer["release"]` of the manager next to it; the status line when done.
    ReleaseError (nothing kept) on any failure. progress(text, done, total) follows it, in bytes; what it raises
    ends it, with nothing kept."""
    manager = Path(manager or config.MANAGER)
    why = can_update(settings, manager)
    if why:
        raise releases.ReleaseError(why)
    info = releases.release_info(manager)
    tag = newer.get("release") if isinstance(newer, dict) else None
    if not (isinstance(tag, str) and releases._TAG.match(tag)):
        raise releases.ReleaseError("There is no newer release to update to.")
    target = dict(info, tag=tag)
    src = releases.GITHUB.format(repo=info["repo"], tag=tag)
    log(f"Getting the list of release {tag} ...")
    index = releases.fetch_index(dataclasses.replace(settings, release_source=""), target, setup=False)
    if index["release"] != tag:
        raise releases.ReleaseError(f"The list of release {tag} names release {index['release']}; try again later.")
    name = MANAGER_ZIP.format(tag=tag)
    entry = index.get("manager")
    if releases._file_entry_problem(entry) is not None or entry["file"] != name:
        raise releases.ReleaseError(NO_CHECKED_ZIP)
    state = Path(settings.state)
    work = state / f"{releases.DOWNLOADS}manager"
    part = manager / PART
    for leftover in (work, part):
        if leftover.exists():
            shutil.rmtree(leftover, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        zip_path = work / name
        tell = progress or (lambda *_args: None)
        releases._fetch(src, name, zip_path, entry["sha256"], entry["size"], log,
                        lambda done, total: tell(f"Downloading release {tag} of the manager", done, total))
        log(f"Unpacking {name} ...")
        tell(f"Unpacking release {tag} of the manager", None, None)
        releases._unpack(zip_path, part, name)
        try:
            updater.check_new(part)
        except updater.UpdateError as err:
            raise releases.ReleaseError(f"{name} is not a release of the manager ({err}).") from None
        got = releases.release_info(part)
        if got is None or got["tag"] != tag or got["repo"] != info["repo"]:
            raise releases.ReleaseError(f"{name} holds another release than {tag}; try again later.")
        ready_dir = manager / updater.NEW
        if ready_dir.exists():
            shutil.rmtree(ready_dir)
        os.replace(part, ready_dir)
        config.write_json_atomic(state / READY, {"release": tag})
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return f"Release {tag} of the manager is ready: press RESTART TO UPDATE."


def ready(settings: Settings, manager: Path | None = None) -> str | None:
    """The release waiting in .update-new to be put in place, or None."""
    manager = Path(manager or config.MANAGER)
    try:
        data = json.loads((Path(settings.state) / READY).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    tag = data.get("release") if isinstance(data, dict) else None
    if not isinstance(tag, str) or updater.release_of(manager / updater.NEW) != tag:
        return None
    return tag


def start_updater(settings: Settings, manager: Path | None = None, popen=subprocess.Popen) -> None:
    """Start updater.py from state/updater with a copy of the bundled Python; the caller then quits.
    ReleaseError when there is nothing ready or the copy cannot be made."""
    manager = Path(manager or config.MANAGER)
    if ready(settings, manager) is None:
        raise releases.ReleaseError("There is no downloaded release to put in place; press UPDATE THE MANAGER "
                                    "again.")
    state = Path(settings.state)
    folder = state / UPDATER_DIR
    try:
        if folder.exists():
            shutil.rmtree(folder)
        shutil.copytree(manager / "python", folder / "python")
        shutil.copy2(Path(updater.__file__), folder / "updater.py")
    except OSError as err:
        raise releases.ReleaseError(f"Could not get the update ready ({err}); free some disk space, then try "
                                    "again.") from None
    argv = [str(folder / "python" / "pythonw.exe"), str(folder / "updater.py"), "--manager", str(manager),
            "--new", str(manager / updater.NEW), "--state", str(state), "--pid", str(os.getpid())]
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = popen(argv, cwd=str(folder), creationflags=flags, close_fds=True)
    try:
        (folder / UPDATER_PID).write_text(str(int(proc.pid)), encoding="utf-8")
    except (OSError, TypeError, ValueError, AttributeError):
        pass
    (state / READY).unlink(missing_ok=True)


def _is_updater(pid: int, folder: Path) -> bool:
    """Whether process `pid` runs the updater's own Python copy (a PID Windows gave to another program since is not)."""
    path = updater.image(pid)
    if not path:
        return False
    wanted = {os.path.normcase(os.path.abspath(folder / "python" / name)) for name in ("pythonw.exe", "python.exe")}
    return os.path.normcase(os.path.abspath(path)) in wanted


def _updater_running(state: Path) -> int:
    """The process id of an updater that is still at work, or 0."""
    folder = state / UPDATER_DIR
    try:
        pid = int((folder / UPDATER_PID).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0
    return pid if pid and updater.alive(pid) and _is_updater(pid, folder) else 0


def recover(settings: Settings, log, manager: Path | None = None) -> str | None:
    """At start: put back an update that was cut short, tidy what an update left, and return what the last
    update said (once), or None. Nothing is touched while the updater still runs (STILL_UPDATING when it is moving
    files). When the roll back cannot
    finish (or its record cannot be read), .update-old and .update-new are kept, as the only copies of those
    files, and the answer says where the old ones are."""
    manager = Path(manager or config.MANAGER)
    state = Path(settings.state)
    pid = _updater_running(state)
    if pid:
        log(f"The updater (PID {pid}) is still running; its files are left for the next start.")
        return STILL_UPDATING if (state / updater.JOURNAL).exists() else None
    try:
        updater.roll_back(state, log)
    except OSError as err:
        log(f"Could not put the manager's files back after an update that was cut short ({err}).")
    if (state / updater.JOURNAL).exists():
        message = f"{UNDO_FAILED}; your old files are in {manager / updater.OLD}."
        log(message)
        shutil.rmtree(state / UPDATER_DIR, ignore_errors=True)
        return message
    for leftover in (manager / updater.OLD, manager / PART, state / UPDATER_DIR):
        if leftover.exists():
            shutil.rmtree(leftover, ignore_errors=True)
    if ready(settings, manager) is None and (manager / updater.NEW).exists():
        shutil.rmtree(manager / updater.NEW, ignore_errors=True)
    path = state / updater.RESULT
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    path.unlink(missing_ok=True)
    message = result.get("message") if isinstance(result, dict) else None
    return message if isinstance(message, str) else None
