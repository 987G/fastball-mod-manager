"""Built-in mods: mods the manager zip carries (builtin/<id>/: mod.json, release/card.json, release/features.md)
and puts in the mods folder itself, so a player has them without ticking them in GET MODS.

ensure() runs at manager startup. A built-in mod missing from the mods folder is installed (switched off), once:
<state>/music/builtin.json remembers each id it has handled (with the version it put there), so a mod the player
REMOVEs is not put back (Music+ has a button on its tab that asks for it). The built-in mods are Music+ and Developer
(Developer is out of sight while SETTINGS' Developer tools is off: mods.hidden_ids).
A built-in mod starts switched OFF (it changes the game's code, so a player who never asks for it is not given a
combined build). When a new manager carries a newer version of one it installed, only those few files are
replaced; nothing else in the mod's folder is touched."""
import json
import logging
import os
import shutil
from pathlib import Path

from . import config
from .music import state

LOG = logging.getLogger("manager")
FOLDER = "builtin"
MARKER = "builtin"            # <state>/music/builtin.json: {mod id: version installed}


def _version(manifest: Path) -> tuple:
    try:
        text = str(json.loads(manifest.read_text(encoding="utf-8")).get("version", ""))
    except (OSError, ValueError, AttributeError):
        return ()
    return tuple(int(p) if p.isdigit() else 0 for p in text.split("."))


def _copy(src: Path, dst: Path) -> None:
    """The files of src into dst, mod.json last (a refresh that stops half way still has the old mod.json, so it is
    tried again and the mod keeps loading)."""
    files = sorted((p for p in src.rglob("*") if p.is_file()), key=lambda p: (p.name == "mod.json", str(p)))
    for path in files:
        target = dst / path.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def _install(src: Path, dest: Path) -> None:
    """All of src into the new folder dest or none: copied beside the mods (where no mod.json sits at the top, so
    nothing reads it as a mod), then moved into place in one step."""
    stage = dest.parent / ".builtin-partial" / dest.name
    shutil.rmtree(stage, ignore_errors=True)
    try:
        _copy(src, stage)
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.replace(stage, dest)
    finally:
        shutil.rmtree(stage.parent, ignore_errors=True)


def _leave_off(settings, mod_id: str) -> None:
    """A built-in mod starts OFF. With a selection file it is simply not added; without one every mod counts as on,
    so the file is made, listing the mods already there (not this one).
    Not transfer.keep_selection: that writes nothing when any mod.json is broken, which would leave this mod ON."""
    path = Path(settings.state) / "selection.json"
    if path.exists():
        return
    root = Path(settings.mods)
    ids = sorted(p.name for p in root.iterdir() if p.is_dir() and p.name != mod_id and (p / "mod.json").is_file())         if root.is_dir() else []
    path.parent.mkdir(parents=True, exist_ok=True)
    config.write_json_atomic(path, ids)


def _marker(settings) -> dict | None:
    """The handled ids, {} when there is no file yet, None when it cannot be read (then nothing is installed)."""
    path = state.folder(settings) / (MARKER + ".json")
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        value = None
    if not isinstance(value, dict):
        LOG.warning("%s cannot be read, so built-in mods are not installed this time.", path)
        return None
    return value


def restore(settings, mod_id: str, source: Path | None = None) -> bool:
    """Forget that the player removed a built-in mod and install it again (off). False when this manager has no such
    built-in mod or it is already there."""
    src = (Path(source) if source is not None else config.MANAGER / FOLDER) / mod_id
    if not (src / "mod.json").is_file() or (Path(settings.mods) / mod_id / "mod.json").is_file():
        return False
    marker = state.load_for_update(settings, MARKER, {})   # there but unreadable: raises, nothing is overwritten
    marker.pop(mod_id, None)
    state.save(settings, MARKER, marker)
    return mod_id in ensure(settings, source)


def available(mod_id: str, source: Path | None = None) -> bool:
    return ((Path(source) if source is not None else config.MANAGER / FOLDER) / mod_id / "mod.json").is_file()


def ensure(settings, source: Path | None = None) -> list[str]:
    """Install or refresh the built-in mods; the ids put in place. Never raises (a failure is logged)."""
    source = Path(source) if source is not None else config.MANAGER / FOLDER
    done = []
    if not source.is_dir():
        return done
    marker = _marker(settings)
    if marker is None:
        return done
    for src in sorted(p for p in source.iterdir() if (p / "mod.json").is_file()):
        mod_id, dest = src.name, Path(settings.mods) / src.name
        new = ".".join(map(str, _version(src / "mod.json")))
        try:
            if mod_id not in marker:
                if not (dest / "mod.json").is_file():
                    _leave_off(settings, mod_id)   # first: a crash after the copy must not leave it on
                    _install(src, dest)
                    done.append(mod_id)
                marker[mod_id] = new
                state.save(settings, MARKER, marker)
            elif (dest / "mod.json").is_file() and _version(dest / "mod.json") < _version(src / "mod.json"):
                _copy(src, dest)
                marker[mod_id] = new
                state.save(settings, MARKER, marker)
                done.append(mod_id)
        except OSError as err:
            LOG.warning("Built-in mod %s could not be put in place: %r", mod_id, err)
    return done
