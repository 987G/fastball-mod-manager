"""The SCOREBOARDS screen's API: every request under /api/create/scoreboards/ (createapi.py hands them over).

GET   scoreboards/themes                     the five themes and whether the game has them
GET   scoreboards/theme?theme=               a theme's overlays and its texture pack
GET   scoreboards/teams                      the clubs for the pretend game (abbreviation, number, colours)
GET   scoreboards/saved?theme=&asset=        the sandbox state last saved into the Saving-to mod for that overlay
POST  scoreboards/draw {theme, asset, game, forced, state}    the overlay's draw list with the edits
POST  scoreboards/tracks {theme, asset, state, index}         one animation's keys
POST  scoreboards/pictures {pack, indices}   starts (or joins) drawing those textures (tex/job, tex/picture serve them)
POST  scoreboards/save {theme, asset, state} the edits as layouts/<theme>-<overlay>.json in the Saving-to mod
POST  scoreboards/style {theme, asset, state, name}           a new mod "Scorebug: <name>" with one style

Designs, boards and packages (phase 7b, scoredesigns.py):
GET   scoreboards/screens                    themes, broadcast packs and every park's boards
GET   scoreboards/design/starters            our starter designs, the two cards, a blank one, the data list
GET   scoreboards/design/picture?design=&file=   a design's own picture
POST  scoreboards/design/draw {theme, design, game, forced}   the screen with the design compiled in
POST  scoreboards/design/save {theme, design}                 into the Saving-to mod (layouts, designs, textures)
POST  scoreboards/design/open {name, data}   a .json / .mtsbug file (base64): the design, its pictures kept
POST  scoreboards/design/bundle {design}     a .mtsbug (base64) to save
POST  scoreboards/design/picture {design, name, data}         a PNG of the design's own (base64)
POST  scoreboards/boards/colours {park}      the park's eight most used colours
POST  scoreboards/boards/recolour {park, from, to}            one colour changed everywhere in the park
POST  scoreboards/boards/match {park | "all", source, keep, font}   boards repainted in a scorebug's palette
POST  scoreboards/broadcast/match {pack, source, font}        a broadcast pack repainted the same way
POST  scoreboards/boards/clear {park}        the park's board colours taken out of the Saving-to mod
POST  scoreboards/package {theme, design, name, keep, font}   a new mod "Scorebug Package: <name>"

Imported fonts (phase 7c, scorefonts.py), into the Saving-to mod of the theme's kind:
GET   scoreboards/fonts?theme=                the game fonts an imported font can replace, and the mod's imported fonts
GET   scoreboards/fonts/file?theme=&name=     an imported font's file (the preview draws with it)
GET   scoreboards/fonts/design-file?design=&name=   a design's own font file
POST  scoreboards/fonts/import {theme, font, name, data}       a .ttf/.otf (base64) in place of game font `font`
POST  scoreboards/fonts/remove {theme, font}  that game font back to its own letters
POST  scoreboards/design/font {design, font, name, data}       a font of the design's own (kept with the design)

Replacing a piece's texture goes through tex/replace and tex/put-back (the TEXTURES screen's own routes). Every save
is checked before a mod is made, so a refused save makes and changes nothing.
"""
from . import gamefiles, library, saving, scoreboards, scoredesigns, scorefonts, textures
from .layouts import recipe


def _int_list(value) -> list | None:
    if not isinstance(value, list) or len(value) > 512:
        return None
    if not all(isinstance(i, int) and not isinstance(i, bool) and i >= 0 for i in value):
        return None
    return value


def get(handler, path, query):
    from . import createapi as create
    app = handler.app
    s = app.settings
    q = lambda k: (query.get(k) or [""])[0]
    if path == "scoreboards/themes":
        return scoreboards.themes(s)
    if path == "scoreboards/theme":
        out = scoreboards.theme(s, q("theme"))
        out["saving"] = create._saving_info(app, scoreboards.saving_kind(s, q("theme")))["target"]
        return out
    if path == "scoreboards/teams":
        return scoreboards.teams(s)
    if path == "scoreboards/screens":
        return scoredesigns.screens(s)
    if path == "scoreboards/design/starters":
        return scoredesigns.starters()
    if path == "scoreboards/design/picture":
        return handler._file(scoredesigns.picture(s, q("design"), q("file")), "image/png",
                             {"Cache-Control": "no-cache"})
    if path.startswith("scoreboards/fonts"):
        t = create._peek(app, scoreboards.saving_kind(s, q("theme") or "THEME1"))
        folder = t.folder if t else None
        if path == "scoreboards/fonts":
            out = scorefonts.listing(s, folder)
            out["saving"] = create._saving_info(app, scoreboards.saving_kind(s, q("theme") or "THEME1"))["target"]
            return out
        if path == "scoreboards/fonts/file":
            return handler._file(scorefonts.font_path(folder, q("name")), "application/octet-stream",
                                 {"Cache-Control": "no-cache"})
        if path == "scoreboards/fonts/design-file":
            ws = scoredesigns.workspace(s, {"name": q("design")})
            return handler._file(scorefonts.design_font_path(ws, q("name")), "application/octet-stream",
                                 {"Cache-Control": "no-cache"})
    if path == "scoreboards/saved":
        t = create._peek(app, scoreboards.saving_kind(s, q("theme")))
        return {"state": scoreboards.read_saved(t.folder if t else None, q("theme"), q("asset"),
                                                scoreboards.overlay_alias(s, q("theme"), q("asset")))}
    raise create.CreateError(f"no such endpoint: GET {create.PREFIX}{path}", 404)


def post(handler, path, body):
    from . import createapi as create
    app = handler.app
    s = app.settings
    body = body if isinstance(body, dict) else {}
    if path == "scoreboards/draw":
        t = create._peek(app, scoreboards.saving_kind(s, body.get("theme")))
        saved = scoredesigns.saved_colours(t.folder if t else None, body.get("theme"))
        return scoreboards.draw(s, body, t.textures if t else None, saved)
    if path == "scoreboards/tracks":
        return scoreboards.tracks(s, body)
    if path == "scoreboards/pictures":
        indices = _int_list(body.get("indices"))
        if indices is None:
            raise create.CreateError("Say which textures to draw.")
        rel = gamefiles.spelling(s, body.get("pack"))
        if not rel.upper().endswith(".TEX"):
            raise create.CreateError("That file is not a texture pack.")
        return create._pictures(app)._drawn(s, rel, "full", set(indices), {})
    if path == "scoreboards/save":
        create._not_busy(app, "change a mod")
        theme, name, items = scoreboards.check_save(s, body)       # refused here: no mod is made
        state = body.get("state")
        kind = scoreboards.saving_kind(s, theme)
        t = create._peek(app, kind)
        if t is not None:   # a save made under the overlay's old name goes on in that file
            name = scoreboards.saved_name(t.folder, theme, body.get("asset"),
                                          scoreboards.overlay_alias(s, theme, body.get("asset")))
        if any(e.get("runs") for e in items):   # a whole-file style would undo a design in the same mod
            why = scoredesigns.clash(t.folder if t else None, items[0]["file"], "style")
            if why:
                raise create.CreateError(why)
        if not items and (t is None or not (t.folder / "layouts" / name).is_file()):
            raise create.CreateError("Nothing is changed yet.")
        out = create._write_into(app, kind, lambda t: scoreboards.save_recipe(t.folder, name, items, state))
        if any(e.get("runs") for e in items):   # single-piece edits: a style, which starts from the game's file
            all_mods = create._all(app)
            try:
                on = app.selected(all_mods)
            except Exception:
                on = []
            warn = scoreboards.style_warning(scoreboards.others_touching(
                s, all_mods, on, out["mod_id"], scoreboards.original_layout(s, theme)[0]))
            if warn:
                out["warning"] = warn
        return out
    if path == "scoreboards/style":
        create._not_busy(app, "change a mod")
        scoreboards.check_style(s, body)       # refused here: nothing is made
        kind = scoreboards.saving_kind(s, body.get("theme"))
        pack = scoreboards.original_layout(s, body.get("theme"))[0][:-4] + ".TEX"
        with create._MAKING:
            folder, meta, items = scoreboards.check_style(s, body)   # again: another save may have taken the name
            t = create._peek(app, kind)
            scoreboards.make_style(s, folder, meta, items, t.textures if t else None, pack)
            with app._lock:
                library.place(create._all(app), s, [folder])
            app._switch_on([folder])
        app.refresh_in_background()
        return {"mod": meta["name"], "mod_id": folder, "new_mod": True, "mod_on": create._is_on(app, folder),
                "saved": "layouts/style.json"}
    if path in ("scoreboards/fonts/import", "scoreboards/fonts/remove"):
        create._not_busy(app, "change a mod")
        kind = scoreboards.saving_kind(s, body.get("theme") or "THEME1")
        t = create._peek(app, kind)
        if path.endswith("import"):
            all_mods = create._all(app)
            try:
                on = set(app.selected(all_mods))
            except Exception:
                on = set()
            extra = scorefonts.imports_of([m for m in library.ordered(all_mods, s)
                                           if m.id in on and (t is None or m.id != t.mod_id)])
            checked = scorefonts.check_import(s, t.folder if t else None, body.get("font"), body.get("name"),
                                              body.get("data"), extra)       # refused here: nothing is written
            return create._write_into(app, kind, lambda t: scorefonts.write_import(t.folder, checked))
        if t is None or body.get("font") not in scorefonts.mapping(t.folder):
            raise create.CreateError("That game font has no imported font in this mod.")
        return create._write_into(app, kind, lambda t: scorefonts.remove(t.folder, body.get("font")))
    if path == "scoreboards/design/font":
        d = body.get("design")
        if not isinstance(d, dict):
            raise create.CreateError("Open or start a design first.")
        return scorefonts.design_font(s, scoredesigns.workspace(s, d), body.get("font"), body.get("name"),
                                      body.get("data"))
    if path.startswith("scoreboards/design/") or path.startswith("scoreboards/boards/") or path in (
            "scoreboards/broadcast/match", "scoreboards/package"):
        return _designs(app, s, path, body)
    raise create.CreateError(f"no such endpoint: POST {create.PREFIX}{path}", 404)


def _designs(app, s, path, body):
    from . import createapi as create
    if path == "scoreboards/design/draw":
        t = create._peek(app, scoreboards.saving_kind(s, body.get("theme")))
        return scoredesigns.draw(s, body, t.textures if t else None)
    if path == "scoreboards/design/open":
        return scoredesigns.open_file(s, body.get("name"), body.get("data"))
    if path == "scoreboards/design/bundle":
        return scoredesigns.bundle(s, body.get("design"))
    if path == "scoreboards/design/picture":
        return scoredesigns.add_picture(s, body.get("design"), body.get("name"), body.get("data"))
    if path == "scoreboards/design/save":
        create._not_busy(app, "change a mod")
        theme = body.get("theme")
        _rel, entry, pics = scoredesigns.design_entry(s, theme, body.get("design"))   # refused here: no mod made
        scoredesigns.missing_pictures(s, entry["design"])
        t = create._peek(app, scoreboards.saving_kind(s, theme))
        why = scoredesigns.clash(t.folder if t else None, entry["file"], "design")
        if why:
            raise create.CreateError(why)
        src = scoredesigns.workspace(s, entry["design"])
        return create._write_into(app, scoreboards.saving_kind(s, theme),
                                  lambda t: scoredesigns.save_design(s, t.folder, theme, entry, pics, src))
    if path == "scoreboards/boards/colours":
        t = create._peek(app, "stadiums")
        park = body.get("park")
        return scoredesigns.board_colours(s, park, scoredesigns.read_recipe(
            t.folder if t else None, scoredesigns.board_file(park)) if isinstance(park, str) else None)
    if path in ("scoreboards/boards/match", "scoreboards/boards/recolour", "scoreboards/boards/clear"):
        create._not_busy(app, "change a mod")
        park = body.get("park")
        names = [p["park"] for p in scoredesigns.parks(s)]
        todo = ([p["park"] for p in scoredesigns.parks(s) if p["club"]] if park == "all" and
                path.endswith("match") else [park])
        if any(p not in names for p in todo):
            raise create.CreateError("The game has no ballpark boards called that.")
        t = create._peek(app, "stadiums")
        plan = {}
        for p in todo:      # every park worked out before anything is written
            if path.endswith("match"):
                plan[p] = scoredesigns.match_park(s, p, body.get("source"), bool(body.get("keep", True)),
                                                  bool(body.get("font")))
            elif path.endswith("clear"):
                plan[p] = []
            else:
                old, new = body.get("from"), body.get("to")
                if not all(isinstance(c, str) and scoredesigns.dz._HEX.fullmatch(c) for c in (old, new)):
                    raise create.CreateError("Pick a colour as #rrggbb.")
                rels = scoredesigns._park_rels(s, p)
                plan[p] = scoredesigns.recolour(
                    scoredesigns.read_recipe(t.folder if t else None, scoredesigns.board_file(p)),
                    scoredesigns.screens_of(s, rels), old, new)
        for items in plan.values():   # every park checked before any file is written
            if any(recipe.problem(e) for e in items):
                raise create.CreateError("These colours can't be saved: one of them is outside what a recipe can "
                                         "hold.")
        if all(not v for v in plan.values()) and (t is None or not any(
                (t.folder / "layouts" / scoredesigns.board_file(p)).is_file() for p in plan)):
            raise create.CreateError("Nothing to change on these boards.")

        def work(t):
            for p, items in plan.items():
                scoredesigns.write_recipe(t.folder, scoredesigns.board_file(p), items)
            return {"parks": len(plan)}
        return create._write_into(app, "stadiums", work)
    if path == "scoreboards/broadcast/match":
        create._not_busy(app, "change a mod")
        pack = body.get("pack")
        if pack not in dict(scoreboards.BROADCAST):
            raise create.CreateError("That is not one of the game's broadcast packs.")
        items = scoredesigns.match_broadcast(s, pack, body.get("source"), bool(body.get("font")))
        kind = scoreboards.saving_kind(s, pack)
        return create._write_into(app, kind, lambda t: scoredesigns.write_recipe(
            t.folder, f"broadcast-{pack.lower()}.json", items))
    if path == "scoreboards/package":
        create._not_busy(app, "change a mod")
        with create._MAKING:   # worked out once, under the lock: a refusal makes nothing
            folder, meta, files, notes = scoredesigns.check_package(s, body)
            scoredesigns.make_package(s, folder, meta, files)
            with app._lock:
                library.place(create._all(app), s, [folder])
            app._switch_on([folder])
        app.refresh_in_background()
        return {"mod": meta["name"], "mod_id": folder, "new_mod": True, "mod_on": create._is_on(app, folder),
                "parks": sum(1 for k in files if "/board-" in k), "notes": notes}
    raise create.CreateError(f"no such endpoint: POST {create.PREFIX}{path}", 404)
