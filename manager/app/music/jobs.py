"""Music+ background jobs: the walkupdb sync and the start-point search, one at a time.

The tab reads a job's progress through GET /api/music/state (Job.snapshot). The start-point helper (app/music/helper.py)
plugs in at `app.musicapi.FINDER`: FINDER(files, progress[, found]) -> {file path: {"seconds", "method", "confidence"}};
a finder that takes `found` calls found(path, result) for each song as soon as it has it, and each is saved then.
"""
import inspect
import logging
import math
import socket
import threading
import time
import urllib.error
from http import HTTPStatus
from pathlib import Path

from . import state, walkupdb

LOG = logging.getLogger("music")
MAX_START = state.MAX_START
STARTS_LOCK = threading.Lock()   # one starts.json read-modify-write at a time (the page and the job both write it)


class JobError(Exception):
    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def starts(settings) -> dict:
    data = state.load(settings, "starts", {})
    return data if isinstance(data, dict) else {}


def rel(folder, path) -> str | None:
    """A file's name relative to the songs folder, with forward slashes (how picks and starts.json name it);
    None when it is not inside the folder."""
    try:
        return Path(path).resolve().relative_to(Path(folder).resolve()).as_posix()
    except (OSError, ValueError):
        return None


class Job:
    """The one background job: readable at any time."""

    def __init__(self):
        self._lock = threading.Lock()
        self._d = {"kind": None, "running": False, "message": "", "done": 0, "total": 0, "failed": False}

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._d)

    def update(self, **kw) -> None:
        with self._lock:
            self._d.update(kw)

    def start(self, kind: str, first: str, work, failed) -> None:
        """Runs work(job) in a thread; failed(err) -> the one sentence to show when it raises. A second start while
        one runs is refused."""
        with self._lock:
            if self._d["running"]:
                raise JobError("A Music+ job is already running; wait for it to finish.", HTTPStatus.CONFLICT)
            self._d = {"kind": kind, "running": True, "message": first, "done": 0, "total": 0, "failed": False}

        def run():
            try:
                work(self)
            except Exception as err:  # noqa: BLE001 - a job never takes the manager down
                LOG.warning("Music+ %s job failed: %r", kind, err)
                self.update(failed=True, message=failed(err))
            finally:
                self.update(running=False)
        threading.Thread(target=run, daemon=True, name="music-" + kind).start()


def sync_failed(err) -> str:
    """The sentence for a failed sync; the raw error goes to the log, not the screen."""
    if isinstance(err, urllib.error.HTTPError):
        why = "walkupdb answered with an error"
    elif isinstance(err, (OSError, socket.timeout, TimeoutError)):
        why = "walkupdb could not be reached"
    else:
        why = "walkupdb sent something Music+ could not read"
    return f"The walkupdb sync stopped because {why}, and the old list was kept."


def find_failed(err) -> str:
    return "Finding start points stopped before it was done; the start points found before it stopped were kept."


def sync_work(settings, fetch=None, sleep=None):
    def work(job):
        def progress(pages, count):
            job.update(done=pages, message=f"Reading walkupdb: page {pages}, {count} players so far.")
        got = walkupdb.sync(settings, fetch=fetch or walkupdb._get, sleep=sleep or time.sleep, progress=progress)
        if got["players"]:
            job.update(message=f"Done: {got['players']} players from walkupdb.")
        else:
            job.update(failed=True, message="walkupdb gave no players, so the old list was kept.")
    return work


FOUND_BY = ("preview", "guess")


def _entry(got) -> dict | None:
    """A starts.json entry from what the finder gave for one file ({"seconds", "method", "confidence"}), else None."""
    if not isinstance(got, dict) or got.get("method") not in FOUND_BY:
        return None
    try:
        seconds, conf = float(got.get("seconds")), float(got.get("confidence") or 0.0)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(seconds) and 0 <= seconds <= MAX_START and math.isfinite(conf)):
        return None
    return {"seconds": seconds, "method": got["method"], "confidence": round(min(1.0, max(0.0, conf)), 3)}


def _takes_found(finder) -> bool:
    try:
        params = inspect.signature(finder).parameters
    except (TypeError, ValueError):
        return False
    return "found" in params or any(p.kind == p.VAR_KEYWORD for p in params.values())


def save_found(settings, folder, path, got) -> bool:
    """Save one found start point (under STARTS_LOCK, read through state.load_for_update). Never over the player's
    own start for that song, whatever key it sits under. True when it was saved."""
    name = rel(folder, path)
    entry = _entry(got)
    if name is None or entry is None:
        return False
    with STARTS_LOCK:
        data = state.load_for_update(settings, "starts", {})
        mine = state.start_entry(data, name)
        if mine is not None and mine[1].get("method") == "user":
            return False          # the player's own start is never replaced or shadowed
        data[name] = entry
        state.save(settings, "starts", data)
    return True


def find_work(settings, folder, files, finder):
    def work(job):
        saved = set()

        def progress(done, total):
            job.update(done=done, total=total, message=f"Finding start points: {done} of {total} songs.")

        def found(path, got):            # each song is saved as soon as it is found, so a stop keeps what was found
            if path not in saved and save_found(settings, folder, path, got):
                saved.add(path)
        job.update(total=len(files))
        if _takes_found(finder):
            result = finder(files, progress, found=found) or {}
        else:
            result = finder(files, progress) or {}
        for path, got in result.items():
            found(path, got)
        n = len(saved)
        job.update(message=f"Found start points for {n} song{'' if n == 1 else 's'}.")
    return work
