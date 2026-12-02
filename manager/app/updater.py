"""Put a new release of the manager in place: run on its own, after the manager has quit.

The manager (app/selfupdate.py) unpacks the new release into <manager>/.update-new, copies this file and its
bundled Python into state/updater, starts it there and quits. This script waits for the manager's process to
end, then swaps each top-level item of the new release in: the old item moves to <manager>/.update-old first.
The journal state/manager-update.json is written ahead: each move is recorded before it is made, so a failure (a
locked file) or a crash at any point is put back exactly (roll_back looks at where each item really is): what
came in goes back to .update-new and what went out comes back. While a journal is there no new swap starts. The player's own
folders (state, mods, builds, runtime) are never touched: a release that carries one of them is refused.
Last it starts the manager again (Show Mod Manager.exe, else the bundled pythonw -m app) and leaves a line for
it in state/manager-update-result.json.

Standard library only and no imports from the app package: it runs from a copy, beside nothing else."""
import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

NEW, OLD = ".update-new", ".update-old"
JOURNAL = "manager-update.json"         # in state, while items are being moved
RESULT = "manager-update-result.json"   # in state: what the next start of the manager says
KEEP = {"state", "mods", "builds", "runtime", ".git", "shared mods", "saved mods", NEW, OLD}  # never replaced (case-folded)
LAUNCHER = "Show Mod Manager.exe"
MOVE_TRIES = 60     # a file the old manager or a virus scanner still holds: try for MOVE_TRIES x MOVE_WAIT
MOVE_WAIT = 0.5
EXIT_WAIT = 120.0   # seconds the manager may take to quit


class UpdateError(Exception):
    """The update was not put in place; the message says why (everything is back as it was)."""


def note(state: Path, text: str) -> None:
    """A line in the manager's log."""
    try:
        logs = Path(state) / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        with open(logs / "manager.log", "a", encoding="utf-8") as f:
            f.write(f"[update {datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")
    except OSError:
        pass


def _write(path: Path, data) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _move(src: Path, dst: Path) -> None:
    for attempt in range(MOVE_TRIES):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == MOVE_TRIES - 1:
                raise
            time.sleep(MOVE_WAIT)


def _writable(func, path, _exc) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _rmtree(path: Path) -> None:
    shutil.rmtree(path, onexc=_writable)


def release_of(folder: Path) -> str | None:
    try:
        data = json.loads((Path(folder) / "release.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    tag = data.get("tag") if isinstance(data, dict) else None
    return tag if isinstance(tag, str) else None


def check_new(new: Path) -> list[str]:
    """The top-level names of the unpacked release, after checking it is one: UpdateError otherwise."""
    new = Path(new)
    if not (new / "app" / "__main__.py").is_file() or release_of(new) is None:
        raise UpdateError(f"{new} does not hold a release of the manager.")
    names = sorted(p.name for p in new.iterdir())
    bad = [n for n in names if n.casefold() in KEEP]
    if bad:
        raise UpdateError(f"The new release carries {bad[0]}, a folder that holds your own files, so it was "
                          "not put in place.")
    return names


def swap(manager: Path, new: Path, state: Path, log=None) -> None:
    """Move every item of `new` into `manager` (the old ones to .update-old); UpdateError, all put back, when
    a move fails."""
    manager, new, state = Path(manager), Path(new), Path(state)
    log = log or (lambda text: note(state, text))
    path = state / JOURNAL
    if path.exists():
        raise UpdateError("An earlier update of the manager was not finished, so this one was not started; start the "
                          "manager again to put the earlier one back first.")
    names = check_new(new)
    old = manager / OLD
    if old.exists():
        _rmtree(old)
    old.mkdir()
    journal = {"manager": str(manager), "new": str(new), "old": str(old), "out": [], "in": []}
    state.mkdir(parents=True, exist_ok=True)
    _write(path, journal)
    try:
        for name in names:
            here = manager / name
            if here.exists() or here.is_symlink():
                journal["out"].append(name)   # recorded first: a crash before the move is put back too
                _write(path, journal)
                _move(here, old / name)
            journal["in"].append(name)
            _write(path, journal)
            _move(new / name, here)
    except Exception as err:
        log(f"Could not put {name} in place ({err}); putting everything back.")
        roll_back(state, log)
        raise UpdateError(f"The update could not be put in place ({err}); the manager is as it was.") from None
    path.unlink()
    for folder in (old, new):
        try:
            _rmtree(folder)
        except OSError as err:
            log(f"Could not delete {folder} ({err}); delete it by hand.")


def roll_back(state: Path, log=None) -> bool:
    """Undo a swap the journal in `state` records (a failure, or a crash part-way); False when there is none.
    Each step is written back to the journal, so a roll back that is itself cut short can be finished later."""
    state = Path(state)
    log = log or (lambda text: note(state, text))
    path = state / JOURNAL
    try:
        journal = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError) as err:
        log(f"The update's record {path} cannot be read ({err}); check the manager folder by hand.")
        return False
    manager, new, old = Path(journal["manager"]), Path(journal["new"]), Path(journal["old"])
    def there(p: Path) -> bool:
        return p.exists() or p.is_symlink()

    while journal["in"]:
        name = journal["in"][-1]
        if there(manager / name) and not there(new / name):   # it was moved in (a record without its move: not)
            _move(manager / name, new / name)
        journal["in"].pop()
        _write(path, journal)
    while journal["out"]:
        name = journal["out"][-1]
        if there(old / name):   # it was moved out (a record without its move: it never left)
            if there(manager / name) and not there(new / name):   # moved in, but cut off before its record
                _move(manager / name, new / name)
            _move(old / name, manager / name)
        journal["out"].pop()
        _write(path, journal)
    path.unlink()
    log("The manager's files are back as they were before the update.")
    return True


def alive(pid: int) -> bool:
    """Whether process `pid` is still running (False when it cannot be asked)."""
    if pid <= 0:
        return False
    try:
        import ctypes
        kernel = ctypes.windll.kernel32
    except (ImportError, AttributeError):
        return False
    handle = kernel.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
    finally:
        kernel.CloseHandle(handle)


def image(pid: int) -> str | None:
    """The full path of process `pid`'s program, or None when it cannot be asked."""
    if pid <= 0:
        return None
    try:
        import ctypes
        kernel = ctypes.windll.kernel32
    except (ImportError, AttributeError):
        return None
    handle = kernel.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        size = ctypes.c_ulong(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        if not kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return None
        return buf.value
    finally:
        kernel.CloseHandle(handle)


def wait_for_exit(pid: int, timeout: float = EXIT_WAIT) -> bool:
    """Whether process `pid` has ended within `timeout` seconds (True when it is already gone)."""
    if pid <= 0:
        return True
    try:
        import ctypes
        kernel = ctypes.windll.kernel32
    except (ImportError, AttributeError):
        return True
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return True
    try:
        return kernel.WaitForSingleObject(handle, int(timeout * 1000)) == 0
    finally:
        kernel.CloseHandle(handle)


def restart(manager: Path, popen=None) -> None:
    """Start the manager in `manager` again, without a console window."""
    manager = Path(manager)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    exe = manager / LAUNCHER
    argv = [str(exe)] if exe.is_file() else [str(manager / "python" / "pythonw.exe"), "-m", "app"]
    (popen or subprocess.Popen)(argv, cwd=str(manager), creationflags=flags, close_fds=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Put a new release of the manager in place.")
    parser.add_argument("--manager", required=True, type=Path)
    parser.add_argument("--new", required=True, type=Path)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--pid", type=int, default=0)
    args = parser.parse_args(argv)
    log = lambda text: note(args.state, text)  # noqa: E731
    if not wait_for_exit(args.pid):
        log(f"The manager (PID {args.pid}) did not close, so the update was not put in place.")
        try:
            _write(args.state / RESULT, {"ok": False, "release": release_of(args.new),
                                         "message": "The manager did not close, so it was not updated."})
        except OSError:
            pass
        return 1
    tag = release_of(args.new)
    try:
        swap(args.manager, args.new, args.state, log)
    except (UpdateError, OSError) as err:
        message, ok = str(err), False
    else:
        message, ok = f"The manager is now release {tag}.", True
    log(message)
    try:
        _write(args.state / RESULT, {"ok": ok, "release": tag, "message": message})
    except OSError:
        pass
    try:
        restart(args.manager)
    except OSError as err:
        log(f"Could not start the manager again ({err}); start it yourself.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
