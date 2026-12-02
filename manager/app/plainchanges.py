"""SHOW CHANGES in plain words.

`lines(files)` turns the rows of `/api/mods/changes` (one per game file, with raw paths and the layer's own terms)
into short lines a player reads at a glance: "Scorebug, all 4 styles: new colours", "Ball pictures: 5 replaced".
Rows that say the same thing about the same part of the game become one line. Each line keeps the raw paths and the
detailed notes in "title" (shown on hover), for modders.

`note(mod, listed)` is the sentence SHOW CHANGES shows when there are no file rows (or under them), saying what the
mod does change: code, files its own installer writes, or nothing.
"""
from __future__ import annotations

import re

from . import mods

BAD_TEXTURE_NOTES = ("can't be read", "not in this pack", "the pack can't be read")
NORMAL_NOTE = "old logo taken out of the shine"   # tex.replace.NORMAL_NOTE (not imported: no numpy-side imports here)

_THEME = re.compile(r"NSW/UI/GAME/THEME(\d+|MOMENTS)\.(NSW|LANG_EN)")
_PRES = re.compile(r"NSW/UI/GAME/PRES/PRESOSDS(\d+|MOMENTS)\.(NSW|LANG_EN)")
_BOARD = re.compile(r"NSW/STADIUMS/([A-Z0-9_]+)/SCOREBOARD/[^/]+\.(NSW|LANG_EN)")
STYLES = 4   # the game's scorebug and broadcast styles 1-4 (scoreboards.THEMES, BROADCAST)


def _place(path: str) -> tuple[str, tuple[str, str] | None, int | None]:
    """(what part of the game a file is, (member noun, member id) or None, how many members it has in all)."""
    up = path.upper().replace("\\", "/")
    for pattern, subject in ((_THEME, "Scorebug"), (_PRES, "Broadcast graphics")):
        m = pattern.fullmatch(up)
        if m:
            subject += " words" if m.group(2) == "LANG_EN" else ""
            if m.group(1) == "MOMENTS":
                return subject + " for big moments", None, None
            return subject, ("style", m.group(1)), STYLES
    m = _BOARD.fullmatch(up)
    if m:
        return "Ballpark scoreboards", ("park", m.group(1)), None
    if up.startswith("ROSTERS/"):
        return "Rosters", ("file", path.split("/", 1)[1]), None
    name = up.rsplit("/", 1)[-1]
    if name.endswith(".TEX"):
        stem = re.sub(r"_?TEXTURES?$", "", name[:-4]) or name[:-4]
        return stem.replace("_", " ").capitalize() + " pictures", None, None
    if name.endswith(".BNK"):
        return "Sounds", None, None
    if "FONTS" in up:
        return "Fonts", None, None
    return mods._path_kind(path), None, None


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


_VERBS = (("recoloured ", "new colours"), ("moved ", "moved"), ("scaled ", "resized"),
          ("restyled ", "restyled"), ("design", "new design"), ("style", "new style"),
          ("game font ", "new fonts"), ("the whole file", "replaced"))


def _layout_how(path: str, changes: list[dict]) -> str:
    """What a layout, sound or font row does, in a few words ("new colours", "moved and resized", "3 sounds")."""
    if path.upper().endswith(".BNK"):
        sounds = [c for c in changes if c.get("name") != "the whole file"]
        whole = len(sounds) != len(changes)
        bits = (["replaced"] if whole else []) + ([_plural(len(sounds), "sound") + " replaced"] if sounds else [])
        return _join(bits) if bits else "changed"
    verbs = []
    for c in changes:
        name = str(c.get("name", ""))
        verb = next((v for prefix, v in _VERBS if name.startswith(prefix)), "changed")
        if verb not in verbs:
            verbs.append(verb)
    return _join(verbs) if verbs else "changed"


def _row(f: dict) -> dict:
    """One file row as {subject, member, total, how, count, detail, warn_notes, sub}."""
    path = str(f.get("path") or "")   # rows come from the server; an odd one still reads, never a 500
    subject, member, total = _place(path)
    kind = f.get("kind")
    detail = [path]
    warn, sub, count, how = [], [], None, ""
    if kind == "texture":
        pics = [{"name": str(t.get("name", "?")), "note": str(t.get("note", ""))}
                for t in f.get("textures") or [] if isinstance(t, dict)]
        detail += [f"  {t['name']}: {t['note']}" for t in pics]
        good = [t for t in pics if t["note"] not in BAD_TEXTURE_NOTES and t["note"] != NORMAL_NOTE]
        bad = [t for t in pics if t["note"] in BAD_TEXTURE_NOTES]
        count, how = len(good), "replaced"
        if not good:   # nothing goes in: not "0 replaced"
            count, how = None, "nothing replaced"
        if bad:
            warn.append(_plural(len(bad), "picture") + " can't be used: " + ", ".join(t["name"] for t in bad))
    elif kind == "roster":
        teams = [t for t in f.get("teams") or [] if isinstance(t, dict)]
        how = _plural(len(teams), "team")
        sub = [f"{t.get('team', '?')}: {_plural(int(t.get('players') or 0), 'player')}"
               + (", the rest go to free agency" if t.get("replace") else "") for t in teams]
        warn = list(f.get("notes") or [])
    elif kind == "layout":
        changes = [c for c in f.get("changes") or [] if isinstance(c, dict)]
        detail += [f"  {c.get('name', '?')}: {c.get('note', '')}" for c in changes]
        how = _layout_how(path, changes)
    else:   # a whole file of a game-file pack
        count, how = 1, "file replaced"
    return {"subject": subject, "member": member, "total": total, "how": how, "count": count,
            "detail": detail, "warn": warn, "sub": sub,
            "wins_over": list(f.get("wins_over") or []), "loses_to": list(f.get("loses_to") or []),
            "merged": bool(f.get("merged"))}


def _members(rows: list[dict]) -> str:
    """", all 4 styles", ", styles 1 and 3", ", park ARZ" or ""."""
    found = [r["member"] for r in rows if r["member"]]
    if not found:
        return ""
    noun = found[0][0]
    ids = list(dict.fromkeys(m[1] for m in found))
    total = rows[0]["total"]
    if total and len(ids) == total:
        return f", all {total} {noun}s"
    if noun == "file":
        return " (" + _join(ids) + ")"
    return f", {noun if len(ids) == 1 else noun + 's'} " + _join(ids)


def _how(rows: list[dict]) -> str:
    if rows[0]["count"] is None:
        return rows[0]["how"]
    n = sum(r["count"] for r in rows)
    if rows[0]["how"] == "file replaced":
        return _plural(n, "file") + " replaced"
    return f"{n} {rows[0]['how']}"


def _contest(rows: list[dict]) -> tuple[str, bool]:
    """Who else changes the same thing, in plain words, and whether this mod loses some of it."""
    loses = list(dict.fromkeys(n for r in rows for n in r["loses_to"]))
    wins = list(dict.fromkeys(n for r in rows for n in r["wins_over"]))
    if loses:
        return f"{_join(loses)} {'changes' if len(loses) == 1 else 'change'} some of it too and wins there", True
    if wins:
        return f"wins over {_join(wins)}", False
    if any(r["merged"] for r in rows):
        return "goes in together with other mods' changes", False
    return "", False


def lines(files: list[dict]) -> list[dict]:
    """[{"text", "title", "contest", "warn", "notes", "sub"}]: the rows of a mod's changes as plain lines, rows that
    say the same about the same part of the game joined into one, in the order their parts first come."""
    groups: dict = {}
    for f in files:
        r = _row(f)
        key = (r["subject"], r["how"] if r["count"] is None else "#" + r["how"],
               r["member"][0] if r["member"] else None, r["member"] is not None and r["member"][0] == "file"
               and r["member"][1])
        groups.setdefault(key, []).append(r)
    out = []
    for rows in groups.values():
        contest, loses = _contest(rows)
        notes = [n for r in rows for n in r["warn"]]
        out.append({"text": f"{rows[0]['subject']}{_members(rows)}: {_how(rows)}",
                    "title": "\n".join(d for r in rows for d in r["detail"]),
                    "contest": contest, "warn": loses or bool(notes), "notes": notes,
                    "sub": [s for r in rows for s in r["sub"]]})
    return out


def note(mod, listed: bool) -> str | None:
    """The sentence for what a mod changes beyond the listed game files (`listed`: any rows at all), or None."""
    code = bool(mod.runtime or mod.server or mod.patches is not None or mod.code is not None)
    if mod.files:   # its own installer (the mod's "files" steps) writes game files at Play
        touched = ", ".join(mod.touches)
        text = "Its own installer changes game files when you Play"
        text += f" ({touched})." if touched else "."
        return text + (" It also changes the game's code." if code else "")
    if listed:
        return "It also changes the game's code." if code else None
    if code:
        return "This mod changes the game's code, not its files."
    if mods.has_layer_parts(mod):
        return "This mod has nothing for the game's files in it yet, so it changes nothing."
    return "This mod changes nothing in the game."
