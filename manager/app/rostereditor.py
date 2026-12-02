"""The ROSTERS screen's league and its edits.

The view (build_view) is the league as the player will get it: ROSTERS.BIN and PLAYERS.BIN as the layer has them
before any roster file (the originals, or the backups the layer keeps, with the switched-on mods' whole files and
byte merge laid on), then every switched-on mod's roster files in library order and file-name order, carried out
by app/rosters.py on one League, the same way Play builds them. It remembers which mod touched which team and
player, so the screen can say where a value came from.

Edits never go into the game. They are kept in one roster file per mod, rosters/zz-my-edits.json (named so it runs
after the mod's other roster files), in Mod the Show Manager's roster file format wherever the format can say it:
a team is named by its index ("12", which keeps working whatever another mod renames it to), a player by his id
(by his name when his id is not his alone). Moves to free agency, Auto Lineup and Arcade Rosters use the keys only
this manager reads (app/rosters.py). Each edit is carried out in memory with the new file first; only when that
works is the file written (a temporary file, then os.replace), so a refused edit changes nothing.

Team Builder Names (the names and cities the game's custom team builder offers) are two small text files the
game reads whole; changed ones go into the mod as romfs/FRONTEND/CUSTOMTEAM*.TDT.
"""
from __future__ import annotations

import json
import os
import random
import re
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import config, layer, le90, library, mods, packs, rosters

EDITS = "zz-my-edits.json"
# after EDITS in file-name order ("zz-my-edits.j..." < "zz-my-edits.m..."), so new lineups come last
MANAGER_ONLY = "zz-my-edits.manager-only.json"
# Arcade Rosters: before EDITS ("-" sorts before "."), so a player's own edits win over the league-wide settings
ARCADE = "zz-my-edits-arcade.manager-only.json"
OWN_FILES = (ARCADE, EDITS, MANAGER_ONLY)
MANAGER_ONLY_TEXT = ("Some changes in this mod (free agency, Auto Lineup, Arcade Rosters) work only in Show Mod "
                     "Manager.")
MY_ROSTERS = "My Rosters"
MY_ROSTERS_TEXT = "Your changes from the ROSTERS screen."

# (key, label, team indexes)
LEVELS = (("mlb", "MLB", range(0, 30)), ("classic", "ALL-STAR AND CLASSIC", range(30, 35)),
          ("aaa", "TRIPLE-A", range(35, 65)), ("aa", "DOUBLE-A", range(65, 95)),
          ("higha", "HIGH-A", range(95, 125)), ("other", "OTHER TEAMS", range(125, 255)))
FREE = "free"           # the free agents' "level"
COLLEGES = range(135, 154)
POSITIONS = ("P", "C", "1B", "2B", "3B", "SS", "LF", "CF", "RF")
HANDS = ("R", "L", "S")
NO_OWN_ID = 65535       # the id the game gives players who have none of their own
ALUMINUM_BATS = {22: "Generic Metal", 63: "CatX2 OL", 64: "RCKLESS", 119: "Pro Crayon", 120: "Black Pencil"}
MAX_IMPORT = 8 * 1024 * 1024
BUILDER_FILES = {"names": "FRONTEND/CUSTOMTEAMNAMES.TDT", "cities": "FRONTEND/CUSTOMTEAMLOCATIONS.TDT"}
BUILDER_TEXT = 20
NAME_FILES = ("FIRSTNAMESWHITE.TXT", "FIRSTNAMESHISPANIC.TXT", "FIRSTNAMESBLACK.TXT")
LAST_FILES = ("LASTNAMESWHITE.TXT", "LASTNAMESHISPANIC.TXT")

RATING_KEYS = {name: rosters._key(label) for name, label in rosters.RATING_FIELDS.items() if name != "RANK"}
GEAR_KEYS = {name: rosters._key(label) for name, label in rosters.GEAR_FIELDS.items()}


class EditError(ValueError):
    """An edit the screen can't make: one plain sentence; nothing was changed."""


def level_of(index: int) -> str:
    if index == rosters.FREE_AGENT:
        return FREE
    return next((key for key, _label, teams in LEVELS if index in teams), "other")


# ---- the view ------------------------------------------------------------------------------------------------------
@dataclass
class View:
    league: rosters.League
    team_from: dict[int, list[str]] = field(default_factory=dict)     # team -> names of the mods that changed it
    player_from: dict[int, list[str]] = field(default_factory=dict)   # player -> names of the mods that changed him
    notes: list[tuple[str, str, str]] = field(default_factory=list)   # (mod id, file name, note)
    whole_from: list[str] = field(default_factory=list)                # mods whose whole roster files are in
    order: list[str] = field(default_factory=list)                     # the mods' ids, in the order they run
    names: dict[str, str] = field(default_factory=dict)                # mod id -> its name
    # (mod id, every player's (first, last) just before that mod's roster files ran), for each mod that has some
    snaps: list[tuple[str, list[tuple[str, str]]]] = field(default_factory=list)
    original: tuple = ()            # the game's own ROSTERS.BIN and PLAYERS.BIN sources (to tell a whole-file mod's men)
    original_names: list | None = None


def _bases(settings, mods_in_order: list, sources: list | None = None) -> tuple[bytes, bytes, list[str]]:
    """ROSTERS.BIN and PLAYERS.BIN as the switched-on mods' whole files leave them, and those mods' names. The
    game's own two files (their sources) are added to `sources` when it is given."""
    all_targets = layer.targets(mods_in_order)
    names = {m.id: m.name for m in mods_in_order}
    out, whole = [], []
    for k, rel in zip(layer.ROSTER_BASES, (rosters.ROSTERS, rosters.PLAYERS)):
        target = all_targets.get(k) or layer.Target(rel)
        try:
            source = layer._roster_sources(settings, {k: target})[k]
            if sources is not None:
                sources.append(source)
            out.append(layer._read(layer._build_files(target, source)))
        except (OSError, layer.LayerError) as err:
            raise EditError(f"The game's {rel.rsplit('/', 1)[-1]} can't be read ({_why(err)}).") from None
        whole += [names.get(p.mod_id, p.mod_id) for p in layer._files(target)]
    return out[0], out[1], list(dict.fromkeys(whole))


def brings_rosters(mod) -> bool:
    """Whether a mod brings its own whole ROSTERS.BIN or PLAYERS.BIN (a "real rosters" mod). Two file checks, no
    walk of the mod's folders (the MODS screen asks for every mod)."""
    if getattr(mod, "romfs", None) is None:
        return False
    try:
        return any((Path(mod.romfs) / rel).is_file() for rel in (rosters.ROSTERS, rosters.PLAYERS))
    except OSError:
        return False


def saving_to(settings) -> str:
    """The mod the ROSTERS screen saves changes into (its choice in state/rosters.json, else My Rosters)."""
    try:
        wanted = json.loads((Path(settings.state) / "rosters.json").read_text(encoding="utf-8")).get("target")
    except (OSError, ValueError, AttributeError):
        wanted = None
    return wanted if isinstance(wanted, str) and wanted else MY_ROSTERS


def roster_note(mod, on: bool, saving: str | None = None) -> str | None:
    """The MODS screen's sentence for a mod the ROSTERS screen works with: the one it saves changes into (`saving`,
    a mod id), or one that brings whole roster files (the rosters it shows and changes)."""
    if mod.id == saving:
        return "The ROSTERS screen saves your changes in this mod."
    if not brings_rosters(mod):
        return None
    if on:
        return "The ROSTERS screen shows and changes these rosters; your changes there go on top of them."
    return "Switch this mod on to see and change its rosters on the ROSTERS screen."


def base_text(whole_from: list[str]) -> str:
    """One sentence for the ROSTERS screen: whose rosters the edits go on top of."""
    if not whole_from:
        return "You are changing the game's own rosters."
    names = whole_from[0] if len(whole_from) == 1 else ", ".join(whole_from[:-1]) + " and " + whole_from[-1]
    return f"You are changing the rosters from {names}; your changes go on top of them."


def _why(err) -> str:
    return getattr(err, "strerror", None) or str(err)


def _roster_files(mods_in_order: list, swaps: dict | None = None) -> list[tuple]:
    """(mod, file name, doc or None, path or None) in the order Play carries them out (library order, then file
    names the way layer.roster_parts sorts them). `swaps` {(mod id, file name): doc or None} stand in for those
    files, or join the mod's files in name order when it has none of that name; None takes the file away."""
    swaps = swaps or {}
    out = []
    for mod in mods_in_order:
        files: dict[str, tuple] = {p.detail: (None, p.source) for rel, p in layer.roster_parts(mod)
                                   if rel == rosters.ROSTERS}
        for (mod_id, name), doc in swaps.items():
            if mod_id == mod.id:
                files[name] = (doc, None) if doc is not None else ("gone", None)
        for name in sorted(files):
            doc, path = files[name]
            if doc == "gone":
                continue
            out.append((mod, name, doc, path))
    return out


def build_view(settings, mods_in_order: list, swaps: dict | None = None) -> View:
    """The league as Play would build it from these mods (switched-on ones, in library order). `swaps`: {(mod id,
    file name): doc or None} carried out in place of those files (None: as if the file were gone)."""
    sources: list = []
    rdata, pdata, whole = _bases(settings, mods_in_order, sources)
    try:
        league = rosters.League(rdata, pdata)
    except le90.Le90Error as err:
        raise EditError(f"The game's roster files can't be read ({err}).") from None
    view = View(league, whole_from=whole, order=[m.id for m in mods_in_order],
                names={m.id: m.name for m in mods_in_order}, original=tuple(sources))
    for mod, name, doc, path in _roster_files(mods_in_order, swaps):
        if not view.snaps or view.snaps[-1][0] != mod.id:
            view.snaps.append((mod.id, [(p.first, p.last) for p in league.players]))
        if doc is None:
            try:
                doc = rosters.load(path)
            except rosters.RecipeError as err:
                view.notes.append((mod.id, name, f"{name} {err}, so it was skipped."))
                continue
            except OSError as err:
                view.notes.append((mod.id, name, f"{name} can't be opened ({_why(err)}), so it was skipped."))
                continue
        seen = len(league.notes)
        league.apply_doc(doc, name)
        view.notes += [(mod.id, name, note) for note in league.notes[seen:]]
        teams, players = league.last_touched()
        for t in teams:
            _add(view.team_from, t, mod.name)
        for i in players:
            _add(view.player_from, i, mod.name)
    return view


def _add(table: dict, key: int, name: str) -> None:
    names = table.setdefault(key, [])
    if name in names:
        names.remove(name)
    names.append(name)   # the last one is the mod whose change you see


# ---- reading the view ----------------------------------------------------------------------------------------------
def _role(slot: int | None) -> str | None:
    if slot is None:
        return None
    if slot < 5:
        return "SP"
    if slot == 5:
        return "CP"
    if slot < 30:
        return "RP"
    return None


def player_row(view: View, i: int, slot: int | None = None) -> dict:
    p = view.league.players[i]
    return {"i": i, "id": p.id, "first": p.first, "last": p.last, "pos": POSITIONS[p.pos] if p.pos < 9 else "?",
            "role": _role(slot), "number": p.bits("jersey"), "overall": p.rating("RANK"), "team": p.team,
            "bats": HANDS[p.bits("bats")] if p.bits("bats") < 3 else "R", "throws": "L" if p.bits("throws") else "R",
            "from": view.player_from.get(i, [])}


def _team_count(view: View) -> list[int]:
    count = [0] * len(view.league.teams)
    for t in range(len(view.league.teams)):
        count[t] = sum(1 for n in view.league.roster_of(t).slots if n)
    return count


def team_rows(view: View) -> list[dict]:
    counts = _team_count(view)
    return [{"t": t.index, "city": t.city, "name": t.name, "short": t.short, "full": t.full,
             "level": level_of(t.index), "players": counts[t.index], "from": view.team_from.get(t.index, [])}
            for t in view.league.teams]


def team_detail(view: View, t: int) -> dict:
    teams = view.league.teams
    if not 0 <= t < len(teams):
        raise EditError("There is no such team.")
    team = teams[t]
    slots = view.league.roster_of(t).slots
    pitchers = [player_row(view, n - 1, k) for k, n in enumerate(slots[:30]) if n]
    hitters = [player_row(view, n - 1, k) for k, n in enumerate(slots[30:], 30) if n]
    return {"t": t, "city": team.city, "name": team.name, "short": team.short, "full": team.full,
            "level": level_of(t), "college": t in COLLEGES, "from": view.team_from.get(t, []),
            "pitchers": pitchers, "hitters": hitters}


def free_agents(view: View) -> list[dict]:
    rows = [player_row(view, p.i) for p in view.league.players if p.team == rosters.FREE_AGENT]
    rows.sort(key=lambda r: (r["last"].lower(), r["first"].lower(), r["i"]))
    return rows


def player_detail(view: View, i: int) -> dict:
    players = view.league.players
    if not 0 <= i < len(players):
        raise EditError("There is no such player.")
    p = players[i]
    row = player_row(view, i)
    row.update({"height": p.bits("height"), "built_face": p.built_face,
                "team_name": view.league.teams[p.team].full if p.team < len(view.league.teams) else "Free agent",
                "ratings": {key: p.rating(name) for name, key in RATING_KEYS.items()},
                "gear": {key: p.gear(name) for name, key in GEAR_KEYS.items()},
                "own_id": _own_id(view, i)})
    row["can_rename"] = row["own_id"]
    return row


def search(view: View, text: str, limit: int = 60) -> dict:
    words = text.strip().lower().split()
    if not words:
        return {"teams": [], "players": []}
    teams = [r for r in team_rows(view)
             if all(w in f"{r['full']} {r['short']}".lower() for w in words)][:limit]
    players = [player_row(view, p.i) for p in view.league.players
               if all(w in p.name.lower() for w in words)][:limit]
    return {"teams": teams, "players": players}


def _own_id(view: View, i: int) -> bool:
    pid = view.league.players[i].id
    return pid != NO_OWN_ID and sum(1 for p in view.league.players if p.id == pid) == 1


# ---- the edits files -----------------------------------------------------------------------------------------------
@dataclass
class Edits:
    """A mod's two edits files: `doc` (EDITS) holds only what Mod the Show Manager's roster files can say;
    `mgr` (MANAGER_ONLY, "teams" always empty, so the other manager loads it and does nothing) holds free agents
    and new lineups; `arc` (ARCADE, "teams" empty too, carried out before EDITS) holds Arcade Rosters. Only this
    manager carries out the last two."""
    doc: dict
    mgr: dict
    arc: dict = field(default_factory=lambda: {"format": rosters.FORMAT, "teams": []})
    mod_id: str = MY_ROSTERS   # the mod these are in: who an entry is about is read as the league stands before it

    @property
    def empty(self) -> bool:
        return not self.doc["teams"] and not self.manager_only

    @property
    def manager_only(self) -> bool:
        return bool(self.mgr.get("free_agents") or self.mgr.get("auto_lineup") or self.arc.get("arcade"))

    @property
    def later(self) -> bool:
        """Whether the manager-only file after EDITS has anything."""
        return bool(self.mgr.get("free_agents") or self.mgr.get("auto_lineup"))


def empty_doc() -> dict:
    return {"format": rosters.FORMAT, "teams": []}


def empty_edits(mod_id: str = MY_ROSTERS) -> Edits:
    return Edits(empty_doc(), empty_doc(), empty_doc(), mod_id)


def edits_path(folder: Path, name: str = EDITS) -> Path:
    return Path(folder) / "rosters" / name


def _load_one(folder: Path, name: str) -> dict:
    path = edits_path(folder, name)
    if not path.is_file():
        return empty_doc()
    try:
        doc = rosters.load(path)
    except (rosters.RecipeError, OSError) as err:
        raise EditError(f"{name} in {Path(folder).name} can't be read ({err}), so nothing was changed; fix or "
                        "remove it first.") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("teams"), list):
        raise EditError(f"{name} in {Path(folder).name} is not a roster file, so nothing was changed; fix or "
                        "remove it first.")
    return doc


def load_edits(folder: Path) -> Edits:
    edits = Edits(_load_one(folder, EDITS), _load_one(folder, MANAGER_ONLY), _load_one(folder, ARCADE),
                  Path(folder).name)
    if "arcade" in edits.mgr:   # written before Arcade had a file of its own: it moves there at the next save
        old = edits.mgr.pop("arcade")
        edits.arc.setdefault("arcade", old)
    return edits


def write_json(path: Path, data) -> None:
    config.write_json_atomic(path, data)


def _team_entry(doc: dict, t: int, create: bool = True) -> dict | None:
    for entry in doc["teams"]:
        if isinstance(entry, dict) and str(entry.get("team")) == str(t):
            return entry
    if not create:
        return None
    entry = {"team": str(t)}
    doc["teams"].append(entry)
    return entry


def _entries(edits: Edits):
    """Every (list, player entry): the teams' players, then the free agents."""
    for entry in edits.doc["teams"]:
        if isinstance(entry, dict) and isinstance(entry.get("players"), list):
            for raw in entry["players"]:
                if isinstance(raw, dict):
                    yield entry["players"], raw
    if isinstance(edits.mgr.get("free_agents"), list):
        for raw in edits.mgr["free_agents"]:
            if isinstance(raw, dict):
                yield edits.mgr["free_agents"], raw


def _find_entry(edits: Edits, view: View, i: int):
    """(the list holding the player's entry, the entry) or (None, None)."""
    p = view.league.players[i]
    own = _own_id(view, i)
    was = _was(view, i, edits.mod_id)
    for holder, raw in _entries(edits):
        if _is_him(raw, p, own, was):
            if "match" not in raw and raw.get("new") is not True \
                    and ("id" not in raw or not {"first", "last"} & set(raw)):
                raw["match"] = _match_of(view, i, edits.mod_id)   # an entry saved before entries named him
            return holder, raw
    return None, None


def _snaps_until(view: View, mod_id: str | None) -> list[list[tuple[str, str]]]:
    """Every player's name before each roster-file mod that runs before `mod_id`'s own files, and last as they
    stand right before its own (as they are now when it is not among the mods or runs after every other)."""
    now = [(p.first, p.last) for p in view.league.players]
    if mod_id not in view.order:
        return [s for _m, s in view.snaps] + [now]
    at = view.order.index(mod_id)
    out = []
    for m, names in view.snaps:
        out.append(names)
        if view.order.index(m) >= at:
            return out
    return out + [now]


def _was(view: View, i: int, mod_id: str | None) -> tuple[str, str]:
    """Player i's name as the league stands just before `mod_id`'s own roster files: who its edits are about
    (a mod later in the library may rename him; at Play its file runs after these edits)."""
    names = _snaps_until(view, mod_id)[-1]
    p = view.league.players[i]
    return names[i] if i < len(names) else (p.first, p.last)


def _came_from(view: View, i: int, mod_id: str | None) -> str | None:
    """The mod that gave player i the name he has before `mod_id`'s edits: a roster file's mod before it, else a
    mod's whole roster files when that record holds someone else in the game's own; None for the game's own man."""
    snaps = _snaps_until(view, mod_id)
    order = [m for m, _s in view.snaps]
    for k in range(len(snaps) - 2, -1, -1):
        if i < len(snaps[k]) and snaps[k][i] != snaps[k + 1][i]:
            return view.names.get(order[k], order[k])
    if not view.whole_from:
        return None
    if view.original_names is None:
        try:
            game = rosters.League(*(layer._read(s) for s in view.original))
            view.original_names = [(p.first, p.last) for p in game.players]
        except (OSError, le90.Le90Error, TypeError):
            view.original_names = []
    if not view.original_names:
        return None
    if i >= len(view.original_names) or snaps[0][i] != view.original_names[i]:
        return view.whole_from[-1]
    return None


def _match_of(view: View, i: int, mod_id: str | None) -> dict:
    first, last = _was(view, i, mod_id)
    out = {"first": first, "last": last}
    origin = _came_from(view, i, mod_id)
    if origin:
        out["from"] = origin
    return out


def _lower(first, last) -> tuple[str, str]:
    return str(first).lower(), str(last).lower()


def _is_him(raw: dict, p, own: bool, was: tuple[str, str]) -> bool:
    """Whether an entry is about player p (`was`: his name just before this mod's edits). An entry with "match"
    is his by the rule Play uses (rosters.League._match): with an id, that id and rosters.same_man; without
    one, the same name."""
    match = raw.get("match")
    if isinstance(match, dict):
        named = _lower(match.get("first", ""), match.get("last", ""))
        if raw.get("id") is not None:
            return raw.get("id") == p.id and rosters.same_man(*was, str(match.get("first", "")),
                                                              str(match.get("last", "")))
        return named == _lower(*was)
    if own and raw.get("id") == p.id:
        return True
    return raw.get("id") is None and _lower(raw.get("first", p.first), raw.get("last", "")) == _lower(p.first, p.last)


def _new_entry(view: View, i: int, mod_id: str | None) -> dict:
    """A player's entry: his id (or his name when he has no id of his own) for Mod the Show Manager, and "match"
    (ours): his name just before this mod's edits and the mod that gave it to him, so the edit follows the man,
    not his record or id, when a roster mod that has him is switched off or another one comes in (rosters.py)."""
    p = view.league.players[i]
    match = _match_of(view, i, mod_id)
    if _own_id(view, i):
        return {"id": p.id, "match": match}
    return {"first": match["first"], "last": match["last"], "match": match}


def _tidy(edits: Edits) -> Edits:
    """Empty player lists go, then team entries with nothing left in them; empty manager-only parts go."""
    doc = edits.doc
    for entry in doc["teams"]:
        if isinstance(entry, dict) and entry.get("players") == []:
            del entry["players"]
    doc["teams"] = [e for e in doc["teams"] if not (isinstance(e, dict) and set(e) <= {"team", "players"}
                                                    and not e.get("players"))]
    for key in ("free_agents", "auto_lineup"):
        if key in edits.mgr and not edits.mgr[key]:
            del edits.mgr[key]
    if "arcade" in edits.arc and not edits.arc["arcade"]:
        del edits.arc["arcade"]
    edits.mgr["teams"] = []
    edits.arc["teams"] = []
    return edits


# ---- checking what the screen sends --------------------------------------------------------------------------------
def _text(value, what: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise EditError(f"The {what} can't be empty.")
    value = value.strip()
    if len(value) > limit:
        raise EditError(f"The {what} can be at most {limit} letters long.")
    if any(not (32 <= ord(ch) <= 255) for ch in value):
        raise EditError(f"The {what} has letters the game can't show.")
    return value


def _number(value, what: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise EditError(f"The {what} must be a whole number.")
    if not low <= value <= high:
        raise EditError(f"The {what} must be from {low} to {high}.")
    return value


def _limit(view: View, table: str, name: str) -> int:
    db = view.league.rdb if table == "D_TEAM_PROF" else view.league.pdb
    return max(db.schemas[table].field(name).size - 1, 0)


def _gear_top(view: View, name: str) -> int:
    return view.league._gear_top(name) or 0xFFFF


def _player_values(view: View, values) -> dict:
    """The screen's player form, checked, as roster file keys."""
    if not isinstance(values, dict):
        raise EditError("The player's values are missing.")
    out = {}
    for key, what in (("first", "first name"), ("last", "last name")):
        if key in values:
            out[key] = _text(values[key], what, _limit(view, "PLR_PROFS", "FIRST_NAME" if key == "first"
                                                       else "LAST_NAME"))
    if "pos" in values:
        if values["pos"] not in POSITIONS:
            raise EditError("That position is not one the game has.")
        out["pos"] = values["pos"]
    if "number" in values:
        out["number"] = _number(values["number"], "number", 0, rosters.NUMBER_TOP)
    if "bats" in values:
        if values["bats"] not in HANDS:
            raise EditError("A player bats R, L or S.")
        out["bats"] = values["bats"]
    if "throws" in values:
        if values["throws"] not in ("R", "L"):
            raise EditError("A player throws R or L.")
        out["throws"] = values["throws"]
    if "height" in values:
        out["height"] = _number(values["height"], "height", rosters.SHORTEST, rosters.TALLEST)
    if "overall" in values:
        out["overall"] = _number(values["overall"], "overall", 0, rosters.RATING_TOP)
    for block, keys, top in (("ratings", RATING_KEYS, lambda name: rosters.RATING_TOP),
                             ("gear", GEAR_KEYS, lambda name: _gear_top(view, name))):
        raw = values.get(block)
        if raw is None:
            continue
        if not isinstance(raw, dict):
            raise EditError(f"The player's {block} are missing.")
        by_key = {key: name for name, key in keys.items()}
        for key, value in raw.items():
            if key not in by_key:
                raise EditError(f'The game has no {block[:-1] if block == "ratings" else block} called "{key}".')
            out.setdefault(block, {})[key] = _number(value, key.replace("_", " "), 0, top(by_key[key]))
    return out


def _now(view: View, i: int) -> dict:
    """The player's values in the view, as roster file keys."""
    d = player_detail(view, i)
    return {"first": d["first"], "last": d["last"], "pos": d["pos"], "number": d["number"], "bats": d["bats"],
            "throws": d["throws"], "height": d["height"], "overall": d["overall"], "ratings": d["ratings"],
            "gear": d["gear"]}


# ---- the edits -----------------------------------------------------------------------------------------------------
def edit_team(edits: Edits, view: View, t: int, values) -> None:
    team = team_detail(view, t)
    if not isinstance(values, dict):
        raise EditError("The team's names are missing.")
    entry = _team_entry(edits.doc, t)
    rename = dict(entry.get("rename") or {})
    for key, field_name, what in (("city", "CITY_NAME", "city"), ("name", "TEAM_NAME", "team name"),
                                  ("short", "SHORT_NAME", "short name")):
        if key not in values:
            continue
        text = _text(values[key], what, _limit(view, "D_TEAM_PROF", field_name))
        if key == "short" and t in COLLEGES and text != team["short"]:
            raise EditError("A college keeps its short name, because its logos and uniforms are found by it.")
        if text != team[key] or key in rename:
            rename[key] = text
    if rename:
        entry["rename"] = rename
    else:
        entry.pop("rename", None)
    _tidy(edits)


def edit_player(edits: Edits, view: View, i: int, values) -> None:
    wanted = _player_values(view, values)
    now = _now(view, i)
    holder, entry = _find_entry(edits, view, i)
    if entry is None:
        entry = _new_entry(view, i, edits.mod_id)
        holder = _holder(edits, view.league.players[i].team)
        holder.append(entry)
    if "pos" in wanted and (wanted["pos"] == "P") != (now["pos"] == "P"):
        raise EditError("A pitcher stays a pitcher and a position player stays one, because their roster places "
                        "depend on it.")
    names = (wanted.get("first", now["first"]), wanted.get("last", now["last"]))
    if "id" not in entry and names != (now["first"], now["last"]):
        if entry.get("new") is not True:
            raise EditError("This player has no id of his own, so his name can't be changed here.")
        _check_free_name(view, names[0], names[1], i)
    for key, value in wanted.items():
        if key in ("ratings", "gear"):
            block = dict(entry.get(key) or {})
            for k, v in value.items():
                if v != now[key].get(k) or k in block:
                    block[k] = v
            if block:
                entry[key] = block
        elif value != now[key] or key in entry:
            entry[key] = value
    _tidy(edits)


def _check_free_name(view: View, first: str, last: str, i: int | None) -> None:
    for p in view.league.players:
        if p.i != i and p.first.lower() == first.lower() and p.last.lower() == last.lower():
            raise EditError(f"{first} {last} is already a player in the game; pick another name.")


def _holder(edits: Edits, team: int) -> list:
    """Where a player entry for that team goes: a free agent's in the manager-only file (the other manager's roster
    files have no way to change a free agent without putting him on a team)."""
    if team == rosters.FREE_AGENT:
        return edits.mgr.setdefault("free_agents", [])
    return _team_entry(edits.doc, team).setdefault("players", [])


def move_player(edits: Edits, view: View, i: int, to) -> None:
    p = view.league.players[i]
    if to is None or to == FREE:
        to = rosters.FREE_AGENT
    if isinstance(to, bool) or not isinstance(to, int) or not (0 <= to < len(view.league.teams)
                                                                 or to == rosters.FREE_AGENT):
        raise EditError("There is no such team.")
    if to == p.team:
        return
    if to != rosters.FREE_AGENT:
        slots = view.league.roster_of(to).slots
        group, cap, what = ((rosters.PITCHER_SLOTS, rosters.PITCHER_CAP, "pitchers") if p.pitcher else
                            (rosters.HITTER_SLOTS, rosters.HITTER_CAP, "position players"))
        if all(slots[k] for k in group):
            raise EditError(f"The {view.league.teams[to].full} already have {cap} {what}.")
    holder, entry = _find_entry(edits, view, i)
    if entry is None:
        entry = _new_entry(view, i, edits.mod_id)
    else:
        holder.remove(entry)
    _holder(edits, to).append(entry)
    _tidy(edits)


def forget_player(edits: Edits, view: View, i: int) -> None:
    holder, entry = _find_entry(edits, view, i)
    if entry is None:
        raise EditError("This mod has no changes to that player.")
    holder.remove(entry)
    _tidy(edits)


def _auto_teams(edits: Edits) -> list:
    return edits.mgr.setdefault("auto_lineup", [])


def forget_team(edits: Edits, view: View, t: int) -> None:
    team_detail(view, t)
    entry = _team_entry(edits.doc, t, create=False)
    auto = _auto_teams(edits)
    if (entry is None or "rename" not in entry) and str(t) not in auto:
        _tidy(edits)
        raise EditError("This mod has no changes to that team's names or lineups.")
    if entry is not None:
        entry.pop("rename", None)
        entry.pop("lineup", None)
    if str(t) in auto:
        auto.remove(str(t))
    _tidy(edits)


def auto_lineup(edits: Edits, view: View, t: int) -> None:
    team_detail(view, t)
    auto = _auto_teams(edits)
    if str(t) not in auto:
        auto.append(str(t))
    _tidy(edits)


def _names(settings, files) -> list[str]:
    """Names from the game's own name lists (name<TAB>id<TAB>n lines)."""
    out = []
    folder = packs.romfs_root(settings) / "FRONTEND" / "STATS"
    for name in files:
        try:
            text = (folder / name).read_text(encoding="latin-1")
        except OSError:
            continue
        out += [line.split("\t", 1)[0].strip() for line in text.splitlines() if line.strip()]
    return [n for n in out if n and len(n) <= 15 and all(32 <= ord(c) <= 255 for c in n)]


def random_name(settings, view: View, rng=None) -> tuple[str, str]:
    """A first and last name from the game's own lists that no player has yet."""
    rng = rng or random.Random()
    firsts, lasts = _names(settings, NAME_FILES), _names(settings, LAST_FILES)
    if not firsts or not lasts:
        raise EditError("The game's name lists can't be read.")
    taken = {(p.first.lower(), p.last.lower()) for p in view.league.players}
    for _ in range(200):
        first, last = rng.choice(firsts), rng.choice(lasts)
        if (first.lower(), last.lower()) not in taken:
            return first, last
    raise EditError("No free name was found; try again.")


def add_random(edits: Edits, view: View, settings, t: int, pitcher: bool, rng=None) -> dict:
    """A made-up player (a name from the game's lists, plain ratings) joins team t; he takes over a spare player
    with a built face when Play runs (the roster file's own rule for a name the game does not have)."""
    team = team_detail(view, t)
    rng = rng or random.Random()
    group = team["pitchers"] if pitcher else team["hitters"]
    if len(group) >= (rosters.PITCHER_CAP if pitcher else rosters.HITTER_CAP):
        what = "pitchers" if pitcher else "position players"
        raise EditError(f"The {team['full']} already have {len(group)} {what}.")
    first, last = random_name(settings, view, rng)
    used = {r["number"] for r in team["pitchers"] + team["hitters"]}
    numbers = [n for n in range(1, 100) if n not in used] or [0]
    base = rng.randint(45, 70)
    spread = lambda: max(0, min(rosters.RATING_TOP, base + rng.randint(-12, 12)))   # noqa: E731
    keys = (["stamina", "pitching_clutch", "h_per_9", "hr_per_9", "k_per_9", "bb_per_9"] if pitcher else
            ["contact_vs_l", "contact_vs_r", "power_vs_l", "power_vs_r", "vision", "discipline", "clutch", "speed",
             "fielding", "arm_strength", "arm_accuracy", "reaction"])
    entry = {"first": first, "last": last, "new": True,
             "pos": rng.choice(["SP", "RP"]) if pitcher else rng.choice(POSITIONS[1:]),
             "number": rng.choice(numbers), "bats": rng.choice("RRRLLS"), "throws": rng.choice("RRRL"),
             "height": rng.randint(70, 77), "overall": base, "ratings": {k: spread() for k in keys}}
    _team_entry(edits.doc, t).setdefault("players", []).append(entry)
    return entry


def arcade(edits: Edits, view: View, settings_in) -> None:
    """The mod's Arcade Rosters settings ({} or None: none), in their own manager-only file."""
    doc = edits.arc
    if not settings_in:
        doc.pop("arcade", None)
        return
    if not isinstance(settings_in, dict):
        raise EditError("The arcade settings are missing.")
    out = {}
    teams = settings_in.get("teams", "all")
    if teams not in ("mlb", "all"):
        raise EditError('Arcade Rosters go to "mlb" or "all" teams.')
    out["teams"] = teams
    ratings = settings_in.get("ratings") or {}
    if not isinstance(ratings, dict) or any(k not in rosters.RATING_GROUPS for k in ratings):
        raise EditError("Arcade ratings come in hitting, pitching, fielding and running.")
    if ratings:
        out["ratings"] = {k: _number(v, k + " rating", 0, rosters.RATING_TOP) for k, v in ratings.items()}
    if settings_in.get("overall") is not None:
        out["overall"] = _number(settings_in["overall"], "overall", 0, rosters.RATING_TOP)
    if settings_in.get("bat") is not None:
        if settings_in["bat"] not in ALUMINUM_BATS:
            raise EditError("That bat is not one of the aluminum bats every game shows.")
        out["bat"] = settings_in["bat"]
    if settings_in.get("head") is not None:
        out["head"] = _number(settings_in["head"], "head size", 0, rosters.SIZE_TOP)
    body = settings_in.get("body") or {}
    if not isinstance(body, dict) or any(k not in rosters.BODY_PARTS for k in body):
        raise EditError("That body part is not one the game has.")
    if body:
        out["body"] = {k: _number(v, k + " size", 0, rosters.SIZE_TOP) for k, v in body.items()}
    if set(out) == {"teams"}:
        doc.pop("arcade", None)
    else:
        doc["arcade"] = out


# ---- the mod the edits go into -------------------------------------------------------------------------------------
@dataclass
class Target:
    """The mod edits go into. My Rosters may not exist yet: it is made (and put last in the library, so its changes
    win) only right before the first change is written (make), so a refused change leaves no trace."""
    mod: object
    exists: bool
    settings: object = None

    def make(self) -> None:
        if self.exists:
            return
        my_rosters(self.settings)
        all_mods = mods.load_all(self.settings)
        library.move(all_mods, self.settings, MY_ROSTERS, "bottom")
        self.mod = next(m for m in all_mods if m.id == MY_ROSTERS)
        self.exists = True


def _virtual_my_rosters(settings):
    return mods.Mod(id=MY_ROSTERS, name=MY_ROSTERS, description=MY_ROSTERS_TEXT,
                    folder=Path(settings.mods) / MY_ROSTERS, art="", files=None, runtime=None, server=None,
                    profile=None, order=0)


def target_of(settings, all_mods: list, target_id: str) -> Target:
    """The target mod; My Rosters stands in, unmade, when it does not exist yet."""
    found = next((m for m in all_mods if m.id == target_id), None)
    if found is not None:
        return Target(found, True, settings)
    if target_id != MY_ROSTERS:
        raise EditError("The mod your changes go into is not there any more; pick another.")
    return Target(_virtual_my_rosters(settings), False, settings)


def my_rosters(settings) -> Path:
    """My Rosters' folder, made with its mod.json when missing."""
    folder = Path(settings.mods) / MY_ROSTERS
    (folder / "rosters").mkdir(parents=True, exist_ok=True)
    manifest = folder / "mod.json"
    if not manifest.is_file():
        write_json(manifest, {"name": MY_ROSTERS, "author": "", "version": "1", "description": MY_ROSTERS_TEXT})
    return folder


def in_order(settings, all_mods: list, on_ids: set, also=None) -> list:
    """The switched-on mods (and `also`, a mod id or a Target) in library order: the mods the view is built from.
    A target not made yet comes last, where it will go."""
    extra = None
    if isinstance(also, Target):
        extra = None if also.exists else also.mod
        also = also.mod.id
    out = [m for m in library.ordered(all_mods, settings)
           if (m.id in on_ids or m.id == also) and not mods.unavailable_reason(m)]
    return out + ([extra] if extra is not None else [])


def _new_notes(before: View, after: View, mod_id: str, names) -> list[str]:
    old = [n for m, f, n in before.notes if m == mod_id and f in names]
    return [n for m, f, n in after.notes if m == mod_id and f in names and n not in old]


def _swaps(mod_id: str, edits: Edits) -> dict:
    return {(mod_id, EDITS): edits.doc if edits.doc["teams"] else None,
            (mod_id, MANAGER_ONLY): edits.mgr if edits.later else None,
            (mod_id, ARCADE): edits.arc if edits.arc.get("arcade") else None}


def save(settings, chosen: list, target: Target, edits: Edits, view: View) -> View:
    """Writes the mod's two edits files once the league with them works and they add no note (each file goes when
    it has nothing left), and the mod's description says whether some changes work only here; the new view."""
    _tidy(edits)
    mod = target.mod
    after = build_view(settings, chosen, swaps=_swaps(mod.id, edits))
    # an edit for a player a switched-off roster mod has is skipped with a note; not a reason to refuse this one
    fresh = [n for n in _new_notes(view, after, mod.id, OWN_FILES) if rosters.MISSING_NOTE not in n]
    if fresh:
        raise EditError(_plain_note(fresh[0]))
    target.make()
    folder = target.mod.folder
    for name, doc, keep in ((EDITS, edits.doc, bool(edits.doc["teams"])),
                            (MANAGER_ONLY, edits.mgr, edits.later),
                            (ARCADE, edits.arc, bool(edits.arc.get("arcade")))):
        path = edits_path(folder, name)
        if keep:
            write_json(path, doc)
        elif path.exists():
            path.unlink()
    mark_manager_only(folder, edits.manager_only)
    return after


def mark_manager_only(folder: Path, on: bool) -> None:
    """The mod's description gets (or loses) the sentence saying some of its changes work only here."""
    manifest = Path(folder) / "mod.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return
    text = data.get("description") if isinstance(data.get("description"), str) else ""
    if on == (MANAGER_ONLY_TEXT in text):
        return
    text = f"{text} {MANAGER_ONLY_TEXT}" if on else text.replace(MANAGER_ONLY_TEXT, "")
    data["description"] = " ".join(text.split())
    write_json(manifest, data)


def _plain_note(note: str) -> str:
    """A roster file note ("zz-my-edits.json: the ... .") as the screen says it."""
    for name in OWN_FILES:
        if note.startswith(name + ": "):
            note = note[len(name) + 2:]
    return note[:1].upper() + note[1:]


# ---- roster files in and out ---------------------------------------------------------------------------------------
def _height_text(inches: int) -> str:
    return f"{inches // 12}'{inches % 12}"


def export_doc(view: View, teams: list[int]) -> dict:
    """The teams as a roster file Mod the Show Manager and this manager both read: each team by its full name,
    "replace" on, every player with his id and all his values (pitchers first: rotation, closer, bullpen)."""
    ids = Counter(p.id for p in view.league.players)
    out = empty_doc()
    for t in teams:
        d = team_detail(view, t)
        players = []
        for row in d["pitchers"] + d["hitters"]:
            p = view.league.players[row["i"]]
            entry = {"id": p.id} if p.id != NO_OWN_ID and ids[p.id] == 1 else {}
            entry.update({"first": p.first, "last": p.last, "pos": row["role"] or row["pos"],
                          "number": row["number"], "bats": row["bats"], "throws": row["throws"],
                          "height": _height_text(p.bits("height")), "overall": row["overall"],
                          "ratings": {key: p.rating(name) for name, key in RATING_KEYS.items()},
                          "gear": {key: p.gear(name) for name, key in GEAR_KEYS.items()}})
            players.append(entry)
        out["teams"].append({"team": d["full"], "replace": True, "players": players})
    return out


def sample_doc() -> dict:
    """A small roster file to start from (made-up players)."""
    return {"format": rosters.FORMAT, "teams": [
        {"team": "Chicago Cubs", "rename": {"city": "Chicago", "name": "Whales", "short": "CHW"},
         "players": [
             {"first": "Sample", "last": "Slugger", "pos": "1B", "number": 44, "bats": "L", "throws": "R",
              "height": "6'3", "overall": 88, "ratings": {"contact_vs_r": 90, "power_vs_r": 99, "speed": 40}},
             {"first": "Sample", "last": "Ace", "pos": "SP", "number": 31, "throws": "L",
              "ratings": {"stamina": 95, "k_per_9": 90, "bb_per_9": 80}}]}]}


_SAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(1, 10)), *(f"LPT{n}" for n in range(1, 10))}
STEM_MAX = 80


def safe_stem(file_name: str) -> str:
    """A file name's stem the mods folder can hold: no characters Windows refuses, not a reserved device name, at
    most STEM_MAX characters."""
    stem = _SAFE.sub("", Path(str(file_name).replace("\\", "/")).stem).strip(" .")[:STEM_MAX].strip(" .")
    if not stem:
        return "roster"
    if stem.split(".")[0].strip().upper() in RESERVED:
        return "roster " + stem
    return stem


WHAT_IMPORT_TAKES = ("This button takes the roster files this screen saves (EXPORT THIS TEAM, EXPORT ALL 30 MLB TEAMS, "
                     "SAVE A SAMPLE FILE TO EDIT) or roster files from Mod the Show Manager; a mod that brings its own "
                     "rosters goes in MODS instead, and this screen then shows its rosters.")


def import_file(settings, chosen: list, target: Target, file_name: str, doc) -> tuple[str, list[str], View]:
    """A roster file saved as its own file in the mod's rosters folder (renamed when the name is taken); the edits
    file's entries for the teams it brings are dropped. (file name, its notes, the new view)."""
    if not isinstance(doc, dict) or not isinstance(doc.get("teams"), list) \
            or doc.get("format") not in (None, rosters.FORMAT):
        raise EditError(f"{Path(str(file_name)).name or 'That file'} is not a roster file. {WHAT_IMPORT_TAKES}")
    mod = target.mod
    stem = safe_stem(file_name)
    folder = Path(mod.folder) / "rosters"
    name, n = f"{stem}.json", 1
    while (folder / name).exists() or name.lower() in OWN_FILES:
        n += 1
        name = f"{stem} ({n}).json"
    edits = load_edits(mod.folder) if target.exists else empty_edits()
    # the teams it brings, as the league stands without this mod's edits (a team the edits renamed still counts)
    plain = build_view(settings, chosen, swaps={(mod.id, name): None for name in OWN_FILES})
    teams = {str(team.index) for e in doc["teams"] if isinstance(e, dict)
             and (team := plain.league.find_team(e.get("team"))) is not None}
    dropped = [e for e in edits.doc["teams"] if isinstance(e, dict) and str(e.get("team")) in teams]
    edits.doc["teams"] = [e for e in edits.doc["teams"] if e not in dropped]
    _tidy(edits)
    swaps = _swaps(mod.id, edits)
    swaps[(mod.id, name)] = doc
    after = build_view(settings, chosen, swaps=swaps)
    target.make()
    folder = Path(target.mod.folder) / "rosters"
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / name, doc)
    if dropped:
        if edits.doc["teams"]:
            write_json(edits_path(target.mod.folder), edits.doc)
        else:
            edits_path(target.mod.folder).unlink(missing_ok=True)
    before_notes = rosters.check_doc(doc, name)
    notes = before_notes + [n for m, f, n in after.notes if (m, f) == (mod.id, name) and n not in before_notes]
    if dropped:
        notes.append(f"Your earlier changes to {len(dropped)} of these teams were replaced by this file.")
    return name, notes, after


# ---- Team Builder Names --------------------------------------------------------------------------------------------
def _whole_file(settings, mods_in_order: list, rel: str) -> tuple[bytes, str | None]:
    """A game file as the switched-on mods leave it: the last mod's whole file, else the original; and that mod."""
    target = layer.targets(mods_in_order).get(packs.key(rel))
    files = layer._files(target) if target else []
    if files:
        who = next((m.name for m in mods_in_order if m.id == files[-1].mod_id), files[-1].mod_id)
        return Path(files[-1].source).read_bytes(), who
    k = packs.key(rel)
    source = layer._roster_sources(settings, {k: layer.Target(rel)})[k]
    return Path(source).read_bytes(), None


def _builder_rows(data: bytes) -> list[list]:
    rows = []
    for line in data.decode("latin-1").splitlines():
        if not line.strip():
            continue
        text, _tab, ident = line.partition("\t")
        rows.append([text, ident.strip()])
    return rows


def builder_names(settings, mods_in_order: list) -> dict:
    out = {}
    for kind, rel in BUILDER_FILES.items():
        try:
            data, who = _whole_file(settings, mods_in_order, rel)
        except (OSError, layer.LayerError) as err:
            raise EditError(f"The game's {rel.rsplit('/', 1)[-1]} can't be read ({_why(err)}).") from None
        out[kind] = {"rows": _builder_rows(data), "from": who}
    return out


def write_bytes(path: Path, body: bytes) -> None:
    """A file written through a temporary file beside it, put in place at once; the temporary file never stays."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(body)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save_builder_names(settings, mods_in_order: list, target: Target, kind: str, texts) -> None:
    """The new list (one per line; rows may be added or taken away, a last empty line is ignored) for the names
    or the cities, saved into the mod as a whole file. A row keeps the id of the row at its place; a new row gets
    the next free id. When the list is the game's own again, the mod's file goes."""
    if kind not in BUILDER_FILES:
        raise EditError("Team Builder Names has names and cities.")
    rel = BUILDER_FILES[kind]
    data, _who = _whole_file(settings, [m for m in mods_in_order if m.id != target.mod.id], rel)
    old = _builder_rows(data)
    if not isinstance(texts, list) or not all(isinstance(t, str) for t in texts):
        raise EditError("The list is missing.")
    texts = list(texts)
    while texts and not texts[-1].strip():
        texts.pop()
    if not texts:
        raise EditError("The list needs at least one line.")
    what = "name" if kind == "names" else "city"
    ids = [r[1] for r in old]
    next_id = max((int(i) for i in ids if i.isdigit()), default=0) + 1
    rows = []
    for k, text in enumerate(texts):
        text = _text(text, what, BUILDER_TEXT)
        if "\t" in text or not text.isascii():
            raise EditError(f"The {what} {text!r} has letters the game's list can't hold.")
        if k < len(ids):
            ident = ids[k]
        else:
            ident, next_id = str(next_id), next_id + 1
        rows.append([text, ident])
    path = Path(target.mod.folder) / "romfs" / rel
    if rows == old:
        if path.exists():
            path.unlink()
        return
    target.make()
    write_bytes(Path(target.mod.folder) / "romfs" / rel, "".join(f"{t}\t{i}\r\n" for t, i in rows).encode("ascii"))


# ---- equipment names -----------------------------------------------------------------------------------------------
EQUIPMENT = "FRONTEND/EQUIPMENT/MLBEQUIPMENT.JSON"
# the equipment list's item type of each gear slot, worked out from the list's model names ("shinGuard_...")
GEAR_TYPES = {"bat": 0, "batting_gloves": 1, "cleats": 2, "glove": 3, "eyewear": 7, "bat_grip": 8, "elbow_guard": 9,
              "catcher_mask": 10, "chest_protector": 11, "shin_guard": 12, "sleeve": 13, "wrist_guard": 14,
              "leg_guards": 15}


def gear_names(settings, mods_in_order: list) -> dict:
    """{gear slot: [[item number, name], ...]} from the game's equipment list as the switched-on mods leave it;
    {} when it can't be read."""
    try:
        data, _who = _whole_file(settings, mods_in_order, EQUIPMENT)
        items = json.loads(data.decode("utf-8-sig"))["eqlist"]
    except (OSError, ValueError, KeyError, TypeError, layer.LayerError):
        return {}
    out: dict[str, list] = {slot: [] for slot in GEAR_TYPES}
    by_type = {t: slot for slot, t in GEAR_TYPES.items()}
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        slot = by_type.get(item.get("type"))
        style, name = item.get("style"), item.get("name")
        if slot and isinstance(style, int) and not isinstance(style, bool) and isinstance(name, str):
            out[slot].append([style, name.strip() or f"Item {style}"])
    for rows in out.values():
        rows.sort()
    return out


# ---- the view, kept ------------------------------------------------------------------------------------------------
def view_key(settings, chosen: list) -> tuple:
    """What the view depends on: the mods and their order, their roster files and whole roster files, the layer's
    record and the game's two roster files (path, size, time)."""
    def stamp(path) -> tuple:
        try:
            st = Path(path).stat()
            return (str(path), st.st_size, st.st_mtime_ns)
        except OSError:
            return (str(path), None, None)
    rows: list = []
    for mod in chosen:
        rows.append(mod.id)
        rows += [stamp(p.source) for rel, p in layer.roster_parts(mod) if rel == rosters.ROSTERS]
        if mod.romfs is not None:   # its two whole roster files, looked at directly (no walk of its romfs)
            rows += [stamp(Path(mod.romfs) / rosters.ROSTERS), stamp(Path(mod.romfs) / rosters.PLAYERS)]
    rows.append(stamp(layer._layer_folder(settings) / layer.LAYER_RECORD))
    root = packs.romfs_root(settings)
    rows += [stamp(root / rosters.ROSTERS), stamp(root / rosters.PLAYERS)]
    return tuple(rows)


def dumps(doc: dict) -> bytes:
    return json.dumps(doc, indent=2, ensure_ascii=False).encode("utf-8")
