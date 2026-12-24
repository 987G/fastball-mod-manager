"""The GAME FILES and TEXTURES screens' API: every request under /api/create/ (server.py hands them over).

GET   files?folder=            the folders and files in a romfs folder
GET   files/search?q=          files whose path holds every word
GET   files/info?path=         a file's size, kind, whether a mod changed it, whether the Saving-to mod has it
GET   files/text?path=         the start of a text file (the original)
GET   files/raw?path=          an image file's bytes (the original)
POST  files/export {path}      a copy of the original in the exports folder
POST  files/replace {path, upload}   the upload as the Saving-to mod's whole-file copy
POST  files/edit-copy {path}   the mod's copy (made from the original when it has none), opened for editing:
                               text in Notepad, pictures with Windows' "edit" action; any other file is refused
POST  files/put-back {path}    takes the mod's copy out
GET   tex/catalog?kind=        uniforms, bats, stadiums or menus
GET   tex/pack?path=           a pack's textures, its Saving-to kind and mod
POST  tex/thumbs {path}        starts (or joins) drawing its thumbnails; a job's status
POST  tex/picture {path, index, kind}   starts drawing one full/mask/rgb picture
GET   tex/job?id=              a job's status
GET   tex/picture?path=&i=&kind=   a drawn picture (404 until it is drawn)
GET   tex/mine?path=&name=     the Saving-to mod's picture of that texture
POST  tex/export {path, indices|null}   PNGs in the exports folder (a job)
POST  tex/replace {path, name, upload}  the upload (a PNG) as the mod's picture of that texture
POST  tex/put-back {path, name}         takes the mod's pictures of that texture out
GET   saving?kind=  /  POST saving {mode, mod}   the Saving-to choice
GET   uniforms                  the schedule and the uniform list (the mod's copies when it has them)
POST  uniforms/rules {rules} · uniforms/list {changes} · uniforms/default {which}
POST  upload                    the body (application/octet-stream) saved as an upload; {"upload": id}
POST  open {what: "exports"}    the exports folder in Explorer
sounds/...                      the SOUNDS screen (soundsapi.py)
models/...                      the 3D MODELS screen (modelsapi.py)
scoreboards/...                 the SCOREBOARDS screen (scoreboardsapi.py)
stadiums/... · player/...       the 3D STADIUMS screen and ON A PLAYER (scenesapi.py)

Every write goes into the Saving-to mod (saving.py), names that mod in its answer, and is refused while Play or a
build runs (Play reads the mods). An automatic "My ..." mod made by a write starts switched on.
"""
import json
import os
import re
import shutil
import threading
import uuid
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs

from . import actions, gamefiles, library, mods, saving, textures, uniforms
from . import sounds, soundsapi   # SOUNDS screen: sounds/... below
from . import models3d, modelsapi   # 3D MODELS screen: models/... below
from . import scoreboards, scoreboardsapi   # SCOREBOARDS screen: scoreboards/... below
from . import player3d, scenesapi, stadium3d   # 3D STADIUMS and ON A PLAYER: stadiums/..., player/... below

PREFIX = "/api/create/"
UPLOAD_PATH = PREFIX + "upload"
UPLOAD_TYPE = "application/octet-stream"
MAX_UPLOAD = 512 * 1024 * 1024
MAX_JSON = 4 * 1024 * 1024          # the schedule is ~110 KB of JSON; room for edits
UPLOAD_ID = re.compile(r"^[0-9a-f]{32}$")
_MAKING = threading.Lock()   # one write at a time picks (and maybe makes) its mod: two never make two "My ..." mods
CHUNK = 1 << 20


class CreateError(Exception):
    def __init__(self, message: str, code: int = 400):
        super().__init__(message)
        self.code = code


PLAIN = (CreateError, gamefiles.GameFileError, textures.TextureError, saving.SavingError, uniforms.UniformError,
         actions.ActionError, sounds.SoundError)
PLAIN += (models3d.ModelsError,)
PLAIN += (scoreboards.ScoreboardError,)
PLAIN += (stadium3d.StadiumError, player3d.PlayerError)


def _pictures(app) -> textures.Pictures:
    pics = getattr(app, "_create_pictures", None)
    if pics is None:
        pics = app._create_pictures = textures.Pictures()
    return pics


def _uploads(app) -> Path:
    return Path(app.settings.state) / "uploads"


def _save_upload(handler) -> dict:
    try:
        length = int(handler.headers.get("Content-Length") or "")
    except ValueError:
        raise CreateError("The upload must say how long it is.", HTTPStatus.LENGTH_REQUIRED) from None
    if length > MAX_UPLOAD:
        raise CreateError("That file is too big (the limit is 512 MB).", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
    if length <= 0:
        raise CreateError("The upload is empty.")
    folder = _uploads(handler.app)
    folder.mkdir(parents=True, exist_ok=True)
    upload = uuid.uuid4().hex
    part = folder / f"{upload}.part"
    handler.connection.settimeout(60)
    try:
        with open(part, "wb") as f:
            left = length
            while left:
                chunk = handler.rfile.read(min(CHUNK, left))
                if not chunk:
                    raise CreateError("The upload stopped before the whole file arrived.")
                f.write(chunk)
                left -= len(chunk)
        os.replace(part, folder / f"{upload}.bin")
    except OSError:
        raise CreateError("The upload could not be saved; try again.") from None
    finally:
        part.unlink(missing_ok=True)
    handler._body_read = True
    return {"upload": upload}


def _layer(body) -> int | None:
    """The layer of a lighting texture a request names, or None."""
    return None if body.get("layer") is None else _int(body["layer"], "layer")


def _take_upload(app, upload) -> Path:
    if not isinstance(upload, str) or not UPLOAD_ID.match(upload):
        raise CreateError("That upload is not one the manager knows.")
    path = _uploads(app) / f"{upload}.bin"
    if not path.is_file():
        raise CreateError("That upload is gone; add the file again.")
    return path


def _not_busy(app, what):
    busy = app._busy(what)
    if busy:
        raise CreateError(busy[1]["error"], HTTPStatus.CONFLICT)


def _all(app):
    return mods.load_all(app.settings)


def _peek(app, kind):
    return saving.peek(app.settings, kind, _all(app))


def _is_on(app, mod_id) -> bool:
    try:
        return mod_id in app.selected(_all(app))
    except Exception:   # an unreadable selection: say nothing about it here
        return True


def _write_into(app, kind, work) -> dict:
    """Runs work(target) on the Saving-to mod for `kind`. A "My ..." mod made for it goes to the bottom of the
    library (so it wins) and is switched on, only once the write worked; if the write fails the new folder is
    taken away again. The answer names the mod and says whether it is on (mod_on)."""
    with _MAKING:
        t = saving.target(app.settings, kind, _all(app))
        try:
            extra = work(t) or {}
        except BaseException:
            if t.created:
                shutil.rmtree(t.folder, ignore_errors=True)
            raise
        if t.created:
            with app._lock:
                library.place(_all(app), app.settings, [t.mod_id])
            app._switch_on([t.mod_id])
    app._kinds.pop(t.mod_id, None)
    app.refresh_in_background()
    return {"mod": t.name, "mod_id": t.mod_id, "new_mod": t.created, "mod_on": _is_on(app, t.mod_id), **extra}


def _saving_info(app, kind) -> dict:
    pick = saving.choice(app.settings)
    t = _peek(app, kind) if kind in saving.KINDS else None
    target = ({"id": t.mod_id, "name": t.name, "new": False} if t is not None else
              {"id": None, "name": saving.KINDS.get(kind, ""), "new": True})
    return {"mode": pick["mode"], "mod": pick["mod"], "target": target,
            "mods": [{"id": m.id, "name": m.name} for m in saving.editable(app.settings, _all(app))]}


def _q(query, key, default=None):
    return query.get(key, [default])[0]


def _int(value, what="number"):
    try:
        return int(value)
    except (TypeError, ValueError):
        raise CreateError(f"The {what} must be a whole number.") from None


def _get(handler, path, query):
    app = handler.app
    s = app.settings
    if path.startswith("sounds/"):
        return soundsapi.get(handler, path, query)
    if path.startswith("models/"):
        return modelsapi.get(handler, path, query)
    if path.startswith("scoreboards/"):
        return scoreboardsapi.get(handler, path, query)
    if path.startswith(("stadiums/", "player/")):
        return scenesapi.get(handler, path, query)
    if path == "files":
        return gamefiles.listing(s, _q(query, "folder", ""))
    if path == "files/search":
        return gamefiles.search(s, _q(query, "q", ""))
    if path == "files/info":
        rel = gamefiles.spelling(s, _q(query, "path"))
        t = _peek(app, "files")
        size = dict(gamefiles.index(s)).get(rel, 0)
        return {"path": rel, "size": size, "kind": gamefiles.kind_of(rel), "editable": gamefiles.how_to_edit(rel),
                "changed_by_mods": gamefiles.changed_by_mods(s, rel),
                "in_mod": gamefiles.in_mod(t.romfs if t else None, rel), "saving": _saving_info(app, "files")}
    if path == "files/text":
        return gamefiles.text_preview(s, _q(query, "path"))
    if path == "files/raw":
        rel = gamefiles.spelling(s, _q(query, "path"))
        ctype = gamefiles.IMAGE_TYPES.get(Path(rel).suffix.upper())
        if ctype is None:
            raise CreateError("Only pictures can be shown here.")
        return handler._file(gamefiles.original(s, rel), ctype, {"Cache-Control": "no-cache"})
    if path == "tex/catalog":
        return textures.catalog(s, _q(query, "kind", ""))
    if path == "tex/pack":
        rel = gamefiles.spelling(s, _q(query, "path"))
        kind = textures.kind_of_pack(rel)
        t = _peek(app, kind)
        out = textures.pack(s, rel, t.textures if t else None)
        out["kind"] = kind
        out["saving"] = _saving_info(app, kind)["target"]
        return out
    if path == "tex/job":
        return _pictures(app).status(_q(query, "id", ""))
    if path == "tex/picture":
        index = _int(_q(query, "i"), "texture number")
        pic = _pictures(app).picture(s, _q(query, "path"), _q(query, "kind", "thumb"), index)
        if pic is None:
            raise CreateError("That picture is not drawn yet.", 404)
        return handler._file(pic, "image/png", {"Cache-Control": "no-cache"})
    if path == "tex/mine":
        rel = gamefiles.spelling(s, _q(query, "path"))
        t = _peek(app, textures.kind_of_pack(rel))
        pic = textures.mine(t.textures, rel, _q(query, "name", "")) if t else None
        if pic is None:
            raise CreateError("Your mod has no picture for this texture.", 404)
        return handler._file(pic, "image/png", {"Cache-Control": "no-cache"})
    if path == "saving":
        return _saving_info(app, _q(query, "kind", "files"))
    if path == "uniforms":
        t = _peek(app, "uniforms")
        out = uniforms.load(s, t.romfs if t else None)
        out["saving"] = _saving_info(app, "uniforms")["target"]
        return out
    raise CreateError(f"no such endpoint: GET {PREFIX}{path}", 404)


def _post(handler, path, body):
    app = handler.app
    s = app.settings
    if not isinstance(body, dict):
        raise CreateError("The request must be a JSON object.")
    if path.startswith("sounds/"):
        return soundsapi.post(handler, path, body)
    if path.startswith("models/"):
        return modelsapi.post(handler, path, body)
    if path.startswith("scoreboards/"):
        return scoreboardsapi.post(handler, path, body)
    if path.startswith(("stadiums/", "player/")):
        return scenesapi.post(handler, path, body)
    if path == "saving":
        return saving.set_choice(s, body, _all(app))
    if path == "files/export":
        out = gamefiles.export(s, body.get("path"), textures.exports_root() / "Game files")
        return {"saved_to": str(out), "folder": str(out.parent)}
    if path == "tex/thumbs":
        return _pictures(app).thumbs(s, body.get("path"))
    if path == "tex/picture":
        kind, view = body.get("kind"), None
        light = textures.LIGHT_KIND.match(kind) if isinstance(kind, str) else None
        if light and light[1] == "mine":
            rel = gamefiles.spelling(s, body.get("path"))
            t = _peek(app, textures.kind_of_pack(rel))
            view = textures.mine(t.textures, rel, str(body.get("name")), int(light[2])) if t else None
        return _pictures(app).one(s, body.get("path"), kind, _int(body.get("index"), "texture number"), view)
    if path == "tex/export":
        indices = body.get("indices")
        if indices is not None and not (isinstance(indices, list) and all(type(i) is int for i in indices)):
            raise CreateError("The textures to export must be a list of numbers.")
        return _pictures(app).export(s, body.get("path"), indices)
    if path == "open":
        if body.get("what") != "exports":
            raise CreateError("The manager only opens its exports folder from here.")
        folder = textures.exports_root()
        folder.mkdir(parents=True, exist_ok=True)
        actions.open_folder(folder)
        return {"opened": str(folder)}
    # writes into a mod -------------------------------------------------------------------------------------------
    if path == "files/replace":
        _not_busy(app, "change a mod")
        rel = gamefiles.spelling(s, body.get("path"))
        src = _take_upload(app, body.get("upload"))
        out = _write_into(app, "files", lambda t: gamefiles.put_in_mod(s, t.romfs, rel, src) and None)
        src.unlink(missing_ok=True)
        return dict(out, saved=f"romfs/{rel}")
    if path == "files/edit-copy":
        _not_busy(app, "change a mod")
        rel = gamefiles.spelling(s, body.get("path"))
        how = gamefiles.how_to_edit(rel)
        if how is None:   # refused before anything is copied: a program is never opened, so never run
            raise CreateError(gamefiles.CANT_EDIT)
        out = _write_into(app, "files", lambda t: {"opened": str(gamefiles.copy_to_mod(s, t.romfs, rel))})
        gamefiles.open_to_edit(Path(out["opened"]), how)
        return dict(out, saved=f"romfs/{rel}")
    if path == "files/put-back":
        _not_busy(app, "change a mod")
        rel = gamefiles.spelling(s, body.get("path"))
        t = _peek(app, "files")
        removed = bool(t) and gamefiles.remove_from_mod(t.romfs, rel)
        if t:
            app.refresh_in_background()
        return {"removed": removed, "mod": t.name if t else None}
    if path == "tex/replace":
        _not_busy(app, "change a mod")
        rel = gamefiles.spelling(s, body.get("path"))
        src = _take_upload(app, body.get("upload"))
        kind = textures.kind_of_pack(rel)
        # every check that needs no mod first, so a refusal makes no "My ..." mod
        which = _layer(body)
        textures.check_replace(s, rel, body.get("name"), src, which)
        out = _write_into(app, kind, lambda t: textures.replace(s, t.textures, rel, body.get("name"), src, which))
        src.unlink(missing_ok=True)
        return out
    if path == "tex/put-back":
        _not_busy(app, "change a mod")
        rel = gamefiles.spelling(s, body.get("path"))
        t = _peek(app, textures.kind_of_pack(rel))
        removed = bool(t) and textures.put_back(t.textures, rel, body.get("name"), _layer(body))
        if t:
            app.refresh_in_background()
        return {"removed": removed, "mod": t.name if t else None}
    if path in ("uniforms/rules", "uniforms/list", "uniforms/default"):
        _not_busy(app, "change a mod")
        if path == "uniforms/default":
            t = _peek(app, "uniforms")
            removed = bool(t) and uniforms.back_to_default(t.romfs, body.get("which"))
            if t:
                app._kinds.pop(t.mod_id, None)
                app.refresh_in_background()
            return {"removed": removed, "mod": t.name if t else None}
        # checked before a "My Uniforms" mod is made: a refused edit makes nothing
        if path == "uniforms/rules":
            uniforms.check_rules(s, body.get("rules"))
        else:
            uniforms.check_list(s, body.get("changes"))
        return _write_into(app, "uniforms", lambda t: {"kept": (
            uniforms.save_rules(s, t.romfs, body.get("rules")) if path == "uniforms/rules"
            else uniforms.save_list(s, t.romfs, body.get("changes")))})
    raise CreateError(f"no such endpoint: POST {PREFIX}{path}", 404)


def handle(handler, method: str, url) -> None:
    """Answers one /api/create/ request on `handler` (server.Handler)."""
    path = url.path[len(PREFIX):]
    try:
        if method == "POST" and url.path == UPLOAD_PATH:
            return handler._json(200, _save_upload(handler))
        if method == "GET":
            out = _get(handler, path, parse_qs(url.query))
        else:
            body = handler._body(MAX_JSON)
            out = _post(handler, path, body)
        if out is not None:
            handler._json(200, out)
    except PLAIN as err:
        handler._drain_body()
        handler._json(getattr(err, "code", 400) or 400, {"error": str(err)})
