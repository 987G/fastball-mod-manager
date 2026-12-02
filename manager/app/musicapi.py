"""The MUSIC+ tab's API: every request under /api/music/ (server.py hands them over).

GET   state             setup status, counts and the running job
GET   teams             the teams, and the picks that were skipped (with the reason)
GET   team?t=           a team's pitchers and hitters, each with his walk-up and entrance songs
GET   player?i=         one player the same way
GET   made              created / RTTS players the game exported, with their picks
GET   songs             the MP3s in the songs folder with their start points
GET   playlists         the playlists
GET   missing           the walkupdb songs that have no file in the songs folder, with how many players want each
GET   file?name=        an MP3 of the songs folder (Range-capable)
POST  sync              starts the walkupdb sync (a job)
POST  find-starts       starts finding start points for songs that have none (a job)
POST  pick {i, id, last, role, value}     a player's pick; value null clears it (refused when i now holds someone else)
POST  playlist {name, files, new?}         makes / replaces a playlist ([] deletes it); new: true refuses a taken name
POST  playlist {old, new}                  renames a playlist
POST  switch-on        switches the Music+ mod on (it is built in but starts off)
POST  bring-back       puts the built-in Music+ mod back after the player removed it (off)
POST  open-songs        shows the songs folder in Explorer (made first when it is not there)
POST  start {file, seconds}                the player's own start point ("yours"); seconds null takes it out
POST  made {last, jersey, bats, rtts, role, value}   a pick for a created / RTTS player

Writes are refused while a game is being installed, built or started (not while it runs: the changes play from the
next game); switch-on and bring-back, which change the mods, also while mods are downloaded or removed or a game runs.
A picks or start-point file that cannot be read refuses the write (409) and is never overwritten. One job runs at a
time; nothing starts unless a POST asks.
"""
import logging
import math
import threading
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs

from . import actions, builtin, launcher, mods
from . import rostereditor as ed
from .music import helper, jobs, lookup, picks, songs, state

LOG = logging.getLogger("music")
PREFIX = "/api/music/"
MAX_JSON = 1024 * 1024
BUSY_WORDS = {"applying": "mod files are being installed", "building": "the game is being built",
              "starting": "the game is starting", "running": "the game is running",
              "downloading": "mods are being downloaded", "removing": "a mod is being removed"}
BUILDING = {k: BUSY_WORDS[k] for k in ("applying", "building", "starting")}   # refuses every write
MODS_CHANGE = ("switch-on", "bring-back")      # these change the mods: refused in every launcher.BUSY status
UNREADABLE = {"picks": "Music+ could not read your saved picks, so nothing was changed; try again.",
              "starts": "Music+ could not read your saved start points, so nothing was changed; try again.",
              "builtin": "Music+ could not read which built-in mods it has put in place, so nothing was changed; "
                         "try again."}
MAX_START = jobs.MAX_START
HELPER_MISSING = "The start-point helper is not built yet."
EXPORT = "roster-export.tsv"
EXPORT_NONE = "The list fills after one game with Music+ on."

# The start-point helper (app/music/helper.py): FINDER(files, progress[, found]) -> {file path: {"seconds", "method":
# "preview"|"guess", "confidence"}}, where files is a list of Paths, progress(done, total) tells the job how far it is,
# and files it cannot judge are left out. AUTO (the default) looks for tools/musicplus-helper/musicplus-helper.exe each
# time find-starts runs or the state is reported (not at import, so a helper built later is found); None means there
# is none, and find-starts says the helper is not built yet. Tests set FINDER directly.
AUTO = object()
FINDER = AUTO
FETCH = None              # tests: stands in for walkupdb's network fetch
SLEEP = None              # tests: stands in for its wait between pages

_STARTS = jobs.STARTS_LOCK
_JOBS = threading.Lock()


MusicError = jobs.JobError


def _finder():
    return helper.finder() if FINDER is AUTO else FINDER


# ---- jobs (app/music/jobs.py) ----------------------------------------------------------------------------------

def _job(app) -> jobs.Job:
    with _JOBS:
        if getattr(app, "_music_job", None) is None:
            app._music_job = jobs.Job()
        return app._music_job


# ---- the league, the songs folder, files ------------------------------------------------------------------------

def _songs_folder(app) -> Path:
    try:
        mod = next((m for m in mods.load_all(app.settings) if m.id == lookup.MOD_ID), None)
    except (mods.ManifestError, OSError):
        mod = None
    if mod is None:
        raise MusicError("Music+ is not installed, so it has no songs folder.", HTTPStatus.CONFLICT)
    _migrate_once(app, mod)
    return state.songs_folder(app.settings)


def _migrate_once(app, mod) -> None:
    """The first Music+ request after an update copies the old mod-folder data and songs into state (copy only)."""
    if getattr(app, "_music_migrated", False):
        return
    app._music_migrated = True
    try:
        state.ensure_migrated(app.settings, Path(mod.folder))
    except OSError as err:
        LOG.warning("Music+ migration failed: %r", err)


def _view_of(app):
    """The league as the switched-on mods leave it (the same view lookup.write builds), kept while nothing it
    depends on changes."""
    try:
        all_mods = mods.load_all(app.settings)
        chosen = ed.in_order(app.settings, all_mods, set(app.selected(all_mods)))
        key = ed.view_key(app.settings, chosen)
        kept = getattr(app, "_music_view", None)
        if kept is not None and kept[0] == key:
            return kept[1]
        view = ed.build_view(app.settings, chosen)
    except Exception as err:  # noqa: BLE001
        raise MusicError("The rosters could not be read, so there are no players to show yet.",
                         HTTPStatus.CONFLICT) from err
    app._music_view = (key, view)
    return view


def _safe(folder: Path, name) -> Path:
    """The file `name` (relative, inside the songs folder), else a refusal: never absolute, never "..", never a
    drive, never out of the folder."""
    if not isinstance(name, str) or not name.strip() or "\x00" in name or ":" in name:
        raise MusicError("That is not a song file name.")
    norm = name.replace("\\", "/")
    if norm.startswith("/") or ".." in norm.split("/"):
        raise MusicError("That song is not inside the songs folder.")
    root = Path(folder).resolve()
    path = (root / norm).resolve()
    if path == root or not path.is_relative_to(root):
        raise MusicError("That song is not inside the songs folder.")
    return path


_rel = jobs.rel


def _check_files(folder, files) -> list:
    if not isinstance(files, list):
        raise MusicError("The songs must be a list of file names.")
    return [_rel(folder, _safe(folder, f)) for f in files]


_starts = jobs.starts


def _start_of(starts: dict, rel: str):
    """A song's start point as the tab shows it, from state.start_entry (the lookup the game's song list uses)."""
    got = state.start_entry(starts, rel)
    if got is None:
        return None
    e = got[1]
    out = {"seconds": float(e["seconds"]), "by": "yours" if e.get("method") == "user" else "found"}
    if e.get("method") in jobs.FOUND_BY:
        out["how"] = e["method"]          # how the helper found it: the tab says so in one sentence
    return out


def _index(settings) -> dict:
    data = state.load(settings, "songs", {})
    return data if isinstance(data, dict) else {}


def _song(folder: Path, rel, index: dict, starts: dict, title=None, artist=None) -> dict:
    """One song as the tab shows it: its name, tags (from the scan index), whether the file is there, its start."""
    path = Path(folder) / rel if rel else None
    tags = ((index.get(str(path)) or {}).get("tags") or {}) if path else {}
    return {"file": rel, "title": tags.get("title") or title or (Path(rel).stem if rel else None),
            "artist": tags.get("artist") or artist, "missing": not (path and path.is_file()),
            "start": _start_of(starts, rel) if rel else None}


# ---- reading ----------------------------------------------------------------------------------------------------

class _Ctx:
    """What one request needs to say where each player's songs come from. The source rule is lookup.role_sources,
    the same one that writes the game's song list."""

    def __init__(self, app, view, folder):
        self.settings, self.view, self.folder = app.settings, view, folder
        self.index = _index(self.settings)
        self.starts = _starts(self.settings)
        self._src = None

    def _sources(self) -> tuple:
        if self._src is None:
            try:
                self._src = lookup.role_sources(self.settings, self.view, self.folder)
            except Exception:  # noqa: BLE001 - no scan: the hand picks still show
                self._src = ({}, {}, {})
        return self._src

    def songs_of(self, files) -> list:
        out = []
        for f in files:
            rel = _rel(self.folder, self.folder / f) if _clean_rel(f) else None
            out.append(_song(self.folder, rel or f, self.index, self.starts))
        return out

    def _db_songs(self, rows) -> list:
        out, seen = [], {}
        for s, f in rows:
            artist = ", ".join(s.get("artists") or []) or s.get("artist")
            rel = _rel(self.folder, f) if f else None
            if rel is None:
                song = {"file": None, "title": s.get("title"), "artist": artist, "missing": True, "start": None}
            else:
                song = _song(self.folder, rel, self.index, self.starts, title=s.get("title"), artist=artist)
            key = (s.get("title"), artist)        # walkupdb lists some songs twice: one stays, the one with a file wins
            if key in seen:
                if out[seen[key]]["missing"] and not song["missing"]:
                    out[seen[key]] = song
                continue
            seen[key] = len(out)
            out.append(song)
        return out

    def _picked(self, kind, name, files) -> dict:
        out = {"source": kind, "songs": self.songs_of(files)}
        if name is not None:
            out["playlist"] = name
        return out

    def role(self, i: int, role: str) -> dict:
        chosen, hand, db = self._sources()
        got = chosen.get((i, role))
        if got is not None and got[0] != "walkupdb":
            return self._picked(*hand[(i, role)][:2], hand[(i, role)][2])
        if got is not None:
            out = {"source": "walkupdb", "songs": self._db_songs(db[i])}
        elif role == "walkup" and db.get(i):   # walkupdb names songs for him, none has a file yet: show them
            out = {"source": "walkupdb", "songs": self._db_songs(db[i])}
        elif (i, role) in hand:          # a pick whose files are all gone and nothing else to play
            return self._picked(*hand[(i, role)][:2], hand[(i, role)][2])
        else:
            out = {"source": "none", "songs": []}
            if role == "entrance":
                out["note"] = "With no entrance song he comes in to his walk-up song."
        if (i, role) in hand:            # the game skips this pick (none of its files is there); the tab can mark it
            out["pick"] = self._picked(*hand[(i, role)][:2], hand[(i, role)][2])
            out["pick_skipped"] = "None of this pick's songs is in the songs folder, so the game ignores it."
        return out

    def player(self, row: dict) -> dict:
        return dict(row, walkup=self.role(row["i"], "walkup"), entrance=self.role(row["i"], "entrance"))


def _clean_rel(f) -> bool:
    return isinstance(f, str) and ":" not in f and not f.startswith(("/", "\\")) and ".." not in f.replace("\\", "/").split("/")


def _count_db(app) -> int:
    path = state._path(app.settings, "walkupdb")
    try:
        st = path.stat()
    except OSError:
        return 0
    key = (st.st_mtime_ns, st.st_size)
    kept = getattr(app, "_music_db_count", None)
    if kept and kept[0] == key:
        return kept[1]
    data = state.load(app.settings, "walkupdb", [])
    n = len(data) if isinstance(data, list) else 0
    app._music_db_count = (key, n)
    return n


def _is_on(app) -> bool:
    try:
        return lookup.MOD_ID in app.selected(mods.load_all(app.settings))
    except Exception:  # a broken selection reads as off, as the mods page does
        return False


def _switch_on(handler, body):
    app = handler.app
    _songs_folder(app)                       # not installed: the same sentence as everywhere
    try:
        app.select({"id": lookup.MOD_ID, "on": True})
    except Exception as err:  # noqa: BLE001 - BadRequest or a broken mod folder: said, not raised
        raise MusicError(str(err).rstrip(".") + ".") from err
    return {"ok": True, "on": _is_on(app)}


def _bring_back(handler, body):
    if not builtin.restore(handler.app.settings, lookup.MOD_ID):
        raise MusicError("Music+ is already in your mods, or this manager does not carry it.", HTTPStatus.CONFLICT)
    app = handler.app
    app._music_migrated = False
    return {"ok": True}


def _state(handler, q):
    app = handler.app
    try:
        folder = _songs_folder(app)
    except MusicError:
        folder = None
    doc = picks._doc(app.settings)
    n_db = _count_db(app)
    index = _index(app.settings)
    starts = _starts(app.settings)
    no_start = 0
    if folder is not None:
        for key in index:
            name = _rel(folder, key)
            if name is not None and _start_of(starts, name) is None:
                no_start += 1
    try:
        updated = state._path(app.settings, "walkupdb").stat().st_mtime
    except OSError:
        updated = None
    return {"installed": folder is not None, "on": _is_on(app) if folder is not None else False,
            "can_restore": folder is None and builtin.available(lookup.MOD_ID), "songs_folder": str(folder) if folder else None,
            "songs_folder_exists": bool(folder and folder.is_dir()),
            "walkupdb_updated": updated,
            "counts": {"walkupdb": n_db, "songs": len(index), "no_start": no_start,
                       "picks": len(doc["players"]) + len(doc["made"]), "playlists": len(doc["playlists"])},
            "setup": {"walkupdb": n_db > 0, "helper": _finder() is not None},
            "job": _job(app).snapshot()}


def _skipped(ctx_settings, view) -> list:
    return [{"name": picks._named(e), "reason": why} for e, why in picks.skipped(ctx_settings, view)]


def _teams(handler, q):
    app = handler.app
    view = _view_of(app)
    return {"teams": ed.team_rows(view), "skipped": _skipped(app.settings, view)}


def _int(value, what):
    if isinstance(value, bool):
        raise MusicError(f"The {what} must be a whole number.")
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        raise MusicError(f"The {what} must be a whole number.") from None


def _team(handler, q):
    app = handler.app
    view = _view_of(app)
    try:
        detail = ed.team_detail(view, _int(q.get("t", [None])[0], "team"))
    except ed.EditError as err:
        raise MusicError(str(err), HTTPStatus.NOT_FOUND) from None
    ctx = _Ctx(app, view, _songs_folder(app))
    detail["pitchers"] = [ctx.player(r) for r in detail["pitchers"]]
    detail["hitters"] = [ctx.player(r) for r in detail["hitters"]]
    detail["skipped"] = _skipped(app.settings, view)
    return detail


def _player(handler, q):
    app = handler.app
    view = _view_of(app)
    i = _int(q.get("i", [None])[0], "player")
    if not 0 <= i < len(view.league.players):
        raise MusicError("There is no such player.", HTTPStatus.NOT_FOUND)
    return _Ctx(app, view, _songs_folder(app)).player(ed.player_row(view, i))


def _songs(handler, q):
    app = handler.app
    folder = _songs_folder(app)
    if not folder.is_dir():
        return {"folder": str(folder), "exists": False, "songs": [],
                "message": "The songs folder does not exist yet; put your MP3 files in it."}
    read, save = lookup._cached_reader(app.settings, songs.read_tags)
    found = songs.scan(folder, read)
    save()
    starts = _starts(app.settings)
    out = []
    for f in found:
        rel = _rel(folder, f["path"])
        if rel is None:
            continue
        out.append({"file": rel, "title": f.get("title") or Path(rel).stem, "artist": f.get("artist"),
                    "duration_s": f.get("duration_s"), "start": _start_of(starts, rel)})
    return {"folder": str(folder), "exists": True, "songs": out}


def _playlists(handler, q):
    app = handler.app
    folder = _songs_folder(app)
    index, starts = _index(app.settings), _starts(app.settings)
    return {"playlists": {name: [{k: v for k, v in _song(folder, f, index, starts).items()
                                  if k in ("file", "title", "artist", "missing", "start")} for f in files]
                          for name, files in picks.playlists(app.settings).items()}}


def _described(app, folder, doc, entry, role) -> dict:
    """A made player's role as the tab shows it."""
    value = entry.get(role) if isinstance(entry, dict) else None
    if not isinstance(value, dict):
        return {"source": "none", "songs": []}
    files, why = picks._files(doc, value)
    index, starts = _index(app.settings), _starts(app.settings)
    out = {"source": "playlist" if "playlist" in value else "pick",
           "songs": [_song(folder, f, index, starts) for f in files or []]}
    if "playlist" in value:
        out["playlist"] = value["playlist"]
    if why:
        out["reason"] = why
    return out


def _made_key(last, jersey, bats, rtts):
    return picks._made_key(last, jersey, bats, rtts)


def _read_export(app) -> list | None:
    """The created players of the game's roster export. Its 8th column (rtts, written by newer runtimes) is 1 on the
    Road to the Show player's own row: that row is left out, since the YOUR PLAYER tab already lists him once. An export
    without the column cannot tell him apart, so each row is marked maybe_rtts and the tab says so."""
    try:
        text = (state.folder(app.settings) / EXPORT).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    rows = []
    for line in text.splitlines()[1:]:
        c = line.split("\t")
        if len(c) < 7 or c[0] != str(ed.NO_OWN_ID):
            continue
        if len(c) >= 8 and c[7].strip() == "1":
            continue
        try:
            team, jersey, bats = int(c[2]), int(c[3]), int(c[6])
        except ValueError:
            continue
        row = {"last": c[1], "team": team, "jersey": jersey,
               "bats": ed.HANDS[bats] if 0 <= bats < len(ed.HANDS) else "R"}
        if len(c) < 8:
            row["maybe_rtts"] = True
        rows.append(row)
    return rows


def _made(handler, q):
    app = handler.app
    folder = _songs_folder(app)
    doc = picks._doc(app.settings)
    stored = {_made_key(m.get("last"), m.get("jersey"), m.get("bats"), bool(m.get("rtts"))): m
              for m in doc["made"] if isinstance(m, dict)}
    rows = _read_export(app)
    out, used = [], set()
    for r in rows or []:
        key = _made_key(r["last"], r["jersey"], r["bats"], False)
        if key in used:
            continue
        used.add(key)
        m = stored.get(key)
        out.append(dict(r, rtts=False, exported=True, walkup=_described(app, folder, doc, m, "walkup"),
                        entrance=_described(app, folder, doc, m, "entrance")))
    for key, m in stored.items():
        if key not in used:
            out.append({"last": m.get("last"), "team": None, "jersey": m.get("jersey"), "bats": m.get("bats"),
                        "rtts": bool(m.get("rtts")), "exported": False,
                        "walkup": _described(app, folder, doc, m, "walkup"),
                        "entrance": _described(app, folder, doc, m, "entrance")})
    reply = {"exported": rows is not None, "players": out}
    if rows is None:
        reply["message"] = EXPORT_NONE
    return reply


def _file(handler, q):
    app = handler.app
    path = _safe(_songs_folder(app), q.get("name", [None])[0])
    if not path.is_file():
        raise MusicError("That song file is not there.", HTTPStatus.NOT_FOUND)
    handler._file_range(path, "audio/mpeg")


# ---- changing ---------------------------------------------------------------------------------------------------

def _value(folder, value):
    """A pick's value, checked: None, {"playlist": name} or {"songs": [files]} (files inside the songs folder)."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise MusicError("A pick is a list of songs or a playlist.")
    if "songs" in value:
        return {"songs": _check_files(folder, value["songs"])}
    return value


def _save_pick(call, *args):
    try:
        call(*args)
    except ValueError:
        raise MusicError("That pick is not one Music+ can save.") from None


def _pick(handler, body):
    app = handler.app
    view = _view_of(app)
    i = _int(body.get("i"), "player")
    if not 0 <= i < len(view.league.players):
        raise MusicError("There is no such player.")
    row = ed.player_row(view, i)
    if body.get("id") != row["id"] or body.get("last") != row["last"]:
        raise MusicError("The rosters changed since this page was shown, so that spot now holds someone else; "
                         "nothing was changed.", HTTPStatus.CONFLICT)
    value = _value(_songs_folder(app), body.get("value"))
    _save_pick(picks.set_pick, app.settings, view, i, body.get("role"), value)
    return {"ok": True, "message": "Saved. It plays from the next game."}


def _playlist(handler, body):
    app = handler.app
    if "old" in body or ("new" in body and "name" not in body):     # a rename; {name, files, new: true} makes one
        try:
            picks.rename_playlist(app.settings, body.get("old"), body.get("new"))
        except ValueError as err:
            raise MusicError(str(err).rstrip(".") + ".") from None
        return {"ok": True, "message": "Renamed the playlist."}
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        raise MusicError("A playlist needs a name.")
    files = _check_files(_songs_folder(app), body.get("files"))
    try:
        picks.set_playlist(app.settings, name, files, new=body.get("new") is True)
    except picks.Taken as err:
        raise MusicError(str(err), HTTPStatus.CONFLICT) from None
    except ValueError:
        raise MusicError("That playlist is not one Music+ can save.") from None
    return {"ok": True, "message": "Saved the playlist." if files else "Took the playlist out."}


def _start(handler, body):
    app = handler.app
    folder = _songs_folder(app)
    path = _safe(folder, body.get("file"))
    rel = _rel(folder, path)
    seconds = body.get("seconds")
    if seconds is not None:
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) \
                or not 0 <= seconds <= MAX_START:
            raise MusicError("The start must be a number of seconds from the beginning of the song.")
        if not path.is_file():
            raise MusicError("That song file is not there.")
    with _STARTS:
        starts = state.load_for_update(app.settings, "starts", {})
        if seconds is None:
            if isinstance(starts.get(rel), dict) and starts[rel].get("method") == "user":
                del starts[rel]
        else:
            starts[rel] = {"seconds": float(seconds), "method": "user"}
        state.save(app.settings, "starts", starts)
    return {"ok": True, "message": "Saved your start point." if seconds is not None
            else "Took your start point out."}


def _made_post(handler, body):
    app = handler.app
    folder = _songs_folder(app)
    rtts = body.get("rtts") is True
    bats = body.get("bats")
    if isinstance(bats, int) and not isinstance(bats, bool) and 0 <= bats < len(ed.HANDS):
        bats = ed.HANDS[bats]
    if rtts:
        last, jersey, bats = "", 0, "R"      # one RTTS player: the key ignores the rest
    else:
        last, jersey = body.get("last"), body.get("jersey")
        if not isinstance(last, str) or not last.strip() or bats not in ed.HANDS:
            raise MusicError("A created player needs a last name and a batting side.")
        jersey = _int(jersey, "jersey number")
    _save_pick(picks.set_made_pick, app.settings, last, jersey, bats, rtts, body.get("role"),
               _value(folder, body.get("value")))
    return {"ok": True, "message": "Saved. It plays from the next game."}


def _sync(handler, body):
    _job(handler.app).start("sync", "Starting the walkupdb sync.", jobs.sync_work(handler.app.settings, FETCH, SLEEP),
                            jobs.sync_failed)
    return {"started": True, "job": _job(handler.app).snapshot()}


def _find_starts(handler, body):
    app = handler.app
    finder = _finder()
    if finder is None:
        raise MusicError(HELPER_MISSING, HTTPStatus.CONFLICT)
    folder = _songs_folder(app)
    if not folder.is_dir():
        raise MusicError("The songs folder does not exist yet; put your MP3 files in it.")
    starts = _starts(app.settings)
    files = [p for p in sorted(folder.rglob("*")) if p.is_file() and p.suffix.lower() in songs.EXTENSIONS
             and _rel(folder, p) is not None and _start_of(starts, _rel(folder, p)) is None]
    if not files:
        return {"started": False, "message": "Every song already has a start point."}
    _job(app).start("find-starts", "Starting to look for start points.", jobs.find_work(app.settings, folder, files, finder),
                    jobs.find_failed)
    return {"started": True, "job": _job(app).snapshot()}


def _missing(handler, q):
    app = handler.app
    folder = _songs_folder(app)
    try:
        db = lookup.role_sources(app.settings, _view_of(app), folder)[2]
    except MusicError:
        raise
    except Exception:  # noqa: BLE001
        db = {}
    found = {}
    for rows in db.values():
        for s, f in rows:
            if f is None:
                artist = ", ".join(s.get("artists") or []) or s.get("artist")
                found[(s.get("title"), artist)] = found.get((s.get("title"), artist), 0) + 1
    ranked = sorted(found.items(), key=lambda kv: (-kv[1], str(kv[0][0])))
    return {"total": len(ranked),
            "songs": [{"title": t, "artist": a, "players": n} for (t, a), n in ranked]}     # all of them: it is only text, and the tab folds it


def _open_songs(handler, body):
    folder = _songs_folder(handler.app)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        actions.open_folder(folder)
    except (actions.ActionError, OSError) as err:
        raise MusicError("The songs folder could not be opened: " + str(err).rstrip(".") + ".") from err
    return {"ok": True, "message": "Opened the songs folder."}


GET = {"state": _state, "teams": _teams, "team": _team, "player": _player, "made": _made, "songs": _songs,
       "playlists": _playlists, "missing": _missing, "file": _file}
POST = {"sync": _sync, "find-starts": _find_starts, "pick": _pick, "playlist": _playlist, "start": _start,
        "made": _made_post, "open-songs": _open_songs, "switch-on": _switch_on,
        "bring-back": _bring_back}


def _not_building(app, name: str):
    status = app.session.status
    if status in BUILDING or (name in MODS_CHANGE and status in launcher.BUSY):
        raise MusicError(f"Cannot change Music+ while {BUSY_WORDS.get(status, status)}; wait for it to finish.",
                         HTTPStatus.CONFLICT)


def handle(handler, method: str, url) -> None:
    """Answers one /api/music/ request on `handler` (server.Handler)."""
    name = url.path[len(PREFIX):]
    try:
        if method == "GET":
            fn = GET.get(name)
            if fn is None:
                raise MusicError("Music+ has no such request.", HTTPStatus.NOT_FOUND)
            out = fn(handler, parse_qs(url.query))
        else:
            fn = POST.get(name)
            if fn is None:
                raise MusicError("Music+ has no such request.", HTTPStatus.NOT_FOUND)
            body = handler._body(MAX_JSON)
            if not isinstance(body, dict):
                raise MusicError("The request must be a JSON object.")
            _not_building(handler.app, name)
            out = fn(handler, body)
        if out is not None:
            handler._json(200, out)
    except MusicError as err:
        handler._drain_body()
        handler._json(err.code, {"error": str(err)})
    except state.Unreadable as err:          # a picks / starts file that is there but cannot be read: left as it is
        LOG.warning("Music+ refused a change: %s", err)
        handler._drain_body()
        handler._json(HTTPStatus.CONFLICT, {"error": UNREADABLE.get(
            err.name, "Music+ could not read its saved settings, so nothing was changed; try again.")})
