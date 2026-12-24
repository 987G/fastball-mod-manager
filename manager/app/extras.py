"""SETTINGS > OFFLINE EXTRAS: the Road to the Show equipment and Diamond Dynasty offline, which Fastball's setup adds.

state() reads both from the game folder, never from a copy of the last choice: Fastball's own window and the game's menu
(F1) change them too. change() has Fastball's setup make a choice true (fastball.rebuild with options()).

Two things the setup does not do are done here after it. It locks the equipment whenever the packages are on, and
Diamond Dynasty needs those, so "owned" beside Diamond Dynasty is its equipment tool run once more. A later setup run
does not know of that: it locks the items again, or takes them out when its own options are off. With
settings.keep_equipment_unlocked put_back() unlocks them again: for whoever chose "owned" beside Diamond Dynasty, and
for everyone who had the All Equipment mod on. And the setup skips a step it has a record of: items it
does not know to be unlocked stay so, and Diamond Dynasty stays off when the game's menu turned it off. So change()
looks at the files afterwards and finishes what is missing.

Game-file mods that replace a file the equipment tool rewrites come out of the game first, by the step Play uses
(applier.SYNC); the next Play puts them back on top. While they are on top, the file under them counts.

PLAY with a code mod on starts the exe in the build folder, which reads the mlb.cfg and the packages folder beside it.
The setup knows only the game folder. So the state is that of the exe PLAY would start, and a change writes its two
settings into the build's mlb.cfg too (_match_build)."""
import contextlib
import errno
import json
import os
import re
import shutil
import subprocess
import time
from collections import namedtuple
from pathlib import Path
from typing import Callable

from . import (applier, builder, codemods, config, ddlog, display, fastball, launcher, layer, library, mods, packs, procs,
               releases)
from .config import Settings
from .progress import Progress, megabytes

EQUIPMENT = ("game", "owned", "packs")   # as the game has it; everything unlocked; earned from packs
MARK = "rtts-equipment"   # around what the equipment tool adds to its two XML files (tools/equipment/equipment.py MARK)
INVENTORY, OWNED = "FRONTEND/RTTS/INVENTORYDATA.XML", "FRONTEND/RTTS/INVQUANTITYDATA.XML"
SHARED = (INVENTORY, OWNED, "FRONTEND/EQUIPMENT/MLBEQUIPMENT.JSON", "NSW/LIVECONTENT/LIVE.TEX")   # all it rewrites
TOOL = "tools/equipment/equipment.py"
PACKAGES, DYNASTY = "OFFLINE_PACKAGES", "DIAMOND_DYNASTY"   # in mlb.cfg, as MLB_X, TOTK_X or X
CFG_NOTE = b"# --- Set in Show Mod Manager (SETTINGS > OFFLINE EXTRAS) ---"   # above lines that are new in the build's
SETUP_NOTE = b"# Road to the Show's Packages without a connection"   # how the setup's own begins (installer/steps.py)
ORIGINAL, PART = ".orig", ".orig.manager.tmp"   # beside a file of SHARED: the game's own, and one being copied
BANK, PICTURE = b"TX12NSW", b"RTTSMOD_EQ_"   # how LIVE.TEX begins; how the names of the tool's pictures in it do
SETUP = "Changing the game's files"
# The steps of Diamond Dynasty's first run: how the setup's text for each begins, and its title here
DOWNLOADS = (("Downloading the Diamond Dynasty card list", "Downloading the card list"),
             ("Downloading the card pictures", "Downloading the card pictures"),
             ("Packing the card pictures", "Packing the card pictures"),
             ("Downloading the equipment and unlockables", "Getting the equipment and unlockables"))
TOOL_TITLES = {"owned": "Unlocking the equipment", "packs": "Locking the equipment"}
NOW = {"game": "as the game has it", "owned": "all unlocked", "packs": "earned from packs"}
DONE = {"game": "The equipment is as the game has it", "owned": "All the equipment is unlocked",
        "packs": "The equipment is earned from packs"}
OLD_MOD, OLD_RECORD = "all-equipment", "all-equipment-before.json"   # the mod this replaces, and its file in state
BACKUPS = "backups"   # in state: where that mod goes

Log = Callable[[str], None]
# items: how many the equipment tool listed (None: it did not run), owned: how many of them are owned; packages and
# dynasty: whether the game that PLAY starts has them on; the options: whether the setup has them in the game folder (a 0
# in mlb.cfg only pauses them)
_Have = namedtuple("_Have", "items owned packages packages_option dynasty dynasty_option")
NEW = 2_000_000_000   # nanoseconds: a file changed since may change once more and keep its time
_looked: dict = {}   # (file, how it is read) -> (its time and size, what was read)


class ExtrasError(Exception):
    """A change that was refused or did not finish; the text is shown to the player."""


class Stopped(ExtrasError):
    """fastball.stop() ended the change."""


# --- the state ---------------------------------------------------------------------------------
def _read(path: Path, parse: Callable):
    """parse(the text of `path`), "" for one that is not there; read again only when its time or size changed, or
    when it was that new at the last look: a 1 made a 0 keeps the size, and two quick writes can get one time. A file
    that is held for a moment gives its last answer."""
    times, last = fastball._times(path)[0], _looked.get((path, parse))
    if last and last[0] == times:
        return last[1]
    if times is None:
        return parse("")
    try:
        answer = parse(path.read_text(encoding="utf-8-sig", errors="replace"))
    except OSError:
        return last[1] if last else parse("")
    _looked[path, parse] = (times if time.time_ns() - times[0] > NEW else "too new to tell", answer)
    return answer


def _count(text: str) -> int | None:
    """How many items the equipment tool put into one of its XML files; None when it did not change it."""
    parts = text.split(MARK)
    return parts[1].count("<item ") if len(parts) > 2 else None


def _setting(line: str) -> tuple[str, str] | None:
    """(key without its prefix, value) of a line of mlb.cfg as the game reads it (runtime/mlb/cfg.c), or None."""
    key, equals, value = re.split("[#;]", line, maxsplit=1)[0].partition("=")
    return (re.sub(r"\A(MLB_|TOTK_)", "", key.strip().upper()), value.strip()) if equals else None


def _settings(text: str) -> dict:
    return dict(filter(None, map(_setting, text.splitlines())))   # of two lines with one key the later one counts


def _is_on(cfg: dict, key: str) -> bool:
    return cfg.get(key, "") not in ("", "0")


def _backups(text: str) -> dict:
    """{key of a game file that mods changed: its path} of the mod layer's record; {} for a damaged one."""
    try:
        return {key: entry["path"] for key, entry in json.loads(text)["files"].items()
                if entry["original"] != layer.ABSENT and packs._safe_rel(entry["path"])}
    except (ValueError, TypeError, KeyError, AttributeError):
        return {}


def _release(text: str) -> str | None:
    try:
        release = json.loads(text)["release"]
    except (ValueError, TypeError, KeyError):
        return None
    return release if isinstance(release, str) else None


def _steps(text: str) -> bool:
    """Whether the setup's record says that it added the equipment, by itself or for the packages: a run without
    options does that again."""
    try:
        steps = json.loads(text)["steps"]
        return any(steps.get(name, {}).get("installed") for name in ("equipment", "packages", "diamond_dynasty"))
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def _plays_build(settings: Settings) -> bool:
    """Whether PLAY would start the build's exe, and with an mlb.cfg of its own (the first PLAY copies the game's)."""
    if not (Path(settings.build_out) / "mlb.cfg").is_file():
        return False
    try:
        all_mods = mods.visible(mods.load_all(settings), settings)
        return launcher.uses_combined_exe(codemods.selected_ids(settings, all_mods), all_mods, settings)
    except (mods.ManifestError, codemods.patchsets.PatchSetError, OSError, ValueError):
        return False   # PLAY says what is wrong with them


def _have(settings: Settings) -> _Have:
    game, romfs, folder = Path(settings.game), packs.romfs_root(settings), layer._layer_folder(settings)
    under = _read(folder / layer.LAYER_RECORD, _backups)   # a mod's file on top says nothing of the game's own

    def count(rel: str) -> int | None:
        backup = folder / "romfs" / under.get(packs.key(rel), "")
        return _read(backup if backup.is_file() else romfs / rel, _count)
    own, server = _read(game / "mlb.cfg", _settings), game / "packages"
    options = [key in own and (server / name).is_file()
               for key, name in ((PACKAGES, "server.py"), (DYNASTY, "ddbridge.py"))]
    cfg = own
    if _plays_build(settings):   # as builder.stage_runtime leaves both for that exe
        cfg = {**own, **_read(Path(settings.build_out) / "mlb.cfg", _settings)}
        if not server.is_dir():
            server = Path(settings.build_out) / "packages"
    packages = _is_on(cfg, PACKAGES) and (server / "server.py").is_file()
    return _Have(count(INVENTORY), count(OWNED) or 0, packages, options[0],
                 packages and _is_on(cfg, DYNASTY) and (server / "ddbridge.py").is_file(), options[1])


def _record(settings: Settings) -> Path | None:
    """The file in which Fastball's setup keeps what it did to this game."""
    return next((path for name in fastball.RECORDS if (path := Path(settings.game) / name).is_file()), None)


def _cannot(settings: Settings) -> str | None:
    """What has to be put right before Fastball's setup can change this game, as a sentence, or None."""
    problem = config.game_problem(settings)
    if problem:
        return problem
    game, record = Path(settings.game), _record(settings)
    if record is None:
        return (f"Fastball's setup did not install the game in {game}; choose the Game folder in SETTINGS, or install "
                "the game with Fastball.exe first.")
    if settings.setup is None:
        return "Choose the Fastball setup folder in SETTINGS (Setup folder) first; it makes these changes."
    setup = Path(settings.setup)
    if (setup / ".git").exists():
        return (f"The Setup folder {setup} is a copy of Fastball's source code; choose the folder of a Fastball "
                "release in SETTINGS.")
    have, release = fastball._version(setup), _read(record, _release)
    if not have or not fastball.whole(settings, have, quick=True):
        return f"The Setup folder {setup} is not a complete Fastball setup; choose the right one in SETTINGS."
    if any(not (setup / rel).is_file() for rel in (TOOL, "tools/packages/ddbridge.py")):
        return f"This needs Fastball 0.2.2 or newer, and the Setup folder has Fastball {have}; update Fastball first."
    if release is None:
        return f"Fastball has not finished installing the game in {game}; open Fastball.exe and finish it first."
    if release != have:
        return (f"The Setup folder has Fastball {have}, and the game was made with Fastball {release}; update the game "
                "with that setup first.")
    return None


def _equipment(have: _Have) -> str:
    if have.items and have.owned >= have.items:
        return "owned"
    # items that are listed and locked can be earned only while the packages run; without them it is the game's own way
    return "packs" if have.items and have.packages else "game"


def state(settings: Settings) -> dict:
    """{"equipment": "game", "owned" or "packs", "diamond_dynasty": whether the game starts it, "cannot": why neither
    can be changed now, or None, "unlocks_at_play": as the function, "unfinished": whether an "equipment" of "game" is
    not all of it: items are still listed (locked, and nothing hands them out) or the packages are still there, as after
    a stop between two steps of the setup}, from the files. "equipment" is what they have now, also while the next PLAY
    will unlock it. It starts no program and reads a large file only when it changed, so the page may ask every second.
    What runs at the moment (fastball.running) is not in "cannot"."""
    have = _have(settings)
    equipment = _equipment(have)
    return {"equipment": equipment, "diamond_dynasty": have.dynasty, "cannot": _cannot(settings),
            "unlocks_at_play": _waiting(settings, have),
            "unfinished": equipment == "game" and bool(have.items or have.packages or have.packages_option)}


def _waiting(settings: Settings, have: _Have) -> bool:
    return settings.keep_equipment_unlocked and _equipment(have) != "owned"


def unlocks_at_play(settings: Settings) -> bool:
    """Whether the player has everything unlocked and the game has not, so that put_back() will unlock it."""
    return _waiting(settings, _have(settings))


# --- the change --------------------------------------------------------------------------------
def options(equipment: str, dd: bool) -> list[str]:
    """The options of Fastball's setup for a choice. ValueError for an unknown one, ExtrasError for the one that is not
    possible."""
    if equipment not in EQUIPMENT:
        raise ValueError(f"equipment must be one of {', '.join(EQUIPMENT)}")
    if dd and equipment == "game":
        raise ExtrasError("Diamond Dynasty offline needs the added equipment; choose Everything unlocked or Earn it "
                          "from packs with it.")
    if dd:
        return ["--diamond-dynasty"]
    return {"game": ["--no-equipment"], "owned": ["--no-diamond-dynasty", "--no-packages", "--equipment"],
            "packs": ["--no-diamond-dynasty", "--packages"]}[equipment]


def change(settings: Settings, equipment: str, dd: bool, log: Log, progress: Progress,
           settings_path: Path | None = None, stopping: Callable[[], bool] = lambda: False) -> list[str]:
    """Make the choice true and give back the warnings to show (a card download that failed, say). It calls
    fastball.begin(); fastball.stop() ends the setup, and the equipment tool after it, some seconds, is finished.
    begin() forgets a stop from before it, so `stopping` is asked right after it: whether the caller was told to stop.
    ValueError and ExtrasError as options(); ExtrasError also when something is in the way, with nothing changed, or
    when a step failed; Stopped after a stop. state() is true after each of them, and items that were unlocked, and
    should stay so, are unlocked again first. A choice that is true already (and not "unfinished") starts nothing, but
    unless it is "owned" the next PLAY no longer unlocks anything. settings.keep_equipment_unlocked is set in `settings`
    itself and saved to `settings_path` (settings.json in the state folder when not given) once the setup went well."""
    flags, before, had = options(equipment, dd), state(settings), _have(settings)
    path = Path(settings_path or Path(settings.state) / "settings.json")
    keep = dd and equipment == "owned"   # without Diamond Dynasty the setup takes the packages out, and nothing locks
    if (before["equipment"], before["diamond_dynasty"]) == (equipment, dd) and not before["unfinished"]:
        still = settings.keep_equipment_unlocked or had.packages_option
        return _remember(settings, equipment == "owned" and still, path, log)
    fastball.begin()
    if stopping():
        raise Stopped("The change was stopped before it began.")
    _check(settings)
    kept, warnings = settings.keep_equipment_unlocked, []
    steps = [SETUP]
    if dd and not had.dynasty_option:
        steps += [title for _, title in DOWNLOADS]
    if keep:
        steps.append(TOOL_TITLES[equipment])
    progress.step(1, SETUP, len(steps))
    make_way(settings, log, progress)
    earned = dd or equipment == "packs"

    def check() -> None:
        if fastball._cancelled:
            raise Stopped("The change was stopped; what is done so far is kept.")
    try:
        if equipment != "game":
            keep_originals(settings, log, lambda *said: progress.tell(*megabytes(*said)), check)
        # the setup takes a 0 for "not there", and would leave them in
        paused = not earned and had.packages_option and _unpause(settings, PACKAGES, log)
        if keep and before["equipment"] == "owned":
            # The setup locks the items in its first seconds, and the downloads after that take long: should the PC be
            # shut down meanwhile, the next PLAY unlocks them.
            warnings += _remember(settings, True, path, log)
        try:
            warnings += _setup(settings, flags, steps, log, progress)
            if dd:
                _unpause(settings, DYNASTY, log)   # the setup takes a 0 for on, and leaves it
        except ExtrasError:
            with contextlib.suppress(ExtrasError):   # what went wrong first is what the player has to know
                if paused:
                    _pause(settings, PACKAGES, log)
                _match_build(settings, had, earned, dd, log)
            raise
        _match_build(settings, had, earned, dd, log)
        check()
        warnings += _remember(settings, keep, path, log)
        if equipment != "game" and _equipment(_have(settings)) != equipment:
            number = len(steps) if keep else len(steps) + 1
            progress.step(number, TOOL_TITLES[equipment], number)
            _run_tool(settings, equipment == "owned", log, progress)
    except ExtrasError as err:
        have = _have(settings)
        if equipment == before["equipment"] == "owned" != _equipment(have):   # the setup locked them
            _remember(settings, True, path, log)
            try:
                _run_tool(settings, True, log, progress)
            except ExtrasError as again:
                log(str(again))   # the next PLAY tries it again, and says so below
        elif keep and not have.packages_option:   # it did not come so far: no setup run will lock them
            _remember(settings, kept, path, log)
        now = state(settings)
        if all(now[key] == before[key] for key in ("equipment", "unlocks_at_play")):
            raise
        until = ", until the next PLAY unlocks it" if now["unlocks_at_play"] else ""
        raise type(err)(f"{err} For now the equipment is {NOW[now['equipment']]}{until}.") from None
    now = state(settings)
    if (now["equipment"], now["diamond_dynasty"]) != (equipment, dd):
        raise ExtrasError(f"Fastball's setup ended without an error, but the change is not in the game; its log is in "
                          f"{Path(settings.setup) / 'logs'}.")
    return warnings


def put_back(settings: Settings, log: Log) -> bool:
    """Unlock the equipment when settings.keep_equipment_unlocked is on and not every item is owned, whatever Fastball's
    options are: a run of its setup (an update, or its own window) locked the items or took them out, or the All
    Equipment mod was on and never played. The equipment tool adds items that are not in the game. True when that was
    needed. For PLAY, before the game files are applied, and for the end of UPDATE EVERYTHING. ExtrasError when it is
    needed and cannot be done. An earlier stop() does not count."""
    if not unlocks_at_play(settings):
        return False
    _check(settings)
    log("The Road to the Show equipment is not unlocked in the game's files; unlocking it ...")
    make_way(settings, log)
    keep_originals(settings, log, lambda *_said: None, lambda: None)
    _run_tool(settings, True, log)
    return True


def unlock_again(settings: Settings, log: Log) -> str:
    """put_back() for PLAY and UPDATE EVERYTHING, which go on when it cannot be done: the sentence saying so, or ""."""
    try:
        put_back(settings, log)
        return ""
    except (ExtrasError, OSError) as err:
        said = f"The Road to the Show equipment is still locked: {err}"
        log(said)
        return said


def tell_server(settings: Settings, exe: Path, profile: Path, log: Log) -> str:
    """Before PLAY starts `exe`: Fastball's card server reads its settings from the mlb.cfg beside the saves' folder
    (tools/packages/ddbridge.py cfg_settings), which is not always the one `exe` reads: the build has its own, and a
    player can keep the saves anywhere. Give that file the same Diamond Dynasty settings, those of the game's menu (F1)
    too. A sentence for the player when Diamond Dynasty is on and that cannot be done, else ""."""
    source, target = Path(exe).parent / "mlb.cfg", Path(profile).parent / "mlb.cfg"
    if os.path.normcase(source.resolve()) == os.path.normcase(target.resolve()):
        return ""
    wanted, there = ({key: value for key, value in _read(path, _settings).items() if key == DYNASTY or
                      key.startswith("DD_")} for path in (source, target))
    if not _is_on(wanted, DYNASTY) and not _is_on(there, DYNASTY):
        return ""
    values = {key: value for key, value in wanted.items() if there.get(key) != value}
    if target.parent.resolve() != Path(settings.game).resolve():   # in the game's own, a line more is the player's
        values.update({key: None for key in there if key not in wanted})
    if not values:
        return ""
    try:
        if builder._games_in(target.parent, unknown=True):
            raise display.DisplayError(f"a game that is running uses {target}.")
        display.write_values([target], values, CFG_NOTE, (CFG_NOTE, SETUP_NOTE))
    except (display.DisplayError, OSError) as err:
        said = f"The Diamond Dynasty settings did not reach its card server: {err}"
        log(said)
        return said if _is_on(wanted, DYNASTY) else ""
    log(f"{target}: the Diamond Dynasty settings of {source}, for the card server")
    return ""


def done_text(equipment: str, dd: bool, warnings: list[str]) -> str:
    """The line for the player after change()."""
    text = f"{DONE[equipment]}, and Diamond Dynasty offline is {'on' if dd else 'off'}."
    return text + (" Not everything went well: " + " ".join(" ".join(w.split()) for w in warnings) if warnings else "")


def _check(settings: Settings) -> None:
    why = _cannot(settings) or fastball.running(settings)
    if why:
        raise ExtrasError(why)


def _remember(settings: Settings, keep: bool, path: Path, log: Log) -> list[str]:
    """Set and save keep_equipment_unlocked; the answer is a warning when it could not be saved."""
    if settings.keep_equipment_unlocked == keep:
        return []
    settings.keep_equipment_unlocked = keep
    try:
        config.save(settings, path)
    except OSError as err:
        said = f"The choice could not be saved in {path} ({err}), so it is forgotten when the manager closes."
        log(said)
        return [said]
    return []


def _in_the_way(settings: Settings) -> tuple[set, list, set]:
    """(the mods with a file of SHARED in the game, every mod, the ones whose files stay). ExtrasError when Play's step
    would refuse to take them out."""
    keys = {packs.key(rel) for rel in SHARED}
    out = {mod_id for key, entry in layer._read_layer(settings).items() if key in keys
           for mod_id in entry.get("from", [])}
    if not out:
        return out, [], set()
    all_mods = mods.load_all(settings)
    keep = {m.id for m in applier.layer_mods(layer.recorded_mods(settings) - out, all_mods, settings)}
    why = launcher.files_block(keep, all_mods, settings)
    if why:
        raise ExtrasError(why)
    return out, all_mods, keep


def check_ahead(settings: Settings) -> None:
    """ExtrasError when make_way() or keep_originals() would refuse this game before a run of the setup without options.
    It only reads."""
    try:
        if _in_the_way(settings)[0]:
            layer.check_recorded(settings)
        if copies_ahead(settings):
            _check_originals(settings, _to_copy(settings))
    except (layer.LayerError, packs.PackError, mods.ManifestError, OSError) as err:
        raise ExtrasError(str(err)) from None


def make_way(settings: Settings, log: Log, progress: Progress | None = None) -> None:
    """Take the game-file mods that are in a file of SHARED out of the game, as an update of a mod does; others stay.
    The equipment tool starts from the game's own files: it would lose such a mod's or take them for the original, and
    the next Play would refuse the file as changed by something else."""
    try:
        out, all_mods, keep = _in_the_way(settings)
        if not out:
            return
        names = ", ".join(sorted({m.id: m.name for m in all_mods}.get(i, i) for i in out))
        log(f"Taking the game files of {names} out first; the next PLAY puts them back.")
        if progress:
            progress.tell("Taking your mods' game files out; the next PLAY puts them back")
        applier.apply([applier.SYNC], all_mods, settings, log, selected=keep)
    except applier.GameRunning as err:
        raise ExtrasError(f"Your mods' game files have to change for this, and {err}.") from None
    except (applier.StepFailed, layer.LayerError, packs.PackError, mods.ManifestError, OSError) as err:
        raise ExtrasError(str(err)) from None


def _to_copy(settings: Settings) -> list[Path]:
    """The files of SHARED whose original the equipment tool has not kept yet."""
    paths = [packs.romfs_root(settings) / rel for rel in SHARED]
    return [path for path in paths if path.is_file() and not path.with_name(path.name + ORIGINAL).exists()]


def copies_ahead(settings: Settings) -> int:
    """How many bytes of the game's own files a run of the setup without options has to copy first; 0 when it adds no
    equipment. For the look at the free space, and to know whether keep_originals() is needed."""
    record = _record(settings)
    if record is None or not _read(record, _steps):
        return 0
    try:
        return sum(path.stat().st_size for path in _to_copy(settings))
    except OSError:
        return 0


def _changed(path: Path, listed: bool) -> bool:
    """Whether the equipment tool has changed this file of SHARED. `listed`: its items are in the item list. The
    equipment list has no mark of its own, but the tool changes it before the item list and puts it back after that."""
    if path.suffix.upper() == ".XML":
        return MARK in path.read_text(encoding="utf-8-sig", errors="replace")
    if path.suffix.upper() != ".TEX":
        return listed
    with open(path, "rb") as f:   # tools/equipment/live_bank.py Table: a head, then one entry for each picture
        head = f.read(0x30)
        return head.startswith(BANK) and PICTURE in f.read(int.from_bytes(head[0x14:0x18], "little") * 0x140)


def _check_originals(settings: Settings, missing: list[Path]) -> None:
    """ExtrasError when one of `missing` (_to_copy) is no original: it has the equipment tool's items already. Where a
    mod's file is on top, the game's own file that the mod layer keeps is looked at: make_way() puts that one back."""
    romfs, folder = packs.romfs_root(settings), layer._layer_folder(settings)
    under = _read(folder / layer.LAYER_RECORD, _backups)

    def own(path: Path) -> Path:
        backup = folder / "romfs" / under.get(packs.key(path.relative_to(romfs).as_posix()), "")
        return backup if backup.is_file() else path
    items = own(romfs / INVENTORY)
    listed = items.is_file() and _changed(items, False)
    for path in missing:
        if _changed(own(path), listed):
            raise ExtrasError(f"{path} has the added equipment in it already, but Fastball's copy of the original "
                              f"({path.name}{ORIGINAL}) is gone. Put the game's original file back first.")


def keep_originals(settings: Settings, log: Log, tell: Callable, check: Callable[[], None]) -> None:
    """Copy each file of SHARED to its .orig, which the equipment tool starts from and puts back one day. The tool makes
    a missing one itself, but trusts any that is there: a stop during its copy (1.4 GB) would leave a damaged one of the
    full size. Here it gets its name when it is whole. The tool takes any file without an .orig for the original; one
    that has its items already is refused here. make_way() comes first: a mod's file is no original either.
    tell(text, bytes done, bytes in all) follows it, check() may raise to stop it."""
    try:
        missing = _to_copy(settings)
        if not missing:
            return
        _check_originals(settings, missing)
        total = sum(path.stat().st_size for path in missing)
        drive, free = fastball._drive(Path(settings.game))
        need = total + fastball.GAME_ROOM
        if free < need:
            raise ExtrasError(f"Adding the equipment needs {fastball.gigabytes(need, up=True)} GB free on drive {drive}, "
                              f"and it has {fastball.gigabytes(free)} GB; free some space there, then try again.")
        log("Keeping a copy of the game's own files that the equipment changes ...")
        done = 0
        for path in missing:
            part = path.with_name(path.name + PART)
            try:
                with open(path, "rb") as src, open(part, "wb") as dst:
                    while True:
                        check()
                        tell("Keeping a copy of the game's own files", done, total)
                        chunk = src.read(16 << 20)
                        if not chunk:
                            break
                        dst.write(chunk)
                        done += len(chunk)
                    check()
                    dst.flush()
                    os.fsync(dst.fileno())
                shutil.copystat(path, part)
                packs._replace(part, path.with_name(path.name + ORIGINAL))
            finally:
                part.unlink(missing_ok=True)   # gone when it got its name
    except OSError as err:
        raise ExtrasError(f"Could not keep a copy of the game's own files ({err}); close anything using them or free "
                          "some space, then try again.") from None


def _setup(settings: Settings, flags: list[str], steps: list[str], log: Log, progress: Progress) -> list[str]:
    """Run Fastball's setup with `flags`; its events and the counts in its log go to `progress`."""
    followers = []

    def tell(text: str, done=None, total=None) -> None:
        for start, title in DOWNLOADS:
            if text.startswith(start) and title in steps:
                progress.step(steps.index(title) + 1, title, len(steps))
        progress.tell(text, done, total)

    def follow(path: Path) -> None:
        followers.append(ddlog.Follower(path, progress))
        followers[-1].start()
    try:
        return fastball.rebuild(settings, log, tell, flags, follow)
    except fastball.Stopped:
        raise Stopped("The change was stopped; what is done so far is kept, and the next try goes on from "
                      "there.") from None
    except fastball.FastballError as err:
        raise ExtrasError(str(err)) from None
    finally:
        for follower in followers:
            follower.stop()


def _unpause(settings: Settings, key: str, log: Log) -> bool:
    """Set `key` to 1 in the game's mlb.cfg when it is there with a 0 (Diamond Dynasty: from the game's menu, F1).
    Whether it did."""
    path = Path(settings.game) / "mlb.cfg"
    cfg = _read(path, _settings)
    if key not in cfg or _is_on(cfg, key):
        return False
    _write_cfg(settings, path, {key: "1"}, log)
    return True


def _pause(settings: Settings, key: str, log: Log) -> None:
    """The 0 that _unpause() changed, after a setup that failed: when the setting is still there, it stays off."""
    path = Path(settings.game) / "mlb.cfg"
    if key in _read(path, _settings):
        _write_cfg(settings, path, {key: "0"}, log)


def _match_build(settings: Settings, had: _Have, packages: bool, dd: bool, log: Log) -> None:
    """Make both settings in the build's mlb.cfg, when there is one, those the setup left in the game's: PLAY only adds
    what that file lacks, and an old 1 would start what is off now. What is off has no line there, not a 0: that would
    count for more than a later choice in Fastball's own window. Only after a change that failed can the game's file have
    on what the build had off with a 0 of its own (the game's menu, F1): that 0 stays."""
    path, own = Path(settings.build_out) / "mlb.cfg", _read(Path(settings.game) / "mlb.cfg", _settings)
    if not path.is_file():
        return
    there, values = _read(path, _settings), {}
    for key, wanted in ((PACKAGES, packages or had.packages), (DYNASTY, dd or had.dynasty)):
        if _is_on(own, key):
            values[key] = "1" if wanted else "0"
        elif key in there and not (key in own and wanted):   # a 0 in the game's file counts without a line here
            values[key] = None
    if any(value != there.get(key) for key, value in values.items()):
        _write_cfg(settings, path, values, log)


def _write_cfg(settings: Settings, path: Path, values: dict, log: Log) -> None:
    why = fastball.running(settings)   # the game writes its mlb.cfg itself; it may have been started meanwhile
    if why:
        raise ExtrasError(why)
    try:
        display.write_values([path], values, CFG_NOTE, (CFG_NOTE, SETUP_NOTE))
    except display.DisplayError as err:
        raise ExtrasError(str(err)) from None
    log(f"{path}: " + ", ".join(f"{key} taken out" if value is None else f"{key}={value}"
                                for key, value in values.items()))


def _run_tool(settings: Settings, own: bool, log: Log, progress: Progress | None = None) -> None:
    """List every item as owned, or as not owned, with the setup's equipment tool. It takes seconds, but some minutes
    the first time in a game folder, for the item pictures (which then stay in its equipment-pictures)."""
    why = fastball.running(settings)   # again: the game may have been started during a long download
    if why:
        raise ExtrasError(why)
    setup, last, job = Path(os.path.abspath(settings.setup)), "", None
    argv = [str(setup / "python" / "python.exe"), "-I", "-X", "utf8", str(setup / TOOL), "install",
            *([] if own else ["--no-own"]), "--game", os.path.abspath(settings.game)]
    try:
        job = procs.Job()
        proc = job.popen(argv, cwd=str(setup), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                         creationflags=fastball.FLAGS | fastball.BELOW_NORMAL)
    except OSError as err:
        if job:
            job.close()
        raise ExtrasError(f"Could not start Fastball's equipment tool ({argv[0]}: {err}).") from None
    try:
        for line in proc.stdout:
            last = line.strip() or last
            log(line.rstrip())
            counted = ddlog.count(line)
            if counted and progress:
                progress.tell(*counted)
        code = proc.wait()
    finally:   # also when log raised: the tool never goes on unseen
        job.close()
        proc.wait()
        proc.stdout.close()
    if code:
        raise ExtrasError(f"Fastball's equipment tool could not {'unlock' if own else 'lock'} the items ({last}); "
                          "close the game and anything using its files, then try again.")


# --- the mod this replaces ---------------------------------------------------------------------
def take_over(settings: Settings, log: Log, settings_path: Path | None = None) -> bool:
    """The All Equipment mod becomes a choice of this module: at the start of the manager, and before PLAY and a change
    as long as something was in the way. A player who has it on keeps the equipment unlocked: nothing in the game is
    changed, keep_equipment_unlocked is set (and saved, as in change()), whatever Fastball's options are, and the mod is
    switched off, so that this happens once and undoes no later choice; the next PLAY unlocks what is not (put_back()).
    Then the mod's folder and record move to <state>/backups, and it leaves the manager's lists. A folder the manager
    never downloaded is a mod maker's own and stays where it is; the manager lists and runs it no more (mods.RETIRED).
    True when the folder was moved, or stays and the mod was on. False when the folder waits for the next time, because
    a game runs, and with nothing changed while a download of mods is not put back yet or a file needed for this cannot
    be read or written. It runs none of Fastball's or the mod's programs."""
    folder, state_dir = Path(settings.mods) / OLD_MOD, Path(settings.state)
    if not os.path.lexists(folder):
        _forget_mod(settings, log)   # what a start that was cut short left
        return False
    if (state_dir / releases.JOURNAL).exists():
        log("The All Equipment mod is put away later: a download is not finished.")
        return False
    try:
        downloaded, on = OLD_MOD in releases.installed(settings), releases._is_on(OLD_MOD, settings)
        if on:
            if _remember(settings, True, Path(settings_path or state_dir / "settings.json"), log):
                return False
            _switch_off(settings)
        if not downloaded:
            if on:
                log(f"The All Equipment mod is part of the manager now ({releases.RETIRED[OLD_MOD]}); {folder} is not "
                    "from a download, so it stays there and is not used.")
            return on
        if procs.running_games():
            log("The folder of the All Equipment mod is put away later: a game is running.")
            return False
        target = _put_away(folder, state_dir / BACKUPS)
    except (releases.ReleaseError, mods.ManifestError, OSError, ValueError) as err:
        log(f"The All Equipment mod is put away later: {err}")
        return False
    log(f"The All Equipment mod is part of the manager now ({releases.RETIRED[OLD_MOD]}); its folder is in {target}.")
    _forget_mod(settings, log)
    return True


def _switch_off(settings: Settings) -> None:
    """Take the old mod out of the mods that are on; without a selection file that is every mod."""
    path = Path(settings.state) / releases.SELECTION
    ids = (json.loads(path.read_text(encoding="utf-8")) if path.exists() else [m.id for m in mods.load_all(settings)])
    config.write_json_atomic(path, [i for i in ids if i != OLD_MOD])


def _put_away(folder: Path, backups: Path) -> Path:
    """Move a mod's folder into `backups`, under a name that is free there; also from another drive."""
    backups.mkdir(parents=True, exist_ok=True)
    target, n = backups / folder.name, 1
    while os.path.lexists(target):
        n += 1
        target = backups / f"{folder.name} ({n})"
    try:
        releases._move(folder, target)
    except OSError as err:
        if err.errno != errno.EXDEV:
            raise
        part = backups / (target.name + ".partial")
        if part.exists():
            releases._rmtree(part)   # of a copy that was cut short; the mod's own folder is whole
        shutil.copytree(folder, part)
        releases._move(part, target)
        releases._rmtree(folder)
    return target


def _forget_mod(settings: Settings, log: Log) -> None:
    """Take the old mod out of the mods that are on, the library's order and the list of downloaded mods, and put its
    record beside its folder. What cannot be written now is done at the next start; an entry without a mod is harmless
    until then."""
    state_dir = Path(settings.state)
    for name, without in ((releases.SELECTION, lambda ids: [i for i in ids if i != OLD_MOD]),
                          (library.LIBRARY, lambda doc: dict(doc, order=[i for i in doc["order"] if i != OLD_MOD])),
                          (releases.INSTALLED, lambda doc: {k: v for k, v in dict(doc).items() if k != OLD_MOD})):
        path = state_dir / name
        try:
            before = json.loads(path.read_text(encoding="utf-8-sig"))
            after = without(before)
            if after != before:
                config.write_json_atomic(path, after)
        except (FileNotFoundError, ValueError, TypeError, KeyError):
            pass   # none, or a damaged one: whoever reads it says so
        except OSError as err:
            log(f"Could not take the All Equipment mod out of {path} ({err}).")
    record = state_dir / OLD_RECORD
    if record.exists():
        try:
            (state_dir / BACKUPS).mkdir(parents=True, exist_ok=True)
            os.replace(record, state_dir / BACKUPS / OLD_RECORD)
        except OSError as err:
            log(f"Could not move {record} ({err}).")
