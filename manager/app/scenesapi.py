"""The 3D STADIUMS screen's and ON A PLAYER's API: requests under /api/create/stadiums/ and /api/create/player/
(createapi.py hands them over).

GET   stadiums/parks                   the parks with a scene
GET   stadiums/info?park=              its parts (roof, helper, texture, glow), where each texture is (pack, number,
                                       writable, own: in the park's folder, mine: a mod's picture goes in)
POST  stadiums/build {park}            starts building the viewer's data (a job); {"ready": true} when it is cached
GET   stadiums/job?id=                 that job's status
GET   stadiums/blob?park=              the viewer's data (application/octet-stream; 404 until built)
POST  stadiums/textures {park}         starts drawing the park's textures, one "scene" picture run per pack
GET   stadiums/mine?pack=&name=  ·  player/mine?pack=&name=   the picture a mod puts in for that texture (404: none)
POST  stadiums/replace {park, part, upload}   the upload as the part's colour texture in the Saving-to mod, and as its
                                       glow texture too when it has one the manager can write (so the new sign, not
                                       the old ad, lights up at night); {mod, saved, glow: replaced | cant | none}
GET   player/geometry                  the mannequin (application/octet-stream; player3d.geometry)
GET   player/uniform?slot=&letters=    a uniform's textures by role and the lettering's glyph strips
POST  player/textures {slot, letters}  starts drawing them ("scene" pictures: see-through kept for the lettering)

Pictures are fetched with GET tex/picture?kind=scene and jobs polled with GET tex/job (createapi). The views show
what the game will: the textures switched-on mods (and the Saving-to mod, the player's own edits) put in, the last
in library order winning (stadium3d.mod_pictures). Only stadiums/replace writes, through createapi's Saving-to mod
and textures.replace, every check done before anything is written.
"""
import shutil

from . import applier, player3d, stadium3d, textures


def _scenes(app) -> stadium3d.Scenes:
    sc = getattr(app, "_create_scenes", None)
    if sc is None:
        sc = app._create_scenes = stadium3d.Scenes()
    return sc


def _draw(create, app, wanted: dict) -> list:
    """One picture run per pack for {pack: {index}}; their statuses with the pack named."""
    pics = create._pictures(app)
    out = []
    for pack in sorted(wanted):
        st = pics.many(app.settings, pack, sorted(wanted[pack]))
        out.append(dict(st, pack=pack))
    return out


def _layer_mods(create, app, kind) -> list:
    """The mods whose pictures the game will show, in library order: the switched-on ones and the Saving-to mod."""
    all_mods = create._all(app)
    chosen = set(app.selected(all_mods))
    t = create._peek(app, kind)
    if t is not None:
        chosen.add(t.mod_id)
    return applier.layer_mods(chosen, all_mods, app.settings)


def _mine(create, app, kind, query):
    pic = stadium3d.mine_picture(app.settings, _layer_mods(create, app, kind), query.get("pack", [None])[0],
                                 query.get("name", [""])[0])
    if pic is None:
        raise create.CreateError("No mod has a picture for this texture.", 404)
    return pic


def _group(where_list) -> dict:
    wanted: dict = {}
    for w in where_list:
        if w:
            wanted.setdefault(w["pack"], set()).add(w["index"])
    return wanted


def get(handler, path, query):
    from . import createapi as create
    app = handler.app
    s = app.settings
    q = lambda key, default=None: query.get(key, [default])[0]   # noqa: E731
    if path == "stadiums/parks":
        return {"parks": stadium3d.parks(s)}
    if path == "stadiums/info":
        out = stadium3d.info(s, q("park"), _layer_mods(create, app, "stadiums"))
        out["saving"] = create._saving_info(app, "stadiums")["target"]
        return out
    if path == "stadiums/job":
        return _scenes(app).status(q("id", ""))
    if path == "stadiums/blob":
        found = stadium3d.cached(s, q("park"))
        if found is None:
            raise stadium3d.StadiumError("This park is not read yet.", 404)
        return handler._file(found, "application/octet-stream", {"Cache-Control": "no-cache"})
    if path == "player/geometry":
        handler._send(200, player3d.geometry(s), "application/octet-stream", {"Cache-Control": "no-cache"})
        return None
    if path == "player/uniform":
        return player3d.uniform(s, q("slot"), q("letters") or None, _layer_mods(create, app, "uniforms"))
    if path in ("stadiums/mine", "player/mine"):
        pic = _mine(create, app, "stadiums" if path.startswith("stadiums") else "uniforms", query)
        return handler._file(pic, "image/png", {"Cache-Control": "no-cache"})
    raise create.CreateError(f"no such endpoint: GET {create.PREFIX}{path}", 404)


def post(handler, path, body):
    from . import createapi as create
    app = handler.app
    s = app.settings
    if path == "stadiums/build":
        if stadium3d.cached(s, body.get("park")) is not None:
            return {"ready": True}
        return dict(_scenes(app).start(s, body.get("park")), ready=False)
    if path == "stadiums/textures":
        data = stadium3d.info(s, body.get("park"))
        drawn = {p["texture"] for p in data["parts"] if not p["skip"] and not p["why"]}
        return {"runs": _draw(create, app, _group(w for n, w in data["textures"].items() if n in drawn))}
    if path == "player/textures":
        u = player3d.uniform(s, body.get("slot"), body.get("letters") or None)
        return {"runs": _draw(create, app, _group(list(u["textures"].values()) + list(u["lettering"].values())))}
    if path == "stadiums/replace":
        return _replace(create, app, body)
    raise create.CreateError(f"no such endpoint: POST {create.PREFIX}{path}", 404)


def _replace(create, app, body) -> dict:
    """REPLACE WITH PNG on a part: its colour texture, and its glow texture from the same picture when the manager
    can write it. Every check first (a refusal writes nothing and makes no mod)."""
    s = app.settings
    create._not_busy(app, "change a mod")
    data = stadium3d.info(s, body.get("park"))
    i = body.get("part")
    if type(i) is not int or not 0 <= i < len(data["parts"]):
        raise stadium3d.StadiumError("This park has no such part.")
    part = data["parts"][i]
    where = data["textures"].get(part["texture"]) if part["texture"] else None
    if where is None:
        raise stadium3d.StadiumError("This part has no texture the manager can find, so it can't be replaced.")
    src = create._take_upload(app, body.get("upload"))
    try:
        textures.check_replace(s, where["pack"], part["texture"], src)
        glow = data["textures"].get(part["emissive"]) if part["emissive"] else None
        glow_ok = False
        if glow is not None:
            try:
                textures.check_replace(s, glow["pack"], part["emissive"], src)
                glow_ok = True
            except textures.TextureError:
                glow_ok = False
        copy = src.with_name(src.name + ".glow")
        if glow_ok:
            shutil.copyfile(src, copy)
        saved = []

        def work(t):
            out = textures.replace(s, t.textures, where["pack"], part["texture"], src)
            saved.append(out["saved"])
            if glow_ok:
                saved.append(textures.replace(s, t.textures, glow["pack"], part["emissive"], copy)["saved"])
        out = create._write_into(app, "stadiums", work)
    finally:
        src.unlink(missing_ok=True)
        src.with_name(src.name + ".glow").unlink(missing_ok=True)
    state = "replaced" if glow_ok else "cant" if part["emissive"] else "none"
    return dict(out, saved=saved, glow=state, name=part["texture"])
