"""The 3D MODELS screen's API: every request under /api/create/models/ (createapi.py hands them over).

GET   models/catalog                      the groups with their counts, the bat's path
GET   models/list?group=&q=&offset=       a group's models, or with q every model whose path holds every word
GET   models/info?path=                   meshes, textures (pack and number), whether and why not it can be changed,
                                          the mod's copy, the Saving-to mod
GET   models/geometry?path=&mine=         the viewer's data (application/octet-stream; models3d.geometry)
GET   models/bat-shapes                   the presets and the thickness range
POST  models/export {path, mesh|null, mine}   OBJ + MTL + PNG textures in the exports folder (a job)
GET   models/job?id=                      an export's status
POST  models/hide {path, mesh} · models/scale {path, mesh, x, y, z} · models/replace {path, mesh, upload, fit}
      · models/revert {path, mesh}        a change to one mesh, into the Saving-to mod
POST  models/put-back {path}              takes the mod's copy of the model out
POST  models/bat-shape {preset, thickness}   every bat reshaped (from the game's bat), into the Saving-to mod

"mine" means the Saving-to mod's copy instead of the game's. A change is worked out in memory first, so a refused
one makes no "My Models" mod and changes no mod.
"""
from . import models3d


def _exports(app) -> models3d.Exports:
    ex = getattr(app, "_create_models", None)
    if ex is None:
        ex = app._create_models = models3d.Exports()
    return ex


def _int(value, default=0):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _mine(value) -> bool:
    return bool(value) and value not in ("0", "false")


def _root(create, app):
    t = create._peek(app, "models")
    return t.romfs if t else None


def get(handler, path, query):
    from . import createapi as create
    app = handler.app
    s = app.settings
    q = lambda key, default=None: query.get(key, [default])[0]   # noqa: E731
    if path == "models/catalog":
        return models3d.catalog(s)
    if path == "models/list":
        return models3d.listing(s, q("group", ""), q("q", ""), _int(q("offset")))
    if path == "models/info":
        out = models3d.info(s, q("path"), _root(create, app))
        out["saving"] = create._saving_info(app, "models")["target"]
        return out
    if path == "models/geometry":
        blob = models3d.geometry(s, q("path"), _root(create, app), _mine(q("mine")))
        handler._send(200, blob, "application/octet-stream", {"Cache-Control": "no-cache"})
        return None
    if path == "models/bat-shapes":
        return models3d.bat_shapes()
    if path == "models/job":
        return _exports(app).status(q("id", ""))
    raise create.CreateError(f"no such endpoint: GET {create.PREFIX}{path}", 404)


EDITS = {"models/hide": "hide", "models/scale": "scale", "models/replace": "replace", "models/revert": "revert",
         "models/bat-shape": "bat-shape"}


def post(handler, path, body):
    from . import createapi as create
    app = handler.app
    s = app.settings
    if path == "models/export":
        return _exports(app).start(s, create._pictures(app), body.get("path"), body.get("mesh"), _root(create, app),
                                   _mine(body.get("mine")))
    if path in EDITS:
        create._not_busy(app, "change a mod")
        op = EDITS[path]
        rel = models3d.BAT if op == "bat-shape" else body.get("path")
        upload = create._take_upload(app, body.get("upload")) if op == "replace" and body.get("upload") else None
        try:
            made = models3d.check_edit(s, _root(create, app), rel, op, body, upload)   # every refusal is here
        finally:
            if upload is not None:
                upload.unlink(missing_ok=True)
        if made[2] is None and _root(create, app) is None:
            return {"removed": False, "mod": None, "same_as_game": True}
        create._not_busy(app, "change a mod")
        if made[2] is None:          # the model is the game's again: the mod's copy goes
            t = create._peek(app, "models")
            removed = models3d.put_back(t.romfs, made[0])
            app._kinds.pop(t.mod_id, None)
            app.refresh_in_background()
            return {"removed": removed, "mod": t.name, "same_as_game": True}
        out = create._write_into(app, "models", lambda t: models3d.put_edit(t.romfs, made) and None)
        return dict(out, saved=[f"romfs/{made[0]}", f"romfs/{made[1]}"], same_as_game=False)
    if path == "models/put-back":
        create._not_busy(app, "change a mod")
        t = create._peek(app, "models")
        rel = models3d.spelling(s, body.get("path"))[0]
        removed = bool(t) and models3d.put_back(t.romfs, rel)
        if t:
            app._kinds.pop(t.mod_id, None)
            app.refresh_in_background()
        return {"removed": removed, "mod": t.name if t else None}
    raise create.CreateError(f"no such endpoint: POST {create.PREFIX}{path}", 404)
