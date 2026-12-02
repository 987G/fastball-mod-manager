"""The ROSTERS screen's API (/api/rosters/...), on app/rostereditor.py and app/rosterpics.py.

Every edit goes into one roster mod: My Rosters or the mod picked on the screen (kept in state/rosters.json). My
Rosters is made (switched on and put last in the library, so its changes win) only when a change is first written:
a refused change leaves no mod and no library change behind. The screen shows the league the edits apply to: the
switched-on mods plus the mod edits go into. Edits are refused while a Play or a build is under way (they write into
the mods folder Play reads). Answers are (status, content type, body, headers); JSON bodies are dicts.
"""
from __future__ import annotations

import base64
import binascii
import json
import re
import threading
from http import HTTPStatus
from pathlib import Path
from urllib.parse import quote

from . import config, mods, releases, rostereditor as ed, rosterpics as pics, rosters

STATE = "rosters.json"
BIG_BODY = 24 * 1024 * 1024          # a picture (base64) or a roster file
SMALL_BODY = 1024 * 1024
BIG_PATHS = ("/api/rosters/picture", "/api/rosters/import")
CAREERS = ("Careers and seasons you have already started keep the rosters saved with them, so changes here show "
           "in new ones and in single games.")
WHERE = "Your changes go into a roster mod, never straight into the game; Play puts them in."
ONLY_HERE = "This works only in Show Mod Manager; Mod the Show Manager skips it."
JSON = "application/json; charset=utf-8"


def body_limit(path: str) -> int:
    return BIG_BODY if path in BIG_PATHS else SMALL_BODY


class Refused(Exception):
    def __init__(self, text: str, code: int = HTTPStatus.BAD_REQUEST):
        super().__init__(text)
        self.code = code


_SCREENS: dict[int, "RosterScreen"] = {}
_SCREENS_LOCK = threading.Lock()


def screen_of(app) -> "RosterScreen":
    with _SCREENS_LOCK:
        screen = _SCREENS.get(id(app))
        if screen is None or screen.app is not app:
            screen = _SCREENS[id(app)] = RosterScreen(app)
        return screen


class RosterScreen:
    def __init__(self, app):
        self.app = app
        self._lock = threading.Lock()   # one edit at a time
        self._kept: tuple | None = None  # (view key, view): the last league built

    # ---- plumbing ------------------------------------------------------------------------------------------------
    @property
    def settings(self):
        return self.app.settings

    def handle(self, method: str, path: str, query: dict, body) -> tuple[int, str, bytes, dict]:
        route = ROUTES.get((method, path))
        if route is None:
            return _json(HTTPStatus.NOT_FOUND, {"error": f"no such endpoint: {method} {path}"})
        try:
            if method == "POST":
                busy = self.app._busy("change rosters")
                if busy:
                    return _json(busy[0], busy[1])
                if not isinstance(body, dict):
                    raise Refused("The request is not in the form the screen sends.")
                with self._lock:
                    return route(self, body)
            return route(self, {k: v[0] for k, v in query.items()})
        except Refused as err:
            return _json(err.code, {"error": str(err)})
        except (ed.EditError, pics.PictureError) as err:
            return _json(HTTPStatus.BAD_REQUEST, {"error": str(err)})
        except OSError as err:
            why = getattr(err, "strerror", None) or str(err)
            return _json(HTTPStatus.INTERNAL_SERVER_ERROR,
                         {"error": f"A file the rosters need could not be read or written ({why})."})

    def _mods(self) -> tuple[list, set]:
        all_mods = mods.load_all(self.settings)
        chosen = set(self.app._selected_or_none(all_mods))
        on = {m.id for m in all_mods if m.id in chosen and not mods.unavailable_reason(m)}
        return all_mods, on

    def _state(self) -> dict:
        try:
            data = json.loads((Path(self.settings.state) / STATE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _targets(self, all_mods: list) -> list:
        """Mods edits may go into: the player's own (not release mods), My Rosters included."""
        try:
            downloaded = set(releases.installed(self.settings))
        except releases.ReleaseError:
            downloaded = {m.id for m in all_mods}
        return [m for m in all_mods if m.id not in downloaded and not m.runtime and not m.files
                and not mods.unavailable_reason(m)]

    def _target_id(self, all_mods: list) -> str:
        wanted = self._state().get("target")
        ids = {m.id for m in self._targets(all_mods)}
        return wanted if wanted in ids else ed.MY_ROSTERS

    def _context(self) -> tuple:
        """(the target (My Rosters not made yet stands in unmade), the mods the league is built from with it, every
        mod, the switched-on ids)."""
        all_mods, on = self._mods()
        target = ed.target_of(self.settings, all_mods, self._target_id(all_mods))
        return target, ed.in_order(self.settings, all_mods, on, also=target), all_mods, on

    def _view(self, chosen: list):
        """The league from these mods, kept while nothing it depends on changes."""
        key = ed.view_key(self.settings, chosen)
        if self._kept is not None and self._kept[0] == key:
            return self._kept[1]
        view = ed.build_view(self.settings, chosen)
        self._kept = (key, view)
        return view

    def _saved(self, target, text: str) -> dict:
        """After a write: the mod switched on (its changes go in at the next Play) and the page's lists refreshed."""
        self.app._switch_on([target.mod.id])
        self.app.refresh_in_background()
        return {"ok": True, "message": text, "target": target.mod.id, "target_name": target.mod.name}

    def _edits(self, target) -> ed.Edits:
        """The target's edits for showing (unreadable ones show as none; an edit then says why it is refused)."""
        if not target.exists:
            return ed.empty_edits()
        try:
            return ed.load_edits(target.mod.folder)
        except ed.EditError:
            return ed.empty_edits(target.mod.id)

    # ---- reading -------------------------------------------------------------------------------------------------
    def overview(self, q) -> tuple:
        target, chosen, all_mods, on = self._context()
        view = self._view(chosen)
        names = {m.id: m.name for m in all_mods}
        notes = [f"{names.get(m, m)}: {n}" for m, _f, n in view.notes]
        free = sum(1 for p in view.league.players if p.team == rosters.FREE_AGENT)
        targets = [{"id": m.id, "name": m.name, "on": m.id in on} for m in self._targets(all_mods)]
        if not target.exists:
            targets.insert(0, {"id": ed.MY_ROSTERS, "name": ed.MY_ROSTERS, "on": False, "new": True})
        return _json(200, {
            "levels": [{"key": k, "label": label} for k, label, _r in ed.LEVELS] + [{"key": ed.FREE,
                                                                                       "label": "FREE AGENTS"}],
            "teams": ed.team_rows(view), "free_count": free, "targets": targets, "target": target.mod.id,
            "target_on": target.mod.id in on or not target.exists, "careers": CAREERS, "where": WHERE,
            "only_here": ONLY_HERE,
            "notes": notes, "whole_from": view.whole_from, "base": ed.base_text(view.whole_from),
            "aluminum": [{"style": s, "name": n} for s, n in ed.ALUMINUM_BATS.items()],
            "arcade": self._edits(target).arc.get("arcade"),
            "body_parts": list(rosters.BODY_PARTS), "rating_groups": list(rosters.RATING_GROUPS)})

    def team(self, q) -> tuple:
        target, chosen, _all, _on = self._context()
        view = self._view(chosen)
        if q.get("t") == ed.FREE:
            return _json(200, {"free": True, "full": "Free agents", "hitters": ed.free_agents(view), "pitchers": [],
                               "from": []})
        t = _int(q.get("t"), "team")
        out = ed.team_detail(view, t)
        edits = self._edits(target)
        entry = ed._team_entry(edits.doc, t, create=False) or {}
        out["auto_lineup"] = str(t) in (edits.mgr.get("auto_lineup") or [])
        out["edited"] = "rename" in entry or out["auto_lineup"]
        return _json(200, out)

    def player(self, q) -> tuple:
        target, chosen, _all, _on = self._context()
        view = self._view(chosen)
        i = _int(q.get("i"), "player")
        out = ed.player_detail(view, i)
        _holder, entry = ed._find_entry(self._edits(target), view, i)
        out["edited"] = entry is not None
        out["new"] = bool(entry and entry.get("new"))
        out["can_rename"] = out["own_id"] or out["new"]
        out["faces"] = [] if out["built_face"] else [
            {"folder": f, "pack": pics.face_pack(f)[0], "name": pics.face_pack(f)[1]}
            for f in pics.face_folders(self.settings, out["first"], out["last"])]
        out["gear_names"] = ed.gear_names(self.settings, chosen)
        return _json(200, out)

    def random_name(self, q) -> tuple:
        _target, chosen, _all, _on = self._context()
        first, last = ed.random_name(self.settings, self._view(chosen))
        return _json(200, {"first": first, "last": last})

    def search(self, q) -> tuple:
        _target, chosen, _all, _on = self._context()
        return _json(200, ed.search(self._view(chosen), str(q.get("q") or "")))

    def export(self, q) -> tuple:
        _target, chosen, _all, _on = self._context()
        view = self._view(chosen)
        wanted = str(q.get("teams") or "")
        if wanted == "mlb":
            teams, name = list(range(30)), "MLB teams"
        else:
            teams = [_int(t, "team") for t in wanted.split(",") if t.strip()]
            if not teams:
                raise Refused("Pick a team to save.")
            name = view.league.teams[teams[0]].full if len(teams) == 1 and teams[0] < len(view.league.teams) \
                else "Teams"
        return _download(ed.dumps(ed.export_doc(view, teams)), name)

    def sample(self, q) -> tuple:
        return _download(ed.dumps(ed.sample_doc()), "Sample roster file")

    def builder_get(self, q) -> tuple:
        _target, chosen, _all, _on = self._context()
        return _json(200, ed.builder_names(self.settings, chosen))

    def colleges(self, q) -> tuple:
        _target, chosen, _all, _on = self._context()
        view = self._view(chosen)
        data, _who = ed._whole_file(self.settings, chosen, pics.UNIFORM_LIST)
        return _json(200, {"colleges": pics.colleges(self.settings, data, view.league.teams)})

    def pictures(self, q) -> tuple:
        target, chosen, _all, _on = self._context()
        rel = str(q.get("pack") or "")
        rows = pics.names_in(self.settings, rel)
        seen = pics.shown_all(chosen, rel)
        mine = pics.shown_all([target.mod], rel) if target.exists else {}
        for row in rows:
            got = seen.get(row["name"].lower())
            row["from"] = got[0] if got else None
            row["mine"] = row["name"].lower() in mine
        return _json(200, {"pack": rel, "pictures": rows})

    def picture(self, q) -> tuple:
        _target, chosen, _all, _on = self._context()
        rel, name = str(q.get("pack") or ""), str(q.get("name") or "")
        if q.get("original") != "1":
            got = pics.shown(chosen, rel, name)
            if got is not None:
                return 200, "image/png", Path(got[1]).read_bytes(), {"Cache-Control": "no-store"}
        path = pics.export(self.settings, rel, name)
        return 200, "image/png", path.read_bytes(), {"Cache-Control": "no-store"}

    # ---- changing ------------------------------------------------------------------------------------------------
    def set_target(self, body) -> tuple:
        all_mods, _on = self._mods()
        wanted = body.get("id")
        if wanted != ed.MY_ROSTERS and wanted not in {m.id for m in self._targets(all_mods)}:
            raise Refused("Changes can go into My Rosters or a mod of your own only.")
        config.write_json_atomic(Path(self.settings.state) / STATE, {"target": wanted})
        return _json(200, {"target": wanted})

    OPS = {"team": "edit_team", "player": "edit_player", "move": "move_player", "forget-player": "forget_player",
           "forget-team": "forget_team", "lineup": "auto_lineup", "arcade": "arcade", "random": "add_random"}
    DONE = {"team": "Saved the team's names", "player": "Saved the player", "move": "Moved the player",
            "forget-player": "Put the player back as he was", "forget-team": "Put the team's names and lineups back",
            "lineup": "The lineups will be made from the best players", "arcade": "Saved the Arcade Rosters",
            "random": "Added a new player"}

    def edit(self, body) -> tuple:
        op = body.get("op")
        if op not in self.OPS:
            raise Refused("The screen asked for a change the manager does not know.")
        target, chosen, _all, _on = self._context()
        view = ed.build_view(self.settings, chosen)
        edits = ed.load_edits(target.mod.folder) if target.exists else ed.empty_edits()
        if op in ("team", "forget-team", "lineup"):
            args = (_int(body.get("t"), "team"),) + ((body.get("values"),) if op == "team" else ())
        elif op == "random":
            args = (self.settings, _int(body.get("t"), "team"), bool(body.get("pitcher")))
        elif op == "arcade":
            args = (body.get("values"),)
        else:
            i = _int(body.get("i"), "player")
            if not 0 <= i < len(view.league.players):
                raise Refused("There is no such player.")
            args = (i,) + ((body.get("values"),) if op == "player" else
                           (body.get("to") if body.get("to") == ed.FREE else _int(body.get("to"), "team"),)
                           if op == "move" else ())
        made = getattr(ed, self.OPS[op])(edits, view, *args)
        ed.save(self.settings, chosen, target, edits, view)
        out = self._saved(target, f"{self.DONE[op]} in {target.mod.name}.")
        if op == "random" and isinstance(made, dict):
            out["player"] = {"first": made["first"], "last": made["last"]}
        return _json(200, out)

    def import_file(self, body) -> tuple:
        name, text = body.get("name"), body.get("text")
        if not isinstance(name, str) or not isinstance(text, str):
            raise Refused('expected {"name": str, "text": str}')
        if len(text.encode("utf-8")) > ed.MAX_IMPORT:
            raise Refused("That roster file is over 8 MB.")
        try:
            doc = json.loads(text.lstrip("﻿"))
        except ValueError:
            raise Refused(f"{name} is not readable JSON. {ed.WHAT_IMPORT_TAKES}") from None
        target, chosen, _all, _on = self._context()
        saved, notes, _after = ed.import_file(self.settings, chosen, target, name, doc)
        out = self._saved(target, f"Added {saved} to {target.mod.name}.")
        out.update(file=saved, notes=notes)
        return _json(200, out)

    def builder_set(self, body) -> tuple:
        target, chosen, _all, _on = self._context()
        kind = body.get("kind")
        ed.save_builder_names(self.settings, chosen, target, kind, body.get("texts"))
        if not target.exists:   # the game's own list again: nothing was made
            return _json(200, {"ok": True, "message": "That is the game's own list.", "target": target.mod.id,
                               "target_name": target.mod.name})
        return _json(200, self._saved(target, f"Saved the team builder's {kind} in {target.mod.name}."))

    def picture_set(self, body) -> tuple:
        rel, name, data = body.get("pack"), body.get("name"), body.get("png")
        if not all(isinstance(x, str) for x in (rel, name, data)):
            raise Refused('expected {"pack": str, "name": str, "png": base64 text}')
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            raise Refused("The picture did not arrive whole; try again.") from None
        target, _chosen, _all, _on = self._context()
        pics.replace(self.settings, target, rel, name, raw)
        return _json(200, self._saved(target, f"Saved the picture in {target.mod.name}; Play puts it in the game."))

    def picture_forget(self, body) -> tuple:
        rel, name = body.get("pack"), body.get("name")
        if not isinstance(rel, str) or not isinstance(name, str):
            raise Refused('expected {"pack": str, "name": str}')
        target, _chosen, _all, _on = self._context()
        if not target.exists or not pics.forget(target.mod.folder, rel, name):
            raise Refused(f"{target.mod.name} has no picture of its own for that.")
        return _json(200, self._saved(target, f"Took the picture out of {target.mod.name}."))


ROUTES = {
    ("GET", "/api/rosters"): RosterScreen.overview,
    ("GET", "/api/rosters/team"): RosterScreen.team,
    ("GET", "/api/rosters/player"): RosterScreen.player,
    ("GET", "/api/rosters/random-name"): RosterScreen.random_name,
    ("GET", "/api/rosters/search"): RosterScreen.search,
    ("GET", "/api/rosters/export"): RosterScreen.export,
    ("GET", "/api/rosters/sample"): RosterScreen.sample,
    ("GET", "/api/rosters/builder-names"): RosterScreen.builder_get,
    ("GET", "/api/rosters/colleges"): RosterScreen.colleges,
    ("GET", "/api/rosters/pictures"): RosterScreen.pictures,
    ("GET", "/api/rosters/picture"): RosterScreen.picture,
    ("POST", "/api/rosters/target"): RosterScreen.set_target,
    ("POST", "/api/rosters/edit"): RosterScreen.edit,
    ("POST", "/api/rosters/import"): RosterScreen.import_file,
    ("POST", "/api/rosters/builder-names"): RosterScreen.builder_set,
    ("POST", "/api/rosters/picture"): RosterScreen.picture_set,
    ("POST", "/api/rosters/picture/forget"): RosterScreen.picture_forget,
}


def _int(value, what: str) -> int:
    if isinstance(value, bool):
        raise Refused(f"No {what} was picked.")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,6}", value.strip()):
        return int(value)
    raise Refused(f"No {what} was picked.")


def _json(code: int, data: dict) -> tuple[int, str, bytes, dict]:
    return code, JSON, json.dumps(data).encode("utf-8"), {"Cache-Control": "no-store"}


def _download(data: bytes, name: str) -> tuple[int, str, bytes, dict]:
    plain = re.sub(r"[^A-Za-z0-9 ._()+\-]", "_", name)
    return 200, "application/json", data, {
        "Content-Disposition": f"attachment; filename=\"{plain}.json\"; filename*=UTF-8''{quote(name)}.json",
        "Cache-Control": "no-store"}
