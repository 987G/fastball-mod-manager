"""Play: bring the install in line with the selection, build if needed, start the
mods' local servers, launch the game with the right env, clean up when it exits."""
import os
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Callable

from . import applier, builder, codemods, config, layer, library, mods, mtsm, packs, procs, profiles, savebackups
from .config import Settings

LOG_LINES = 500
SERVER_READY_TIMEOUT = 20.0
STOP_TIMEOUT = 5.0
BUSY = {"applying", "building", "starting", "running",
        "downloading", "removing"}  # the last two: Get mods (server.App.get_mods, remove_mod)


class Session:
    """Status of the current/last Play, shared between the Play thread and the UI."""

    def __init__(self):
        self._lock = threading.Lock()
        self.status = "idle"
        self.message = ""
        self.log: list[str] = []
        self.log_file: Path | None = None
        self.servers: list[subprocess.Popen] = []  # mod servers of the current Play
        self.progress = None  # the bar of a job that has one (progress.Progress); gone when it ends
        self.warning = ""  # what the current Play could not do before it started the game, for its status lines

    def set(self, status: str, message: str = "") -> None:
        with self._lock:
            self.status, self.message = status, message
            if status not in BUSY:
                self.progress = None
        self.add(f"[{status}] {message}" if message else f"[{status}]")

    def add(self, line: str) -> None:
        with self._lock:
            self.log.append(line)
            del self.log[:-LOG_LINES]
            if self.log_file is not None:
                try:
                    self.log_file.parent.mkdir(parents=True, exist_ok=True)
                    with open(self.log_file, "a", encoding="utf-8") as f:
                        f.write(line + "\n")
                except OSError:
                    pass

    def claim(self) -> bool:
        """Mark the session as applying unless a Play is already under way."""
        with self._lock:
            if self.status in BUSY:
                self.message = f"Play is already under way ({self.status})."
                return False
            self.status, self.message = "applying", ""
            return True

    def snapshot(self) -> dict:
        with self._lock:
            return {"status": self.status, "message": self.message, "log": list(self.log),
                    "progress": self.progress.snapshot() if self.progress is not None else None}


class PlayStopped(Exception):
    """Ends a Play with status error and this message (apply_only raises it too)."""


_Stop = PlayStopped


def _norm(value: str) -> str:
    return os.path.normpath(value) if ("/" in value or "\\" in value) else value


def _same_file(a, b) -> bool:
    """Whether two paths name one file: the file system's answer when both exist (8.3
    names, trailing dots, links), else the resolved paths, else the spelled ones."""
    try:
        return os.path.samefile(a, b)
    except (OSError, ValueError):
        pass
    try:
        return (os.path.normcase(str(Path(a).resolve()))
                == os.path.normcase(str(Path(b).resolve())))
    except (OSError, ValueError, RuntimeError):
        return (os.path.normcase(os.path.normpath(str(a)))
                == os.path.normcase(os.path.normpath(str(b))))


def _game_text(game: dict) -> str:
    return f"PID {game['pid']} ({game['exe'] or 'path unknown'})"


MAX_BESIDE = 3  # test copies Play may start next to: the user's game may be the 4th copy (the user, 2026-11-23)


def play_gate(games: list[dict], settings: Settings) -> tuple[str | None, list[dict]]:
    """(block, beside) for the running games: block is why Play cannot start at all;
    beside are the test copies (mlb.exe outside the install and the combined build), up
    to MAX_BESIDE, that Play may start next to as long as no mod files need changing.
    Never more copies than that, never two copies of the user's own game, and a copy
    whose path is unknown blocks."""
    if not games:
        return None, []
    if len(games) > MAX_BESIDE:
        return (f"{len(games)} copies of the game are running; close all but {MAX_BESIDE} first: "
                + ", ".join(_game_text(g) for g in games)), []
    own = (Path(settings.game) / "mlb.exe", Path(settings.build_out) / "mlb.exe")
    if any(not g["exe"] or any(_same_file(g["exe"], exe) for exe in own) for g in games):
        return str(applier.GameRunning(games)), []
    return None, list(games)


def _copies_text(games: list[dict], start: bool = False) -> str:
    """"a test copy (PID ...)" / "2 test copies (PID ..., PID ...)", capitalised to start a sentence."""
    head = ("A test copy" if start else "a test copy") if len(games) == 1 else f"{len(games)} test copies"
    return f"{head} ({', '.join(_game_text(g) for g in games)})"


def play_note(games: list[dict]) -> str | None:
    """The note shown beside an enabled Play while test copies run."""
    if not games:
        return None
    return (f"{_copies_text(games, start=True)} {'is' if len(games) == 1 else 'are'} running; "
            f"Play works if no mod files need changing.")


def missing_needs(selected, all_mods: list, cant_run=frozenset()) -> str | None:
    """Why Play cannot start this selection: the first selected mod (in mod order) that
    needs a mod which is off or missing, as one sentence; None when every need is met.
    A mod in `cant_run` (codemods.cant_run_mods: no switch, it changes nothing) is off for this:
    its own needs don't count, and a need on it is met."""
    by_id = {m.id: m for m in all_mods}
    for mod in all_mods:
        if mod.id not in selected or mod.id in cant_run:
            continue
        for need in mod.needs:
            if need not in by_id:
                return f"{mod.name} needs the mod {need!r}, which is not in the mods folder."
        off = [by_id[n].name for n in mod.needs if n not in selected and n not in cant_run]
        if off:
            return f"{mod.name} needs {' and '.join(off)} switched on."
    return None


def layer_block(selected, all_mods: list, settings: Settings) -> str | None:
    """Why Play cannot start this selection because of game files: a selected mod that cannot be
    switched on here (blocked parts, or an always-off folder), or a script mod whose "touches" names
    a game file a game-file mod also changes. One sentence, None when there is no such problem."""
    ordered = [m for m in library.ordered(all_mods, settings) if m.id in selected]
    for mod in ordered:
        reason = mods.unavailable_reason(mod)
        if reason:
            return reason if reason.startswith(mod.name) else f"{mod.name}: {reason}"
    # only a whole file: pictures, layouts, sounds and roster files are built into the file that is there, the script's
    # (they come out before it runs and go back in on what it made: applier._on_top)
    wanted = [replace(m, textures=None, rosters=None, layouts=None, sounds=None) for m in ordered
              if mods.is_layer_mod(m) and m.romfs is not None]
    by_id = {m.id: m for m in wanted}
    try:
        plan = layer.targets(wanted) if any(m.touches for m in ordered) else {}
    except layer.LayerError as err:   # a picture outside a texture pack folder
        return str(err)
    for mod in ordered:
        for rel in mod.touches if not mods.is_layer_mod(mod) else []:
            target = plan.get(packs.key(rel))
            if target is not None:
                winner = by_id[target.parts[-1].mod_id]
                return f"{mod.name} and {winner.name} both change {rel}; switch one of them off."
    return None


def mtsm_block(selected, all_mods: list, settings: Settings) -> str | None:
    """Why Play cannot start because Mod the Show Manager changed a game file one of the selected
    mods also sets: the layer would take that file's original from the wrong place. One sentence,
    None when there is no such file."""
    found = mtsm.find(settings)
    if found is None or not found.backups:
        return None
    changed = {packs.key(rel) for rel in found.backups}
    wanted = [m for m in library.ordered(all_mods, settings) if m.id in selected and mods.is_layer_mod(m)]
    for k, target in layer.targets(wanted).items():
        if k in changed:
            return (f"Mod the Show Manager changed {target.rel}. "
                    "Press UNDO ITS CHANGES on HOME first, then Play again.")
    return None


def files_block(selected, all_mods: list, settings: Settings) -> str | None:
    """Every check Play makes on the game files of `selected` before it changes any: a mod that
    cannot be switched on or whose script and game files clash (layer_block), a file Mod the Show
    Manager changed (mtsm_block), a file a game-file mod replaces that the game does not have, and
    every texture picture (layer.check_texture_plan: a name the pack has, a format the manager can
    write, a size it can read), every roster file (layer.check_roster_plan: carried out in
    memory; what it cuts, clamps or skips is a note, not a reason to stop) and every layout recipe
    (layer.check_layout_plan), imported font (layer.check_font_plan) and sound put in a bank
    (layer.check_sound_plan). One sentence naming the mods, None when all is well. Remove and
    update share it with Play."""
    why = layer_block(selected, all_mods, settings)
    if why:
        return why
    try:
        why = mtsm_block(selected, all_mods, settings)
        if why:
            return why
        wanted = applier.layer_mods(set(selected), all_mods, settings)
        for mod in wanted:
            rel = next(iter(layer.missing_files(settings, mod)), None)
            if rel is not None:
                return applier.missing_text(mod, rel)
        layer.check_texture_plan(settings, wanted)
        layer.check_roster_plan(settings, wanted)
        layer.check_layout_plan(settings, wanted)
        layer.check_font_plan(settings, wanted)
        layer.check_sound_plan(settings, wanted)
    except (layer.LayerError, packs.PackError, OSError) as err:
        return applier.layer_text(err)
    return None


def code_ready(selected: set[str], all_mods: list, settings: Settings) -> tuple[set[str], Settings, tuple | None]:
    """(the selection and settings Play decides its exe with, why it can't start or None). Unchanged for a game the
    mods' code is made for. For another one (config.code_problem), mods whose code can't run here count as off, as
    HOME shows them, and "always the combined exe" is ignored: Play starts the game's own exe unless a mod that is
    on still needs a build, which could never work."""
    problem = config.code_problem(settings)
    if problem is None:
        return selected, settings, None
    selected = selected - codemods.cant_run_ids(settings, all_mods, builder.builtin_patches(settings))
    settings = replace(settings, always_combined_exe=False)
    return selected, settings, problem if uses_combined_exe(selected, all_mods, settings) else None


def uses_combined_exe(selected: set[str], all_mods: list, settings: Settings) -> bool:
    """Whether Play runs the combined exe: a selected mod has code in it (a runtime
    branch, our own code patches, or a code folder's / someone else's set switched on), or the setting says always. A switch-only runtime (env_on /
    env_off, no branch) switches code the port has built in: the install's exe has it too."""
    if settings.always_combined_exe:
        return True
    imported = None
    for mod in all_mods:
        if mod.id not in selected:
            continue
        if mod.runtime and mod.runtime.get("branch"):
            return True
        if mod.patches or mod.code is not None:
            if imported is None:
                imported = set(codemods.load_state(settings)["imported"])
            if mod.patches and mod.id not in imported:   # our own code patches: as before, without reading them
                return True
            if mod.id in codemods.built_mods(settings, all_mods, set(selected)):
                return True   # someone else's or a code folder's: only with a set switched on
    return False


def build_branches(selected, all_mods: list,
                   settings: Settings | None = None) -> tuple[list[str], frozenset]:
    """(branches, optional) for builder.build: every mod's runtime branch in mod order
    (each once), and those that belong only to mods that are off (the build may leave
    such a branch out when it will not merge). None in player mode: the release's
    prebuilt runtime holds the mods' code. builder.build adds the code menu's branch itself."""
    if settings is not None and config.mode(settings) == "player":
        return [], frozenset()
    branches, required = [], set()
    for mod in all_mods:
        branch = mod.runtime.get("branch") if mod.runtime else None
        if not branch:
            continue
        if branch not in branches:
            branches.append(branch)
        if mod.id in selected:
            required.add(branch)
    return branches, frozenset(b for b in branches if b not in required)


def build_needed(build_state: dict, selected, all_mods: list) -> bool:
    """Whether Play must (re)build: the exe is not up to date, or a selected mod's branch
    was left out of it."""
    if not build_state.get("up_to_date"):
        return True
    branches, optional = build_branches(selected, all_mods)
    return any(b in branches and b not in optional for b in build_state.get("left_out") or {})


def exe_for(selected: set[str], all_mods: list, settings: Settings) -> Path:
    """The exe Play launches for this selection."""
    if uses_combined_exe(selected, all_mods, settings):
        return Path(settings.build_out) / "mlb.exe"
    return Path(settings.game) / "mlb.exe"


def launch_env(selected: set[str], all_mods: list, settings: Settings, profile) -> dict[str, str]:
    """The game's environment: the install's paths, every code patch set's switch ("1" when its
    mod is selected and the set is switched on, codemods.env_values; else "0"), then the manifests'
    env_on / env_off, which win, but not over a set the player switched off (codemods.switched_off)."""
    env = dict(os.environ)
    env["MLB_EXEFS"] = str(Path(settings.game) / "game" / "exefs")
    env["MLB_ROMFS"] = str(Path(settings.game) / "game" / "romfs")
    env["MLB_PROFILE"] = str(profile)
    sets = codemods.plan(settings, all_mods, builder.builtin_patches(settings))
    env.update(codemods.env_values(settings, all_mods, set(selected), sets))
    for mod in all_mods:
        if not mod.runtime:
            continue
        values = mod.runtime.get("env_on" if mod.id in selected else "env_off") or {}
        for key, value in mods.expand(values, mod, settings).items():
            env[key] = _norm(str(value))
    env.update(dict.fromkeys(codemods.switched_off(sets, set(selected), codemods.load_state(settings)), "0"))
    return env


def with_warning(text: str, session: Session) -> str:
    """A status line of Play with the session's warning after it, when there is one."""
    return f"{text} {session.warning}".rstrip()


def _game_argv(exe: Path) -> list[str]:
    return [str(exe)]


def _spawn_server(argv: list[str], cwd: str, env: dict[str, str]) -> subprocess.Popen:
    return subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace",
                            creationflags=subprocess.CREATE_NO_WINDOW)


def _uses_port(cmd) -> bool:
    """Whether a server command is given the Packages port: "{port}" in any of its parts."""
    parts = cmd if isinstance(cmd, list) else [cmd]
    return any(isinstance(part, str) and "{port}" in part for part in parts)


def _start_server(mod, settings: Settings, session: Session,
                  env: dict[str, str]) -> subprocess.Popen:
    """Start the mod's server with the game's environment (MLB_PROFILE, MLB_ROMFS, the
    mods' switches) and wait for its ready line. Only a server given the Packages port
    ({port} in its cmd) needs that port free; one without it (a folder watcher) does not."""
    if _uses_port(mod.server["cmd"]):
        owner = procs.port_owner(settings.packages_port)
        if owner:
            raise _Stop(f"Port {settings.packages_port} is in use by PID {owner}; "
                        f"close that process, then Play again.")
    state = Path(settings.state)
    (state / "logs").mkdir(parents=True, exist_ok=True)
    (state / "profiles" / mod.id).mkdir(parents=True, exist_ok=True)
    cwd = mods.expand(mod.server["cwd"], mod, settings)
    argv = procs.python_argv(mods.expand(mod.server["cmd"], mod, settings))
    ready_text = mod.server["ready"]
    session.add(f"Starting {mod.id} server: {argv}")
    try:
        proc = _spawn_server(argv, cwd, env)
    except OSError as err:
        raise _Stop(f"Cannot start the {mod.id} server: {err}") from err
    ready = threading.Event()

    def read():
        for line in proc.stdout:
            line = line.rstrip("\r\n")
            session.add("[server] " + line)
            if ready_text in line:
                ready.set()
        proc.stdout.close()

    threading.Thread(target=read, daemon=True).start()
    deadline = time.monotonic() + SERVER_READY_TIMEOUT
    while not ready.wait(0.1):
        if proc.poll() is not None:
            reason = f"it exited with code {proc.returncode}"
        elif time.monotonic() >= deadline:
            reason = f"no {ready_text!r} within {SERVER_READY_TIMEOUT:g} s"
        else:
            continue
        _stop_server(proc, session)
        raise _Stop(f"The {mod.id} server did not start ({reason}); see the log.")
    return proc


def _stop_server(proc: subprocess.Popen, session: Session) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    session.add(f"Server PID {proc.pid} stopped (exit code {proc.returncode}).")


def _run_game(exe: Path, env: dict, settings: Settings, session: Session) -> int:
    logs = Path(settings.state) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    with open(logs / "game-stdout.log", "w", encoding="utf-8", errors="replace") as out:
        try:
            game = subprocess.Popen(_game_argv(exe), cwd=str(Path(exe).parent), env=env,
                                    stdout=out, stderr=subprocess.STDOUT,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as err:
            raise _Stop(f"Cannot launch {exe}: {err}") from err
        session.set("running", with_warning(f"The game is running (PID {game.pid}).", session))
        return game.wait()


def _apply_files(selected: set[str], settings: Settings, session: Session,
                 on_applied: Callable[[], None] | None = None,
                 check_needs: bool = True, before: Callable[[list, Path], None] | None = None) -> tuple[list, Path]:
    """Play's steps up to and including the file mods' install/uninstall/sync (game files and
    scripts): (all mods, the profile). `before(all mods, the profile)` runs once nothing stops it, before anything
    changes. Raises _Stop, applier.GameRunning or applier.StepFailed."""
    block, beside = play_gate(procs.running_games(), settings)
    if block:
        raise _Stop(block)
    all_mods = mods.load_all(settings)
    blocked = (check_needs and missing_needs(selected, all_mods, codemods.cant_run_ids(
        settings, all_mods, builder.builtin_patches(settings)))) or files_block(selected, all_mods, settings)
    if blocked:
        raise _Stop(blocked)
    profile = profiles.for_selection(selected, all_mods, settings)
    session.set("applying", "Installing and removing file mods ...")
    steps = applier.plan(selected, all_mods, settings, profile)
    if beside and steps:
        one = len(beside) == 1
        raise _Stop(f"{_copies_text(beside, start=True)} of the game {'is' if one else 'are'} running "
                    f"and mod files need changing; close {'it' if one else 'them'} first, then Play again.")
    if beside:
        session.add(f"No mod files need changing; playing beside {_copies_text(beside)}.")
    if before is not None:
        before(all_mods, profile)
    # The profile exists before any file step writes into it (a step creating part of a
    # missing own profile would stop ensure() from copying the normal one).
    profiles.ensure(profile, settings, session.add)
    try:
        applier.apply(steps, all_mods, settings, session.add, profile, selected)
    finally:
        if on_applied is not None:  # the files may have changed, even on a failed step
            on_applied()
    return all_mods, profile


def _code_clash(selected: set[str], settings: Settings) -> None:
    """Play only (never apply_only, which puts the game back): two of our mods whose switched-on code mods change
    one instruction stop Play before anything changes."""
    try:
        clash = codemods.site_clash(settings, mods.load_all(settings), selected)
    except (patchsets.PatchSetError, mods.ManifestError):
        clash = None   # the build or _apply_files reports an unreadable patch file or manifest itself
    if clash:
        raise _Stop(clash)


def apply_only(selected: set[str], settings: Settings, session: Session,
               on_applied: Callable[[], None] | None = None, check_needs: bool = True) -> None:
    """Play's steps up to and including applier.apply: put the game files (and file mods) in line
    with `selected`, but build nothing and start nothing. check_needs=False skips the "needs a mod
    that is off" check (putting the game back keeps code-only mods whose file mod went off). Raises
    what Play stops on (PlayStopped, applier.GameRunning, applier.StepFailed); the caller reports it.
    A hidden mod (mods.hidden_ids: Developer while Developer tools is off) counts as off."""
    _apply_files(set(selected) - mods.hidden_ids(settings), settings, session, on_applied, check_needs)


def _play(selected: set[str], settings: Settings, session: Session, servers: list,
          on_applied: Callable[[], None] | None = None) -> None:
    _, _, problem = code_ready(selected, mods.load_all(settings), settings)
    if problem:
        raise _Stop(problem[0])   # before any game file changes
    _code_clash(selected, settings)
    from . import extras   # here: extras uses this module
    if extras.unlocks_at_play(settings):   # the first time it can take some minutes
        session.set("applying", "Unlocking the Road to the Show equipment ...")
    session.warning = extras.unlock_again(settings, session.add)   # before the mods' files go on top of its files
    met = [lambda: None]

    def keep_saves(all_mods: list, profile: Path) -> None:
        try:
            savebackups.finish(settings, session.add, playing=profile)
        except savebackups.BackupError as err:
            raise _Stop(str(err)) from err
        said, met[0] = savebackups.before_play(settings, all_mods, selected, profile, session.add,
                                               tell=lambda: session.set("applying", "Backing up your saves ..."))
        if session.message == "Backing up your saves ...":
            session.set("applying", "Installing and removing file mods ...")
        session.warning = f"{session.warning} {said}".strip()

    all_mods, profile = _apply_files(selected, settings, session, on_applied, before=keep_saves)
    selected, settings, _ = code_ready(selected, all_mods, settings)

    exe = exe_for(selected, all_mods, settings)
    if uses_combined_exe(selected, all_mods, settings):
        if build_needed(builder.state(settings), selected, all_mods):
            session.set("building", "Building the combined game exe ...")
            branches, optional = build_branches(selected, all_mods, settings)
            builder.build(branches, settings, session.add, optional=optional)
        builder.stage_runtime(settings, session.add)

    session.warning = f"{session.warning} {extras.tell_server(settings, exe, profile, session.add)}".strip()
    env = launch_env(selected, all_mods, settings, profile)
    _write_music_lookup(selected, all_mods, settings, session)
    cfg = _write_codemods_cfg(selected, all_mods, settings, session, exe, env)
    session.set("starting", "Starting mod servers ...")
    for mod in all_mods:
        if mod.id in selected and mod.server:
            servers.append(_start_server(mod, settings, session, env))

    # Again just before launch: a build can take minutes, and a game started meanwhile
    # (one copy too many, or the user's own) must not get another copy beside it.
    block, _ = play_gate(procs.running_games(), settings)
    if block:
        raise _Stop(block)

    session.add(f"Launching {exe} with profile {profile}")
    met[0]()   # from here on the saves have met these mods
    code = _run_game(exe, env, settings, session)
    session.add(f"The game exited with code {code}.")
    if cfg is not None:
        _read_codemods_cfg(selected, all_mods, settings, session, *cfg)


def _write_music_lookup(selected, all_mods, settings: Settings, session: Session) -> None:
    """Music+'s song list for the game (lookup.tsv); a failure is logged and the game starts with the last one."""
    try:
        from .music import lookup
        if lookup.MOD_ID not in selected:
            return
        lookup.write(settings, set(selected), all_mods)
    except Exception as err:  # noqa: BLE001 - songs must never stop the game from starting
        session.add(f"Could not write Music+'s song list, so the game starts with the last one: {err}")


def _write_codemods_cfg(selected, all_mods, settings: Settings, session: Session, exe: Path,
                        env: dict) -> tuple[Path, str] | None:
    """codemods.cfg beside the combined exe (the code mods' switches and dials for the game's list), each switch as
    the launch environment `env` has it, so the file is what the game runs with; (the folder, the text written), or
    None when the game runs without the combined exe or the file could not be written (logged)."""
    if not uses_combined_exe(selected, all_mods, settings):
        return None
    try:
        sets = codemods.plan(settings, all_mods, builder.builtin_patches(settings))
        text = codemods.cfg_text(settings, all_mods, selected, sets, env=env)
        codemods.write_cfg(Path(exe).parent, text)
    except (OSError, patchsets.PatchSetError) as err:
        session.add(f"Could not write the code mods' settings for the game: {err}")
        return None
    return Path(exe).parent, text


def _read_codemods_cfg(selected, all_mods, settings: Settings, session: Session, folder: Path, written: str) -> None:
    """What the game's code mod list changed, into the CODE MODS switches and dials (logged; never fails Play). A row
    still as it was written is no change."""
    try:
        changes = codemods.read_back(settings, all_mods, selected, folder, written=written)
    except (OSError, ValueError, patchsets.PatchSetError) as err:
        session.add(f"Could not read back the code mods' settings from the game: {err}")
        return
    if changes:
        session.add("Changed in the game's code mod list: " + ", ".join(changes) + ".")


def play(selected: set[str], settings: Settings, session: Session,
         on_applied: Callable[[], None] | None = None) -> None:
    """Run a whole Play synchronously. Never raises: failures end in status error.
    on_applied() is called right after the file mods were applied (or failed to). A hidden mod (mods.hidden_ids:
    Developer while Developer tools is off) counts as off, whatever the selection says."""
    session.log_file = Path(settings.state) / "logs" / "manager.log"
    servers: list[subprocess.Popen] = []
    session.servers, session.warning = servers, ""
    error = None
    try:
        _play(set(selected) - mods.hidden_ids(settings), settings, session, servers, on_applied)
    except _Stop as err:
        error = str(err)
    except (applier.GameRunning, applier.StepFailed, builder.BuildFailed) as err:
        error = str(err)
    except Exception as err:  # OSError, FileNotFoundError, timeouts, bad manifests
        error = f"{type(err).__name__}: {err}"
    finally:
        for proc in servers:
            try:
                _stop_server(proc, session)
            except OSError as err:
                session.add(f"Could not stop server PID {proc.pid}: {err}")
    if error:
        lines = error.strip().splitlines() or ["Play failed."]
        for line in lines[1:]:
            session.add(line)
        session.set("error", lines[0])
    else:
        session.set("idle", with_warning("The game has exited.", session))


def shutdown(session: Session) -> None:
    """Stop the mod servers the current Play started (manager exit: none may outlive it)."""
    for proc in list(session.servers):
        try:
            _stop_server(proc, session)
        except OSError as err:
            session.add(f"Could not stop server PID {proc.pid}: {err}")


def start(selected: set[str], settings: Settings, session: Session,
          on_applied: Callable[[], None] | None = None) -> threading.Thread | None:
    """Run play() in a daemon thread; None (session untouched, but for its message when busy)
    if busy or if the Game folder holds no game."""
    if config.game_problem(settings):
        return None
    if not session.claim():
        return None
    thread = threading.Thread(target=play, args=(set(selected), settings, session, on_applied),
                              daemon=True)
    thread.start()
    return thread
