"""Living beside Mod the Show Manager (MTSM): find what it changed in the game, copy its mods into
this manager's mods folder, or put the game back the way it was before MTSM touched it.

MTSM changes the install in place. What it leaves, and what this module reads (all of it read-only
until the player presses UNDO ITS CHANGES):
  <game>\\mods\\<folder>\\mod.json       its mods; <game>\\mods\\modtheshow.json {"order": [folder, ...],
                                        "disabled": [folder, ...]} is its list (folders it does not
                                        name come last, A to Z; a folder starting "_" is always off)
  <game>\\mod-backup\\<rel>              the original of every game file it replaced. Facts confirmed
                                        by reading MTSM's source (never run, nothing copied from it):
                                        1. <rel> is relative to <game>\\game\\romfs, not to the game
                                           folder, and applied.json (what it last applied) sits
                                           loose in the root of mod-backup beside those backups.
                                        2. When it writes <game>\\game\\romfs\\BOOT\\CONFIG_MAIN_USER.TXT
                                           itself, the file's first line is exactly
                                           "# Written by Mod the Show Manager (Code Mods, Developer)."
                                           (a file somebody made by hand has no such line).
  <game>\\mlb.original.exe             the game's own exe, kept when MTSM puts a changed one at mlb.exe
                                        (its mts-code.cfg lists the code changes; this module leaves
                                        that file alone).
Undo is journaled in state\\mtsm-undo.json so a run that stopped halfway can simply be pressed again.
"""
import json
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import codemods, config, layer, library, mods, packs, procs, transfer
from .config import Settings

MARK = "# Written by Mod the Show Manager (Code Mods, Developer)."
STATE_FILE = "modtheshow.json"
APPLIED = "applied.json"
JOURNAL = "mtsm-undo.json"
STARTUP = "BOOT/CONFIG_MAIN_USER.TXT"


class MtsmError(Exception):
    """A plain message the player can read."""


@dataclass
class Found:
    backups: list[str] = field(default_factory=list)   # romfs rels with a backup
    exe_swapped: bool = False                          # mlb.original.exe exists
    startup_file: bool = False                         # CONFIG_MAIN_USER.TXT with MTSM's marker
    mods: list[Path] = field(default_factory=list)     # folders in <game>\mods with a mod.json
    order: list[str] = field(default_factory=list)
    disabled: set[str] = field(default_factory=set)


def _game(settings: Settings) -> Path:
    return Path(settings.game)


def _romfs(settings: Settings) -> Path:
    return packs.romfs_root(settings)


def _backup_rels(settings: Settings) -> list[str]:
    root = _game(settings) / "mod-backup"
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if path.parent == root and name.lower() == APPLIED:
                continue
            out.append(path.relative_to(root).as_posix())
    return out


def _has_marker(path: Path) -> bool:
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            return f.readline().strip() == MARK
    except OSError:
        return False


def _mts_state(mods_dir: Path) -> tuple[list[str], set[str]]:
    try:
        data = json.loads((mods_dir / STATE_FILE).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return [], set()
    if not isinstance(data, dict):
        return [], set()
    order, disabled = data.get("order"), data.get("disabled")
    return ([i for i in order if isinstance(i, str)] if isinstance(order, list) else [],
            {i for i in disabled if isinstance(i, str)} if isinstance(disabled, list) else set())


def find(settings: Settings) -> Found | None:
    """What MTSM left in this game folder; None when none of its marks are there."""
    mods_dir = _game(settings) / "mods"
    folders = []
    if mods_dir.is_dir():
        folders = sorted(p for p in mods_dir.iterdir() if p.is_dir() and (p / "mod.json").is_file())
    order, disabled = _mts_state(mods_dir)
    by_name = {p.name: p for p in folders}
    listed = [by_name[n] for n in dict.fromkeys(order) if n in by_name]
    listed += [p for p in folders if p not in listed]
    found = Found(backups=_backup_rels(settings),
                  exe_swapped=(_game(settings) / "mlb.original.exe").is_file(),
                  startup_file=_has_marker(_romfs(settings) / STARTUP),
                  mods=listed, order=order, disabled=disabled)
    if not (found.backups or found.exe_swapped or found.startup_file or found.mods
            or (mods_dir / STATE_FILE).is_file()):
        return None
    return found


# bringing its mods in ----------------------------------------------------------------------
def _tree(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): packs.file_hash(p, fresh=True)
            for p in sorted(folder.rglob("*")) if p.is_file()}


def _selection_path(settings: Settings) -> Path:
    return Path(settings.state) / "selection.json"


def _switch_on(settings: Settings, new_ids: list[str], on: set[str],
               log: Callable[[str], None]) -> None:
    """Add `on` to the switched-on mods, written as server.App.select does: ids in mod order, atomic.
    No selection file yet means every mod was on, so it starts from every mod that was there."""
    all_mods = mods.load_all(settings)
    path = _selection_path(settings)
    try:
        ids = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        ids = [m.id for m in all_mods if m.id not in new_ids]
    except (OSError, ValueError):
        ids = None
    if ids is None or not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        log("Your mod selection file can't be read, so the brought-in mods stay switched off.")
        return
    chosen = set(ids) | on
    config.write_json_atomic(path, [m.id for m in all_mods if m.id in chosen])


def bring_in(settings: Settings, log: Callable[[str], None]) -> list[str]:
    """Copy MTSM's mods into this manager's mods folder; returns the new ids. They sit at the bottom in
    MTSM's order and are switched on when MTSM had them on and this version can use them. MTSM's own
    folders are never moved or changed."""
    found = find(settings)
    if found is None or not found.mods:
        return []
    mods_dir = Path(settings.mods)
    if mods_dir.resolve() == (_game(settings) / "mods").resolve():
        raise MtsmError("The mods folder here is the same one Mod the Show Manager uses, "
                        "so there is nothing to copy.")
    mods_dir.mkdir(parents=True, exist_ok=True)
    new: list[str] = []
    wanted_on: set[str] = set()
    for src in found.mods:
        try:
            data = json.loads((src / "mod.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            log(f"Skipped {src.name}: its mod.json cannot be read.")
            continue
        if transfer.unsafe_manifest(data):
            log(f"Skipped {src.name}: it runs programs.")
            continue
        try:
            mod = mods._load(src)
        except mods.ManifestError:
            log(f"Skipped {src.name}: its mod.json cannot be read.")
            continue
        target = mods_dir / src.name
        if target.is_dir() and _tree(target) == _tree(src):
            log(f"{src.name} is already here.")
            continue
        name = transfer._free_name(settings, src.name)
        temp = Path(tempfile.mkdtemp(prefix=".import-", dir=mods_dir))
        coded = bool(mod.patches or mod.code is not None)   # someone else's code: labelled, off until switched on
        try:
            shutil.copytree(src, temp / name)
            if coded:   # labelled before it is in the mods folder
                codemods.mark_imported(settings, name)
            os.rename(temp / name, mods_dir / name)
        except OSError as err:
            if coded:
                codemods.forget_imported(settings, name)
            raise MtsmError(f"Copying {src.name} failed ({err}); free some disk space or close "
                            "anything using the mods folder, then try again.") from None
        finally:
            shutil.rmtree(temp, ignore_errors=True)
        new.append(name)
        log(f"Copied {src.name}" + (f" as {name}" if name != src.name else "") + ".")
        if src.name not in found.disabled and not src.name.startswith("_") \
                and not mods.unavailable_reason(mod):
            wanted_on.add(name)
    if new:
        library.place(mods.load_all(settings), settings, new)
        _switch_on(settings, new, wanted_on, log)
    return new


# undoing its changes -----------------------------------------------------------------------
def _rename(src: Path, dest: Path) -> None:
    os.replace(src, dest)


def _journal_path(settings: Settings) -> Path:
    return Path(settings.state) / JOURNAL


def _done_steps(settings: Settings, fingerprint: dict) -> list[str]:
    """Steps a stopped run finished, but only when the backups and exe are the very ones it saw;
    if MTSM has applied again since, the old journal says nothing about the files now there."""
    try:
        data = json.loads(_journal_path(settings).read_text(encoding="utf-8"))
        if data["fingerprint"] != fingerprint:
            return []
        return [s for s in data["done"] if isinstance(s, str)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _links(settings: Settings) -> str | None:
    """A symbolic link or junction inside mod-backup (its path), or None."""
    for dirpath, dirnames, filenames in os.walk(_game(settings) / "mod-backup"):
        for name in dirnames + filenames:
            path = Path(dirpath) / name
            if path.is_symlink() or (os.name == "nt" and os.path.isjunction(path)):
                return str(path)
    return None


def _check_backups(settings: Settings, rels: list[str]) -> dict[str, str]:
    """{rel: sha256 of its backup}. MtsmError, with nothing changed, if any backup would put a file
    outside game\\romfs or cannot be read."""
    romfs = _romfs(settings).resolve()
    backup = _game(settings) / "mod-backup"
    out = {}
    for rel in rels:
        if not (romfs / rel).resolve().is_relative_to(romfs) or Path(rel).is_absolute():
            raise MtsmError(f"Mod the Show Manager's backup names {rel}, which is outside the "
                            "game's files, so nothing was changed.")
        try:
            digest = packs.file_hash(backup / rel, fresh=True)
        except OSError as err:
            raise MtsmError(f"The backup of {rel} cannot be read ({err}), so nothing was changed. "
                            "Close anything using the mod-backup folder, then try again.") from None
        if digest is None:
            raise MtsmError(f"The backup of {rel} cannot be read, so nothing was changed.")
        out[rel] = digest
    return out


def _check_layer(settings: Settings, hashes: dict[str, str]) -> None:
    """MtsmError, with nothing changed, when the manager's own layer also keeps a file MTSM backed
    up and MTSM's backup is no version of that file the layer knows (its original, what it built, or
    what it was writing): writing it would put a stranger's file under the layer's record and leave
    it stuck. A backup of what the layer built (the player used this manager first) is fine."""
    try:
        record = layer._read_layer(settings)
    except layer.LayerError as err:
        raise MtsmError(str(err)) from None
    for rel, digest in hashes.items():
        entry = record.get(packs.key(rel))
        if entry is not None and digest not in layer._ours(entry):
            raise MtsmError(f"The manager is also keeping {rel}; press PUT THE GAME BACK TO HOW IT "
                            "WAS in SETTINGS first, then UNDO ITS CHANGES.")


def undo(settings: Settings, log: Callable[[str], None]) -> None:
    """Put the game back as it was before MTSM changed it. Refuses while the game runs. Every backup
    is checked before any file is touched; each step is written to state\\mtsm-undo.json, so pressing
    it again after a stop finishes the rest."""
    journal = _journal_path(settings)
    found = find(settings)
    if found is None or not (found.backups or found.exe_swapped or found.startup_file):
        journal.unlink(missing_ok=True)
        log("Mod the Show Manager has changed nothing here.")
        return
    if procs.running_games():
        raise MtsmError("The game is running; close it, then undo Mod the Show Manager's changes.")
    link = _links(settings)
    if link:
        raise MtsmError(f"{link} is a link, not a saved file, so nothing was changed. "
                        "Delete that link from the mod-backup folder, then try again.")
    hashes = _check_backups(settings, found.backups)
    _check_layer(settings, hashes)
    fingerprint = {"backups": hashes,
                   "exe": packs.file_hash(_game(settings) / "mlb.original.exe", fresh=True),
                   "startup": found.startup_file}
    done = _done_steps(settings, fingerprint)

    def step(name: str, action: Callable[[], None]) -> None:
        if name in done:
            return
        action()
        done.append(name)
        config.write_json_atomic(journal, {"fingerprint": fingerprint, "done": done})

    game, romfs, backup = _game(settings), _romfs(settings), _game(settings) / "mod-backup"
    config.write_json_atomic(journal, {"fingerprint": fingerprint, "done": done})
    for rel, digest in hashes.items():
        def restore(rel=rel, digest=digest):
            dest = romfs / rel
            if packs.file_hash(dest, fresh=True) == digest:
                return
            packs._put(backup / rel, dest)
            if packs.file_hash(dest, fresh=True) != digest:
                raise MtsmError(f"{rel} did not come back right; press UNDO ITS CHANGES again.")
            log(f"Restored {rel}.")
        step(f"restore:{rel}:{digest}", restore)
    step("index", lambda: packs.sync_index(settings, list(hashes)))

    def swap_exe():
        original, current, mtsm_exe = game / "mlb.original.exe", game / "mlb.exe", game / "mlb.mtsm.exe"
        if not original.is_file():
            return
        if current.is_file():
            _rename(current, mtsm_exe)
        _rename(original, current)
        log("Put the game's own mlb.exe back; the changed one is kept as mlb.mtsm.exe.")
    step("exe", swap_exe)

    def drop_startup():
        path = romfs / STARTUP
        if _has_marker(path):
            path.unlink()
            log("Removed the start-up file Mod the Show Manager wrote.")
    step("startup", drop_startup)

    def clean():
        if backup.exists():
            shutil.rmtree(backup)
    step("cleanup", clean)
    journal.unlink(missing_ok=True)
    log("Mod the Show Manager's changes are undone.")
