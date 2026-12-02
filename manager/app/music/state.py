"""Music+ state: JSON files under <state>/music, plus the one-time move of the
walk-up mod's old data files into it. The songs folder lives here too (<state>/music/songs), not in the mod folder:
a mod update swaps the whole mod folder and a removal sends it to the Recycle Bin, and neither may take the
player's MP3 files with it."""
import json
import logging
import math
import os
import shutil
from pathlib import Path

from .. import config

LOG = logging.getLogger("music")
MAX_START = 36000.0          # seconds: a start point past ten hours is a typo

# Files copied from the mod folder's data/ on first run.
MIGRATED = ("overrides", "created", "starts", "walkupdb")


def folder(settings) -> Path:
    p = Path(settings.state) / "music"
    p.mkdir(parents=True, exist_ok=True)
    return p


def songs_folder(settings) -> Path:
    """The player's MP3 folder (not made here; the Open songs folder button makes it)."""
    return Path(settings.state) / "music" / "songs"


def _path(settings, name: str) -> Path:
    return folder(settings) / (name if name.endswith(".json") else name + ".json")


def load(settings, name: str, default):
    """For reading only: whatever cannot be read gives the default. A writer uses load_for_update."""
    try:
        return json.loads(_path(settings, name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


class Unreadable(OSError):
    """A state file is there but cannot be read; `name` is which ("picks", "starts", ...)."""

    def __init__(self, name: str, err: OSError):
        super().__init__(f"{name}.json cannot be read: {err!r}")
        self.name = name


def load_for_update(settings, name: str, default):
    """The file's value for a read-modify-write. No file: the default. A file that exists but cannot be read (locked,
    no access) raises Unreadable (an OSError), so the caller changes nothing and the file is never overwritten. A file that reads but is
    not JSON, or not the default's kind (a list where a dict belongs), is moved aside to <name>.json.bad (one kept) and
    the default is returned."""
    path = _path(settings, name)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))    # not UTF-8 or not JSON: ValueError, moved aside
        if isinstance(value, type(default)):
            return value
    except FileNotFoundError:
        return default
    except OSError as err:
        raise Unreadable(name, err) from err
    except ValueError:
        pass
    os.replace(path, path.with_name(path.name + ".bad"))
    LOG.warning("Music+ moved %s aside to %s.bad: it was not readable JSON.", path.name, path.name)
    return default


def save(settings, name: str, data) -> None:
    config.write_json_atomic(_path(settings, name), data)


def start_entry(starts: dict, rel) -> tuple | None:
    """The one start-point lookup (the game's song list, the tab and the start-point search all use it): the entry for
    the song `rel` (its name relative to the songs folder, forward slashes) as (key, entry), or None. Keys tried: the
    name, the name with backslashes, the bare file name (old lists). The player's own start ("method": "user") under
    any of them wins over a found one; an entry without a method or with no usable seconds counts as none."""
    if not isinstance(starts, dict) or not isinstance(rel, str) or not rel:
        return None
    found = None
    for key in dict.fromkeys((rel, rel.replace("/", "\\"), rel.rsplit("/", 1)[-1])):
        e = starts.get(key)
        if not isinstance(e, dict) or not e.get("method"):
            continue
        try:
            seconds = float(e.get("seconds"))
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(seconds) and 0 <= seconds <= MAX_START):
            continue
        if e.get("method") == "user":
            return key, e
        if found is None:
            found = (key, e)
    return found


def start_seconds(starts: dict, rel) -> float:
    """start_entry's seconds; 0 when the song has no start point."""
    got = start_entry(starts, rel)
    return float(got[1]["seconds"]) if got else 0.0


def migrate(settings, mod_folder: Path) -> list[str]:
    """Copy the mod's data files into state once. Existing state is never
    overwritten and the originals are left in place. Of starts.json only the
    player's own entries (method "user") come across."""
    moved = []
    data = Path(mod_folder) / "data"
    for name in MIGRATED:
        if _path(settings, name).exists():
            continue
        try:
            value = json.loads((data / (name + ".json")).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if name == "starts":
            if not isinstance(value, dict):
                continue
            value = {k: v for k, v in value.items()
                     if isinstance(v, dict) and v.get("method") == "user"}
        save(settings, name, value)
        moved.append(name)
    if _copy_songs(Path(mod_folder) / "songs", songs_folder(settings)):
        moved.append("songs")
    return moved


def _copy_songs(old: Path, new: Path) -> bool:
    """Copy the files of the mod folder's old songs folder that the new one lacks; the old ones stay."""
    if not old.is_dir():
        return False
    copied = False
    for src in sorted(old.rglob("*")):
        if not src.is_file():
            continue
        dst = new / src.relative_to(old)
        if dst.exists():
            continue
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied = True
        except OSError as err:
            logging.getLogger("music").warning("Music+ could not copy %s: %r", src.name, err)
    return copied


def ensure_migrated(settings, mod_folder: Path) -> list[str]:
    """migrate() once per install: a marker in the music folder says it has run, so a file the player later
    deletes from state is not copied back."""
    mark = folder(settings) / "migrated.json"
    if mark.exists():
        return []
    moved = migrate(settings, mod_folder)
    config.write_json_atomic(mark, {"moved": moved})
    return moved
