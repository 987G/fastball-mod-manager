"""Uniform schedule and uniform list: the game's MLBUNIRULES.JSON (when a team wears what) and MLBUNIS.JSON (each
uniform's name, whether it shows in the menus, its type: 2 is the City Connect look).

Edits start from the mod's own copy when it has one, else from the game's original (gamefiles.original), and are
saved as the mod's whole-file copy under its romfs folder, written the way the game's files are (indent 4, CRLF,
UTF-8: an unchanged file comes out byte for byte the same). Saving something equal to the game's file takes the
mod's copy out instead (nothing left to change). Rules: dayOfWeekMask bit 0 is Sunday ... bit 6 Saturday (127 every
day), homeOrAway 1 home / 0 road, dates month * 100 + day (0 = any day), percentage 0..100.
"""
import json
import os
from pathlib import Path

from . import gamefiles

RULES = "FRONTEND/UNIFORMS/MLBUNIRULES.JSON"
LIST = "FRONTEND/UNIFORMS/MLBUNIS.JSON"
FILES = {"rules": RULES, "list": LIST}
RULE_INTS = {"teamid": (0, 9999), "uni_id": (0, 999999), "pants_id": (0, 999999), "cap_id": (0, 999999),
             "homeOrAway": (0, 1), "percentage": (0, 100), "dayOfWeekMask": (0, 127), "dayOrNight": (0, 2),
             "date_start": (0, 1231), "date_stop": (0, 1231)}
CITY_CONNECT = 2
UNI_TYPES = range(0, 16)
NAME_MAX = 64
SHOWN = ("id", "teamabb", "gameid", "assetname", "dpy_name", "hideInFE", "unitype", "uniform_path", "teamname")


class UniformError(Exception):
    """A plain sentence: why the edit can't be saved."""


def dump(data) -> bytes:
    return json.dumps(data, indent=4, ensure_ascii=False).replace("\n", "\r\n").encode("utf-8")


def _read(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        raise UniformError(f"{Path(path).name} can't be read as a uniform file.") from None
    if not isinstance(data, dict):
        raise UniformError(f"{Path(path).name} is not a uniform file the manager knows.")
    return data


def _current(settings, romfs_root, which) -> tuple[dict, bool]:
    rel = FILES[which]
    own = Path(romfs_root) / rel if romfs_root else None
    if own is not None and own.is_file():
        return _read(own), True
    return _read(gamefiles.original(settings, rel)), False


def _list_of(data, key) -> list:
    items = data.get(key)
    if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
        raise UniformError("The uniform file has no list the manager knows.")
    return items


def load(settings, romfs_root) -> dict:
    rules_data, rules_own = _current(settings, romfs_root, "rules")
    list_data, list_own = _current(settings, romfs_root, "list")
    original = _list_of(_read(gamefiles.original(settings, LIST)), "uniforms")
    first_type = {u.get("id"): u.get("unitype") for u in original}
    unis = _list_of(list_data, "uniforms")
    rules = _list_of(rules_data, "uni_rules")
    team_of = {u.get("id"): u.get("teamabb") for u in unis}
    votes: dict = {}
    for r in rules:
        abb = team_of.get(r.get("uni_id"))
        if abb:
            votes.setdefault(str(r.get("teamid")), {}).setdefault(abb, 0)
            votes[str(r.get("teamid"))][abb] += 1
    teams = {t: max(v.items(), key=lambda kv: kv[1])[0] for t, v in votes.items()}
    # a uniform's "gameid" is its team's id (the rules' teamid), so a team without a rule yet can get one
    for u in unis:
        if type(u.get("gameid")) is int and isinstance(u.get("teamabb"), str):
            teams.setdefault(str(u["gameid"]), u["teamabb"])
    shown = []
    for u in unis:
        row = {k: u.get(k) for k in SHOWN}
        row["original_unitype"] = first_type.get(u.get("id"), u.get("unitype"))
        shown.append(dict(sorted(row.items(), key=lambda kv: list(SHOWN + ("original_unitype",)).index(kv[0]))))
    return {"rules": rules, "uniforms": shown, "teams": teams, "from_mod": {"rules": rules_own, "list": list_own}}


MONTH_DAYS = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def _date_ok(v) -> bool:
    return v == 0 or (1 <= v // 100 <= 12 and 1 <= v % 100 <= MONTH_DAYS[v // 100 - 1])


def _check_rule(n, rule, base_keys) -> dict:
    if not isinstance(rule, dict):
        raise UniformError(f"Rule {n} is not a rule.")
    for key, (low, high) in RULE_INTS.items():
        v = rule.get(key)
        if type(v) is not int or not low <= v <= high:
            raise UniformError(f"Rule {n}: {key} must be a whole number from {low} to {high}.")
    for key in ("date_start", "date_stop"):
        if not _date_ok(rule[key]):
            raise UniformError(f"Rule {n}: {key} must be a date as month and day (704 is July 4), or 0 for any day.")
    if not isinstance(rule.get("comment", ""), str) or len(rule.get("comment", "")) > 200:
        raise UniformError(f"Rule {n}: the note must be text of at most 200 characters.")
    extra = set(rule) - set(RULE_INTS) - {"comment"} - base_keys
    if extra:
        raise UniformError(f"Rule {n} has fields the game doesn't use ({', '.join(sorted(extra))}).")
    return rule


def _write(settings, romfs_root, which, data) -> bool:
    """Writes the mod's copy, or takes it out when `data` is the game's file; whether a copy is kept."""
    rel = FILES[which]
    raw = dump(data)
    if raw == gamefiles.original(settings, rel).read_bytes():
        gamefiles.remove_from_mod(romfs_root, rel)
        return False
    dest = Path(romfs_root) / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    part.write_bytes(raw)
    os.replace(part, dest)
    return True


def _checked_rules(data, rules) -> list:
    base_keys = {k for r in _list_of(data, "uni_rules") for k in r}
    if not isinstance(rules, list):
        raise UniformError("The schedule must be a list of rules.")
    return [_check_rule(n, r, base_keys) for n, r in enumerate(rules, 1)]


def check_rules(settings, rules) -> None:
    """UniformError when save_rules would refuse these rules (checked against the game's file)."""
    _checked_rules(_read(gamefiles.original(settings, RULES)), rules)


def save_rules(settings, romfs_root, rules) -> bool:
    data, _ = _current(settings, romfs_root, "rules")
    checked = _checked_rules(data, rules)
    data["uni_rules"] = checked
    if "count" in data:
        data["count"] = len(checked)
    return _write(settings, romfs_root, "rules", data)


def check_list(settings, changes) -> None:
    """UniformError when save_list would refuse these changes (checked against the game's file)."""
    _check_changes(_list_of(_read(gamefiles.original(settings, LIST)), "uniforms"), changes)


def _check_changes(unis, changes) -> dict:
    by_id = {u.get("id"): u for u in unis}
    if not isinstance(changes, list):
        raise UniformError("The changes must be a list.")
    for change in changes:
        if not isinstance(change, dict) or change.get("id") not in by_id:
            raise UniformError("A change names a uniform the list doesn't have.")
        extra = set(change) - {"id", "dpy_name", "hideInFE", "unitype"}
        if extra:
            raise UniformError(f"Only a uniform's name, In Menus and look can change here, not "
                               f"{', '.join(sorted(extra))}.")
        if "dpy_name" in change and not (isinstance(change["dpy_name"], str) and
                                         0 < len(change["dpy_name"].strip()) <= NAME_MAX):
            raise UniformError(f"A uniform's name must be 1 to {NAME_MAX} characters.")
        if "hideInFE" in change and (type(change["hideInFE"]) is not int or change["hideInFE"] not in (0, 1)):
            raise UniformError("In Menus must be on or off.")
        if "unitype" in change and (type(change["unitype"]) is not int or change["unitype"] not in UNI_TYPES):
            raise UniformError("That uniform type is not one the game uses.")
    return by_id


def save_list(settings, romfs_root, changes) -> bool:
    data, _ = _current(settings, romfs_root, "list")
    by_id = _check_changes(_list_of(data, "uniforms"), changes)
    for change in changes:
        u = by_id[change["id"]]
        for key in ("dpy_name", "hideInFE", "unitype"):
            if key in change:
                u[key] = change[key].strip() if key == "dpy_name" else change[key]
    return _write(settings, romfs_root, "list", data)


def back_to_default(romfs_root, which) -> bool:
    if which not in FILES:
        raise UniformError("That is not one of the uniform files.")
    return gamefiles.remove_from_mod(romfs_root, FILES[which])
