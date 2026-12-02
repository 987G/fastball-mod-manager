"""The Music+ start-point helper (tools/musicplus-helper/musicplus-helper.exe, built from helper.c there).

finder() is what app.musicapi resolves when it needs the helper: None when the exe is not there, else
find(files, progress, found=None) -> {file path: {"seconds", "method": "preview"|"guess", "confidence"}}. Each file's title and artist come from its tags
(else an "Artist - Title" file name); the helper runs once per file with no window, at below-normal priority and with
a time limit, so a stuck helper cannot hold the job. Files it cannot judge are left out. found(path, result), when
given, hears each result as soon as it is in, so the job can save it at once.
"""
import json
import logging
import subprocess
import time
from pathlib import Path

from . import songs

LOG = logging.getLogger("music")
EXE = Path(__file__).resolve().parents[2] / "tools" / "musicplus-helper" / "musicplus-helper.exe"
TIMEOUT = 90.0            # seconds per file: decode, one iTunes search, the preview download, the alignment
GAP = 3.0                 # seconds between iTunes searches (Apple allows about 20 a minute)
METHODS = ("preview", "guess")
_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)


def title_artist(path) -> tuple[str, str]:
    tags = songs.read_tags(path)
    title, artist = tags.get("title"), tags.get("artist")
    if not (title and artist):
        pairs = songs._from_filename(Path(path).stem)
        if pairs:
            artist, title = pairs[-1]
    return title or "", artist or ""


def run(exe, args, timeout=TIMEOUT) -> dict | None:
    """The helper's JSON answer, or None (error, timeout, nothing readable)."""
    try:
        r = subprocess.run([str(exe), *map(str, args)], capture_output=True, timeout=timeout, creationflags=_FLAGS)
        out = json.loads(r.stdout.decode("utf-8", "replace") or "{}")
    except (OSError, ValueError, subprocess.TimeoutExpired) as err:
        LOG.warning("Music+ helper failed on %s: %r", args[1:2], err)
        return None
    if r.returncode != 0 or not isinstance(out, dict) or "error" in out:
        LOG.warning("Music+ helper said no on %s: %s", args[1:2], out.get("error") if isinstance(out, dict) else out)
        return None
    return out


def finder(exe=EXE, runner=run, sleep=time.sleep, clock=time.monotonic):
    if not Path(exe).is_file():
        return None

    def find(files, progress, found=None):
        results, last = {}, None
        for i, path in enumerate(files):
            title, artist = title_artist(path)
            if title and last is not None:
                wait = last + GAP - clock()
                if wait > 0:
                    sleep(wait)
            out = runner(exe, ["start", path, title, artist])
            if title:
                last = clock()
            if out and out.get("method") in METHODS:
                try:
                    got = {"seconds": float(out["seconds"]), "method": out["method"],
                           "confidence": float(out.get("confidence") or 0.0)}
                except (KeyError, TypeError, ValueError):
                    got = None
                if got is not None:
                    results[path] = got
                    if found is not None:
                        found(path, got)
            progress(i + 1, len(files))
        return results
    return find
