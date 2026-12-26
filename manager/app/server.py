"""The manager's local HTTP API (127.0.0.1 only), the game art and the web page."""
import json
import os
import re
import shutil
import socket
import tempfile
import threading
import time
import uuid
from dataclasses import fields, replace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import (actions, applier, builder, codemods, config, display, extras, fastball, gamecard, lastgame, launcher,
               layer, library, mods, mtsm, packs, patchsets, procs, profiles, progress, releases, rosters, selfupdate,
               share, shared, transfer, updateall)
from . import features as feature_list
from . import musicapi   # the MUSIC+ tab: every /api/music/ request
from . import createapi   # GAME FILES and TEXTURES screens: every /api/create/ request
from . import samples     # SAMPLE MODS: /api/samples, /api/samples/make
from . import plainchanges   # SHOW CHANGES in plain words
from . import savebackups, supportapi   # REPORT A PROBLEM and SAVE BACKUPS: /api/report/, /api/saves
from .config import Settings

HOST = "127.0.0.1"
WEB = config.MANAGER / "web"
ART_NAME = re.compile(r"^[A-Z0-9_]+$")
CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                 ".js": "text/javascript; charset=utf-8", ".png": "image/png",
                 ".svg": "image/svg+xml", ".webp": "image/webp"}
LOGS = {"server": "packages-server.log", "build": "build.log", "manager": "manager.log"}
ART_FILE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


PING = {"app": "show-mod-manager"}  # GET /api/ping: a second start knows the port is ours


def _url_id(mod_id: str) -> str:
    """A mod id (its folder name, spaces, "+" and brackets included) as one URL path part."""
    return quote(mod_id, safe="")


def art_url(mod) -> str | None:
    """Where the page gets a mod's picture: its own image file, or a game art name from CROSS/LIVE."""
    if mod.art_file:
        return f"/modart/{_url_id(mod.id)}"
    if isinstance(mod.art, str) and ART_NAME.match(mod.art):
        return f"/art/{mod.art}"
    return None
MAX_LOG_LINES = 2000
PARTS = ("files", "runtime", "patches", "server", "profile")  # a release mod's parts, in chip order
BUSY_WORDS = {"applying": "mod files are being installed", "building": "the game is being built",
              "starting": "the game is starting", "running": "the game is running",
              "downloading": "mods are being downloaded", "removing": "a mod is being removed"}
MAX_BODY = 64 * 1024
MAX_CODE_BODY = 4 * codemods.MAX_PATCH_BYTES   # POST /api/code/add carries a patch file's text (JSON-escaped)
MAX_UPLOAD = 1 << 30  # bytes in one uploaded zip
UPLOAD_CHUNK = 1 << 20
UPLOAD_KEEP = 86400.0  # seconds an unused upload stays in state/uploads
UPLOAD_ID = re.compile(r"^[0-9a-f]{32}$")
NAME_MAX = 60  # characters in a mod's name or author
ILLEGAL_IN_FOLDER = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
            *(f"LPT{i}" for i in range(1, 10))}
DRAIN_TIMEOUT = 5.0  # seconds to wait for a refused request's body
GAMES_TTL = 2.0
NEWER_EVERY = 3600.0  # seconds: the check for a newer release on GitHub runs at most this often
NEWER_RETRY = 300.0  # seconds: how soon it may run again after a check that failed (offline)
SHARED_TTL = 600.0  # seconds the lists of shared mods are kept before GET MODS fetches them again
SAVE_ZIP_LOCK = threading.Lock()   # SAVE AS ZIP: one at a time (state/exports/<id>.zip is shared)


GUIDES = (config.MANAGER / "guides", config.MANAGER / "docs" / "public" / "guides")


class BadRequest(Exception):
    """A request the client got wrong: answered with `code` (400) and this message."""

    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


def tail(path: Path, count: int) -> list[str]:
    """The last `count` lines of a text file, reading backwards from its end."""
    try:
        f = open(path, "rb")
    except OSError:
        return []
    with f:
        f.seek(0, os.SEEK_END)
        pos, data = f.tell(), b""
        while pos > 0 and data.count(b"\n") <= count:
            step = min(65536, pos)
            pos -= step
            f.seek(pos)
            data = f.read(step) + data
    lines = data.decode("utf-8", errors="replace").splitlines()
    return lines[-count:]


def validate_settings(changes, current: Settings) -> Settings:
    """`current` with the keys of a partial settings object applied; BadRequest if invalid."""
    if not isinstance(changes, dict):
        raise BadRequest("settings must be a JSON object")
    values = {}
    for key, value in changes.items():
        try:
            values[key] = config.check_value(key, value)
        except ValueError as err:
            raise BadRequest(str(err)) from None
    return replace(current, **values)


def settings_json(settings: Settings) -> dict:
    return {f.name: (str(v) if isinstance(v := getattr(settings, f.name), Path) else v)
            for f in fields(Settings)}


def _and(names: list[str]) -> str:
    return ", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else "".join(names)


def catalog_mod(entry: dict, records: dict, here: dict, on: set, release: str) -> dict:
    """One mod of a release's index as the picker shows it. The index comes from the network:
    only checked text, sizes and shapes reach the page (it draws them as text, never HTML).
    `here` maps the mods on this PC to their own versions (mod.json, or None). The entry's
    version is the mod's own (tools/package.py) or, for a mod without one and in older releases,
    the release tag: own_version is it only in the first case; local_version is the installed
    mod's own version."""
    mod_id = entry["id"]
    art, parts, sections = entry.get("art"), entry.get("parts"), entry.get("features")
    try:
        card = mods.clean_card_text(entry.get("card"))
    except ValueError:
        card = None
    try:
        version = mods.clean_version(entry.get("version"))
    except ValueError:
        version = ""
    installed = mod_id in records and mod_id in here
    return {"id": mod_id, "name": entry["name"],
            "version": version, "own_version": version if version not in ("", release) else None,
            "local_version": here[mod_id] if installed else None,
            "description": (entry["description"] if isinstance(entry.get("description"), str)
                            else ""),
            "art_url": f"/art/{art}" if isinstance(art, str) and ART_NAME.match(art) else None,
            "size": entry["size"],
            "parts": [p for p in PARTS if p in parts] if isinstance(parts, list) else [],
            "card_text": card,
            "features": sections if sections and feature_list.valid(sections) else None,
            "installed": installed, "installed_release": records[mod_id] if installed else None,
            "update": installed and records[mod_id] != release,
            "on": installed and mod_id in on}


class _Stopped(Exception):
    """Ends a Get mods or Remove with status error: its first line is the status line, the
    rest goes to the log."""


OTHER_WAY_BACK = "What going back does has changed since you were asked, so nothing was started; press the button again."


class SelectionError(Exception):
    """selection.json exists but cannot be read: every mod counts as off, Play is refused."""


# errors whose first line is already a plain sentence for the player (no class name in front)
PLAIN_ERRORS = (releases.ReleaseError, applier.GameRunning, applier.StepFailed, _Stopped,
                SelectionError, launcher.PlayStopped, layer.LayerError, transfer.TransferError,
                mtsm.MtsmError, codemods.CodeModError, updateall.UpdateFailed, extras.ExtrasError, savebackups.BackupError)


def _error_text(err: Exception) -> str:
    """An error as the player reads it; its first line becomes the status line."""
    text = str(err).strip() or type(err).__name__
    return text if isinstance(err, PLAIN_ERRORS) else f"{type(err).__name__}: {text}"


class App:
    """Everything the handlers share: settings, the Play/build session, caches."""

    def __init__(self, settings: Settings, settings_path: Path, web: Path = WEB):
        self.settings_path = Path(settings_path)
        self.settings = config.with_found_game(settings, self.settings_path)
        self.web = Path(web)
        self.session = launcher.Session()
        self._lock = threading.Lock()
        self._installed: dict[str, bool | None] = {}
        self._status_errors: dict[str, str] = {}  # mod id -> why its status check failed
        self._status_notes: dict[str, str] = {}  # mod id -> a pack part-way: "older" or "partly"
        self._refreshes = 0  # installed-status refreshes started
        self._shown = 0  # the refresh whose answers are cached
        self._games: tuple[float, list] = (0.0, [])
        self._kinds: dict[str, list[str]] = {}  # mod id -> what it changes (a walk of its folders)
        self._wins: dict[str, dict[str, int]] = {}  # winner id -> {loser name: files it wins}
        self._mtsm: dict | None = None  # what Mod the Show Manager left in the game folder
        self._newer: dict | None = None  # the last check's newer release (/api/state)
        self._index: dict | None = None  # the newest release's list as that check read it (updateall.offer)
        self.updating: updateall.Run | None = None  # UPDATE EVERYTHING while it runs
        self.changing: threading.Event | None = None  # a change of OFFLINE EXTRAS while it runs; set: it is to stop
        self._extras_failed: str | None = None  # the line the last such change ended with, when it failed
        self._extras_seen: dict | None = None  # extras.state's last answer
        self._newer_at: float | None = None  # when that check started (time.monotonic)
        self._newer_wait = NEWER_EVERY  # seconds before the next check: NEWER_RETRY after a failure
        self.httpd: ThreadingHTTPServer | None = None  # set by make_server
        self.quit = threading.Event()  # set by POST /api/quit; main() then exits
        self._shared: tuple[float, list] | None = None  # (when, the lists of shared mods)
        self._shared_lock = threading.Lock()   # one fetch of the lists at a time
        self._adding = threading.Lock()        # one shared mod added at a time
        self.net_opener = None                 # tests: stands in for the network (shared.py's opener)
        self.support = supportapi.Support(self)
        self._clean_uploads()

    # selection -------------------------------------------------------------
    def _selection_path(self) -> Path:
        return Path(self.settings.state) / "selection.json"

    def selected(self, all_mods) -> list[str]:
        """Selected mod ids in mod order; no selection file yet means every mod.
        SelectionError when the file exists but is unreadable or not a list of ids."""
        path = self._selection_path()
        try:
            ids = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return [m.id for m in all_mods]
        except (OSError, ValueError) as err:
            raise SelectionError(self._selection_problem(f"cannot read it ({err})")) from err
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise SelectionError(self._selection_problem("it is not a list of mod ids"))
        chosen = set(ids)
        return [m.id for m in all_mods if m.id in chosen]

    def _selection_problem(self, why: str) -> str:
        return (f"The mod selection {self._selection_path()} is broken: {why}. Every mod "
                "counts as off and Play is refused until you switch a mod on or off.")

    def _selected_or_none(self, all_mods) -> list[str]:
        """selected(), with an unreadable selection read as no mods (for display only)."""
        try:
            return self.selected(all_mods)
        except SelectionError:
            return []

    def select(self, body) -> dict:
        if not isinstance(body, dict) or not isinstance(body.get("id"), str) \
                or type(body.get("on")) is not bool:
            raise BadRequest('expected {"id": str, "on": bool}')
        all_mods = mods.load_all(self.settings)   # the hidden ones too: their lines in selection.json are kept
        chosen_mod = next((m for m in mods.visible(all_mods, self.settings) if m.id == body["id"]), None)
        if chosen_mod is None:
            raise BadRequest(f"unknown mod {body['id']!r}")
        reason = mods.unavailable_reason(chosen_mod) if body["on"] else None
        if reason:
            raise BadRequest(reason)
        with self._lock:
            chosen = set(self._selected_or_none(all_mods))  # a broken file starts from none
            (chosen.add if body["on"] else chosen.discard)(body["id"])
            ids = [m.id for m in all_mods if m.id in chosen]
            config.write_json_atomic(self._selection_path(), ids)
        return {"selected": ids}

    # installed-status cache ------------------------------------------------
    def refresh_installed(self) -> None:
        """Run every mod's status script (slow) and cache the answers, unless a
        refresh started later has already cached newer ones."""
        with self._lock:
            self._refreshes += 1
            generation = self._refreshes
        try:   # a hidden mod (mods.hidden_ids) counts as off, as at Play
            all_mods = mods.visible(mods.load_all(self.settings), self.settings)
        except (mods.ManifestError, OSError):
            return
        result, errors, notes = {}, {}, {}
        no_game = config.game_problem(self.settings) is not None  # nothing to check against
        profile = self._current_profile(all_mods)  # a mod's status may depend on it
        selected = set(self._selected_or_none(all_mods))
        kinds = {m.id: mods.kinds(m) for m in all_mods}
        wins = {} if no_game else self._wins_over(all_mods, selected)
        found = None if no_game else self._mtsm_summary()
        for mod in all_mods:
            if not mod.has_files or no_game:
                result[mod.id] = None
                continue
            try:
                if mods.is_layer_mod(mod):   # its state depends on the selection and the library order
                    result[mod.id] = applier.layer_status(mod, self.settings, selected, all_mods)
                else:
                    result[mod.id] = (applier.is_installed(mod, self.settings, profile) if mod.id in selected
                                      else applier.in_game(mod, self.settings, all_mods, profile))
            except applier.PackNote as note:  # a pack part-way: the next Play finishes it
                result[mod.id] = None
                if note.kind == "stale":  # a layout recipe that no longer fits: Play refuses it
                    errors[mod.id] = str(note)
                elif note.kind != "missing":
                    notes[mod.id] = note.kind
                elif mod.id in selected:  # it gained a file the game lacks: Play refuses to switch it on
                    errors[mod.id] = str(note)
                else:  # ... but takes the older version out
                    notes[mod.id] = "older"
            except Exception as err:  # a status script that fails or cannot run: unknown
                result[mod.id] = None
                errors[mod.id] = str(err)
        with self._lock:
            if generation > self._shown:
                self._shown = generation
                self._installed, self._status_errors, self._status_notes = result, errors, notes
                self._kinds, self._wins, self._mtsm = kinds, wins, found

    def refresh_in_background(self) -> None:
        threading.Thread(target=self.refresh_installed, daemon=True).start()

    # a newer release on GitHub ------------------------------------------------
    def check_newer(self) -> None:
        """Ask GitHub whether a newer release is out (releases.newer_release) and keep the answer
        for /api/state. After a good check the next one waits NEWER_EVERY seconds; after a failed
        one (offline) only NEWER_RETRY, and the last good answer stays. A dev copy never asks and
        shows nothing: no release.json beside the manager, a Fastball source clone in Settings,
        or a Release source of its own."""
        settings = self.settings
        try:
            info = releases.release_info()
        except releases.ReleaseError:
            info = None
        if info is None or config.mode(settings) == "dev" or settings.release_source:
            with self._lock:
                self._newer = self._index = None
            return
        source = self._newer_source(settings)
        with self._lock:
            now = time.monotonic()
            if self._newer_source(self.settings) != source or (
                    self._newer_at is not None and now - self._newer_at < self._newer_wait):
                return
            self._newer_at, self._newer_wait = now, NEWER_EVERY  # stamped first: one check at a time
        failed = object()  # newer_release answers `last` when the check fails
        lists = []
        newer = releases.newer_release(settings, info, last=failed, seen=lists.append)
        with self._lock:
            if self._newer_source(self.settings) != source:
                # Release source or the Fastball clone changed while it ran: its answer is stale,
                # and update_settings already cleared the line and the stamp
                return
            if newer is failed:
                self._newer_wait = NEWER_RETRY
            else:
                self._newer, self._index = newer, lists[0] if lists else None

    @staticmethod
    def _newer_source(settings: Settings) -> tuple:
        """What a newer-release answer depends on in Settings: a change of any other setting (a
        port, the game folder) leaves a check under way valid."""
        return settings.release_source, settings.recomp, config.mode(settings)

    def check_newer_in_background(self) -> None:
        threading.Thread(target=self.check_newer, daemon=True).start()

    def _games_running(self) -> list:
        stamp, games = self._games
        if time.monotonic() - stamp > GAMES_TTL:
            games = procs.running_games()
            self._games = (time.monotonic(), games)
        return games

    # endpoints -------------------------------------------------------------
    def state(self, refresh: bool) -> dict:
        if refresh:
            self.refresh_installed()
        session = self.session.snapshot()
        out = {"session": {"status": session["status"], "message": session["message"],
                           "last_line": session["log"][-1] if session["log"] else None,
                           "progress": session["progress"]},
               "games_running": self._games_running(), "mode": config.mode(self.settings),
               "newer_release": self._newer, "game_problem": config.game_problem(self.settings),
               "update": {"cannot": selfupdate.can_update(self.settings), "ready": selfupdate.ready(self.settings)},
               "extras": self._extras()}
        block, beside = launcher.play_gate(out["games_running"], self.settings)
        out["play_block"] = config.NO_GAME_PLAY if out["game_problem"] else block
        out["play_note"] = launcher.play_note(beside)
        try:   # a hidden mod (mods.hidden_ids) has no row, is not counted and is not in "selected"
            all_mods = mods.visible(mods.load_all(self.settings), self.settings)
        except (mods.ManifestError, OSError) as err:
            return dict(out, mods=[], selected=[], build=None, profile=None, error=str(err),
                        update_all=self._update_offer(None), go_back=self._back_offer(None))
        try:
            selected = self.selected(all_mods)
        except SelectionError as err:
            selected, out["error"] = [], str(err)
        # Skip the journal while a Play/build is under way: a read could collide with
        # its atomic write (Windows), and an in-progress step reads as interrupted.
        redo = (set() if session["status"] in launcher.BUSY else
                {mod_id for _, mod_id in applier.pending_from_journal(self.settings)})
        names = {m.id: m.name for m in all_mods}
        place = {m.id: i for i, m in enumerate(library.ordered(all_mods, self.settings))}
        try:
            downloaded = set(releases.installed(self.settings))
        except releases.ReleaseError:
            downloaded = {m.id for m in all_mods}   # unreadable list: /api/mods/info refuses every mod
        dev = config.mode(self.settings) == "dev"
        on_now = {m.id: m.id in selected and not mods.unavailable_reason(m) for m in all_mods}
        from . import rostereditor   # a mod that brings whole roster files: what the ROSTERS screen does with it
        saving = rostereditor.saving_to(self.settings)
        out["mods"] = [{"id": m.id, "name": m.name, "description": m.description, "art": m.art,
                        "on": on_now[m.id],
                        "editable": m.id not in downloaded and not (dev and bool(m.runtime)),
                        "installed": self._installed.get(m.id),
                        "status_error": self._status_errors.get(m.id),
                        "status_note": self._status_notes.get(m.id),
                        "redo": m.has_files and not mods.is_layer_mod(m) and m.id in redo,
                        "has_files": m.has_files, "has_runtime": bool(m.runtime),
                        "branch": (m.runtime or {}).get("branch") or None,
                        "has_server": bool(m.server), "own_profile": m.profile == "own",
                        "has_patches": bool(m.patches), "has_code": m.code is not None,
                        "art_url": art_url(m),
                        "card_url": f"/modcard/{_url_id(m.id)}" if m.card else None,
                        "card_text": m.card_text, "features": m.features, "version": m.version,
                        "needs": [{"id": n, "name": names.get(n, n), "on": n in selected}
                                  for n in m.needs],
                        "folders": list(m.folders), "author": m.author,
                        "jerseys": mods.has_jerseys(m), "keep_normals": m.keep_normals,
                        "kinds": self._kinds_of(m), "preview": m.preview is not None,
                        "blocked": mods.blocked_reason(m), "always_off": m.always_off,
                        "roster_note": rostereditor.roster_note(m, on_now[m.id], saving),
                        "position": place[m.id], "wins_over": self._wins.get(m.id, {}),
                        "pending": self._pending(m, on_now[m.id], m.id in redo)}
                       for m in all_mods]
        out["pending_changes"] = sum(m["pending"] for m in out["mods"])
        out["mtsm"] = self._mtsm
        out["selected"] = selected
        try:
            out["build"] = builder.state(self.settings)
        except builder.BuildFailed as err:
            out["build"] = {"error": str(err)}
        out["update_all"], out["go_back"] = self._update_offer(out["build"]), self._back_offer(out["build"])
        cant_run = set((out["build"] or {}).get("code_cant_run") or ())   # only code mods, none can run here
        for m in out["mods"]:
            m["code_cant_run"] = m["id"] in cant_run
        problem = config.code_problem(self.settings)
        out["code_problem"] = problem[0] if problem else None
        ready = launcher.code_ready(set(selected), all_mods, self.settings)   # what Play would start, and why not
        if ready[2] and not out["play_block"]:
            out["play_block"] = problem[1]
        out["play_block"] = (out["play_block"] or launcher.missing_needs(set(selected), all_mods, cant_run)
                             or launcher.layer_block(set(selected), all_mods, self.settings))
        out["profile"] = str(profiles.for_selection(set(selected), all_mods, self.settings))
        out["saves"] = self.support.state(out["profile"])
        out["game_card"] = gamecard.card(ready[1], ready[0], all_mods, self._installed)
        return out

    def play(self) -> tuple[int, dict]:
        busy = self._busy("play") if self.updating or self.changing else None   # None: that job ended just now
        if busy:
            return busy
        if config.game_problem(self.settings):
            return HTTPStatus.CONFLICT, {"error": config.NO_GAME_PLAY}
        if self.session.status not in launcher.BUSY:
            self._take_over()
        try:
            selected = set(self.selected(mods.visible(mods.load_all(self.settings), self.settings)))
        except SelectionError as err:
            return HTTPStatus.CONFLICT, {"error": str(err)}
        thread = launcher.start(selected, self.settings, self.session,
                                on_applied=self.refresh_in_background)
        if thread is None:
            return HTTPStatus.CONFLICT, {"error": self.session.message}
        snap = self.session.snapshot()
        return HTTPStatus.ACCEPTED, {"status": snap["status"], "message": snap["message"]}

    def build(self) -> tuple[int, dict]:
        busy = self._busy("build") if self.updating or self.changing else None
        if busy:
            return busy
        settings = self.settings
        all_mods = mods.visible(mods.load_all(settings), settings)
        branches, optional = launcher.build_branches(set(self._selected_or_none(all_mods)),
                                                     all_mods, settings)
        if not self.session.claim():
            return HTTPStatus.CONFLICT, {"error": self.session.message}
        self.session.log_file = Path(settings.state) / "logs" / "manager.log"
        self.session.set("building", "Building the combined game exe ...")

        def run():
            try:
                builder.build(branches, settings, self.session.add, optional=optional)
            except Exception as err:  # BuildFailed, OSError, ...
                lines = str(err).strip().splitlines() or [type(err).__name__]
                for line in lines[1:]:
                    self.session.add(line)
                self.session.set("error", lines[0])
            else:
                self.session.set("idle", "The combined game exe is built.")

        threading.Thread(target=run, daemon=True).start()
        snap = self.session.snapshot()
        return HTTPStatus.ACCEPTED, {"status": snap["status"], "message": snap["message"]}

    def _busy(self, what: str) -> tuple[int, dict] | None:
        """A 409 answer for `what` while a Play/build is under way, else None."""
        status = self.session.status
        if self.updating:
            stop = "STOP GOING BACK" if self.updating.back else "STOP UPDATING"
            return HTTPStatus.CONFLICT, {"error": f"Cannot {what} while {self.doing(status)}; wait for it to finish, or "
                                                  f"press {stop}."}
        if self.changing:
            return HTTPStatus.CONFLICT, {"error": f"Cannot {what} while {self.doing(status)}; wait for it to finish, "
                                                  "or press STOP in SETTINGS > OFFLINE EXTRAS."}
        if status in launcher.BUSY:
            return HTTPStatus.CONFLICT, {"error": f"Cannot {what} while {status}; wait for it "
                                                  "to finish."}
        return None

    def doing(self, status: str) -> str:
        """The busy session in words: "the game is being built"."""
        if self.updating:
            return "Fastball is being changed to an older one" if self.updating.back else "everything is being updated"
        return "the offline extras are being changed" if self.changing else BUSY_WORDS.get(status, status)

    # release mods: the picker's list, Get mods, Remove ------------------------------
    def catalog(self) -> tuple[int, dict]:
        """The mods of the release this manager downloads from, and which of them are here.
        Opening GET MODS also looks for a newer release (at most once an hour)."""
        self.check_newer_in_background()
        settings = self.settings
        try:
            index = releases.fetch_index(settings, releases.release_info())
        except releases.ReleaseError as err:
            return HTTPStatus.BAD_GATEWAY, {"error": str(err)}
        try:
            records = releases.installed(settings)
        except releases.ReleaseError as err:
            return HTTPStatus.CONFLICT, {"error": str(err)}
        try:
            all_mods = mods.load_all(settings)
        except (mods.ManifestError, OSError):
            all_mods = []
        here, on = {m.id: m.version for m in all_mods}, set(self._selected_or_none(all_mods))
        release, hidden = index["release"], mods.hidden_ids(settings)
        return HTTPStatus.OK, {"release": release, "mods": [
            catalog_mod(m, records, here, on, release) for m in index["mods"]
            if m.get("id") not in hidden and m.get("id") not in releases.RETIRED]}

    def get_mods(self, body) -> tuple[int, dict]:
        ids = body.get("ids") if isinstance(body, dict) else None
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise BadRequest('expected {"ids": [mod id, ...]}')
        hidden = mods.hidden_ids(self.settings)   # GET MODS never offers them
        if ids and all(i in hidden for i in ids):
            raise BadRequest("That mod is not offered here.")
        retired = next((i for i in ids if i in releases.RETIRED), None)
        if retired is not None:
            raise BadRequest(releases.RETIRED_TEXT.format(releases.RETIRED[retired]))
        ids = [i for i in ids if i not in hidden]
        refused = self._refused("download mods")
        if refused:
            return refused
        count = len(set(ids))
        message = (f"Downloading {count} mod{'s' * (count != 1)} ..." if count
                   else "Updating your mods ...")
        return self._run_session("downloading", message, self._get_mods, list(ids))

    def remove_mod(self, body) -> tuple[int, dict]:
        mod_id = body.get("id") if isinstance(body, dict) else None
        if not isinstance(mod_id, str) or not mod_id:
            raise BadRequest('expected {"id": str}')
        try:
            name = next((m.name for m in mods.load_all(self.settings) if m.id == mod_id), mod_id)
        except (mods.ManifestError, OSError):
            name = mod_id
        refused = self._refused("remove a mod")
        if refused:
            return refused
        return self._run_session("removing", f"Removing {name} ...", self._remove_mod, mod_id)

    def _refused(self, what: str) -> tuple[int, dict] | None:
        """Play's busy rule: a 409 while the Game folder holds no game, while the game runs
        (play_gate) or a Play, build, download or removal is under way; else None, with the
        session claimed for `what`."""
        if config.game_problem(self.settings):
            return HTTPStatus.CONFLICT, {"error": config.NO_GAME_PLAY}
        block, _ = launcher.play_gate(procs.running_games(), self.settings)
        if block:
            return HTTPStatus.CONFLICT, {"error": f"Cannot {what} now: {block}."}
        if not self.session.claim():
            status = self.session.status
            return HTTPStatus.CONFLICT, {"error": f"Cannot {what} while "
                                                  f"{self.doing(status)}; wait for "
                                                  "that to finish, then try again."}
        return None

    def _run_session(self, status: str, message: str, work, *args) -> tuple[int, dict]:
        """Run work(settings, *args) in a thread as the claimed session. What it returns is
        the status line when it ends; an error's first line is (the rest goes to the log).
        The installed-status cache is refreshed after it either way."""
        settings = self.settings
        self.session.log_file = Path(settings.state) / "logs" / "manager.log"
        self.session.set(status, message)

        def run():
            try:
                done = work(settings, *args)
            except Exception as err:  # every failure ends the session with its message
                lines = _error_text(err).splitlines()
                for line in lines[1:]:
                    self.session.add(line)
                self.session.set("error", lines[0])
            else:
                self.session.set("idle", done)
            finally:
                self.refresh_in_background()

        threading.Thread(target=run, daemon=True).start()
        snap = self.session.snapshot()
        return HTTPStatus.ACCEPTED, {"status": snap["status"], "message": snap["message"]}

    def _get_mods(self, settings: Settings, ids: list[str]) -> str:
        log = self.session.add
        log("Getting the release's list of mods ...")
        index = releases.fetch_index(settings, releases.release_info())
        self._take_out_before_update(index, settings, log)
        releases.install(ids, index, settings, log)
        self._switch_on(ids)
        if not ids:
            return f"Your mods are from release {index['release']} now."
        names = {m["id"]: m["name"] for m in index["mods"]}
        return f"Downloaded {_and([names.get(i, i) for i in dict.fromkeys(ids)])}."

    def _take_out_before_update(self, index: dict, settings: Settings, log) -> None:
        """Run the uninstall step (the old version's) of every downloaded mod this release
        updates whose files are in the game, so the next Play installs the new version.
        _Stopped, before anything is downloaded, when one fails."""
        records, release = releases.installed(settings), index["release"]
        all_mods = mods.load_all(settings)
        pending = {mod_id for _, mod_id in applier.pending_from_journal(settings)}
        steps, names, layer_ids = [], {}, set()
        for mod in all_mods:
            if not mod.has_files or records.get(mod.id) in (None, release) or mod.id in releases.RETIRED:
                continue
            layered = mods.is_layer_mod(mod)
            if (layered or mod.id not in pending) and not self._files_in_game(
                    mod, settings, "updated", all_mods):
                continue
            if layered:   # game-file mods come out together, in one layer sync
                layer_ids.add(mod.id)
            else:
                steps.append(("uninstall", mod.id))
            names[mod.id] = mod.name
        keep = None
        if layer_ids:
            steps.append(applier.SYNC)
            keep = self._layer_keep(layer_ids, all_mods, settings, "Nothing was downloaded.")
        if not steps:
            return
        log(f"Taking the old files of {_and(list(names.values()))} out of the game before "
            "the update ...")
        try:
            applier.apply(steps, all_mods, settings, log, selected=keep)
        except applier.StepFailed as err:
            who = (_and([names[i] for i in names if i in layer_ids]) if err.mod_id == "layer"
                   else names.get(err.mod_id, err.mod_id))
            raise _Stopped(f"Updating {who} stopped: taking its "
                           "old files out of the game failed, so nothing was downloaded.\n"
                           f"{err}") from None
        except applier.GameRunning as err:
            raise _Stopped(f"Updating {_and(list(names.values()))} needs the game closed, so "
                           f"nothing was downloaded: {err}.") from None

    def _layer_keep(self, out_ids: set[str], all_mods: list, settings: Settings, nothing: str) -> set[str]:
        """The game-file mods that stay in the game when `out_ids` come out: the ones the layer
        record lists now (not the selection: a switch not yet played stays unplayed), in library
        order, that still exist and can be used. _Stopped, with nothing changed, when Play's own
        checks (launcher.files_block) refuse that set."""
        try:
            recorded = layer.recorded_mods(settings) - out_ids
        except layer.LayerError as err:
            raise _Stopped(str(err)) from None
        keep = {m.id for m in applier.layer_mods(recorded, all_mods, settings)}
        why = launcher.files_block(keep, all_mods, settings)
        if why:
            raise _Stopped(f"{why} {nothing}")
        return keep

    @staticmethod
    def _files_in_game(mod, settings: Settings, what: str, all_mods: list) -> bool:
        try:
            return applier.in_game(mod, settings, all_mods)
        except applier.StepFailed as err:
            raise _Stopped(f"Cannot tell whether {mod.name}'s files are in the game, so it was "
                           f"not {what}.\n{err}") from None

    def _switch_on(self, ids: list[str]) -> None:
        """Downloaded mods start switched on (with no selection file yet, every mod is)."""
        with self._lock:
            if not ids or not self._selection_path().exists():
                return
            chosen = self._selected_or_none(mods.load_all(self.settings))
            config.write_json_atomic(self._selection_path(),
                                     chosen + [i for i in dict.fromkeys(ids) if i not in chosen])

    def _remove_mod(self, settings: Settings, mod_id: str) -> str:
        """Its uninstall step first when its files are in the game, then releases.remove."""
        log = self.session.add
        all_mods = mods.load_all(settings)
        mod = next((m for m in all_mods if m.id == mod_id), None)
        name = mod.name if mod else mod_id
        if mod is not None and mod_id in self._selected_or_none(all_mods):
            raise _Stopped(f"{name} is switched on; turn it off first, then remove it.")
        if mod is not None and mod.has_files and mod_id in releases.installed(settings):
            pending = {i for _, i in applier.pending_from_journal(settings)}
            layered = mods.is_layer_mod(mod)
            if (mod_id in pending and not layered) or self._files_in_game(
                    mod, settings, "removed", all_mods):
                log(f"Taking {name}'s files out of the game ...")
                try:
                    if layered:   # the layer puts the originals back, with this mod left out
                        applier.apply([applier.SYNC], all_mods, settings, log,
                                      selected=self._layer_keep({mod_id}, all_mods, settings,
                                                                f"{name} was not removed."))
                    else:
                        applier.apply([("uninstall", mod_id)], all_mods, settings, log)
                except applier.StepFailed as err:
                    raise _Stopped(f"Taking {name}'s files out of the game failed, so it was "
                                   f"not removed.\n{err}") from None
        releases.remove(mod_id, settings, log)
        return f"Removed {name}."

    # what Play would change, the library order, what wins ----------------------------------
    def _kinds_of(self, mod) -> list[str]:
        """What a mod changes (walks its folders): from the last status refresh, else worked out once."""
        kinds = self._kinds.get(mod.id)
        if kinds is None:
            kinds = self._kinds[mod.id] = mods.kinds(mod)
        return kinds

    def _pending(self, mod, on: bool, redo: bool) -> bool:
        """Whether Play would change this mod's files: from the cached status answers and the
        selection as it is now (a switch counts at once, before the next refresh)."""
        if not mod.has_files:
            return False
        note, result = self._status_notes.get(mod.id), self._installed.get(mod.id)
        if redo or note in ("older", "partly"):
            return True
        return result is not None and result != on

    def _original_sizes(self, plan: dict) -> dict[str, int]:
        romfs, sizes = packs.romfs_root(self.settings), {}
        for k, target in plan.items():
            try:
                sizes[k] = (romfs / target.rel).stat().st_size
            except OSError:
                pass
        return sizes

    def _plan(self, chosen: list):
        """The game files the mods in `chosen` (library order) build, merges marked."""
        plan = layer.targets(chosen)
        layer.mark_mergeable(plan, self._original_sizes(plan))
        layer.resolve_sounds(self.settings, plan)   # bank sounds counted by waveform ("#12" and its name are one)
        return plan

    def _wins_over(self, all_mods: list, selected: set[str]) -> dict[str, dict[str, int]]:
        """{winner id: {loser's name: files the winner takes from it}} for the mods switched on."""
        try:
            plan = self._plan(applier.layer_mods(selected, all_mods, self.settings))
            wins = layer.wins(plan, layer.team_table(self.settings) if layer.has_rosters(plan) else None)
        except (OSError, layer.LayerError, packs.PackError):
            return {}
        names = {m.id: m.name for m in all_mods}
        return {w: {names.get(i, i): n for i, n in losers.items()} for w, losers in wins.items()}

    def _mtsm_summary(self) -> dict | None:
        try:
            found = mtsm.find(self.settings)
        except OSError:
            return None
        if found is None:
            return None
        return {"backups": len(found.backups), "exe_swapped": found.exe_swapped,
                "startup_file": found.startup_file, "mods": len(found.mods)}

    def _mod(self, mod_id, code: int = 400):
        """The mod with this id; BadRequest (`code`) when there is none."""
        if not isinstance(mod_id, str) or not mod_id:
            raise BadRequest('expected {"id": str}')
        mod = next((m for m in mods.load_all(self.settings) if m.id == mod_id), None)
        if mod is None:
            raise BadRequest(f"There is no mod {mod_id!r}.", code)
        return mod

    def mod_changes(self, query: dict) -> dict:
        """The game files a mod changes and who wins each, as if it were switched on."""
        all_mods = mods.load_all(self.settings)
        mod = self._mod(query.get("id", [""])[0], 404)
        out = {"files": []}
        if mods.is_layer_mod(mod):
            chosen = set(self._selected_or_none(all_mods)) | {mod.id}
            try:
                out = self._changes(mod, all_mods, chosen)
            except (layer.LayerError, packs.PackError, OSError) as err:
                raise BadRequest(f"The changes of {mod.name} cannot be worked out: {err}",
                                 HTTPStatus.CONFLICT) from None
        out["lines"] = plainchanges.lines(out["files"])   # the same rows in plain words, raw paths on hover
        out["note"] = plainchanges.note(mod, bool(out["files"]))
        return out

    @staticmethod
    def _roster_file(part) -> tuple[list, list]:
        """A roster file's teams (rosters.summary) and the notes it gets without the game's files."""
        try:
            doc = rosters.load(part.source)
        except rosters.RecipeError as err:
            return [], [f"{part.detail} {err}, so it was skipped."]
        except OSError as err:
            return [], [f"{part.detail} can't be opened ({err.strerror or err}), so it was skipped."]
        return rosters.summary(doc), rosters.check_doc(doc, part.detail)

    def _changes(self, mod, all_mods: list, chosen: set) -> dict:
        wanted = [m for m in library.ordered(all_mods, self.settings)
                  if m.id in chosen and mods.is_layer_mod(m)
                  and (m.id == mod.id or not mods.unavailable_reason(m))]
        names = {m.id: m.name for m in all_mods}
        files = []
        plan = self._plan(wanted)
        table = layer.team_table(self.settings) if layer.has_rosters(plan) else None
        roster_files = set()
        run_notes = None   # {roster file: notes} from Play's in-memory run, made when first needed
        for target in plan.values():
            ids = [p.mod_id for p in target.parts]
            if mod.id not in ids:
                continue
            if any(p.kind == "roster" for p in target.parts):   # one row per roster file, not per database
                for part in target.parts:
                    if part.mod_id != mod.id or part.kind != "roster" or part.source in roster_files:
                        continue
                    roster_files.add(part.source)
                    before, after = layer.roster_contest(target, part, table)
                    teams, notes = self._roster_file(part)
                    if run_notes is None:
                        try:
                            run_notes = layer.roster_file_notes(self.settings, wanted)
                        except (layer.LayerError, packs.PackError, OSError):
                            run_notes = {}   # the game's roster files can't be read: the file's own notes only
                    notes = run_notes.get(str(part.source), notes)
                    files.append({"path": f"rosters/{part.detail}", "kind": "roster", "merged": False,
                                  "wins_over": [names.get(i, i) for i in before],
                                  "loses_to": [names.get(i, i) for i in after], "teams": teams,
                                  "notes": notes})
                if not any(p.mod_id == mod.id and p.kind == "file" for p in target.parts):
                    continue
            if any(p.mod_id == mod.id and p.kind == "font" for p in target.parts):   # imported fonts: one row
                if target.rel.upper().endswith(".TEX"):   # the letter table's row says it for the sheet too
                    if not any(p.mod_id == mod.id and p.kind != "font" for p in target.parts):
                        continue
                else:
                    before, after = layer.font_contest(target, mod.id)
                    files.append({"path": target.rel, "kind": "layout", "merged": target.merged,
                                  "wins_over": [names.get(i, i) for i in before],
                                  "loses_to": [names.get(i, i) for i in after],
                                  "changes": layer.font_changes(self.settings, target, mod.id)})
                    continue
            if any(p.mod_id == mod.id and p.kind == "sound" for p in target.parts):   # sounds in a bank: one row
                before, after = layer.sound_contest(target, mod.id)
                files.append({"path": target.rel, "kind": "layout", "merged": target.merged,
                              "wins_over": [names.get(i, i) for i in before],
                              "loses_to": [names.get(i, i) for i in after],
                              "changes": layer.sound_changes(self.settings, target, mod.id)})
                continue
            if any(p.kind == "layout" for p in target.parts):   # whole files, then recipes on top
                before, after = layer.layout_contest(target, mod.id)
                files.append({"path": target.rel, "kind": "layout", "merged": target.merged,
                              "wins_over": [names.get(i, i) for i in before],
                              "loses_to": [names.get(i, i) for i in after],
                              "changes": layer.layout_changes(self.settings, target, mod.id)})
                continue
            if any(p.mod_id == mod.id and p.kind == "texture" for p in target.parts):
                before, after = layer.texture_contest(target, mod.id)
                files.append({"path": target.rel, "kind": "texture", "merged": target.merged,
                              "wins_over": [names.get(i, i) for i in before],
                              "loses_to": [names.get(i, i) for i in after],
                              "textures": layer.texture_changes(self.settings, target, mod.id)})
                continue
            mine = next(p for p in target.parts if p.mod_id == mod.id and p.kind == "file")
            rel = Path(mine.source).relative_to(mod.romfs).as_posix()
            merged = target.merged
            if any(p.kind == "texture" for p in target.parts):   # a whole pack, other mods' pictures on top:
                ids = [p.mod_id for p in target.parts if p.kind == "file"]   # whole files decide who wins
                merged = target.merged and len(set(ids)) == 1
            elif any(p.kind == "roster" for p in target.parts):   # roster files on top: whole files decide
                ids = [p.mod_id for p in target.parts if p.kind == "file"]
            winner = ids[-1] == mod.id and not merged
            loses = ids[-1] != mod.id and not merged
            before = [i for i in dict.fromkeys(ids) if i != mod.id]
            files.append({"path": rel, "kind": mods._path_kind(rel), "merged": merged,
                          "wins_over": [names.get(i, i) for i in before] if winner else [],
                          "loses_to": [names.get(ids[-1], ids[-1])] if loses else []})
        return {"files": sorted(files, key=lambda f: f["path"])}

    def library_move(self, body) -> dict:
        if not isinstance(body, dict) or not isinstance(body.get("id"), str) \
                or not isinstance(body.get("to"), str):
            raise BadRequest('expected {"id": str, "to": "up"|"down"|"top"|"bottom"}')
        all_mods = mods.load_all(self.settings)
        with self._lock:
            try:
                order = library.move(all_mods, self.settings, body["id"], body["to"])
            except ValueError as err:
                raise BadRequest(str(err)) from None
        self.refresh_in_background()
        return {"order": order}

    def library_all(self, body) -> dict:
        """Every mod on (but the ones that cannot be switched on) or every mod off. A mod that is not listed
        (mods.visible) keeps its line in selection.json as it was."""
        if not isinstance(body, dict) or type(body.get("on")) is not bool:
            raise BadRequest('expected {"on": bool}')
        everything = mods.load_all(self.settings)
        all_mods = mods.visible(everything, self.settings)
        cant_run = (codemods.cant_run_ids(self.settings, all_mods, builder.builtin_patches(self.settings))
                    if body["on"] else set())   # no switch on MODS: ALL ON leaves it off
        chosen = {m.id for m in all_mods if body["on"] and not mods.unavailable_reason(m) and m.id not in cant_run}
        chosen |= set(self._selected_or_none(everything)) - {m.id for m in all_mods}
        ids = [m.id for m in everything if m.id in chosen]
        with self._lock:
            config.write_json_atomic(self._selection_path(), ids)
        self.refresh_in_background()
        return {"selected": ids}

    # making, editing and removing mods ------------------------------------------------------
    @staticmethod
    def _clean_name(value, what: str = "name", empty_ok: bool = False) -> str:
        if not isinstance(value, str):
            raise BadRequest(f"The {what} must be text.")
        value = value.strip()
        if not (value or empty_ok) or len(value) > NAME_MAX or not value.isprintable():
            raise BadRequest(f"The {what} must be {'at most' if empty_ok else '1 to'} {NAME_MAX} "
                             "characters, with nothing unprintable in it.")
        return value

    def new_mod(self, body) -> dict:
        """An empty mod folder (mod.json only), named after the mod."""
        name = self._clean_name(body.get("name") if isinstance(body, dict) else None)
        base = ILLEGAL_IN_FOLDER.sub("", name).strip(" .")
        if not base or base.split(".")[0].upper() in RESERVED:
            raise BadRequest("That name cannot be used as a folder name; try another.")
        root = Path(self.settings.mods)
        root.mkdir(parents=True, exist_ok=True)
        transfer.keep_selection(self.settings)   # a new mod starts switched off
        folder_name, n = base, 1
        while True:
            try:
                (root / folder_name).mkdir()
                break
            except FileExistsError:
                n += 1
                folder_name = f"{base} ({n})"
        config.write_json_atomic(root / folder_name / "mod.json",
                                 {"name": name, "author": "", "version": "1"})
        self.refresh_in_background()
        return {"id": folder_name}

    def samples_list(self) -> dict:
        return samples.listing(self.settings, mods.load_all(self.settings))

    def samples_make(self, body) -> tuple[int, dict]:
        """Make one sample mod: switched off, last in the library. Refused (nothing made) while Play or a build
        runs, or when samples.make says why not."""
        if not isinstance(body, dict) or not isinstance(body.get("id"), str):
            raise BadRequest('expected {"id": a sample, "club": a club for Old-Time Look}')
        with self._lock:
            busy = self._busy("make a sample mod")
        if busy:
            return busy
        # made outside the request lock (Fireball waits on the texture worker); samples.make takes its own lock and
        # builds in a work folder, so a Play starting meanwhile sees the mod only once it is complete
        try:   # samples.make writes the selection file (new mods start off) only when it makes one
            made = samples.make(self.settings, mods.load_all(self.settings), body["id"],
                                {"club": body.get("club")}, pictures=createapi._pictures(self))
        except samples.SampleError as err:
            return HTTPStatus.CONFLICT, {"error": str(err)}
        with self._lock:
            try:
                library.move(mods.load_all(self.settings), self.settings, made, "bottom")
            except (ValueError, mods.ManifestError, OSError):
                pass   # the order is only where it shows; the mod is made
        self.refresh_in_background()
        return HTTPStatus.OK, {"id": made}

    def mod_info(self, body) -> dict:
        keys = ("id", "name", "author", "version", "description")
        if not isinstance(body, dict) or not all(isinstance(body.get(k), str) for k in keys):
            raise BadRequest('expected {"id", "name", "author", "version", "description"}, all text')
        mod = self._mod(body["id"])
        keep = body.get("keep_normals")
        if keep is not None and not isinstance(keep, bool):
            raise BadRequest("keep_normals must be true or false")
        if keep is not None and not mods.has_jerseys(mod):
            raise BadRequest(f"{mod.name} has no jersey pictures, so it has no stitching to keep or take out.")
        name = self._clean_name(body["name"])
        author = self._clean_name(body["author"], "author", empty_ok=True)
        try:
            version = mods.clean_version(body["version"])
        except ValueError as err:
            raise BadRequest(str(err)) from None
        if len(body["description"]) > 4000:
            raise BadRequest("The description must be at most 4000 characters.")
        try:
            downloaded = mod.id in releases.installed(self.settings)
        except releases.ReleaseError as err:
            raise BadRequest(str(err), HTTPStatus.CONFLICT) from None
        if downloaded:
            raise BadRequest(f"{mod.name} came with a release, so its details cannot be changed here.",
                             HTTPStatus.CONFLICT)
        if config.mode(self.settings) == "dev" and mod.runtime:
            raise BadRequest(f"{mod.name} is built from the Fastball source, so its details cannot "
                             "be changed here.", HTTPStatus.CONFLICT)
        path = Path(mod.folder) / "mod.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest.update(name=name, author=author, version=version, description=body["description"])
        if keep:
            manifest["keep_normals"] = True
        elif keep is False:
            manifest.pop("keep_normals", None)
        config.write_json_atomic(path, manifest)
        self.refresh_in_background()
        return {"id": mod.id}

    def _claim_for_removal(self) -> None:
        """Hold the session while mods are removed, so Play cannot start half way."""
        refused = self._refused("remove a mod")
        if refused:
            raise BadRequest(refused[1]["error"], refused[0])

    def _release_session(self) -> None:
        self.session.set("idle", "")
        self.refresh_in_background()

    def remove_one(self, body) -> dict:
        mod = self._mod(body.get("id") if isinstance(body, dict) else None, 404)
        self._claim_for_removal()
        try:
            transfer.remove_mod(mod.id, self.settings)
        except (transfer.TransferError, releases.ReleaseError, applier.StepFailed, OSError) as err:
            raise BadRequest(str(err).strip().splitlines()[0] if str(err).strip()
                             else f"{mod.name} could not be removed.", HTTPStatus.CONFLICT) from None
        finally:
            self._release_session()
        return {"removed": [mod.id]}

    def remove_off(self) -> dict:
        """Remove every mod that is switched off; what cannot go is listed with the reason."""
        all_mods = mods.load_all(self.settings)
        try:
            on = set(self.selected(all_mods))
        except SelectionError as err:
            raise BadRequest(str(err), HTTPStatus.CONFLICT) from None
        cant_run = codemods.cant_run_ids(self.settings, all_mods, builder.builtin_patches(self.settings))
        self._claim_for_removal()
        removed, kept = [], []
        try:
            for mod in all_mods:
                if mod.id in on:
                    continue
                if mod.id in cant_run:   # it shows no switch, so it is neither on nor off to the player
                    kept.append({"id": mod.id, "why": f"{mod.name} has no switch here, so it stays; "
                                                      "remove it on its own if you want it gone."})
                    continue
                if mod.always_off:
                    kept.append({"id": mod.id, "why": f"{mod.name} is in a folder starting with \"_\"; "
                                                      "remove it on its own if you want it gone."})
                    continue
                if transfer.is_source(mod, self.settings):
                    kept.append({"id": mod.id, "why": transfer.source_text(mod)})
                    continue
                try:
                    transfer.remove_mod(mod.id, self.settings)
                except (transfer.TransferError, releases.ReleaseError, applier.StepFailed,
                        OSError) as err:
                    kept.append({"id": mod.id, "why": str(err).strip() or f"{mod.name} could not be removed."})
                else:
                    removed.append(mod.id)
        finally:
            self._release_session()
        return {"removed": removed, "kept": kept}

    # mods shared by players (GET MODS, second tab) ---------------------------------------------
    def shared_lists(self, refresh: bool) -> dict:
        """Both lists of shared mods, each entry marked with the mod here that came from it."""
        with self._shared_lock:
            if refresh or self._shared is None or time.monotonic() - self._shared[0] > SHARED_TTL:
                self._shared = (time.monotonic(), shared.fetch_lists(self.settings, self.net_opener))
            lists = self._shared[1]
        return {"lists": shared.mark(lists, self.settings)}

    def shared_add(self, body) -> dict:
        """Download one shared mod and add it, switched off (the page names it by list and id)."""
        if not (isinstance(body, dict) and isinstance(body.get("list"), str) and isinstance(body.get("id"), str)):
            raise BadRequest('expected {"list": str, "id": str}')
        if not self._adding.acquire(blocking=False):
            raise BadRequest("Another mod is being added; wait for it to finish.", HTTPStatus.CONFLICT)
        try:
            lists = self._shared[1] if self._shared else None
            try:
                mod_id = shared.add(self.settings, body["list"], body["id"], self.net_opener, lists)
            except shared.SharedError as err:
                raise BadRequest(str(err), HTTPStatus.CONFLICT) from None
        finally:
            self._adding.release()
        self.refresh_in_background()
        return {"id": mod_id}

    def share_mod(self, body) -> dict:
        """Pack a mod's share zip, show its folder and open the share form in the browser (nothing is sent)."""
        mod_id = body.get("id") if isinstance(body, dict) else None
        if not isinstance(mod_id, str):
            raise BadRequest('expected {"id": str}')
        mod = self._mod(mod_id, 404)
        try:
            result = share.pack(mod, self.settings)
        except share.ShareError as err:
            raise BadRequest(str(err), HTTPStatus.CONFLICT) from None
        share.open_out(self.settings)
        form = share.form_url(self._repo())
        try:
            actions.open_page(form)
        except (actions.ActionError, OSError):
            pass
        return dict(result, form=form)

    @staticmethod
    def _repo() -> str:
        """The public repo: this release's, else the project's own."""
        try:
            info = releases.release_info()
        except releases.ReleaseError:
            info = None
        return info["repo"] if info else config.PROJECT_REPO

    # zips -------------------------------------------------------------------------------------
    def _uploads(self) -> Path:
        return Path(self.settings.state) / "uploads"

    def _clean_uploads(self) -> None:
        """Uploads nobody imported within a day are removed (the page may have been closed)."""
        try:
            entries = list(self._uploads().iterdir())
        except OSError:
            return
        cutoff = time.time() - UPLOAD_KEEP
        for entry in entries:
            try:
                if entry.stat().st_mtime >= cutoff:
                    continue
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink()
            except OSError:
                pass

    @staticmethod
    def _zip_name(header: str | None) -> str:
        """The uploaded file's name (URL-encoded in X-File-Name) as a safe "<name>.zip"."""
        name = unquote(header or "").replace("\\", "/").rsplit("/", 1)[-1]
        name = ILLEGAL_IN_FOLDER.sub("", name).strip(" .")[:100]
        if name.split(".")[0].upper() in RESERVED:  # a Windows device name (NUL.zip)
            name = ""
        if not name.lower().endswith(".zip"):
            name = (name or "mod") + ".zip"
        return name

    def save_upload(self, stream, length: int, file_name: str | None) -> str:
        """Read exactly `length` bytes of a zip from `stream` into state/uploads and return its id."""
        folder = self._uploads()
        folder.mkdir(parents=True, exist_ok=True)
        upload = uuid.uuid4().hex
        part, name_path = folder / f"{upload}.part", folder / f"{upload}.name"
        try:
            with open(part, "wb") as f:
                left = length
                while left:
                    chunk = stream.read(min(UPLOAD_CHUNK, left))
                    if not chunk:
                        raise BadRequest("The upload stopped before the whole file arrived.")
                    f.write(chunk)
                    left -= len(chunk)
            name_path.write_text(self._zip_name(file_name), encoding="utf-8")
            os.replace(part, folder / f"{upload}.zip")
        except BaseException:
            name_path.unlink(missing_ok=True)
            raise
        finally:
            part.unlink(missing_ok=True)
        return upload

    def import_upload(self, body) -> dict:
        upload = body.get("upload") if isinstance(body, dict) else None
        if not isinstance(upload, str) or not UPLOAD_ID.fullmatch(upload):
            raise BadRequest('expected {"upload": the id /api/upload gave}')
        folder = self._uploads()
        zip_path, name_path, work = (folder / f"{upload}.zip", folder / f"{upload}.name",
                                     folder / f"{upload}.work")
        if not zip_path.is_file():
            raise BadRequest("That upload is not here any more; choose the zip again.", 404)
        try:
            try:
                name = name_path.read_text(encoding="utf-8")
            except OSError:
                name = "mod.zip"
            work.mkdir(exist_ok=True)
            named = work / name
            os.replace(zip_path, named)  # imported under the name it was uploaded with
            try:
                mod_id = transfer.import_zip(named, self.settings)
            except transfer.TransferError as err:
                raise BadRequest(str(err)) from None
        finally:
            zip_path.unlink(missing_ok=True)
            name_path.unlink(missing_ok=True)
            shutil.rmtree(work, ignore_errors=True)
        self.refresh_in_background()
        return {"id": mod_id}

    SAVED_DIR = "Saved mods"   # SAVE AS ZIP: beside the state folder (beside the manager, as installed)

    def save_zip(self, body) -> dict:
        """SAVE AS ZIP: the manager saves the mod's zip in "Saved mods" beside it and shows it in Explorer, so the
        browser never downloads anything (no download bubble). {"path", "replaced": an earlier zip of it was there}.
        One at a time (a double click sends two): they share the export's zip, and each writes its own temp file."""
        mod_id = body.get("id") if isinstance(body, dict) else None
        if not isinstance(mod_id, str):
            raise BadRequest('expected {"id": str}')
        with SAVE_ZIP_LOCK:
            made, name = self.export_zip(mod_id)
            out = Path(self.settings.state).parent / self.SAVED_DIR
            target = out / (re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") + ".zip")
            part = None
            try:
                out.mkdir(parents=True, exist_ok=True)
                replaced = target.exists()
                fd, part = tempfile.mkstemp(prefix=target.stem + "-", suffix=".part", dir=out)
                os.close(fd)
                shutil.copyfile(made, part)
                os.replace(part, target)
            except OSError as err:
                if part:
                    Path(part).unlink(missing_ok=True)
                raise BadRequest(f"The zip could not be saved in {out} ({err.strerror or err}).",
                                 HTTPStatus.INTERNAL_SERVER_ERROR) from None
        actions.show_file(target)
        return {"path": str(target), "replaced": replaced}

    def export_zip(self, mod_id: str) -> tuple[Path, str]:
        """(the zip of a mod, the folder name it is called after)."""
        mod = self._mod(mod_id, 404)
        try:
            return transfer.export_zip(mod, self.settings), Path(mod.folder).name
        except transfer.TransferError as err:
            raise BadRequest(str(err), HTTPStatus.INTERNAL_SERVER_ERROR) from None

    # restore and Mod the Show Manager (session thread, like Play) -----------------------------
    def restore(self) -> tuple[int, dict]:
        refused = self._refused("restore the game")
        if refused:
            return refused
        return self._run_session("applying", "Putting the game's original files back ...",
                                 self._restore)

    def _restore(self, settings: Settings) -> str:
        """Every mod with game files comes out and the originals go back; the mods that only
        change the code stay on, even one that needs a mod that came out (Play says so later). The
        selection is written last, so a refusal leaves the ticks as they were."""
        all_mods = mods.load_all(settings)
        with_files = {m.id for m in all_mods if m.has_files}
        keep = {i for i in self.selected(all_mods) if i not in with_files}
        launcher.apply_only(keep, settings, self.session, on_applied=self.refresh_in_background,
                            check_needs=False)
        layer.restore_all(settings, self.session.add, all_mods)
        with self._lock:
            config.write_json_atomic(self._selection_path(),
                                     [m.id for m in all_mods if m.id in keep])
        for name in codemods.startup_names(settings):   # its file is out of the game now: untick them too
            codemods.set_startup(settings, name, False)
        found = extras.state(settings)
        if found["equipment"] == "game" and not found["unfinished"]:
            return "The game is back to its original files."
        return "The game is back to its original files, except for what you chose in SETTINGS > OFFLINE EXTRAS."

    # CODE MODS ----------------------------------------------------------------------------------
    def code_screen(self) -> dict:
        """Every code mod (set) with its switch, why it is left out of the build, and the Developer box (shown only
        with SETTINGS' Developer tools on; a hidden mod's code mods are not listed)."""
        all_mods = mods.visible(mods.load_all(self.settings), self.settings)
        selected = set(self._selected_or_none(all_mods))
        on_now = {m.id: m.id in selected and not mods.unavailable_reason(m) for m in all_mods}
        out = {"sets": [], "error": None}
        try:
            plan = codemods.plan(self.settings, all_mods, builder.builtin_patches(self.settings))
        except patchsets.PatchSetError as err:
            plan, out["error"] = [], str(err)
        state = codemods.load_state(self.settings)
        last = lastgame.read(self.settings.build_out, running=self._game_session())   # the combined exe's folder
        runs, ran_on = last["runs"] or {}, last["on"] or {}
        # the dials a site of a set in the build loads: any other dial has nothing reading it in this game
        read = {patchsets.dial_word(w) for c in plan if codemods.in_build(c, selected, state)
                for *_, words in c.sites for w in words} - {None}
        # a set sharing a word with a set that ran in the last game: the build runs the first switched-on set of a
        # word, so "ran 0 times" is no fault there (the code Effects share one word)
        by_word: dict = {}
        for c in plan:
            for module, offset, *_ in c.sites:
                by_word.setdefault((module, offset), []).append(c.name)
        for cs in plan:
            stored = state["sets"].get(cs.key)
            shared_ran = any(runs.get(n) for module, offset, *_ in cs.sites
                             for n in by_word.get((module, offset), []) if n != cs.name)
            by = state["preset"]["by"]
            dials = [dict(d, value=codemods.dial_value(d, cs.mod_id, state), read=d["name"] in read,
                          set_by=by.get(f"{cs.mod_id}/{d['name']}"))
                     if "start" in d else dict(d, read=False, set_by=None) for d in cs.dials]
            if cs.key in state["preset"]["sets"]:   # a preset mod that is on (Moonshot League) holds this switch
                stored = state["preset"]["sets"][cs.key]
            if cs.kept_off:
                stored = False
            group = cs.group or cs.mod_name
            out["sets"].append({   # label: its name made readable; description: its #: line or the manager's note
                "name": cs.name, "label": codemods.readable_name(cs.name), "mod": cs.mod_id, "mod_name": cs.mod_name,
                "mod_on": on_now.get(cs.mod_id, False), "by_mod": group != cs.mod_name,
                "file": cs.file.name, "group": group, "description": codemods.screen_description(cs),
                "tags": cs.tags, "dials": dials, "origin": cs.origin, "foreign": cs.foreign,
                "switch": codemods.default_on(cs) if stored is None else stored,
                "on": codemods.is_on(cs, on_now.get(cs.mod_id, False), state),
                "problem": cs.problem, "reason": codemods.row_note(cs), "checked": cs.checked,
                "runs": runs.get(cs.name), "ran_on": ran_on.get(cs.name), "shared_ran": shared_ran,
                "set_by": by.get(cs.key), "kept_off": codemods.kept_off_text(cs)})
        out["last_game"] = {"values": last["values"], "when": last["when"], "runs": last["runs"] is not None,
                            "in_progress": last["in_progress"]}
        ticked = set(codemods.startup_names(self.settings))
        try:
            pending = layer.own_pending(self.settings)
        except (layer.LayerError, packs.PackError, OSError):
            pending = False
        out["startup"] = {"switches": [{"name": n, "text": t, "on": n in ticked} for n, t in codemods.STARTUP_SWITCHES],
                          "pending": pending, "shown": self.settings.developer_tools}
        return out

    def _not_busy(self, what: str) -> None:
        """BadRequest (409) while a Play or build is under way: it reads the mods folder and the switches."""
        busy = self._busy(what)
        if busy:
            raise BadRequest(busy[1]["error"], busy[0])

    def code_switch(self, body) -> dict:
        if not isinstance(body, dict) or not isinstance(body.get("name"), str) \
                or not isinstance(body.get("mod", ""), str) or type(body.get("on")) is not bool:
            raise BadRequest('expected {"mod": str, "name": str, "on": bool}')
        self._not_busy("switch code mods")
        all_mods = mods.visible(mods.load_all(self.settings), self.settings)
        plan = codemods.plan(self.settings, all_mods, builder.builtin_patches(self.settings))
        cs = next((c for c in plan if c.name == body["name"] and body.get("mod", c.mod_id) == c.mod_id), None)
        if cs is None:
            raise BadRequest(f"There is no code mod called {body['name']!r}.", HTTPStatus.NOT_FOUND)
        if body["on"] and cs.problem:
            raise BadRequest(codemods.row_text(cs))
        held = codemods.kept_off_text(cs) or codemods.preset_refusal(codemods.load_state(self.settings), cs.key)
        if held:
            raise BadRequest(held, HTTPStatus.CONFLICT)
        codemods.set_switch(self.settings, cs.mod_id, cs.name, body["on"])
        return {"name": cs.name, "on": body["on"]}

    def _game_session(self) -> bool:
        """A game runs from the build folder (Play's own, or one started by hand): its log is still being written."""
        if self.session.status == "running":
            return True
        out = os.path.normcase(os.path.abspath(str(self.settings.build_out)))
        try:
            games = self._games_running()   # cached a few seconds, as the page's own state
        except OSError:
            return False
        return any(os.path.normcase(os.path.abspath(str(g.get("exe") or ""))).startswith(out + os.sep) for g in games)

    def code_dial(self, body) -> dict:
        """A dial's number from its slider (kept in its range); the game gets it at the next Play (codemods.cfg)."""
        if not isinstance(body, dict) or not isinstance(body.get("name"), str) or not isinstance(body.get("mod"), str) \
                or type(body.get("value")) not in (int, float):
            raise BadRequest('expected {"mod": str, "name": str, "value": number}')
        self._not_busy("turn a dial")
        held = codemods.preset_refusal(codemods.load_state(self.settings), f"{body['mod']}/{body['name']}")
        if held:
            raise BadRequest(held, HTTPStatus.CONFLICT)
        try:
            shown = mods.visible(mods.load_all(self.settings), self.settings)
            value = codemods.set_dial(self.settings, shown, body["mod"], body["name"], body["value"])
        except codemods.CodeModError as err:
            raise BadRequest(str(err)) from None
        return {"name": body["name"], "value": value}

    def code_startup(self, body) -> dict:
        if not isinstance(body, dict) or not isinstance(body.get("name"), str) or type(body.get("on")) is not bool:
            raise BadRequest('expected {"name": str, "on": bool}')
        if not self.settings.developer_tools:
            raise BadRequest("Start-up switches are hidden; turn on Developer tools in SETTINGS first.")
        try:
            codemods.set_startup(self.settings, body["name"], body["on"])
        except codemods.CodeModError as err:
            raise BadRequest(str(err)) from None
        return {"name": body["name"], "on": body["on"]}

    def code_add(self, body) -> dict:
        """A .patch file the page read (its name and text) into My Code Mods, which is switched on (its new
        code mods stay off until switched on themselves)."""
        if not isinstance(body, dict) or not isinstance(body.get("name"), str) or not isinstance(body.get("text"), str):
            raise BadRequest('expected {"name": str, "text": str}')
        self._not_busy("add a code mod")
        try:
            path = codemods.add_patch(self.settings, body["name"], body["text"])
        except codemods.CodeModError as err:
            raise BadRequest(str(err)) from None
        self._switch_on([codemods.MY_CODE_MODS])
        self.refresh_in_background()
        return {"path": str(path), "name": path.name}

    def code_start(self) -> dict:
        """START A CODE MOD OF MY OWN: a commented starter file in My Code Mods, and its folder opened."""
        self._not_busy("start a code mod")
        path = codemods.start_own(self.settings)
        self._switch_on([codemods.MY_CODE_MODS])
        self.refresh_in_background()
        actions.open_folder(path.parent)
        return {"path": str(path)}

    def mtsm_bring_in(self) -> tuple[int, dict]:
        refused = self._refused("bring in Mod the Show Manager's mods")
        if refused:
            return refused
        return self._run_session("applying", "Bringing in Mod the Show Manager's mods ...",
                                 self._mtsm_bring_in)

    def _mtsm_bring_in(self, settings: Settings) -> str:
        count = len(mtsm.bring_in(settings, self.session.add))
        return (f"Brought in {count} mod{'s' * (count != 1)} from Mod the Show Manager." if count
                else "There were no mods to bring in from Mod the Show Manager.")

    def mtsm_undo(self) -> tuple[int, dict]:
        refused = self._refused("undo Mod the Show Manager's changes")
        if refused:
            return refused
        return self._run_session("applying", "Undoing Mod the Show Manager's changes ...",
                                 self._mtsm_undo)

    def _mtsm_undo(self, settings: Settings) -> str:
        mtsm.undo(settings, self.session.add)
        return "Mod the Show Manager's changes are undone."

    # SETTINGS > GAME DISPLAY ----------------------------------------------------------------------
    def display_get(self) -> dict:
        """The four display settings as the exe Play starts reads them, and the files a change goes into."""
        out = display.read(self.settings, self._exe_folder())
        out["files"] = [str(p) for p in display.files(self.settings)]
        return out

    def display_set(self, body) -> tuple[int, dict]:
        busy = self._busy("change the game's display settings")
        if busy:
            return busy
        log = lambda line: actions.note(self.settings, line)  # noqa: E731
        try:
            written = display.write(self.settings, body, log)
        except display.DisplayError as err:
            return HTTPStatus.CONFLICT, {"error": str(err)}
        return HTTPStatus.OK, dict(self.display_get(), written=written)

    # updating the manager in place ------------------------------------------------------------
    def update_download(self) -> tuple[int, dict]:
        """Download the newer release of the manager and unpack it beside this one (a session job)."""
        why = selfupdate.can_update(self.settings)
        if why:
            return HTTPStatus.CONFLICT, {"error": why}
        newer = self._newer
        if not newer:
            return HTTPStatus.CONFLICT, {"error": "There is no newer release of the manager."}
        if not self.session.claim():
            status = self.session.status
            return HTTPStatus.CONFLICT, {"error": f"Cannot update the manager while {self.doing(status)}; "
                                                  "wait for that to finish, then try again."}
        return self._run_session("downloading", f"Downloading release {newer['release']} of the manager ...",
                                 lambda settings: selfupdate.download(settings, newer, self.session.add))

    def update_apply(self) -> tuple[int, dict]:
        """Start the updater; the manager then quits (as QUIT MANAGER does) and starts again updated."""
        busy = self._busy("update the manager")
        if busy:
            return busy
        try:
            selfupdate.start_updater(self.settings)
        except releases.ReleaseError as err:
            return HTTPStatus.CONFLICT, {"error": str(err)}
        return HTTPStatus.OK, {"status": "updating"}

    # UPDATE EVERYTHING ------------------------------------------------------------------------
    def _update_offer(self, build: dict | None) -> dict | None:
        """"update_all" in /api/state: updateall.offer's answer, or the running update's state()."""
        run = self.updating
        if run is not None:
            return run.state()
        idle = self.session.status not in launcher.BUSY   # asked first: a job that starts now keeps its journal
        found = updateall.offer(self.settings, self._index, self._newer, build, tidy=idle)
        return found and dict(found, running=False, stopping=False, restarting=False)

    def update_all(self, body=None) -> tuple[int, dict]:
        """Update the manager, Fastball, the mods and the game build, or go on with an update that was not finished.
        {"without_backup": true}: go on when the saves cannot be backed up. Refused, with nothing begun, when something
        has to be done first (updateall.offer's "cannot") or closed."""
        busy = self._updating_busy("update everything")
        if busy:
            return busy
        found = updateall.offer(self.settings, self._index, self._newer)
        if found is None:
            return HTTPStatus.CONFLICT, {"error": "There is nothing to update."}
        return self._update_checked(found, lambda: self._begin_update(without_backup=self._without_backup(body)))

    @staticmethod
    def _without_backup(body) -> bool:
        return isinstance(body, dict) and body.get("without_backup") is True

    def _updating_busy(self, what: str) -> tuple[int, dict] | None:
        if self.updating:
            return HTTPStatus.CONFLICT, {"error": f"Cannot {what}: {self.doing(self.session.status)} already."}
        status = self.session.status
        if status in launcher.BUSY:
            return HTTPStatus.CONFLICT, {"error": f"Cannot {what} while {self.doing(status)}; wait for that to finish, "
                                                  "then try again."}
        return None

    def _update_checked(self, found: dict, begin: Callable) -> tuple[int, dict]:
        """begin() what `found` offers, unless something has to be done first or closed."""
        why = found["cannot"] or (fastball.running(self.settings) if found["steps"] != ["manager"] else None)
        if why:
            return HTTPStatus.CONFLICT, {"error": why}
        return begin()

    # GO BACK TO FASTBALL: the same job, for a Fastball that is newer than any release's mods
    def _back_offer(self, build: dict | None) -> dict | None:
        """"go_back" in /api/state: updateall.back_offer's answer; None while a job runs, and until the first check for
        a newer release of the manager, which may fit that Fastball, has answered or failed."""
        if self.updating or (self._index is None and self._newer_wait != NEWER_RETRY):
            return None
        return updateall.back_offer(self.settings, self._index, self._newer, build)

    def go_back(self, body) -> tuple[int, dict]:
        """Go back to the Fastball the mods need, asked for by the player: {"version", "steps"} are what the question
        named. Refused, with nothing begun, when that is not what would be done now, or when a newer release of the
        manager may do instead: it is looked for again when the last check failed."""
        what = "go back to an older Fastball"
        busy = self._updating_busy(what)
        if busy:
            return busy
        if self._index is None:
            self._newer_at = None   # not 5 minutes after the check that failed
        self.check_newer()   # at most once an hour
        if self._index is None:
            return HTTPStatus.CONFLICT, {"error": "The manager could not reach GitHub, so nothing was changed; check "
                                                  "your internet connection, then try again."}
        found = updateall.back_offer(self.settings, self._index, self._newer)
        if found is None:
            return HTTPStatus.CONFLICT, {"error": "There is no need to go back to an older Fastball now; HOME shows "
                                                  "what there is to update."}
        if not isinstance(body, dict) or any(body.get(key) != found[key] for key in ("version", "steps")):
            return HTTPStatus.CONFLICT, {"error": OTHER_WAY_BACK}
        return self._update_checked(found, lambda: self._begin_update(back=True, without_backup=self._without_backup(body)))

    def keep_fastball(self) -> tuple[int, dict]:
        """KEEP FASTBALL: HOME no longer offers to go back while no mod needs the older one (updateall.keep)."""
        try:
            if self.updating or not updateall.keep(self.settings, self._index, self._newer):
                return HTTPStatus.CONFLICT, {"error": "This Fastball cannot be kept as it is; HOME says what is left "
                                                      "to do."}
        except OSError as err:
            return HTTPStatus.CONFLICT, {"error": f"The choice could not be saved ({err})."}
        return HTTPStatus.OK, {"status": "kept"}

    def _begin_update(self, also: Callable[[], str] = str, back: bool = False,
                      without_backup: bool = False) -> tuple[int, dict]:
        """`back`: to the older Fastball the mods need. `also`: what the start had to say, asked for when the update
        ends and put after its own last sentence. `without_backup`: the player said to go on without one."""
        if not self.session.claim():
            return HTTPStatus.CONFLICT, {"error": f"Cannot update everything while {self.doing(self.session.status)}; "
                                                  "wait for that to finish, then try again."}
        try:
            run = updateall.Run(self.settings, self.session, self._newer, self._take_out_before_update,
                                self.finish_quit, plain=(_Stopped, savebackups.BackupError), back=back,
                                keep_saves=self.support.keep("update", without_backup))
        except Exception as err:
            self.session.set("error", str(err).splitlines()[0] if str(err) else type(err).__name__)
            raise
        self.updating = run

        def work(settings: Settings) -> str:
            try:
                return f"{run(settings)} {also()}".rstrip()
            except updateall.UpdateFailed as err:
                first, *rest = str(err).split("\n")   # the first line is the status, the rest goes to the log
                raise updateall.UpdateFailed("\n".join([f"{first} {also()}".rstrip(), *rest])) from err
            finally:
                self.updating = None
        return self._run_session("downloading", "Going back to the older Fastball ..." if run.back else
                                 "Updating everything ...", work)

    def update_all_stop(self) -> tuple[int, dict]:
        """End the running update as soon as that is safe ("stopping"), or forget one that was not finished."""
        run = self.updating
        if run is not None:
            run.stop()
            return HTTPStatus.OK, {"status": "stopping"}
        line = updateall.forget(self.settings)
        if line and self.session.status not in launcher.BUSY:
            self.session.set("idle", line)
        return HTTPStatus.OK, {"status": "stopped"}

    def go_on_updating(self, updated: str | None, also: Callable[[], str] = str) -> None:
        """At start, with what the updater said: an update that was begun goes on by itself when this is the new manager
        it put in place; else the page says that it is not finished. `also()` is what else the start had to say ("" for
        nothing): it stays readable after that. Never raises: the manager starts either way."""
        try:
            action, line = updateall.at_start(self.settings, updated)
            if action == "go on":
                self._begin_update(also)
            elif action is not None and self.session.status not in ("error", *launcher.BUSY):
                self.session.set(action, f"{line} {also()}".rstrip())
        except Exception as err:
            self.session.set("error", f"The update could not go on ({type(err).__name__}: {err}).")

    # SETTINGS > OFFLINE EXTRAS ----------------------------------------------------------------
    def _extras(self) -> dict:
        """"extras" in /api/state: extras.state's answer, whether a change runs, whether it is about to stop, and why the
        last one failed ("failed", while the session still ends with that; null for another job's error). While a
        job may be writing the game's files it is the answer from before the job: a file that is being read cannot be
        replaced (Windows), and half a change is no state to show."""
        job = self.changing
        if self._extras_seen is None or self.session.status not in launcher.BUSY - {"running"}:
            self._extras_seen = extras.state(self.settings)
        session = self.session.snapshot()
        failed = self._extras_failed if (session["status"], session["message"]) == ("error", self._extras_failed) else None
        return dict(self._extras_seen, failed=failed, running=job is not None, stopping=job is not None and job.is_set())

    def _take_over(self) -> None:
        """extras.take_over once more, before PLAY or a change: at the start something may have been in the way. Never
        raises: the old mod is not used any more either way."""
        log = lambda line: actions.note(self.settings, line)  # noqa: E731
        with self._lock:   # it changes the selection and the settings
            try:
                extras.take_over(self.settings, log, self.settings_path)
            except Exception as err:
                log(f"The All Equipment mod could not be put away ({type(err).__name__}: {err}).")

    def change_extras(self, body) -> tuple[int, dict]:
        """Change the equipment and Diamond Dynasty offline, as a session job. Refused, with nothing begun, while
        anything else runs, when something has to be put right or closed first, and when nothing would change: neither
        the game nor what the next PLAY does with the equipment."""
        equipment, dd = (body.get("equipment"), body.get("diamond_dynasty")) if isinstance(body, dict) else (None, None)
        if equipment not in extras.EQUIPMENT or type(dd) is not bool:
            raise BadRequest('expected {"equipment": "game" | "owned" | "packs", "diamond_dynasty": bool}')
        status, busy = self.session.status, ("Cannot change the offline extras while {}; wait for that to finish, then "
                                             "try again.")
        if self.changing:
            return HTTPStatus.CONFLICT, {"error": "The offline extras are being changed already."}
        if status in launcher.BUSY:
            return HTTPStatus.CONFLICT, {"error": busy.format(self.doing(status))}
        try:
            extras.options(equipment, dd)
        except extras.ExtrasError as err:
            return HTTPStatus.CONFLICT, {"error": str(err)}
        self._take_over()   # before the player's choice, which counts for more than the old mod
        now = extras.state(self.settings)
        if (now["equipment"], now["diamond_dynasty"]) == (equipment, dd) and not (
                now["unlocks_at_play"] or now["unfinished"]):
            return HTTPStatus.CONFLICT, {"error": "That is how the game is set already, so there is nothing to change."}
        why = now["cannot"] or fastball.running(self.settings)
        if why:
            return HTTPStatus.CONFLICT, {"error": why}
        with self._lock:   # a change of the settings is finished first, and none starts from here on
            if not self.session.claim():
                return HTTPStatus.CONFLICT, {"error": busy.format(self.doing(self.session.status))}
            self._extras_seen = now
            job = self.changing = threading.Event()
        bar = self.session.progress = progress.Progress(1)
        keep_saves = self.support.keep("extras", body.get("without_backup") is True)

        def work(settings: Settings) -> str:
            try:
                keep_saves()
                return extras.done_text(equipment, dd, extras.change(
                    settings, equipment, dd, self.session.add, bar, self.settings_path, job.is_set))
            except extras.Stopped as err:   # the player asked for it: no error
                return str(err)
            except Exception as err:
                self._extras_failed = _error_text(err).splitlines()[0]
                raise
            finally:
                self.changing = None
        # Diamond Dynasty downloads for half an hour: Music+ may be changed meanwhile, as during any download
        return self._run_session("downloading" if dd else "applying", "Changing the offline extras ...", work)

    def stop_extras(self) -> tuple[int, dict]:
        """End the running change as soon as that is safe ("stopping"); "stopped" when none runs."""
        job = self.changing
        if job is None:
            return HTTPStatus.OK, {"status": "stopped"}
        job.set()   # first: the job may not have come to its fastball.begin() yet
        fastball.stop()
        return HTTPStatus.OK, {"status": "stopping"}

    def request_quit(self) -> tuple[int, dict]:
        return self._busy("quit") or (HTTPStatus.OK, {"status": "quitting"})

    def finish_quit(self) -> None:
        """Stop the Play servers and the HTTP server (called after the reply is sent)."""
        launcher.shutdown(self.session)
        self.quit.set()
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()

    def logs(self, query: dict) -> dict:
        which = query.get("which", [""])[0]
        try:
            count = int(query.get("lines", ["200"])[0])
        except ValueError:
            raise BadRequest("lines must be a number") from None
        count = max(1, min(MAX_LOG_LINES, count))
        if which == "game":
            path = self._exe_folder() / "logs" / "mlb.log"
        elif which in LOGS:
            path = Path(self.settings.state) / "logs" / LOGS[which]
        else:
            raise BadRequest("which must be game, server, build or manager")
        return {"which": which, "path": str(path), "lines": tail(path, count)}

    def _exe_folder(self) -> Path:
        """Where the exe the current selection would launch lives."""
        settings = self.settings
        try:
            all_mods = mods.load_all(settings)
        except (mods.ManifestError, OSError):
            all_mods = []
        return launcher.exe_for(set(self._selected_or_none(all_mods)), all_mods, settings).parent

    def _current_profile(self, all_mods) -> Path:
        return profiles.for_selection(set(self._selected_or_none(all_mods)), all_mods,
                                      self.settings)

    def backup_profile(self) -> tuple[int, dict]:
        busy = self._busy("back up")
        if busy:
            return busy
        games = procs.running_games()
        if games:
            return HTTPStatus.CONFLICT, {"error": "Close the game first: " + ", ".join(
                f"PID {g['pid']} ({g['exe'] or 'path unknown'})" for g in games)}
        path = actions.backup_profile(self._current_profile(mods.load_all(self.settings)))
        return HTTPStatus.OK, {"path": str(path)}

    def open(self, body) -> dict:
        what = body.get("what") if isinstance(body, dict) else None
        if what == "release-page":   # the newer release's page, in the default browser
            page = (self._newer or {}).get("page")
            if not page:
                raise actions.ActionError("There is no newer release to open.", 404)
            actions.open_page(page)
            return {"opened": page}
        if what == "guides":   # the guides beside the manager (a release's guides/, the dev tree's docs/public/guides)
            local = next((g for g in GUIDES if Path(g).is_dir()), None)
            if local is not None:
                actions.open_folder(Path(local))
                return {"opened": str(local)}
        if what in ("help", "guides"):   # the project page or its guides
            page = f"https://github.com/{self._repo()}" + {
                "help": "#readme", "guides": "/tree/HEAD/guides#readme"}[what]
            actions.open_page(page)
            return {"opened": page}
        if what == "manager-log":
            log = Path(self.settings.state) / "logs" / LOGS["manager"]
            actions.open_file(log)
            return {"opened": str(log)}
        all_mods = mods.load_all(self.settings)
        path = actions.folder_for(what, self.settings, {m.id: m.folder for m in all_mods},
                                  self._current_profile(all_mods),
                                  {f"{m.id}:{name}": path for m in all_mods
                                   for name, path in m.folders.items()})
        actions.open_folder(path)
        return {"opened": str(path)}

    def update_settings(self, body) -> tuple[int, dict]:
        """Change settings (used at once, except the manager port: after a restart);
        refused while a Play/build runs on the current ones."""
        found = config.LOOK
        try:  # look for the game before taking the lock: a slow network path must not hold it
            found = config.game_to_adopt(validate_settings(body, self.settings))
        except BadRequest:
            pass  # reported below, after the busy check
        with self._lock:
            busy = self._busy("change settings")
            if busy:
                return busy
            old = self.settings
            new = validate_settings(body, old)
            config.save(new, self.settings_path)
            self.settings = config.with_found_game(config.load(self.settings_path), self.settings_path, found)
            if self._newer_source(old) != self._newer_source(self.settings):
                # the newer-release line was found for the old ones: drop it, and check afresh
                self._newer, self._newer_at, self._index = None, None, None
            game_changed = old.game != self.settings.game
        if game_changed:  # the mods' installed answers were for the old folder
            self.refresh_in_background()
        return HTTPStatus.OK, settings_json(self.settings)


class Handler(BaseHTTPRequestHandler):
    server_version = "ModManager"
    app: App  # set by make_server

    def log_message(self, format, *args):  # quiet: pythonw has no console
        pass

    def _send(self, code: int, body: bytes, content_type: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, data) -> None:
        self._send(code, json.dumps(data).encode("utf-8"), "application/json; charset=utf-8",
                   {"Cache-Control": "no-store"})

    def _body(self, limit: int = MAX_BODY):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise BadRequest("bad Content-Length") from None
        if length < 0:
            raise BadRequest("bad Content-Length")
        if length > limit:
            raise BadRequest("the body is too large", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        raw = self.rfile.read(length) if length else b""
        self._body_read = True
        if not raw.strip():
            return {}
        try:
            return json.loads(raw)
        except ValueError:
            raise BadRequest("the body is not JSON") from None

    def _check_caller(self, method: str, path: str = "") -> None:
        """Only this manager's own page may talk to it: no foreign Host (DNS rebinding),
        no foreign Origin, and JSON POSTs only (a cross-site page cannot send those
        without a CORS preflight, which is never approved)."""
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if (self.headers.get("Host") or "").lower() not in hosts:
            raise BadRequest("foreign Host", HTTPStatus.FORBIDDEN)
        if method != "POST":
            return
        origin = self.headers.get("Origin")
        if origin is not None and origin.lower() not in {"http://" + h for h in hosts}:
            raise BadRequest("foreign Origin", HTTPStatus.FORBIDDEN)
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        wanted = "application/zip" if path == "/api/upload" else "application/json"
        if path == createapi.UPLOAD_PATH:   # a file for GAME FILES / TEXTURES: the body is the file
            wanted = createapi.UPLOAD_TYPE
        if ctype != wanted:
            raise BadRequest(f"POST bodies must be {wanted}", HTTPStatus.UNSUPPORTED_MEDIA_TYPE)

    def _drain_body(self) -> None:
        """Read and drop a refused request's body (when its Content-Length is valid and
        at most MAX_BODY), so closing the connection after the refusal does not make
        Windows reset it, losing the reply, when body bytes arrive after the close."""
        if self._body_read:
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        if not 0 < length <= MAX_BODY:
            return
        try:
            self.connection.settimeout(DRAIN_TIMEOUT)
            self.rfile.read(length)
        except OSError:
            pass
        self._body_read = True

    def _dispatch(self, method: str) -> None:
        url = urlsplit(self.path)
        app = self.app
        self._body_read = False
        try:
            self._check_caller(method, url.path)
            if method == "POST" and url.path == "/api/upload":
                return self._json(200, self._upload())
            if url.path == "/api/rosters" or url.path.startswith("/api/rosters/"):   # the ROSTERS screen
                return self._rosters(method, url)
            if url.path.startswith(createapi.PREFIX):
                return createapi.handle(self, method, url)
            if url.path == supportapi.SAVES or url.path.startswith((supportapi.REPORT, supportapi.SAVES + "/")):
                return supportapi.handle(self, method, url)
            if url.path.startswith(musicapi.PREFIX):
                return musicapi.handle(self, method, url)
            body = (self._body(MAX_CODE_BODY if url.path == "/api/code/add" else MAX_BODY)
                    if method == "POST" else None)
            if method == "GET" and url.path == "/api/ping":  # cheap "is it us?" (python -m app)
                return self._json(200, PING)
            if method == "GET" and url.path == "/api/state":
                refresh = parse_qs(url.query).get("refresh", ["0"])[0] == "1"
                return self._json(200, app.state(refresh))
            if method == "GET" and url.path == "/api/logs":
                return self._json(200, app.logs(parse_qs(url.query)))
            if method == "GET" and url.path == "/api/settings":
                return self._json(200, settings_json(app.settings))
            if method == "POST" and url.path == "/api/settings":
                return self._json(*app.update_settings(body))
            if method == "POST" and url.path == "/api/select":
                return self._json(200, app.select(body))
            if method == "POST" and url.path == "/api/play":
                return self._json(*app.play())
            if method == "POST" and url.path == "/api/build":
                return self._json(*app.build())
            if method == "GET" and url.path == "/api/catalog":
                return self._json(*app.catalog())
            if method == "POST" and url.path == "/api/get-mods":
                return self._json(*app.get_mods(body))
            if method == "POST" and url.path == "/api/remove-mod":
                return self._json(*app.remove_mod(body))
            if method == "POST" and url.path == "/api/backup-profile":
                return self._json(*app.backup_profile())
            if method == "POST" and url.path == "/api/open":
                return self._json(200, app.open(body))
            if method == "GET" and url.path == "/api/shared":
                return self._json(200, app.shared_lists(parse_qs(url.query).get("refresh", ["0"])[0] == "1"))
            if method == "POST" and url.path == "/api/shared/add":
                return self._json(200, app.shared_add(body))
            if method == "POST" and url.path == "/api/mods/share":
                return self._json(200, app.share_mod(body))
            if method == "GET" and url.path == "/api/mods/changes":
                return self._json(200, app.mod_changes(parse_qs(url.query)))
            if method == "GET" and url.path == "/api/mods/preview":
                return self._preview(parse_qs(url.query).get("id", [""])[0])
            if method == "POST" and url.path == "/api/mods/save-zip":
                return self._json(200, app.save_zip(body))
            if method == "GET" and url.path == "/api/mods/export":
                return self._export(parse_qs(url.query).get("id", [""])[0])
            if method == "POST" and url.path == "/api/library/move":
                return self._json(200, app.library_move(body))
            if method == "POST" and url.path == "/api/library/all":
                return self._json(200, app.library_all(body))
            if method == "POST" and url.path == "/api/mods/new":
                return self._json(200, app.new_mod(body))
            if method == "GET" and url.path == "/api/samples":
                return self._json(200, app.samples_list())
            if method == "POST" and url.path == "/api/samples/make":
                return self._json(*app.samples_make(body))
            if method == "POST" and url.path == "/api/mods/info":
                return self._json(200, app.mod_info(body))
            if method == "POST" and url.path == "/api/mods/import":
                return self._json(200, app.import_upload(body))
            if method == "POST" and url.path == "/api/mods/remove":
                return self._json(200, app.remove_one(body))
            if method == "POST" and url.path == "/api/mods/remove-off":
                return self._json(200, app.remove_off())
            if method == "POST" and url.path == "/api/restore":
                return self._json(*app.restore())
            if method == "GET" and url.path == "/api/code":
                return self._json(200, app.code_screen())
            if method == "POST" and url.path == "/api/code/switch":
                return self._json(200, app.code_switch(body))
            if method == "POST" and url.path == "/api/code/dial":
                return self._json(200, app.code_dial(body))
            if method == "POST" and url.path == "/api/code/startup":
                return self._json(200, app.code_startup(body))
            if method == "POST" and url.path == "/api/code/add":
                return self._json(200, app.code_add(body))
            if method == "POST" and url.path == "/api/code/start":
                return self._json(200, app.code_start())
            if method == "POST" and url.path == "/api/mtsm/bring-in":
                return self._json(*app.mtsm_bring_in())
            if method == "POST" and url.path == "/api/mtsm/undo":
                return self._json(*app.mtsm_undo())
            if method == "GET" and url.path == "/api/display":
                return self._json(200, app.display_get())
            if method == "POST" and url.path == "/api/display":
                return self._json(*app.display_set(body))
            if method == "POST" and url.path == "/api/update/download":
                return self._json(*app.update_download())
            if method == "POST" and url.path == "/api/update/all":
                return self._json(*app.update_all(body))
            if method == "POST" and url.path == "/api/update/all/stop":
                return self._json(*app.update_all_stop())
            if method == "POST" and url.path == "/api/update/back":
                return self._json(*app.go_back(body))
            if method == "POST" and url.path == "/api/update/back/keep":
                return self._json(*app.keep_fastball())
            if method == "POST" and url.path == "/api/extras":
                return self._json(*app.change_extras(body))
            if method == "POST" and url.path == "/api/extras/stop":
                return self._json(*app.stop_extras())
            if method == "POST" and url.path in ("/api/quit", "/api/update/apply"):
                code, reply = app.request_quit() if url.path == "/api/quit" else app.update_apply()
                self._json(code, reply)
                if code == HTTPStatus.OK:
                    self.close_connection = True
                    threading.Thread(target=app.finish_quit, daemon=True).start()
                return
            if url.path.startswith("/api/"):
                return self._json(404, {"error": f"no such endpoint: {method} {url.path}"})
            if method != "GET":
                return self._json(405, {"error": "method not allowed"})
            if url.path.startswith("/art/"):
                return self._art(unquote(url.path[len("/art/"):]))
            if url.path.startswith("/modart/"):
                return self._mod_image(unquote(url.path[len("/modart/"):]), "art_file")
            if url.path.startswith("/modcard/"):
                return self._mod_image(unquote(url.path[len("/modcard/"):]), "card")
            return self._static(unquote(url.path))
        except actions.ActionError as err:
            return self._json(err.code, {"error": str(err)})
        except BadRequest as err:
            self._drain_body()
            self.close_connection = True  # an oversize or bad-length body is left unread
            return self._json(err.code, {"error": str(err)})
        except Exception as err:  # ManifestError, OSError, ...: answer instead of hanging
            return self._json(500, {"error": f"{type(err).__name__}: {err}"})

    def _upload(self) -> dict:
        """A zip as the request body, saved in state/uploads (no JSON here: the body is the file).
        Refused before a byte is read when its length is missing or over MAX_UPLOAD."""
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            raise BadRequest("The upload must say how long it is.",
                             HTTPStatus.REQUEST_ENTITY_TOO_LARGE) from None
        if length > MAX_UPLOAD:
            raise BadRequest("That file is too big to import (the limit is 1 GB).",
                             HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        if length <= 0:
            raise BadRequest("The upload is empty.")
        self.connection.settimeout(60)
        try:
            upload = self.app.save_upload(self.rfile, length, self.headers.get("X-File-Name"))
        except OSError:  # the connection stalled or dropped, or the disk is full
            raise BadRequest("The upload could not be saved; try again.") from None
        self._body_read = True
        return {"upload": upload}

    def _rosters(self, method: str, url) -> None:
        """/api/rosters/...: app/rosterscreen.py answers; its POSTs may carry a picture or a roster file."""
        from . import rosterscreen
        body = self._body(rosterscreen.body_limit(url.path)) if method == "POST" else None
        code, ctype, data, extra = rosterscreen.screen_of(self.app).handle(method, url.path, parse_qs(url.query),
                                                                            body)
        self._send(code, data, ctype, extra)

    def _preview(self, mod_id: str) -> None:
        mod = self.app._mod(mod_id, 404)
        ctype = ART_FILE_TYPES.get(mod.preview.suffix.lower()) if mod.preview else None
        if ctype is None:
            return self._json(404, {"error": "not found"})
        self._file(mod.preview, ctype, {"Cache-Control": "no-cache"})

    def _export(self, mod_id: str) -> None:
        path, name = self.app.export_zip(mod_id)
        plain = re.sub(r"[^A-Za-z0-9 ._()+\-\[\]]", "_", name)
        try:
            f = open(path, "rb")
        except OSError:
            return self._json(404, {"error": "not found"})
        with f:
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(os.fstat(f.fileno()).st_size))
            self.send_header("Content-Disposition",
                             f"attachment; filename=\"{plain}.zip\"; filename*=UTF-8''{quote(name)}.zip")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                shutil.copyfileobj(f, self.wfile, UPLOAD_CHUNK)

    def _art(self, name: str) -> None:
        if not ART_NAME.match(name):
            raise BadRequest("art names are A-Z, 0-9 and _ only")
        path = Path(self.app.settings.game) / "game" / "romfs" / "CROSS" / "LIVE" / f"{name}.WEBP"
        self._file(path, "image/webp", {"Cache-Control": "max-age=86400"})

    def _mod_image(self, mod_id: str, attr: str) -> None:
        """A mod's own picture ("art_file") or title card ("card"), looked up by mod id: only the file its
        manifest names is ever served."""
        mod = next((m for m in mods.load_all(self.app.settings) if m.id == mod_id and getattr(m, attr)), None)
        if mod is None:
            return self._json(404, {"error": "not found"})
        path = getattr(mod, attr)
        ctype = ART_FILE_TYPES.get(path.suffix.lower())
        if ctype is None:
            return self._json(404, {"error": "not found"})
        self._file(path, ctype, {"Cache-Control": "no-cache"})

    def _static(self, rel: str) -> None:
        rel = rel.lstrip("/") or "index.html"
        root = self.app.web.resolve()
        if "\\" in rel or ":" in rel or any(part in ("", ".", "..") for part in rel.split("/")):
            raise BadRequest("bad path")
        path = (root / rel).resolve()
        if not path.is_relative_to(root):
            raise BadRequest("bad path")
        ctype = CONTENT_TYPES.get(path.suffix.lower())
        if ctype is None:
            return self._json(404, {"error": "not found"})
        self._file(path, ctype, {"Cache-Control": "no-cache"})

    def _file(self, path: Path, ctype: str, extra: dict) -> None:
        try:
            data = path.read_bytes()
        except (FileNotFoundError, IsADirectoryError, PermissionError):
            return self._json(404, {"error": "not found"})
        self._send(200, data, ctype, extra)

    def _file_range(self, path: Path, ctype: str) -> None:
        """Like _file, but honours one `Range: bytes=a-b | a- | -n` (206 with Content-Range; a start past the end is
        416 with `Content-Range: bytes */size`). A header it cannot read (several ranges, bad numbers) gets the whole
        file. Only the bytes asked for are read."""
        try:
            size = path.stat().st_size
            fh = open(path, "rb")
        except (FileNotFoundError, IsADirectoryError, PermissionError, OSError):
            return self._json(404, {"error": "not found"})
        with fh:
            span = _byte_range(self.headers.get("Range"), size)
            if span == "unsatisfiable":
                return self._send(416, json.dumps({"error": "That part of the file does not exist."}).encode(),
                                  "application/json; charset=utf-8",
                                  {"Content-Range": f"bytes */{size}", "Cache-Control": "no-store"})
            first, last = span if span else (0, size - 1)
            fh.seek(first)
            data = fh.read(last - first + 1) if size else b""
        extra = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}
        if span:
            extra["Content-Range"] = f"bytes {first}-{last}/{size}"
        self._send(206 if span else 200, data, ctype, extra)

    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")


def _byte_range(header, size: int):
    """(first, last) of a single `bytes=` range inside a file of `size` bytes, "unsatisfiable" when it starts past the
    end, None when there is no range or the header cannot be read (the caller then sends the whole file)."""
    m = re.fullmatch(r"\s*bytes\s*=\s*(\d*)\s*-\s*(\d*)\s*", header or "")
    if not m or not (m.group(1) or m.group(2)):
        return None
    a, b = m.group(1), m.group(2)
    if not a:                                    # -n: the last n bytes
        n = int(b)
        return "unsatisfiable" if n == 0 or size == 0 else (max(size - n, 0), size - 1)
    first = int(a)
    last = int(b) if b else size - 1
    if b and last < first:
        return None
    if first >= size:
        return "unsatisfiable"
    return first, min(last, size - 1)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows SO_REUSEADDR would let a second manager bind
    request_queue_size = 64      # a page opens many connections at once; with Python's 5 some were refused

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def make_server(app: App, port: int) -> Server:
    """Bound to 127.0.0.1:port (0 = any free port); OSError if the port is taken."""
    handler = type("BoundHandler", (Handler,), {"app": app})
    app.httpd = Server((HOST, port), handler)
    return app.httpd
