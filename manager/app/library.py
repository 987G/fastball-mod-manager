"""The player's own mod order (state/library.json): a mod lower in the list wins when two
change the same game file. Mods the file does not know sit where their author order puts them."""
import json

from . import config
from .config import Settings

LIBRARY = "library.json"
MOVES = ("up", "down", "top", "bottom")


def _saved(settings: Settings) -> list[str]:
    try:
        data = json.loads((settings.state / LIBRARY).read_text(encoding="utf-8-sig"))
        order = data["order"]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [i for i in order if isinstance(i, str)] if isinstance(order, list) else []


def ordered(all_mods: list, settings: Settings) -> list:
    """`all_mods` (in load order) in the player's order: saved ids that still exist first, then each
    other mod right after the mod that precedes it in load order."""
    by_id = {m.id: m for m in all_mods}
    ids: list[str] = []
    for i in _saved(settings):
        if i in by_id and i not in ids:
            ids.append(i)
    known = set(ids)
    previous = None
    for m in all_mods:
        if m.id not in known:
            ids.insert(ids.index(previous) + 1 if previous is not None else 0, m.id)
        previous = m.id
    return [by_id[i] for i in ids]


def _write(settings: Settings, ids: list[str]) -> None:
    config.write_json_atomic(settings.state / LIBRARY, {"order": ids})


def move(all_mods: list, settings: Settings, mod_id: str, to: str) -> list[str]:
    """Move one mod up/down one place or to the top/bottom; saves and returns the new id order."""
    if to not in MOVES:
        raise ValueError(f"cannot move {to!r}; use one of {', '.join(MOVES)}")
    ids = [m.id for m in ordered(all_mods, settings)]
    if mod_id not in ids:
        raise ValueError(f"no mod {mod_id!r}")
    at = ids.index(mod_id)
    ids.pop(at)
    new = {"up": max(at - 1, 0), "down": min(at + 1, len(ids)), "top": 0, "bottom": len(ids)}[to]
    ids.insert(new, mod_id)
    _write(settings, ids)
    return ids


def place(all_mods: list, settings: Settings, ids_in_order: list[str]) -> None:
    """Put these mods at the bottom of the list, in this order."""
    ids = [m.id for m in ordered(all_mods, settings)]
    known = set(ids)
    moved = [i for i in ids_in_order if i in known]
    _write(settings, [i for i in ids if i not in moved] + moved)
