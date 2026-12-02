"""Music+ picks: which songs a player walks up to and which a reliever enters to.

Stored in <state>/music/picks.json:
  {"players":   [{"match": {...}, "id": int?, "first"/"last"?, "walkup": V?, "entrance": V?}],
   "playlists": {name: [file, ...]},
   "made":      [{"last", "jersey", "bats", "rtts": bool, "walkup": V?, "entrance": V?}]}
where V is {"songs": [file, ...]} or {"playlist": name}; files are relative to the songs folder.

Players are keyed the way the roster editor keys its edits (rostereditor._match_of / _is_him), so a pick
follows his man when roster mods move him, and is skipped when his id holds someone else. Never by name search.
"""
import functools
import threading
from collections import Counter

from .. import rostereditor as re_
from . import state

ROLES = ("walkup", "entrance")
_LOCK = threading.RLock()     # one read-modify-write of picks.json at a time (the server answers on many threads)


def _locked(fn):
    @functools.wraps(fn)
    def run(*a, **k):
        with _LOCK:
            return fn(*a, **k)
    return run

NAME = "picks"


def _doc(settings, update: bool = False) -> dict:
    """picks.json as a full document. update=True for a read-modify-write: a file that cannot be read raises
    state.Unreadable (nothing is changed), one that is not a JSON object is moved aside first (state.load_for_update)."""
    d = state.load_for_update(settings, NAME, {}) if update else state.load(settings, NAME, {})
    if not isinstance(d, dict):
        d = {}
    if not isinstance(d.get("players"), list):
        d["players"] = []
    if not isinstance(d.get("playlists"), dict):
        d["playlists"] = {}
    if not isinstance(d.get("made"), list):
        d["made"] = []
    return d


def _check_value(role, value):
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    if value is None:
        return None
    if isinstance(value, dict) and isinstance(value.get("playlist"), str) and value["playlist"].strip():
        return {"playlist": value["playlist"]}
    if isinstance(value, dict) and isinstance(value.get("songs"), list) and value["songs"]:
        return {"songs": [str(f) for f in value["songs"]]}
    raise ValueError("a pick is {'songs': [files]} or {'playlist': name}")


def _set_role(entry: dict, role: str, value) -> bool:
    """Set or clear a role; True when the entry still holds a pick."""
    if value is None:
        entry.pop(role, None)
    else:
        entry[role] = value
    return any(r in entry for r in ROLES)


def _save(settings, d) -> None:
    state.save(settings, NAME, d)


class Taken(ValueError):
    """The one-sentence refusal of a playlist name that is already used."""


@_locked
def set_playlist(settings, name: str, files, new: bool = False) -> None:
    """Make or replace a playlist ([] deletes it). new=True refuses a name that is already a playlist, so a new
    playlist never silently replaces an old one."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("a playlist needs a name")
    d = _doc(settings, update=True)
    if new and name in d["playlists"]:
        raise Taken(f"There is already a playlist called {name}.")
    files = [str(f) for f in files]
    if files:
        d["playlists"][name] = files
    else:
        d["playlists"].pop(name, None)
    _save(settings, d)


@_locked
def rename_playlist(settings, old: str, new: str) -> None:
    """Rename a playlist and every pick that uses it. Refuses an empty name, a missing playlist or a taken name."""
    if not isinstance(new, str) or not new.strip() or not isinstance(old, str):
        raise ValueError("a playlist needs a name")
    d = _doc(settings, update=True)
    if old not in d["playlists"]:
        raise ValueError(f"There is no playlist \"{old}\".")
    if new in d["playlists"]:
        raise ValueError(f"There is already a playlist \"{new}\".")
    d["playlists"] = {(new if k == old else k): v for k, v in d["playlists"].items()}
    for e in d["players"] + d["made"]:
        for role in ROLES:
            v = e.get(role) if isinstance(e, dict) else None
            if isinstance(v, dict) and v.get("playlist") == old:
                v["playlist"] = new
    _save(settings, d)


def playlists(settings) -> dict:
    return dict(_doc(settings)["playlists"])


def _find(entries, view, i):
    p = view.league.players[i]
    own = re_._own_id(view, i)
    was = re_._was(view, i, None)
    for e in entries:
        if isinstance(e, dict) and re_._is_him(e, p, own, was):
            return e
    return None


@_locked
def set_pick(settings, view, i: int, role: str, value) -> None:
    value = _check_value(role, value)
    d = _doc(settings, update=True)
    e = _find(d["players"], view, i)
    if e is None:
        if value is None:
            return
        p = view.league.players[i]
        match = re_._match_of(view, i, None)
        e = {"match": match}
        if re_._own_id(view, i):
            e["id"] = p.id
        else:
            e["first"], e["last"] = match["first"], match["last"]
        d["players"].append(e)
    if not _set_role(e, role, value):
        d["players"].remove(e)
    _save(settings, d)


def _files(d, value):
    """(files, reason): the files a pick means, or why it means none."""
    if "songs" in value:
        return list(value["songs"]), None
    name = value.get("playlist")
    files = d["playlists"].get(name)
    if not files:
        return None, f"This pick uses the playlist \"{name}\", which no longer exists."
    return list(files), None


def _named(e):
    m = e.get("match") or {}
    return f"{m.get('first', e.get('first', ''))} {m.get('last', e.get('last', ''))}".strip() or "someone"


def _walk(settings, view):
    d = _doc(settings)
    players = view.league.players
    names = re_._snaps_until(view, None)[-1]       # what rostereditor._was gives each player, built once
    ids = Counter(p.id for p in players)

    def own(i):     # rostereditor._own_id, from one count instead of a scan per call
        return players[i].id != re_.NO_OWN_ID and ids[players[i].id] == 1
    by_id, by_name = {}, {}
    for i, p in enumerate(players):
        by_id.setdefault(p.id, []).append(i)
        was = names[i] if i < len(names) else (p.first, p.last)
        by_name.setdefault(re_._lower(*was), []).append(i)
    found, skipped = [], []
    for e in d["players"]:
        if not isinstance(e, dict):
            continue
        if e.get("id") is not None:
            cand = by_id.get(e["id"], [])
        else:
            m = e.get("match") if isinstance(e.get("match"), dict) else e
            cand = by_name.get(re_._lower(m.get("first", ""), m.get("last", "")), [])
        hit = None
        for i in cand:
            p = players[i]
            was = names[i] if i < len(names) else (p.first, p.last)
            if re_._is_him(e, p, own(i), was):
                hit = i
                break
        if hit is None:
            skipped.append((e, f"This pick was for {_named(e)}, but that spot now holds someone else."))
            continue
        for role in ROLES:
            if isinstance(e.get(role), dict):
                files, why = _files(d, e[role])
                if files is None:
                    skipped.append((e, why))
                else:
                    found.append((hit, role, files, e[role]))
    seen, out = set(), []
    for t in sorted(found, key=lambda t: (t[0], ROLES.index(t[1]))):
        if t[:2] not in seen:       # two entries for one man and role: the first stays
            seen.add(t[:2])
            out.append(t)
    return out, skipped


def resolve_detail(settings, view) -> list:
    """[(roster index, role, files, the pick's value {"songs": ..} or {"playlist": name})], as resolve."""
    return _walk(settings, view)[0]


def resolve(settings, view) -> list:
    """[(roster index, role, files)]. Returns only the roles that are set (an entrance with no pick is not
    filled from the walk-up here; the runtime falls back from entrance to walk-up lines)."""
    return [t[:3] for t in _walk(settings, view)[0]]


def skipped(settings, view) -> list:
    """[(entry, one-sentence reason)] for picks that were not applied."""
    return _walk(settings, view)[1]


# ---- created / RTTS players (id 65535, not in the roster view) --------------------------------------------------

def _made_key(last, jersey, bats, rtts):
    return "rtts" if rtts else f"made:{last}|{jersey}|{bats}"


@_locked
def set_made_pick(settings, last: str, jersey, bats: str, rtts: bool, role: str, value) -> None:
    value = _check_value(role, value)
    d = _doc(settings, update=True)
    key = _made_key(last, jersey, bats, rtts)
    e = next((m for m in d["made"] if isinstance(m, dict)
              and _made_key(m.get("last"), m.get("jersey"), m.get("bats"), bool(m.get("rtts"))) == key), None)
    if e is None:
        if value is None:
            return
        e = {"last": last, "jersey": jersey, "bats": bats, "rtts": bool(rtts)}
        d["made"].append(e)
    if not _set_role(e, role, value):
        d["made"].remove(e)
    _save(settings, d)


def resolve_made(settings) -> list:
    """[(key, role, files)] with key "rtts" or "made:<last>|<jersey>|<bats>" (the lookup.tsv keys)."""
    d = _doc(settings)
    out = []
    for m in d["made"]:
        if not isinstance(m, dict):
            continue
        key = _made_key(m.get("last"), m.get("jersey"), m.get("bats"), bool(m.get("rtts")))
        for role in ROLES:
            if isinstance(m.get(role), dict):
                files, _why = _files(d, m[role])
                if files is not None:
                    out.append((key, role, files))
    return out
