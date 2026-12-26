"""File mods: real install status, planning, and journaled install/uninstall runs.
A file mod changes game files through its "files" scripts. Game-file mods (romfs, textures,
rosters, layouts: no scripts) are not stepped one by one: one "sync" step builds every game
file from the original plus every switched-on mod (layer.py)."""
import json
import re
import subprocess
from pathlib import Path
from typing import Callable

from . import layer, library, mods, packs, procs
from .config import Settings, write_json_atomic
from .mods import Mod, expand

TAIL_LINES = 20


class GameRunning(Exception):
    """mlb.exe is running; nothing was changed."""

    def __init__(self, games: list[dict]):
        self.games = games
        names = ", ".join(f"PID {g['pid']} ({g['exe'] or 'path unknown'})" for g in games)
        super().__init__(f"the game is running, close it first: {names}")


class StepFailed(Exception):
    """A file mod's install/uninstall/status script exited non-zero or could not start."""

    def __init__(self, mod_id: str, tail: str, what: str = "failed"):
        self.mod_id = mod_id
        self.tail = tail
        super().__init__(procs.failure_text(f"mod {mod_id!r} {what}", tail, TAIL_LINES))


class PackRefused(StepFailed):
    """A game-file pack's step or status that cannot go on; its message is already plain."""

    def __init__(self, mod_id: str, message: str, tail: str | None = None):
        self.mod_id = mod_id
        self.tail = message if tail is None else tail
        Exception.__init__(self, message)


class PackNote(PackRefused):
    """A game-file mod's status that is no error: it is part-way between on and off (`kind`
    "older" or "partly", or "missing": a file it gained is not in the game) and the next Play
    finishes the job. Kind "stale": it is switched on and a layout recipe of it no longer fits
    the game (Play refuses until it is switched off)."""

    def __init__(self, mod_id: str, message: str, kind: str):
        super().__init__(mod_id, message)
        self.kind = kind


SYNC = ("sync", "layer")   # the one step that brings every game-file mod in line (layer.py)


def layer_text(err: Exception) -> str:
    if isinstance(err, (layer.LayerError, packs.PackError)):
        return str(err)
    return f"Cannot read or change the game's files: {err}"   # OSError


def _layer_refused(err: Exception) -> PackRefused:
    return PackRefused("layer", layer_text(err))


def missing_text(mod: Mod, rel: str) -> str:
    return (f"{mod.name} cannot go on: the game has no file {rel}. A game-file mod can only "
            "replace files the game already has; it cannot add new ones.")


def layer_mods(selected: set[str], all_mods: list[Mod], settings: Settings) -> list[Mod]:
    """The game-file mods that go in the game: selected, usable, in library order (later wins)."""
    return [m for m in library.ordered(all_mods, settings)
            if m.id in selected and mods.is_layer_mod(m) and not mods.unavailable_reason(m)]


def _run_layer(layer_list: list[Mod], all_mods: list[Mod], settings: Settings, log) -> tuple[int, str]:
    """The layer sync as _run answers for a script: (0, its log lines)."""
    lines = []

    def say(line: str) -> None:
        lines.append(line)
        if log:
            log(line)

    try:
        layer.sync(settings, layer_list, say, all_mods)
    except (layer.LayerError, packs.PackError, OSError) as err:
        text = layer_text(err)
        raise PackRefused("layer", text, "\n".join(lines + [text])) from err
    return 0, "\n".join(lines)


def _extra(profile) -> dict:
    return {} if profile is None else {"profile": profile}


def _run(mod: Mod, key: str, settings: Settings, log: Callable[[str], None] | None = None,
         profile=None):
    """Run files[key] in files.cwd; return (exit code, combined stdout+stderr).
    {profile} in the command is the profile Play uses (when given).
    A script that cannot start (missing cwd or executable) raises StepFailed."""
    argv = procs.python_argv(expand(mod.files[key], mod, settings, _extra(profile)))
    cwd = expand(mod.files["cwd"], mod, settings, _extra(profile))
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, errors="replace",
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError as err:
        raise StepFailed(mod.id, f"cannot start {key} {argv} in {cwd}: {err}") from err
    lines = []
    for line in proc.stdout:
        line = line.rstrip("\r\n")
        lines.append(line)
        if log:
            log(line)
    proc.stdout.close()
    return proc.wait(), "\n".join(lines)


def _tail(output: str) -> str:
    return "\n".join(output.splitlines()[-TAIL_LINES:])


def layer_status(mod: Mod, settings: Settings, selected: set[str], all_mods: list[Mod]) -> bool:
    """Whether the game-file mod is in the game, built from what is there now. PackNote when it is
    part-way (kind "older", "partly"; "missing": selected, and it replaces a file the game lacks;
    "stale": selected, and a layout recipe of it no longer fits the game's layout), PackRefused when
    something else changed a file it is in or a record cannot be read."""
    try:
        if mod.id in selected and not mods.unavailable_reason(mod):
            rel = next(iter(layer.missing_files(settings, mod)), None)
            if rel is not None:
                raise PackNote(mod.id, missing_text(mod, rel), "missing")
        changed = layer.foreign_files(settings, mod.id)
        if changed:
            raise PackRefused(mod.id, layer._foreign_text(changed[0]))
        if mod.id in selected and mod.layouts is not None and not mods.unavailable_reason(mod):
            try:
                layer.check_layout_plan(settings, [mod])
            except layer.LayerError as err:
                raise PackNote(mod.id, str(err), "stale") from err
        wanted = layer_mods(selected, all_mods, settings)
        state = layer.mod_state(settings, mod, wanted)
        if state == "older" and not any(m.id == mod.id for m in wanted):
            return True   # switched off but still in the game: the next Play puts the originals back
    except (layer.LayerError, packs.PackError, OSError) as err:
        raise PackRefused(mod.id, layer_text(err)) from err
    if state == "older":
        raise PackNote(mod.id, f"An older version of {mod.name} is in the game; the next Play updates "
                       "it (or takes it out if it is switched off).", "older")
    if state == "partly":
        raise PackNote(mod.id, f"Only part of {mod.name} is in the game; the next Play finishes it "
                       "(or takes it out if it is switched off).", "partly")
    return state == "on"


def in_game(mod: Mod, settings: Settings, all_mods: list[Mod], profile=None) -> bool:
    """Whether a mod that is switched off still has files in the game (a script mod's status, also when
    only a part or an older version is there: _present; a game-file mod: recorded by the layer). A mod with no file steps and no game-file parts
    (runtime-only, or an empty new one) has nothing in the game. StepFailed when that cannot be said."""
    if not mod.has_files:
        return False
    if mods.is_layer_mod(mod):
        return layer_status(mod, settings, set(), all_mods)
    return _present(mod, _status(mod, settings, profile))


def is_installed(mod: Mod, settings: Settings, profile=None) -> bool:
    """The status script's answer for `profile`; StepFailed if it fails (its output is
    then no answer). A game-file mod answers itself as if it alone were switched on (see
    layer_status; PackRefused when it cannot say). A mod with no files answers False."""
    if not mod.has_files:
        return False
    if mods.is_layer_mod(mod):
        return layer_status(mod, settings, {mod.id}, [mod])
    return _installed(mod, _status(mod, settings, profile))


def _status(mod: Mod, settings: Settings, profile=None) -> str:
    """What the script mod's status step says; StepFailed when it fails."""
    code, output = _run(mod, "status", settings, profile=profile)
    if code != 0:
        raise StepFailed(mod.id, _tail(output), what=f"status check failed (exit {code})")
    return output


def _installed(mod: Mod, output: str) -> bool:
    return re.search(mod.files["installed_when"], output) is not None


def _present(mod: Mod, output: str) -> bool:
    """Whether any of the script mod's files are in the game: all of them ("installed_when"), or, when the mod says how
    its status tells that, some or an older version's ("present_when"), as after an update until the next Play."""
    some = mod.files.get("present_when")
    return _installed(mod, output) or (isinstance(some, str) and re.search(some, output) is not None)


def _on_top(steps: list[tuple[str, str]], by_id: dict[str, Mod], settings: Settings) -> set[str]:
    """The game-file mods that are in the game now in a file that a script of `steps` changes ("touches"). They have to
    come out before it runs: it would take their file for the game's own, or put the game's over theirs. A script mod
    that does not say which files it changes may change any, so then it is every one of them."""
    scripts = [by_id[step[1]] for step in steps if step != SYNC and step[1] in by_id]
    if any(not mod.touches for mod in scripts):
        return layer.recorded_mods(settings)
    keys = {packs.key(rel) for mod in scripts for rel in mod.touches}
    if not keys:
        return set()
    return {mod_id for k, entry in layer._read_layer(settings).items() if k in keys for mod_id in entry.get("from", [])}


def plan(selected: set[str], all_mods: list[Mod], settings: Settings,
         profile=None) -> list[tuple[str, str]]:
    """Steps that bring every file mod's real state in line with `selected`.
    A script mod whose last step was interrupted or failed (journal) gets a step toward the
    selection whatever its status says: the status reads one marker, the scripts change
    several files, so a half-done step can look done. Journal ids that are no script mod
    are ignored, and so are mods that are a part of the manager now (mods.RETIRED). A mod that is off is
    uninstalled when any of its files are in the game (_present). Game-file mods get one ("sync", "layer")
    step when the layer would change (or its last run did not finish), and when apply() has to take one of
    them out for a script (_on_top) and it is to stay."""
    pending = pending_from_journal(settings)
    redo = {mod_id for action, mod_id in pending if (action, mod_id) != SYNC}
    uninstalls, installs = [], []
    for mod in all_mods:
        if not mod.has_files or mods.is_layer_mod(mod) or mod.id in mods.RETIRED:
            continue
        if mod.id in redo:
            if mod.id in selected:
                installs.append(("install", mod.id))
            else:
                uninstalls.append(("uninstall", mod.id))
            continue
        status = _status(mod, settings, profile)
        if mod.id in selected:
            if not _installed(mod, status):
                installs.append(("install", mod.id))
        elif _present(mod, status):
            uninstalls.append(("uninstall", mod.id))
    wanted = layer_mods(selected, all_mods, settings)
    try:
        for mod in wanted:
            rel = next(iter(layer.missing_files(settings, mod)), None)
            if rel is not None:
                raise PackRefused(mod.id, missing_text(mod, rel))
        sync = (SYNC in pending or layer.needs_sync(settings, wanted)
                or bool(_on_top(uninstalls + installs, {m.id: m for m in all_mods}, settings) & {m.id for m in wanted}))
    except (layer.LayerError, packs.PackError, OSError) as err:
        raise _layer_refused(err) from err
    return uninstalls + installs + ([SYNC] if sync else [])


def _journal_path(settings: Settings) -> Path:
    return Path(settings.state) / "journal.json"


def _write_journal(settings: Settings, entries: list[dict]) -> None:
    write_json_atomic(_journal_path(settings), entries)


def apply(steps: list[tuple[str, str]], all_mods: list[Mod], settings: Settings,
          log: Callable[[str], None], profile=None, selected: set[str] | None = None) -> None:
    """Run each step's script in order ({profile} = `profile`), journaling it before and after.
    The ("sync", "layer") step builds the game files of the `selected` mods (required with it).
    Game-file mods that lie over a file one of the scripts changes come out first (_on_top); the sync
    step puts back those that stay, or without one the next Play does.
    Refuses (GameRunning) before touching anything while mlb.exe runs and there are
    steps; with no steps it changes nothing (not even the journal) and never refuses.
    Stops at the first failing step (StepFailed). Steps an earlier apply left
    unfinished or failed stay in the journal until this apply has run a step for that mod."""
    if not steps:
        return
    games = procs.running_games()
    if games:
        raise GameRunning(games)
    by_id = {m.id: m for m in all_mods}
    if SYNC in steps and selected is None:
        raise ValueError("apply needs `selected` to run the layer sync")
    for action, mod_id in steps:
        if (action, mod_id) != SYNC and mod_id in by_id and mods.is_layer_mod(by_id[mod_id]):
            raise ValueError(f"{mod_id} is a game-file mod: take it out with the layer sync step")

    try:
        out = _on_top(steps, by_id, settings)
        if any(action == "install" for action, _mod_id in steps) and any(layer.foreign_files(settings, i) for i in out):
            out = set()   # an uninstall once ran over a pack's file (up to 2026.12.20): this install puts right what the
            #               pack was laid over, and only then can the pack come out
        stay = layer.recorded_mods(settings) - out if out else set()
    except layer.LayerError as err:
        raise _layer_refused(err) from err
    order = [(step, selected) for step in steps]
    if out:
        log(f"Taking the game files of {', '.join(sorted(by_id[i].name if i in by_id else i for i in out))} out first.")
        order.insert(0, (SYNC, stay))

    def carries(e) -> bool:   # an unfinished step of a script mod, or of the layer
        step = tuple(e["step"])
        if step == SYNC:
            return True
        mod = by_id.get(step[1])
        return mod is not None and mod.has_files and not mods.is_layer_mod(mod) and mod.id not in mods.RETIRED

    carried = [e for e in _pending_entries(settings) if carries(e)]
    entries = list(carried)
    for (action, mod_id), chosen in order:
        step = (action, mod_id)
        entries = [e for e in entries
                   if not (any(e is c for c in carried)
                           and (tuple(e["step"]) == SYNC) == (step == SYNC)
                           and e["step"][1] == mod_id)]
        entry = {"step": [action, mod_id], "status": "running", "output": ""}
        entries.append(entry)
        _write_journal(settings, entries)
        try:
            if step == SYNC:
                code, output = _run_layer(layer_mods(chosen, all_mods, settings), all_mods,
                                          settings, log)
            else:
                code, output = _run(by_id[mod_id], action, settings, log, profile)
        except StepFailed as err:
            entry["output"] = err.tail
            entry["status"] = "failed"
            _write_journal(settings, entries)
            raise
        entry["output"] = output
        entry["status"] = "done" if code == 0 else "failed"
        _write_journal(settings, entries)
        if code != 0:
            raise StepFailed(mod_id, _tail(output))


def _pending_entries(settings: Settings) -> list[dict]:
    """Journal entries still marked running or failed, with their status and output."""
    try:
        entries = json.loads(_journal_path(settings).read_text(encoding="utf-8"))
        pending = [{"step": [str(e["step"][0]), str(e["step"][1])], "status": e["status"],
                    "output": e.get("output", "")}
                   for e in entries if e.get("status") in ("running", "failed")]
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
        return []
    return pending


def pending_from_journal(settings: Settings) -> list[tuple[str, str]]:
    """Steps that did not finish: the last apply started them but never finished
    (crash, kill, power loss), or they failed. Play redoes each such mod."""
    return [tuple(e["step"]) for e in _pending_entries(settings)]
