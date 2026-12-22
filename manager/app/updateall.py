"""UPDATE EVERYTHING: the manager, Fastball, the mods and the game build, in that order, with one press.

steps() says what is left, from the files alone (release.json, the setup's VERSION and files, fastball-install.json,
installed.json, the runtime's mark, the build's record); offer() is that for the page. A Run does it as a session job.
The manager step ends this manager: updater.py puts the new one in place and starts it, and that one goes on.

state/update-all.json carries the request across that restart, and across a failure: {"release" it updates to, "step"
under way, "steps" of the whole job (so "step 3 of 4" stays right after a restart), "warnings" of Fastball's setup to
show at the end}. It is written before each step and removed at the end or by STOP UPDATING. It never says what is
done: the files do. Only a journal of the manager step whose release is this manager's own goes on by itself at start
(at_start); anything else waits for the player, so nothing can start over and over."""
import json
import re
import threading
import time
from pathlib import Path
from typing import Callable

from . import applier, builder, codemods, config, extras, fastball, launcher, mods, releases, selfupdate, toolkit
from .config import Settings
from .progress import Progress, megabytes

STEPS = ("manager", "fastball", "mods", "build")
TITLES = {"manager": "Updating the manager", "fastball": "Updating Fastball", "mods": "Updating your mods",
          "build": "Building the game with your mods"}
STATUS = {"manager": "downloading", "fastball": "downloading", "mods": "downloading", "build": "building"}
STOPPED = "The update was stopped; the steps that were finished are kept."
MODS_BEHIND = " Fastball is updated and your mods are not, so press GET MODS and update them before you play."
CLOSING = "The manager is closing to put the new release in place; it opens again by itself and goes on."
RESTART_WAIT = 2.5     # seconds between "restarting" in /api/state and the end of the server: the page polls every second
NOT_FASTBALLS = "There is no Fastball setup in the Setup folder ({path}); choose the folder with Fastball.exe in SETTINGS."
NOT_INSTALLED = ("Fastball's setup did not install the game in {path}; choose the Game folder in SETTINGS, or install the "
                 "game with Fastball.exe first.")
_COUNTS = ((re.compile(r"\[gen\] emitted (\d+)/(\d+) chunks"), "Translating the code to C"),
           (re.compile(r"\[(\d+)/(\d+)\] "), "Compiling"))   # what recomp/gen.py and ninja print
_PLAIN = (fastball.FastballError, extras.ExtrasError, releases.ReleaseError, toolkit.ToolkitError,
          builder.BuildFailed, applier.GameRunning, applier.StepFailed, mods.ManifestError)   # errors whose first line is a sentence for the player


UNREADABLE = (mods.ManifestError, OSError, ValueError)   # _code_needed's, when a mod.json or a list of mods is damaged


class UpdateFailed(Exception):
    """A step did not finish; the first line names it and says why, for the player."""


class _Refused(Exception):
    """A step may not start; the text says what to do first."""


class _Stop(Exception):
    """STOP UPDATING was pressed."""


# --- the journal ----------------------------------------------------------------------------------------------------
def journal_path(settings: Settings) -> Path:
    return Path(settings.state) / config.UPDATE_ALL


def _journal(settings: Settings) -> dict | None:
    """The journal; None when there is none or what it holds is no journal. OSError while it cannot be read: that says
    nothing about what it holds, so it is never deleted for it."""
    try:
        doc = json.loads(journal_path(settings).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    if not (isinstance(doc, dict) and isinstance(doc.get("release"), str) and doc.get("step") in STEPS):
        return None
    plan, warnings = doc.get("steps"), doc.get("warnings")
    return {"release": doc["release"], "step": doc["step"],
            "steps": [s for s in STEPS if s in plan] if isinstance(plan, list) else [],
            "warnings": [w for w in warnings if isinstance(w, str)] if isinstance(warnings, list) else []}


def drop(settings: Settings) -> bool:
    """Remove the journal; whether there was one."""
    path = journal_path(settings)
    there = path.exists()
    config.remove_file(path)
    return there


def _drop_quietly(settings: Settings, log: Callable = lambda _line: None) -> None:
    """drop() for a journal with nothing left in it: when another program holds it, a later poll or start does it."""
    try:
        drop(settings)
    except OSError as err:
        log(f"Could not delete {journal_path(settings)} ({err}); it is deleted later.")


def _info(settings: Settings) -> dict | None:
    """This manager's release.json; None for a copy that never updates everything: a developer's (no release.json, a
    git checkout, a Fastball source clone in Settings) or one with a Release source of its own (as check_newer).
    ReleaseError when it cannot be read or is damaged: like a journal that cannot be read, no reason to delete one."""
    info = releases.release_info()
    if config.mode(settings) == "dev" or (config.MANAGER / ".git").exists() or settings.release_source:
        return None
    return info


def pending(settings: Settings, info: dict) -> dict | None:
    """The journal when this manager can go on with it: it is for this release, or for a newer one whose manager step
    did not finish."""
    doc = _journal(settings)
    if doc is None or doc["release"] == info["tag"]:
        return doc
    return doc if doc["step"] == "manager" and releases._older(info["tag"], doc["release"]) else None


# --- what is left ---------------------------------------------------------------------------------------------------
def _game_release(settings: Settings) -> str | None:
    """The Fastball release the game folder was last built with; "" when its record does not say (Fastball up to 0.1.5
    named it otherwise), None when Fastball's setup did not install a game there."""
    game = Path(settings.game)
    if not any((game / name).is_file() for name in fastball.RECORDS):
        return None
    try:
        release = json.loads((game / fastball.RECORDS[0]).read_text(encoding="utf-8")).get("release")
    except (OSError, ValueError, AttributeError):
        return ""
    return release if isinstance(release, str) else ""


def _is_setup(settings: Settings) -> bool:
    """The Setup folder is Fastball's, whole or half updated: never another folder that is only named in Settings."""
    return settings.setup is not None and (config.is_setup_folder(settings.setup)
                                           or config.update_was_cut_short(settings.setup))


def _ahead(settings: Settings, want: str) -> bool:
    """The setup or the game is on a newer Fastball than the mods need: it is left alone, and so is the build."""
    have = [_game_release(settings) or ""] + ([fastball._version(Path(settings.setup))] if settings.setup else [])
    needed = toolkit._version(want)
    return needed is not None and any((toolkit._version(v) or ()) > needed for v in have if v)


def _fastball_left(settings: Settings, want: str, quick: bool = False) -> bool:
    if _ahead(settings, want):
        return False
    game = _game_release(settings)
    return (game is not None and game != want) or (
        _is_setup(settings) and not fastball.whole(settings, want, quick))


def _records(settings: Settings) -> dict:
    """releases.installed without the mods that are a part of the manager now: those are not updated."""
    try:
        return {i: tag for i, tag in releases.installed(settings).items() if i not in releases.RETIRED}
    except releases.ReleaseError:
        return {}   # _problem says it


def _code_needed(settings: Settings) -> tuple[bool, set, list]:
    """(whether PLAY starts the build with the mods in it, the mods that are on, every mod), as launcher._play.
    ManifestError, OSError or ValueError when the mods cannot be read."""
    all_mods = mods.visible(mods.load_all(settings), settings)
    selected = codemods.selected_ids(settings, all_mods) & {m.id for m in all_mods}
    selected, settings, problem = launcher.code_ready(selected, all_mods, settings)
    return problem is None and launcher.uses_combined_exe(selected, all_mods, settings), selected, all_mods


def _mods_left(settings: Settings, release: str) -> bool:
    """A downloaded mod, or the runtime the mods run with, is from an older release. Without a downloaded mod the
    runtime matters only when a code mod of the player's own needs it."""
    records, runtime = _records(settings), releases.runtime_release(settings)
    if any(tag != release and not releases._older(release, tag) for tag in records.values()):
        return True
    if runtime == release or (runtime and releases._older(release, runtime)):
        return False
    if records or runtime is None:
        return bool(records)
    try:
        return _code_needed(settings)[0]
    except UNREADABLE:
        return True


def _build_left(settings: Settings, changed: bool, build: dict | None) -> bool:
    """The game with the mods in it has to be built: something before it changes (`changed`), or it is not up to date.
    Also when the mods cannot be read: never skipped, so that the build step says why."""
    if not _records(settings) and releases.runtime_release(settings) is None:
        return False
    try:
        needed, selected, all_mods = _code_needed(settings)
    except UNREADABLE:
        return True
    if not needed:
        return False
    if changed:
        return True
    try:
        state = build or builder.state(settings)
    except builder.BuildFailed:
        return True   # the build step says why
    return launcher.build_needed(state, selected, all_mods)


def steps(settings: Settings, index: dict, newer: dict | None, build: dict | None = None,
          quick: bool = False) -> list[str]:
    """What is left to bring everything to release index["release"] and Fastball index["fastball"], in order. `newer`
    is the newer manager release when there is one (releases.newer_release); `build` builder.state's answer when the
    caller has it. After a step the ones behind it are worked out again: a build is expected when anything before it
    changes, and then may turn out to be up to date. `quick` is fastball.whole's: for the page, never to decide what a
    job does."""
    info = releases.release_info()
    left = ["manager"] if newer and (info is None or info["tag"] != newer["release"]) else []
    want = index["fastball"]
    if _fastball_left(settings, want, quick):
        left.append("fastball")
    if _mods_left(settings, index["release"]):
        left.append("mods")
    if not _ahead(settings, want) and _build_left(settings, bool(left), build):
        left.append("build")
    return left


def _dropped(settings: Settings, index: dict) -> str | None:
    """releases.install updates every downloaded mod or none: the ones this release no longer has, as a sentence."""
    offered = {m["id"] for m in index["mods"]}
    gone = [i for i, tag in _records(settings).items() if tag != index["release"] and i not in offered]
    if not gone:
        return None
    try:
        names = {m.id: m.name for m in mods.load_all(settings)}
    except (mods.ManifestError, OSError):
        names = {}
    gone = [names.get(i, i) for i in gone]
    one = len(gone) == 1
    listed = gone[0] if one else ", ".join(gone[:-1]) + " and " + gone[-1]
    return (f"Release {index['release']} no longer has {listed}, and mods of one release go together; turn "
            f"{'it' if one else 'them'} off and remove {'it' if one else 'them'} on MODS, then update again.")


def _entry(index: dict) -> dict | None:
    """The index's Fastball setup when this manager understands it (releases._fastball_setup_problem)."""
    entry = releases.fastball_setup(index)
    return entry if entry and releases._fastball_setup_problem(entry, index["fastball"]) is None else None


def _problem(settings: Settings, index: dict, left: list[str], quick: bool = False) -> tuple[str, str] | None:
    """(step, what the player has to do before it can work), checked before anything changes; None when all is well.
    What is running is not looked at. With the manager step still ahead only that one counts: the new manager looks at
    the rest after its restart, and may know better. An `index` without "mods" stands in for the release's list when
    that was not read yet; `quick` as in steps()."""
    full = "mods" in index
    if "manager" in left:
        why = selfupdate.can_update(settings)
        if not why and full and releases._file_entry_problem(index.get("manager")):
            why = selfupdate.NO_CHECKED_ZIP
        return ("manager", why) if why else None
    if "fastball" in left or "build" in left:
        step = "fastball" if "fastball" in left else "build"
        if settings.setup is None:
            return step, toolkit.SETUP_UNSET
        if not _is_setup(settings):
            return step, NOT_FASTBALLS.format(path=settings.setup)
    if "fastball" in left:
        try:
            fastball._setup(settings)
        except fastball.FastballError as err:
            return "fastball", str(err)
        if _game_release(settings) is None:
            return "fastball", config.game_problem(settings) or NOT_INSTALLED.format(path=settings.game)
        want, entry = index["fastball"], _entry(index)
        if entry is None and fastball.whole(settings, want, quick):   # only the installer is left: nothing to download
            entry = {"version": want.split("+")[0], "size": 0, "sha256": ""}
        if entry is not None:
            why = fastball.room(settings, entry, quick, copies=extras.copies_ahead(settings))
            if why:
                return "fastball", why
        elif full:   # a release from before the entry: Fastball's own updater does it
            try:
                toolkit.check_versions(settings, index)
            except toolkit.ToolkitError as err:
                return "fastball", str(err)
    try:
        releases.installed(settings)
    except releases.ReleaseError as err:
        return "mods", str(err)
    why = _dropped(settings, index) if "mods" in left and full else None
    return ("mods", why) if why else None


def _known(info: dict, index: dict | None, newer: dict | None) -> dict:
    """The list of the release to update to when `index` is that; else what release.json and the check for a newer
    release say of it: {"release", "fastball"}."""
    release = newer["release"] if newer else info["tag"]
    if index is not None and index["release"] == release:
        return index
    return {"release": release, "fastball": (newer or {}).get("fastball") or info["fastball"]}


def _goal(info: dict, newer: dict | None, doc: dict | None) -> dict | None:
    """The newer manager release: `newer`, or the journal's while the check for one has not answered."""
    if newer is None and doc is not None and doc["release"] != info["tag"]:
        return {"release": doc["release"]}
    return newer


def offer(settings: Settings, index: dict | None, newer: dict | None, build: dict | None = None,
          tidy: bool = False) -> dict | None:
    """For /api/state: {"steps": what the button would do, "cannot": what the player has to do first or None,
    "resume": an update was begun and not finished}. None when there is nothing to offer: a developer copy, or no newer
    manager, no begun update, and the setup and the game are on the Fastball the mods need (or on a newer one). Mods
    or a build that are behind alone are GET MODS' and PLAY's. `index` is the newest release's list when it was read.
    With `tidy` (nothing is running) a journal is deleted when nothing is offered: what was left is done some other
    way. The page asks every few seconds, so the setup's files are judged by the last full look at them."""
    try:
        info = _info(settings)
    except releases.ReleaseError:
        return None
    read, doc = True, None
    if info is not None:
        try:
            doc = pending(settings, info)
        except OSError:
            read = False   # held for a moment: kept, and the next poll reads it
        newer = _goal(info, newer, doc)
        index = _known(info, index, newer)
        if newer or doc or _fastball_left(settings, index["fastball"], quick=True):
            left = steps(settings, index, newer, build, quick=True)
            if left:
                problem = _problem(settings, index, left, quick=True)
                return {"steps": left, "cannot": problem[1] if problem else None, "resume": doc is not None}
    if tidy and read:
        _drop_quietly(settings)
    return None


def _stopped(settings: Settings, release: str, plan) -> str:
    """The line after STOP UPDATING. PLAY refuses a Fastball the mods were not made for, and an update of the mods alone
    is not this button's, so it says what is left to do then."""
    try:
        info = _info(settings)
    except releases.ReleaseError:
        info = None
    behind = (info is not None and info["tag"] == release and "fastball" in plan
              and _game_release(settings) == info["fastball"] and _mods_left(settings, release))
    return STOPPED + (MODS_BEHIND if behind else "")


def forget(settings: Settings) -> str | None:
    """STOP UPDATING for an update that was begun and is not running: its journal goes. The line to show, or None when
    there was none."""
    try:
        doc = _journal(settings)
    except OSError:
        doc = None   # the player asked for it: it goes unread
    line = _stopped(settings, doc["release"], doc["steps"]) if doc else STOPPED
    return line if drop(settings) else None


def at_start(settings: Settings, updated: str | None) -> tuple[str | None, str | None]:
    """For the start of the manager, with what the updater said (selfupdate.recover): ("go on", None) to go on by
    itself, ("error" or "idle", the line to show), or (None, None). It goes on once: as the new manager that its own
    manager step has just put in place. The old manager back in its place says so and stops. A journal that is not for
    this manager, or has nothing left to do, is dropped; one that cannot be read stays."""
    if updated and updated.startswith((selfupdate.STILL_UPDATING, selfupdate.UNDO_FAILED)):
        return None, None   # the manager's own files are not settled: that is shown as it is, and nothing goes on
    try:
        info = _info(settings)
    except releases.ReleaseError as err:
        begun = journal_path(settings).exists()
        return ("error", f"The update that was begun could not go on: {err}") if begun else (None, None)
    try:
        doc = pending(settings, info) if info else None
    except OSError as err:
        return "error", (f"The update that was begun could not go on, because {journal_path(settings)} cannot be read "
                         f"({err}); close what is using it, or delete that file, then start the manager again.")
    if doc is None:
        _drop_quietly(settings)
        return None, None
    if doc["step"] == "manager" and doc["release"] == info["tag"]:
        return "go on", None
    if doc["step"] == "manager" and updated:
        return "error", f"{TITLES['manager']} stopped: {updated}"
    newer = _goal(info, None, doc)
    if not steps(settings, _known(info, None, newer), newer, quick=True):
        _drop_quietly(settings)
        return None, None
    return "idle", f"The update to release {doc['release']} is not finished; GO ON UPDATING does the rest."


# --- the job --------------------------------------------------------------------------------------------------------
class Run:
    """One UPDATE EVERYTHING, for server.App._run_session: calling it does every step and returns the status line, or
    raises UpdateFailed. `take_out(index, settings, log)` takes the old mods' files out of the game before they are
    replaced; `restart()` ends this manager once updater.py waits for it; `plain` are take_out's errors whose text is
    for the player."""

    def __init__(self, settings: Settings, session, newer: dict | None, take_out: Callable, restart: Callable,
                 plain: tuple = (), clock=time.monotonic):
        self.settings, self.session = settings, session
        self._take_out, self._restart = take_out, restart
        self._plain, self._log = (*_PLAIN, *plain, _Refused), session.add
        self._lock = threading.Lock()   # the journal and the flags
        self.stopping = self.restarting = False
        try:
            self._info = _info(settings)
        except releases.ReleaseError as err:
            raise UpdateFailed(f"The update did not start: {err}") from None
        if self._info is None:
            raise UpdateFailed("This is a developer copy of the manager, so it never updates itself.")
        try:
            doc = pending(settings, self._info)
        except OSError as err:
            raise UpdateFailed(f"The update did not start, because {journal_path(settings)} cannot be read ({err}); "
                               "close what is using it, or delete that file, then try again.") from None
        self._newer = _goal(self._info, newer, doc)
        self._release = self._newer["release"] if self._newer else self._info["tag"]
        same = doc if doc and doc["release"] == self._release else {}
        self.warnings = list(same.get("warnings", ()))
        left = steps(settings, _known(self._info, None, self._newer), self._newer, quick=True)   # _work looks again
        self.plan = self._planned(same.get("steps", ()), left)
        self._step = "manager" if self._newer else (left or self.plan or ["mods"])[0 if left else -1]
        self._progress = Progress(len(self.plan) or 1, clock)
        fastball.begin()

    @staticmethod
    def _planned(before, left) -> list[str]:
        return [s for s in STEPS if s in before or s in left]

    def state(self) -> dict:
        """For /api/state while it runs, in place of offer()."""
        return {"steps": list(self.plan), "cannot": None, "resume": False, "running": True,
                "stopping": self.stopping, "restarting": self.restarting}

    def stop(self) -> None:
        """STOP UPDATING: ends a download or Fastball's installer; a swap of files or a build that is under way is
        finished first, and nothing starts after it. The next start of the manager does not go on."""
        try:
            with self._lock:
                self.stopping = True
                drop(self.settings)
        finally:
            fastball.stop()

    # -- reporting ----------------------------------------------------------------------------------------------------
    def _check(self) -> None:
        if self.stopping:
            raise _Stop

    def _tell(self, text: str, done=None, total=None) -> None:
        self._check()
        self._progress.tell(text, done, total)

    def _bytes(self, text: str, done, total) -> None:
        self._tell(*megabytes(text, done, total))

    def _enter(self, step: str) -> None:
        with self._lock:
            self._check()
            self._step = step
            try:
                config.write_json_atomic(journal_path(self.settings), {
                    "release": self._release, "step": step, "steps": self.plan, "warnings": self.warnings})
            except OSError as err:
                raise _Refused(f"{journal_path(self.settings)} cannot be written ({err}); free some disk space, then "
                               "try again.") from None
        number = self.plan.index(step) + 1 if step in self.plan else 1
        self._progress.step(number, TITLES[step], len(self.plan) or 1)

    # -- the work -----------------------------------------------------------------------------------------------------
    def __call__(self, _settings: Settings | None = None) -> str:
        try:
            return self._work()
        except (_Stop, fastball.Stopped):
            _drop_quietly(self.settings, self._log)   # again: stop() may have found it held by another program
            return _stopped(self.settings, self._release, self.plan)
        except Exception as err:   # every failure ends the job with its step's name; the journal stays
            text = str(err).strip() or type(err).__name__
            if not isinstance(err, self._plain):
                text = f"{type(err).__name__}: {text}"
            raise UpdateFailed(f"{TITLES[self._step]} stopped: {text}") from err

    def _work(self) -> str:
        known = _known(self._info, None, self._newer)
        if not self._newer and not steps(self.settings, known, None):
            return self._finish(known)   # the manager was all there was to do: that needs no network
        self.session.progress = self._progress
        self._enter(self._step)   # also ends the one time a new manager goes on by itself
        self._tell("Getting the release's list of mods")
        index = self._index()
        left = steps(self.settings, index, self._newer)
        self.plan = self._planned(self.plan, left)
        problem = _problem(self.settings, index, left)
        if problem:
            self._step = problem[0]
            raise _Refused(problem[1])
        for step in STEPS:
            if step not in steps(self.settings, index, self._newer):
                continue
            self._enter(step)
            self.session.set(STATUS[step], f"{TITLES[step]} ...")
            if step != "manager":
                why = fastball.running(self.settings)
                if why:
                    raise _Refused(why)
            getattr(self, "_" + step)(index)
            if step == "manager":
                return CLOSING
        return self._finish(index)

    def _finish(self, index: dict) -> str:
        """Everything is done but the equipment, which Fastball's setup may have locked again; PLAY tries that too."""
        locked = extras.unlock_again(self.settings, self._log)
        with self._lock:
            _drop_quietly(self.settings, self._log)
        return f"{self._done(index)} {locked}".rstrip()

    def _index(self) -> dict:
        target = dict(self._info, tag=self._release)
        index = releases.fetch_index(self.settings, target, setup=self._newer is None)
        if index["release"] != self._release:
            raise _Refused(f"The list of release {self._release} names release {index['release']}; try again later.")
        return index

    def _done(self, index: dict) -> str:
        """What is true now, and no more: a player without Fastball's setup, or with a newer one, has no step for it."""
        want, tags = index["fastball"], _records(self.settings).values()
        if _game_release(self.settings) == want and fastball.whole(self.settings, want):
            text = f"Everything is up to date: release {self._release} with Fastball {want.split('+')[0]}."
        elif tags and all(tag == self._release for tag in tags):
            text = f"The manager and your mods are from release {self._release} now."
        else:
            text = f"The manager is from release {self._release} now."
        if self.warnings:
            text += " Fastball's setup said: " + " ".join(" ".join(w.split()) for w in self.warnings)
        return text

    def _manager(self, _index: dict) -> None:
        if selfupdate.ready(self.settings) != self._release:
            selfupdate.download(self.settings, self._newer, self._log, progress=self._bytes)
        with self._lock:
            self._check()
            selfupdate.start_updater(self.settings)   # from here on it waits for this manager to end
            self.restarting = True
        self._progress.tell("Closing the manager; it opens again by itself")
        self.session.set("downloading", CLOSING)
        time.sleep(RESTART_WAIT)
        self._restart()

    def _fastball(self, index: dict) -> None:
        settings, want = self.settings, index["fastball"]
        if not fastball.whole(settings, want):
            entry = _entry(index)
            if entry is None:
                toolkit.check_versions(settings, index)   # says how to update Fastball by hand
                raise _Refused("This release does not say which Fastball setup it needs; try again later.")
            new = fastball.get(settings, entry, self._log, self._bytes)
            self._tell(f"Putting Fastball {entry['version']} in place")
            fastball.swap(settings, new, self._log)
        self._check()
        self.session.set("building", f"{TITLES['fastball']} ...")
        # the setup runs its equipment tool again for a new Fastball: a mod still in a file of that tool would make the
        # next PLAY refuse it as changed by something else
        extras.make_way(settings, self._log, self._progress)
        self._check()
        if extras.copies_ahead(settings):
            extras.keep_originals(settings, self._log, self._bytes, self._check)
        self.warnings += fastball.rebuild(settings, self._log, self._tell)
        # the setup and the game; the mods' runtime is the old one until the next step
        toolkit.check_versions(settings, {"fastball": want})

    def _mods(self, index: dict) -> None:
        self._tell("Taking the old mods' files out of the game")
        self._take_out(index, self.settings, self._log)
        self._check()
        releases.install([], index, self.settings, self._log, self._bytes)

    def _build(self, _index: dict) -> None:
        _code_needed(self.settings)   # raises when the mods cannot be read, and names the one
        def log(line: str) -> None:   # never raises: the compiler would be left running
            self._log(line)
            for pattern, text in _COUNTS:
                found = pattern.match(line)
                if found:
                    self._progress.tell(text, int(found[1]), int(found[2]))
        self._tell("Getting the build ready")
        builder.build([], self.settings, log)
