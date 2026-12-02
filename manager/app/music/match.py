"""Music+ matching: the roster editor's players to walkupdb players.

A game player matches a walkupdb player when the folded first + last name equals the folded walkupdb name
(accents, punctuation and Jr./Sr./II/III/IV dropped). When several walkupdb players share the name, exactly one of
them must be best on (same team) + (same jersey), else nobody. One walkupdb player goes to at most one game
player, by the same rule. No guess is ever made: no match is None.
"""
from collections import defaultdict

from .. import rosters
from .names import fold
from ..rostereditor import player_row

CREATED = 65535   # the id of players the user made


def _number(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _score(g: dict, r: dict) -> int:
    team = bool(g["team_key"]) and g["team_key"] == fold(r.get("team"))
    jersey = _number(r.get("number")) is not None and _number(r.get("number")) == g["number"]
    return int(team) + int(jersey)


def _vetoed(g: dict, r: dict) -> bool:
    """A name match whose team AND jersey both disagree (walkupdb knowing both; the game player not a free agent)."""
    n = _number(r.get("number"))
    return bool(r.get("team")) and n is not None and bool(g["team_key"]) and g["number"] is not None \
        and g["team_key"] != fold(r["team"]) and g["number"] != n


def _best(items, score):
    """The single item with the highest positive score, else None."""
    if not items:
        return None
    top = max(score(x) for x in items)
    keep = [x for x in items if score(x) == top]
    return keep[0] if top > 0 and len(keep) == 1 else None


def match(view, db: list) -> dict:
    """{roster index: walkupdb id or None} for every player in the view."""
    teams = view.league.teams
    by_name = defaultdict(list)
    for r in db:
        by_name[fold(r.get("name"))].append(r)
    games = []
    for i in range(len(view.league.players)):
        row = player_row(view, i)
        t = row["team"]
        full = teams[t].full if t != rosters.FREE_AGENT and 0 <= t < len(teams) else ""
        games.append({"i": i, "key": fold(f"{row['first']} {row['last']}"), "team_key": fold(full),
                      "number": _number(row["number"]), "created": row["id"] == CREATED})
    out, claims = {}, defaultdict(list)
    for g in games:
        c = by_name.get(g["key"], []) if g["key"] and not g["created"] else []
        pick = c[0] if len(c) == 1 and not _vetoed(g, c[0]) else \
            None if len(c) == 1 else _best(c, lambda r: _score(g, r))
        out[g["i"]] = None
        if pick is not None:
            claims[pick["id"]].append(g)
    by_id = {r["id"]: r for r in db}
    for wid, gs in claims.items():
        r = by_id[wid]
        keep = gs[0] if len(gs) == 1 else _best(gs, lambda g: _score(g, r))
        if keep is not None:
            out[keep["i"]] = wid
    return out
