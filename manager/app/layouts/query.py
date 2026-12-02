"""Layout queries: what picks a switch's look, what an overlay copy is handed, what fills a live text.

A query is stored as a list of u32 tokens, last word first; read backwards it spells a bracketed phrase made of the
game's names, e.g. `[ SCOREBAR OUT_TAB ]`, `[ UI CAP_TEAM_CLR [ AWAY_TEAM_ID , 1 ] ]`. A token with the top bit set is a word's
name hash (brackets, commas and operators are words too), any other token a small number.

The words come from the game itself: every run of letters, digits and underscores in the read-only part of
`game\\exefs\\main` (the game's debug text names nearly all of them). They are read once per version of that file and
kept in the manager's cache, so nothing of the game is shipped with the manager.

`answer()` answers the queries a scorebug asks during play for a pretend game (`Game`), the ones MTSM's public notes
list as proven on the scorebug; any other query answers None (the sandbox then picks look 0 and counts a guess).
"""
from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

from .assh import name_hash

_SYMBOLS = ("[", "]", ",", "==", "!=", ">", "<", ">=", "<=")
_RUN = re.compile(rb"[A-Za-z0-9_]{2,48}")
_MAX_DEPTH = 16
_MAX_TOKENS = 256
VERSION = 1


class Words:
    """Name hash -> word."""

    def __init__(self, table: dict[int, str]):
        self.table = dict(table)
        for w in _SYMBOLS:
            self.table[name_hash(w)] = w

    @classmethod
    def from_list(cls, words) -> "Words":
        table: dict[int, str] = {}
        for w in words:
            table.setdefault(name_hash(w), w)
        return cls(table)

    @classmethod
    def from_module(cls, module: Path, cache: Path | None = None) -> "Words":
        """The words of a code module (an NSO such as game\\exefs\\main), cached by the module's size and time."""
        module = Path(module)
        key = None
        if cache is not None:
            try:
                st = module.stat()
                key = Path(cache) / f"layout-words-{VERSION}-{st.st_size}-{st.st_mtime_ns}.json"
                if key.is_file():
                    return cls.from_list(json.loads(key.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
        words = sorted(_module_words(module.read_bytes()))
        if key is not None:
            try:
                key.parent.mkdir(parents=True, exist_ok=True)
                tmp = key.with_suffix(".tmp")
                tmp.write_text(json.dumps(words), encoding="utf-8")
                tmp.replace(key)
            except OSError:
                pass
        return cls.from_list(words)

    def name(self, h: int) -> str | None:
        return self.table.get(h)


def _module_words(data: bytes) -> set[str]:
    """Every word-like run in the module's read-only segment (segment 1 of an NSO)."""
    from ..tex import tx12   # the stdlib LZ4 decoder
    if len(data) < 0x100 or data[:4] != b"NSO0":
        raise ValueError("not a code module")
    flags = struct.unpack_from("<I", data, 0x0C)[0]
    offset, _memory, size = struct.unpack_from("<III", data, 0x20)
    stored = struct.unpack_from("<I", data, 0x64)[0]
    raw = data[offset:offset + stored]
    seg = bytes(tx12.lz4_decompress(raw, size)) if flags & 2 else bytes(raw)
    return {m.group().decode("ascii") for m in _RUN.finditer(seg)}


def words_of(tokens: list[int], words: Words) -> list[str | int]:
    """The tokens in reading order: words (unknown ones as "#xxxxxxxx") and numbers."""
    out: list[str | int] = []
    for t in reversed(tokens[:_MAX_TOKENS]):
        if t & 0x80000000:
            out.append(words.name(t) or f"#{t:08x}")
        else:
            out.append(t)
    return out


def text(tokens: list[int], words: Words) -> str:
    """The query in words without its outer brackets ("SCOREBAR OUT_TAB")."""
    items = words_of(tokens, words)
    if len(items) >= 2 and items[0] == "[" and items[-1] == "]":
        items = items[1:-1]
    return " ".join(str(i) for i in items)


def parse(tokens: list[int], words: Words):
    """The query as nested lists (["UI", "LOGO", ["HOME_TEAM_ID"], [3]]); None when the brackets don't match or it
    nests too deep."""
    items = words_of(tokens, words)
    if not items or items[0] != "[":
        return None
    stack: list[list] = []
    result = None
    for item in items:
        if item == "[":
            if len(stack) >= _MAX_DEPTH:
                return None
            stack.append([])
        elif item == "]":
            if not stack:
                return None
            done = stack.pop()
            if stack:
                stack[-1].append(done)
            elif result is None:
                result = done
            else:
                return None
        elif not stack:
            return None
        else:
            stack[-1].append(item)
    return result if not stack else None


# ---- a pretend game ------------------------------------------------------------------------------------------------

def _rgb(value, default=(0x80, 0x80, 0x80)) -> tuple[int, int, int]:
    if isinstance(value, str) and re.fullmatch(r"#?[0-9a-fA-F]{6}", value):
        v = value.lstrip("#")
        return (int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16))
    return default


@dataclass
class Side:
    abbr: str = "AWY"
    id: int = 0
    colour: tuple = (0x80, 0x80, 0x80)
    colour2: tuple = (0xFF, 0xFF, 0xFF)
    cc: bool = False


@dataclass
class Game:
    away: Side = field(default_factory=Side)
    home: Side = field(default_factory=lambda: Side("HOM", 1))
    away_score: int = 0
    home_score: int = 0
    inning: int = 1
    bottom: bool = False
    balls: int = 0
    strikes: int = 0
    outs: int = 0
    bases: tuple = (0, 0, 0)

    @classmethod
    def from_dict(cls, d) -> "Game":
        d = d if isinstance(d, dict) else {}

        def side(v, fallback):
            v = v if isinstance(v, dict) else {}
            return Side(str(v.get("abbr") or fallback.abbr)[:8].upper(), _int(v.get("id"), fallback.id, 0, 999),
                        _rgb(v.get("colour"), fallback.colour), _rgb(v.get("colour2"), fallback.colour2),
                        bool(v.get("cc")))
        bases = d.get("bases") if isinstance(d.get("bases"), list) else []
        return cls(side(d.get("away"), Side()), side(d.get("home"), Side("HOM", 1)),
                   _int(d.get("away_score"), 0, 0, 99), _int(d.get("home_score"), 0, 0, 99),
                   _int(d.get("inning"), 1, 1, 30), bool(d.get("bottom")), _int(d.get("balls"), 0, 0, 3),
                   _int(d.get("strikes"), 0, 0, 2), _int(d.get("outs"), 0, 0, 3),
                   tuple(1 if (i < len(bases) and bases[i]) else 0 for i in range(3)))

    def side_of(self, team_id) -> Side | None:
        for s in (self.away, self.home):
            if s.id == team_id:
                return s
        return None


def _int(v, default, lo, hi) -> int:
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def _ordinal(n: int) -> str:
    return f"{n}{'TH' if 10 <= n % 100 <= 20 else {1: 'ST', 2: 'ND', 3: 'RD'}.get(n % 10, 'TH')}"


def _bright(rgb) -> int:
    r, g, b = rgb
    return 1 if (0.299 * r + 0.587 * g + 0.114 * b) > 160 else 0


_OPS = {"==": lambda a, b: a == b, "!=": lambda a, b: a != b, ">": lambda a, b: a > b, "<": lambda a, b: a < b,
        ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b}


def _args(group, game, ctx) -> list:
    """An argument list ([a , b]) answered part by part."""
    parts, cur = [], []
    for item in group:
        if item == ",":
            parts.append(cur)
            cur = []
        else:
            cur.append(item)
    parts.append(cur)
    out = []
    for part in parts:
        if len(part) == 1 and isinstance(part[0], int):
            out.append(part[0])
        elif len(part) == 1 and part[0] in _OPS:
            out.append(part[0])
        elif part:
            out.append(answer(part, game, ctx))
    return out


def answer(tree, game: Game, ctx: list | None = None):
    """The value of a parsed query for the pretend game: a number, a string, an (R, G, B) colour, a logo
    {"logo", "abbr", "cc"}, or None when the sandbox doesn't know it. ctx: the values an overlay copy was handed
    (UI TEMPLATE_QUERY_INX [ n ])."""
    if tree is None:
        return None
    ctx = ctx or []
    words = [i for i in tree if isinstance(i, str)]
    groups = [i for i in tree if isinstance(i, list)]
    if len(tree) == 1 and isinstance(tree[0], int):
        return tree[0]
    if len(tree) == 1 and isinstance(tree[0], list):
        return answer(tree[0], game, ctx)
    key = " ".join(words)
    args = []
    for g in groups:
        args.extend(_args(g, game, ctx))
    g = game
    bat, field_ = (g.home, g.away) if g.bottom else (g.away, g.home)
    simple = {
        "SCORER AWAY_SCORE": g.away_score, "SCORER HOME_SCORE": g.home_score, "SCORER INNING": g.inning,
        "SCORER OUTS": g.outs, "SCORER BALLS": g.balls, "SCORER STRIKES": g.strikes, "IG BALLS": g.balls,
        "IG STRIKES": g.strikes, "IG IS_BOTTOM": int(g.bottom), "SCOREBAR OUT_TAB": g.outs,
        "SCOREBAR 1ST_BASE_TAB": g.bases[0], "SCOREBAR 2ND_BASE_TAB": g.bases[1], "SCOREBAR 3RD_BASE_TAB": g.bases[2],
        "AWAY_TEAM TEAM_PROF SHORT_NAME": g.away.abbr, "HOME_TEAM TEAM_PROF SHORT_NAME": g.home.abbr,
        "AWAY_TEAM TEAM_PROF TEAM_INX": g.away.id, "HOME_TEAM TEAM_PROF TEAM_INX": g.home.id,
        "AWAY_TEAM_ID": g.away.id, "HOME_TEAM_ID": g.home.id, "OFF_TEAM_ID": bat.id, "DEF_TEAM_ID": field_.id,
        "WINNING_TEAM_ID": (g.home if g.home_score > g.away_score else g.away).id,
        "PRESENTATION ETEAM": g.home.id,     # the team a broadcast card is about: the home side in the sandbox
    }
    if key in simple and not args:
        return simple[key]
    if key == "SCOREBAR INNING_STR" and args:
        return str(g.inning) if args[0] == 0 else _ordinal(g.inning)
    if key == "UI TEMPLATE_QUERY_INX" and args and isinstance(args[0], int):
        return ctx[args[0]] if 0 <= args[0] < len(ctx) else None
    if key == "UI TEMPLATE_QUERY" and not args:
        return ctx[0] if ctx else None
    if key == "QCOMP" and len(args) == 3 and args[1] in _OPS:
        a, b = args[0], args[2]
        try:
            return int(_OPS[args[1]](a, b)) if a is not None and b is not None else None
        except TypeError:
            return None
    if key == "IF_Q_ELSE_INT" and len(args) == 3:
        return None if args[0] is None else (args[1] if args[0] else args[2])
    side = g.side_of(args[0]) if args else None
    if side is not None:
        shade = args[1] if len(args) > 1 and isinstance(args[1], int) else 0
        if key == "UI CAP_TEAM_CLR":
            return side.colour2 if shade else side.colour
        if key == "UI ACTUAL_TEAM_CLR":
            return side.colour2 if shade else side.colour
        if key == "TEAM_UI IS_CITY_CONNECT_ACTIVE":
            return int(side.cc)
        if key == "CAP_CLR_BRIGHTNESS_TAB":
            return _bright(side.colour)
        if key == "HAS_CAP_LOGO":
            return 1
        if key == "UI LOGO" and len(args) > 1 and isinstance(args[1], int) and 1 <= args[1] <= 5:
            return {"logo": args[1], "abbr": side.abbr, "cc": side.cc}
    return None
