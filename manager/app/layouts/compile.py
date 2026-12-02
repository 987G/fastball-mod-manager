"""Compiling a design (design.py) into the game's own layout format.

What build() does to a layout file (MTSM's public docs, "UI layouts (IFF0ASSH)", "Layout logic: queries", "Layout
text (.LANG_EN)", "Building one from nothing"; the node fields this module writes are listed in the phase 7b plan):

1. The design becomes a new asset `<design name>` appended to the file (assh.Layout.append_asset): a root group of
   the design's size holding one node per piece:
     box      an image with no texture (a plain box in the node colour)
     image    an image drawing a texture of the theme pack by name (a picture of the design's own rides in a
              texture the hidden scorebug no longer needs: `pictures` maps the file to that texture's name)
     text     a text box whose words are a new row of the .LANG_EN beside the layout (fixed words, or live text
              whose ^dN^ are bound to the piece's queries)
     logo     an image slot asking [ UI LOGO [ <team> ] [ <kind> ] ]
     team     a group asking [ UI CAP_TEAM_CLR [ <team> ] ] (or UI ACTUAL_TEAM_CLR for the club's own colour)
              around a plain white box; `team_colors` overrides become a switch picking a fixed colour
     tint     the same group around the piece's own pieces
     switch   a switch on the query, one group per look
     group    a group (bit 0x100 when it clips)
   A piece with a rule ("when") sits in a switch on QCOMP [ q , op , n ] (rules joined by all/any through
   IF_Q_ELSE_INT) whose look 1 is the piece. Pieces with an entry motion get one animation, played when the asset
   appears (section 3). A piece with both a rule and a motion is refused (arriving each time a rule comes true is
   not built).
2. The overlay the design replaces (the theme's scorebug, or the screen a card replaces) keeps its own frame,
   animations and actions: its largest always-drawn copy of another asset (the carrier) is pointed at the design,
   white, the design's size, at the design's x/y; every other piece along the way is hidden with its alpha keys
   (assh.Layout.fade), except, when the design keeps the bars, the pieces the batter/pitcher-bar actions animate,
   and, for a card, the screen's own top-level pieces (its backdrop).

Every query word is checked against the game's words (query.Words) when they are given. Written from MTSM's public
docs only; no third-party code.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field

from . import design as dz
from . import lang as lang_mod
from .assh import Asset, Layout, LayoutError, Node, name_hash

SIDES = {"away": "AWAY_TEAM_ID", "home": "HOME_TEAM_ID", "batting": "OFF_TEAM_ID", "fielding": "DEF_TEAM_ID",
         "card": "PRESENTATION ETEAM"}
ALIGN = {"left": 0, "centre": 1, "center": 1, "right": 2}
NO_TEXTURE = 0x80000000
BAR_WORDS = ("BATTER_BAR", "PITCHER_BAR", "PITCHER_BATTER_BARS")
SCOREBUG = "Scorebar"
_SYM = {"[", "]", ",", "==", "!=", ">", ">=", "<", "<="}


class CompileError(ValueError):
    """A design that can't be built into this layout: a plain sentence."""


# ---- queries -------------------------------------------------------------------------------------------------------

def tokens(text: str, words=None, where: str = "") -> list[int]:
    """A query in the docs' words ("SCORER OUTS") as the game stores it: `[ ... ]` around it, one u32 per word
    (a name hash, or a small number), last word first. CompileError for a word the game doesn't know."""
    items = text.split()
    if not (items and items[0] == "[" and items[-1] == "]" and _closes_at_end(items)):
        items = ["["] + items + ["]"]
    out = []
    for w in items:
        if w.isdigit():
            n = int(w)
            if n >= 0x80000000:
                raise CompileError(f"{where}asks for the number {w}, which is too big for a query.")
            out.append(n)
            continue
        if words is not None and w not in _SYM and words.name(name_hash(w)) is None:
            raise CompileError(f"{where}asks for {w}, a word the game doesn't know.")
        out.append(name_hash(w))
    return out[::-1]


def _closes_at_end(items) -> bool:
    depth = 0
    for i, w in enumerate(items):
        depth += (w == "[") - (w == "]")
        if depth == 0 and i < len(items) - 1:
            return False
    return depth == 0


def _not(q: str) -> str:
    return f"IF_Q_ELSE_INT [ {q} , 0 , 1 ]"


# The comparison words the game's own layouts use are ==, > and <; the other three are written as the opposite
# one turned round (MTSM's docs name IF_Q_ELSE_INT as the way to pick between two answers).
_COMPARE = {"==": ("==", False), ">": (">", False), "<": ("<", False),
            "!=": ("==", True), ">=": ("<", True), "<=": (">", True)}


def condition(rule: dict) -> str:
    """A rule as one query answering 1 (true) or 0."""
    if "all" in rule or "any" in rule:
        return _joined([condition(r) for r in rule.get("all") or rule.get("any")], "all" in rule)
    op, negate = _COMPARE[rule["is"]]
    q = f"QCOMP [ {rule['data']} , {op} , {rule['value']} ]"
    return _not(q) if negate else q


def _joined(parts: list[str], every: bool) -> str:
    """Several 1-or-0 answers joined: every one true (and), or any one (or); the first part asks the rest."""
    head, rest = parts[0], parts[1:]
    if not rest:
        return head
    tail = _joined(rest, every)
    return f"IF_Q_ELSE_INT [ {head} , {tail} , 0 ]" if every else f"IF_Q_ELSE_INT [ {head} , 1 , {tail} ]"


rule_query = condition   # the name the rest of the manager knew it by


# ---- text rows -----------------------------------------------------------------------------------------------------

def row_ids(d: dict, taken=()) -> dict[tuple, int]:
    """{piece path: .LANG_EN row id} for every text piece, from the design's name (the same every build)."""
    out, used = {}, set(taken)
    n = 0
    for path, p in dz.walk(d.get("pieces", [])):
        if dz.kind_of(p) != "text":
            continue
        while True:
            n += 1
            i = name_hash(f"smm:{d['name']}:{n}") & 0x7FFFFFFF
            if i and i not in used:
                break
        used.add(i)
        out[path] = i
    return out


def lang_rows(d: dict, words=None) -> tuple[dict, dict]:
    """(fixed {id: words}, live {id: (words, [token lists])}) the design adds to the .LANG_EN."""
    fixed, live = {}, {}
    ids = row_ids(d)
    for path, p in dz.walk(d.get("pieces", [])):
        if path not in ids:
            continue
        data = p.get("data") or []
        if data:
            live[ids[path]] = (p["text"], [tokens(q, words, _where(path)) for q in data])
        else:
            fixed[ids[path]] = p["text"]
    return fixed, live


def lang_bytes(data: bytes, d: dict, words=None, as_name: str | None = None) -> bytes:
    """The .LANG_EN with the design's words added (lang.LangError when an id is taken); as_name: the name it goes
    in under (free_name)."""
    d = check(d)
    if as_name:
        d = dict(d, name=as_name)
    fixed, live = lang_rows(d, words)
    return lang_mod.add_rows(data, fixed, live)


def _where(path) -> str:
    return "Piece " + ".".join(str(i + 1) for i in path[::2]) + " "


def check(d) -> dict:
    """design.check plus what this compiler can't build yet."""
    try:
        d = dz.check(d)
    except dz.DesignError as err:
        raise CompileError(str(err)) from None
    for n in d.get("fonts") or {}:   # imported fonts go in through the layer (recipe.font_names, layer.font_parts)
        if not (re.fullmatch(r"[0-9]{1,2}", n) and int(n) <= 37):
            raise CompileError(f"Game font {n} is not one an imported font can replace.")
    for path, p in dz.walk(d["pieces"]):
        if "when" in p and "enter" in p:
            raise CompileError(f"{_where(path)}arrives each time its rule comes true, which the manager can't "
                               f"build yet.")
    return d


# ---- nodes ---------------------------------------------------------------------------------------------------------

def _rgba(p: dict, default="#ffffff") -> bytes:
    c = p.get("color", default).lstrip("#")
    a = round(255 * p.get("opacity", 100) / 100)
    return bytes((int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), a))


def _head(kind: int, box, rgba: bytes, length: int) -> bytearray:
    n = bytearray(length)
    n[0:4] = rgba
    struct.pack_into("<5f", n, 4, float(box[0]), float(box[1]), 0.0, float(box[2]), float(box[3]))
    struct.pack_into("<hHHHH", n, 0x1C, 0, 0x0005, 0x0005, 0x80, 0x80)
    n[0x26] = kind
    n[0x27] = 0x01
    struct.pack_into("<I", n, 0x28, 0x184)
    return n


@dataclass
class _Node:
    data: bytearray
    kids: list = field(default_factory=list)
    queries: list = field(default_factory=list)   # (offset in data, query text)
    path: tuple | None = None
    kind: int = 0x0F
    looks: list | None = None                       # switch: index of the kid per look, None = empty
    enter: dict | None = None
    off: int = 0                                    # body offset once laid out


class _Compiler:
    def __init__(self, lay: Layout, d: dict, words, pictures: dict, clubs: dict, template: bytes | None):
        self.lay, self.d, self.words, self.pictures, self.clubs = lay, d, words, pictures or {}, clubs or {}
        self.template = template
        self.ids = row_ids(d)
        self.textures = None     # texture name hashes of the theme's pack, when known (build)
        self.uniform = d.get("team_color", "uniform")

    # pieces -> nodes
    def pieces(self, items, parent_box, base=()) -> list[_Node]:
        out = []
        for i, p in enumerate(items):
            out.append(self.piece(p, base + (i,), parent_box))
        return out

    def piece(self, p: dict, path: tuple, parent_box) -> _Node:
        kind = dz.kind_of(p)
        where = _where(path)
        box = p["box"] if kind == "box" else p.get("at", [0, 0, parent_box[2], parent_box[3]])
        inner = [0, 0, box[2], box[3]]
        if kind == "box":
            node = self.image(box, _rgba(p), NO_TEXTURE)
        elif kind == "image":
            name = p["image"]
            if name.lower().endswith(".png"):
                if name not in self.pictures:
                    raise CompileError(f"{where}draws {name}, which has no room in this theme's pictures.")
                name = self.pictures[name]
            elif self.textures is not None and name_hash(name) not in self.textures:
                raise CompileError(f"{where}draws {name}, a picture the theme's pack doesn't have.")
            node = self.image(box, _rgba(p), name_hash(name))
        elif kind == "text":
            node = self.text(p, box, path)
        elif kind == "logo":
            node = self.image(box, _rgba(p), 0)
            node.data[0x4A] = 1
            node.queries.append((0x30, f"UI LOGO [ {SIDES[p['logo']]} ] [ {p.get('kind', 2)} ]"))
        elif kind == "team":
            plate = self.image(inner, bytes((255, 255, 255, round(255 * p.get("opacity", 100) / 100))),
                               NO_TEXTURE)
            node = self.coloured(p, p["team"], box, [plate], path)
        elif kind == "tint":
            kids = self.pieces(p.get("group", []), box, path + (0,))
            node = self.coloured(p, p["tint"], box, kids, path)
        elif kind == "group":
            node = self.group(box, _rgba(p), self.pieces(p["group"], box, path + (0,)), clip=p.get("clip", False))
        else:   # switch
            looks = [self.group(inner, b"\xff\xff\xff\xff", self.pieces(look, box, path + (li,)))
                     for li, look in enumerate(p["looks"])]
            node = self.switch(box, _rgba(p), p["switch"], looks, list(range(len(looks))))
        node.path = path
        node.enter = p.get("enter")
        if "when" in p:
            whole = [0, 0, parent_box[2], parent_box[3]]
            # a look is a group, as in the game's own switches: the piece sits in a group of the parent's size
            look = self.group(whole, b"\xff\xff\xff\xff", [node])
            node = self.switch(whole, b"\xff\xff\xff\xff", rule_query(p["when"]), [look], [None, 0])
        return node

    def coloured(self, p, side, box, kids, path) -> _Node:
        """A group drawn in a team's colour; with team_colors for clubs, a switch picking a fixed colour first."""
        team = SIDES[side]
        shade = p.get("shade", 0)
        source = p.get("source", "club" if self.uniform == "club" else "uniform")
        word = "UI ACTUAL_TEAM_CLR" if source == "club" else "UI CAP_TEAM_CLR"
        ask = f"{word} [ {team} , {shade} ]" if (shade or source == "club") else f"{word} [ {team} ]"
        inner = [0, 0, box[2], box[3]]
        stock = self.group(inner, b"\xff\xff\xff\xff", kids)
        stock.queries.append((0x40, ask))
        overrides = self.overrides(team)
        if not overrides:
            stock.data[4:12] = struct.pack("<2f", float(box[0]), float(box[1]))
            return stock
        looks, query = [stock], "0"
        for (club, cc), colour in reversed(overrides):
            rgb = bytes.fromhex(colour.lstrip("#")) + b"\xff"
            looks.append(self.group(inner, rgb, [self._copy(k) for k in kids]))
            test = f"QCOMP [ {team} , == , {club} ]"
            if cc:
                test = f"IF_Q_ELSE_INT [ {test} , TEAM_UI IS_CITY_CONNECT_ACTIVE [ {team} ] , 0 ]"
            query = f"IF_Q_ELSE_INT [ {test} , {len(looks) - 1} , {query} ]"
        return self.switch(box, b"\xff\xff\xff\xff", query, looks, list(range(len(looks))))

    def overrides(self, team) -> list:
        out = []
        for key, colour in (self.d.get("team_colors") or {}).items():
            abbr, _, cc = key.upper().partition(" ")
            if abbr not in self.clubs:
                raise CompileError(f"The design gives {abbr} a colour, but the manager doesn't know that club.")
            out.append(((self.clubs[abbr], bool(cc)), colour))
        out.sort(key=lambda o: (o[0][0], not o[0][1]))   # a club's City Connect colour is asked first
        return out

    def _copy(self, n: _Node) -> _Node:
        """A deep copy of a laid-out-to-be node (for a team colour of a club's own): every field it was built with
        (a switch's query and looks, a group's clipping), so the copy builds like the original."""
        out = _Node(bytearray(n.data), [self._copy(k) for k in n.kids], list(n.queries), None, n.kind,
                    list(n.looks) if n.looks is not None else None, None)
        for extra in ("query", "clip"):
            if hasattr(n, extra):
                setattr(out, extra, getattr(n, extra))
        return out

    def image(self, box, rgba, texture: int) -> _Node:
        n = _head(0x18, box, rgba, 0x50)
        struct.pack_into("<I", n, 0x30, texture)
        struct.pack_into("<I", n, 0x38, NO_TEXTURE)
        n[0x48] = 0xFF
        return _Node(n, kind=0x18)

    def text(self, p, box, path) -> _Node:
        n = bytearray(self.template) if self.template else _head(0x22, box, bytes(4), 0x80)
        n[0:4] = _rgba(p)
        struct.pack_into("<5f", n, 4, float(box[0]), float(box[1]), 0.0, float(box[2]), float(box[3]))
        n[0x26] = (n[0x26] & 0xC0) | 0x22
        n[0x27] = 0x01
        if not self.template:
            n[0x40:0x44] = b"\x00\x00\x00\xff"
            struct.pack_into("<f", n, 0x54, 1.0)
            struct.pack_into("<I", n, 0x70, 0x8000)
        struct.pack_into("<I", n, 0x4C, self.ids[path])
        size = max(16, min(0xFFFF, round(p.get("size", 24) * 16)))
        struct.pack_into("<H", n, 0x58, size)
        struct.pack_into("<H", n, 0x60, size)
        word = struct.unpack_from("<I", n, 0x70)[0]
        if "font" in p:
            word = (word & ~0x3F) | p["font"]
        word = (word & ~(3 << 18)) | (ALIGN[p.get("align", "centre")] << 18)
        struct.pack_into("<I", n, 0x70, word)
        return _Node(n, kind=0x22)

    def group(self, box, rgba, kids, clip=False) -> _Node:
        n = _head(0x0F, box, rgba, 0x50)
        node = _Node(n, kids, kind=0x0F)
        node.clip = clip
        return node

    def switch(self, box, rgba, query, kids, looks) -> _Node:
        node = _Node(_head(0x1C, box, rgba, 0x78), kids, kind=0x1C, looks=looks)
        node.query = query
        return node

    # nodes -> bytes (positions in `out` are body offsets)
    def lay_out(self, n: _Node, fix: list, out: bytearray) -> None:
        """Appends n (and what it holds) to `out`; fix gets (body offset, query) pairs to point at records."""
        at = n.off = len(out)
        if n.kind == 0x1C:
            count = len(n.looks)
            table_end = 0x78 + 8 * count
            first = (table_end + 4 * count + 7) // 8 * 8      # a u32 per look after the look table, 8-aligned
            n.data.extend(bytes(first - len(n.data)))
            out.extend(n.data)
            # the game's switches start with a group drawn whatever the look (here an empty one of the switch's
            # size); +0x48 points at it and +0x40 at what it holds (first + 0x50): without it the game reads the
            # looks wrongly (pieces after the switch went missing, a text look crashed the game, 2026-12-01)
            box = struct.unpack_from("<2f", n.data, 0x10)
            always = _head(0x0F, [0, 0, box[0], box[1]], b"\xff\xff\xff\xff", 0x50)
            struct.pack_into("<Q", always, 0x38, 0x50)
            struct.pack_into("<II", always, 0x48, 0x50, 0x8000)
            out.extend(always)
            starts = []
            for k in n.kids:
                starts.append(len(out))
                self.lay_out(k, fix, out)
            struct.pack_into("<QQQQ", out, at + 0x38, table_end, first + 0x50, first, 0x78)
            struct.pack_into("<II", out, at + 0x6C, len(out) - at, count)
            for i, look in enumerate(n.looks):
                struct.pack_into("<Q", out, at + 0x78 + 8 * i, 0 if look is None else starts[look] - at)
            fix.append((at + 0x30, n.query))
            return
        out.extend(n.data)
        for off, q in n.queries:
            fix.append((at + off, q))
        if n.kind == 0x0F:
            for k in n.kids:
                self.lay_out(k, fix, out)
            struct.pack_into("<Q", out, at + 0x38, 0x50)
            struct.pack_into("<II", out, at + 0x48, len(out) - at,
                             len(n.kids) | 0x8000 | (0x100 if getattr(n, "clip", False) else 0))

    def body(self, name: str) -> tuple[bytes, dict]:
        d = self.d
        w, h = d["size"]
        root = self.group([0, 0, w, h], b"\xff\xff\xff\xff", self.pieces(d["pieces"], [0, 0, w, h]))
        out = bytearray(0x90)
        fix: list = []
        self.lay_out(root, fix, out)
        tree_end = len(out)
        # animations: one entry for every piece that enters
        movers = [n for n in _all(root) if n.enter]
        s1 = tree_end
        frames = 0
        if movers:
            entry_at = len(out)
            out.extend(bytes(16))
            tracks_at = len(out)
            out.extend(bytes(24 * len(movers)))
            for t, n in enumerate(movers):
                e = n.enter
                x, y = struct.unpack_from("<2f", out, n.off + 4)
                alpha = out[n.off + 3]
                delay, length = e.get("delay", 0), e.get("frames", 20)
                end = delay + length
                frames = max(frames, end)
                dx, dy = e.get("from", [0, 0])
                chans = []
                # one key per frame, as in the game's own channels: the wait gets a key of its own only when
                # there is one
                lead = (lambda v: [(0, v), (delay, v)]) if delay else (lambda v: [(0, v)])
                if dx:
                    chans.append((0, lead(x + dx) + [(end, x)]))
                if dy:
                    chans.append((1, lead(y + dy) + [(end, y)]))
                if e.get("fade", True):
                    chans.append((11, lead(0) + [(end, alpha)]))
                chan_at = len(out)
                out.extend(bytes(16 * len(chans)))
                for c, (prop, keys) in enumerate(chans):
                    keys_at = len(out)
                    for k, (frame, value) in enumerate(keys):
                        # the game's keys: an alpha key holds its value at +2 and its easing at +5, any other
                        # its easing at +3 and a float at +4 (6 eases toward the next key, 1 on the last)
                        key = bytearray(8)
                        struct.pack_into("<H", key, 0, frame)
                        ease = 1 if k == len(keys) - 1 else 6
                        if prop == 11:
                            key[2] = int(value)
                            key[5] = ease
                        else:
                            key[3] = ease
                            struct.pack_into("<f", key, 4, float(value))
                        out.extend(key)
                    struct.pack_into("<QHBB", out, chan_at + 16 * c, keys_at, end, len(keys), prop)
                struct.pack_into("<QQHHHH", out, tracks_at + 24 * t, chan_at, n.off, 0xFFFF, end, len(chans), 0)
            struct.pack_into("<QHHI", out, entry_at, tracks_at, len(movers), frames, frames)   # +0xC: the length
        # queries: one record per use, then the token lists
        while len(out) % 8:
            out.append(0)
        recs = len(out)
        out.extend(bytes(16 * len(fix)))
        for i, (at, q) in enumerate(fix):
            toks = tokens(q, self.words, "The design ")
            t_at = len(out)
            out.extend(struct.pack(f"<{len(toks)}I", *toks))
            while len(out) % 8:
                out.append(0)
            struct.pack_into("<QQ", out, recs + 16 * i, t_at, len(toks))
            struct.pack_into("<Q", out, at, recs + 16 * i)
        # what the asset does when it appears: play the entrance
        s3 = 0
        if movers:
            s3 = len(out)
            out.extend(struct.pack("<QQQ", s3 + 24, 0x90, (1 << 16) | 0x4444))
            out.extend(struct.pack("<HHIQ", 0x82A, 0, 0, s1))
        while len(out) % 16:
            out.append(0)
        s12 = len(out)
        out.extend(name.encode("ascii", "replace") + b"\0")
        strings_end = len(out)
        while len(out) % 16:
            out.append(0)
        sections = [0x90, s1, 0, s3, 0, 0, 0, 0, 0, 0, 0, 0, s12]
        struct.pack_into("<13Q", out, 0, *sections)
        struct.pack_into("<II", out, 0x68, 0, strings_end)
        struct.pack_into("<HHH", out, 0x70, len(root.kids), 1 if movers else 0, 1 if movers else 0)
        struct.pack_into("<HH", out, 0x84, 1920, 1080)
        out[0x8A] = 0x27
        where = {n.off: list(n.path) for n in _all(root) if n.path is not None}
        return bytes(out), where


def _all(n: _Node):
    yield n
    for k in n.kids:
        yield from _all(k)


# ---- the carrier ---------------------------------------------------------------------------------------------------

def tree(lay: Layout, asset: Asset) -> tuple[list[Node], dict[int, int | None], dict[int, list[Node]]]:
    """(nodes, parent of each node offset (None for the root), direct children by offset)."""
    nodes = lay.nodes(asset)
    parent: dict[int, int | None] = {}
    kids: dict[int, list[Node]] = {}
    stack: list[Node] = []
    for n in nodes:
        while stack and stack[-1].depth >= n.depth:
            stack.pop()
        parent[n.off] = stack[-1].off if stack else None
        if stack:
            kids.setdefault(stack[-1].off, []).append(n)
        stack.append(n)
    return nodes, parent, kids


def carrier(lay: Layout, asset: Asset) -> Node | None:
    """The overlay's largest copy of another asset that is always drawn and sits inside its parent's box: not
    hidden until an animation, at least half opaque, no switch above it, nothing on its way with alpha 0. A screen
    with none (a broadcast screen whose frames start clear) gives its largest such copy of any opacity."""
    return _carrier(lay, asset, 0x80) or _carrier(lay, asset, 0)


def _carrier(lay: Layout, asset: Asset, least: int) -> Node | None:
    nodes, parent, _kids = tree(lay, asset)
    by_off = {n.off: n for n in nodes}
    best, best_area = None, 0.0
    for n in nodes:
        if n.kind != 0x1E or lay.data[n.off + 0x27] & 0x80 or lay.data[n.off + 3] < least:
            continue
        box = by_off.get(parent.get(n.off))
        if box is not None and (n.x < -1 or n.y < -1 or n.x + n.w > box.w + 1 or n.y + n.h > box.h + 1):
            continue
        ok, up = True, parent.get(n.off)
        while up is not None:
            u = by_off[up]
            if u.kind == 0x1C or lay.data[u.off + 3] == 0 or lay.data[u.off + 0x27] & 0x80:
                ok = False
                break
            up = parent.get(up)
        area = n.w * n.h
        if ok and area > best_area:
            best, best_area = n, area
    return best


def bar_nodes(lay: Layout, asset: Asset, words) -> set[int]:
    """Offsets of the nodes the overlay's batter and pitcher bar actions animate."""
    out: set[int] = set()
    if words is None:
        return out
    for h, plays in lay.actions(asset).items():
        word = words.name(h) or ""
        if any(b in word for b in BAR_WORDS):
            for i in plays:
                anim = lay.animation(asset, i)
                for off, _prop, _keys in anim["tracks"] if anim else []:
                    out.add(off)
    return out


def _subtree(n: Node, kids) -> list[Node]:
    out, stack = [], [n]
    while stack:
        x = stack.pop()
        out.append(x)
        stack.extend(kids.get(x.off, []))
    return out


def free_textures(lay: Layout, overlay: Asset, keep: set[int] = frozenset()) -> list[int]:
    """Texture hashes only the overlay's hidden pieces draw (and the assets they show), drawn nowhere else in the
    file: room for a design's own pictures. `keep`: offsets of overlay nodes that stay shown."""
    node = carrier(lay, overlay)
    if node is None:
        return []
    nodes, parent, kids = tree(lay, overlay)
    path = set()
    up = node.off
    while up is not None:
        path.add(up)
        up = parent.get(up)
    hidden = []
    for off in path:
        for k in kids.get(off, []):
            if k.off not in path and not any(x.off in keep for x in _subtree(k, kids)):
                hidden.extend(_subtree(k, kids))
    hidden_offs = {n.off for n in hidden}
    # an asset is shown only by hidden pieces when every copy of it anywhere sits in a hidden piece or in another
    # such asset; one copy on a visible screen (a pop-up, the ticker) keeps its textures in use
    shown_by: dict[int, list[tuple[int, int]]] = {}
    for a in lay.assets:
        for n in lay.nodes(a):
            if n.kind == 0x1E:
                shown_by.setdefault(lay.detail(a, n)["asset"], []).append((a.hash, n.off))
    hidden_assets = {lay.detail(overlay, n)["asset"] for n in hidden if n.kind == 0x1E}
    while True:
        keep_out = {h for h in hidden_assets
                    if not all((owner == overlay.hash and off in hidden_offs) or owner in hidden_assets
                               for owner, off in shown_by.get(h, []))}
        if not keep_out:
            break
        hidden_assets -= keep_out
    used_hidden: set[int] = set()
    for n in hidden:
        if n.kind in (0x18, 0x01):
            t = lay.detail(overlay, n).get("texture")
            if t:
                used_hidden.add(t)
    elsewhere: set[int] = set()
    for a in lay.assets:
        for n in lay.nodes(a):
            if n.kind not in (0x18, 0x01, 0x19):
                continue
            t = lay.detail(a, n).get("texture")
            if not t:
                continue
            if a.hash in hidden_assets or (a is overlay and n.off in hidden_offs):
                used_hidden.add(t)
            else:
                elsewhere.add(t)
    return sorted(used_hidden - elsewhere)


@dataclass
class Result:
    nsw: bytes
    asset: int                 # the design's asset hash
    where: dict                # body offset of a node -> piece path
    carrier: int               # the carrier's body offset in the overlay


def text_template(lay: Layout) -> bytes | None:
    """A text box of the file to copy unknown fields from: one with words and a drawn size."""
    fallback = None
    for a in lay.assets:
        for n in lay.nodes(a):
            if n.kind == 0x22 and n.size == 0x80:
                raw = bytes(lay.data[n.off:n.off + 0x80])
                if struct.unpack_from("<I", raw, 0x4C)[0] and struct.unpack_from("<H", raw, 0x60)[0]:
                    return raw
                fallback = fallback or raw
    return fallback


def free_name(name: str, used: set) -> str:
    """The name a design goes into a file under: its own, or, when an earlier design in that file took it (another
    mod's, or one mod's saved twice), the first of name_2, name_3... nobody took; each then has an asset and words
    of its own. The layout and its .LANG_EN count the same designs in the same order, so they agree."""
    if name not in used:
        return name
    n = 2
    while f"{name}_{n}" in used:
        n += 1
    return f"{name}_{n}"


def build(nsw: bytes, d: dict, overlay: str = SCOREBUG, words=None, pictures: dict | None = None,
          clubs: dict | None = None, carrier_from: bytes | None = None, as_name: str | None = None,
          textures: set | None = None, aliases: dict | None = None) -> Result:
    """The layout with the design in place of `overlay` (CompileError / LayoutError with a sentence).
    carrier_from: the game's own layout, where the carrier is found (an earlier design has moved and resized it
    in `nsw`, so the later design takes the same place over: the later one wins)."""
    d = check(d)
    if as_name:
        d = dict(d, name=as_name)
    lay = Layout(nsw, aliases=aliases)   # aliases: the old names, from the game's own file (assh.Layout.aliases)
    over = lay.find(overlay)
    if over is None:
        raise CompileError(f"This screen layout has no {overlay} for the design to replace.")
    node = _carrier_at(lay, over, carrier_from, overlay)
    if node is None:
        raise CompileError(f"The manager found no place in {overlay} to put a design.")
    keep = bar_nodes(lay, over, words) if d.get("bars") else set()
    if d.get("bars") and not keep:
        raise CompileError("This theme's batter and pitcher bars can't be kept under a design.")
    target = lay.by_hash.get(lay.detail(over, node)["asset"])
    if target is None:
        raise CompileError(f"The manager found no place in {overlay} to put a design.")
    comp = _Compiler(lay, d, words, pictures, clubs, text_template(lay))
    comp.textures = textures
    body, where = comp.body(d["name"])
    rel = node.off - over.body
    new = lay.append_asset(d["name"], body, target)
    over = lay.find(overlay)       # offsets moved with the new directory row
    node = next(n for n in lay.nodes(over) if n.off - over.body == rel)
    if keep:
        keep = bar_nodes(lay, over, words)
    _place(lay, over, node, new.hash, d)
    _hide(lay, over, node, keep, backdrop=bool(d.get("replaces")))
    return Result(lay.bytes(), new.hash, where, node.off - over.body)


def _carrier_at(lay: Layout, over: Asset, original: bytes | None, overlay: str) -> Node | None:
    """The carrier: found in the game's own layout when given (by its place in the overlay's body), else here."""
    if original is None:
        return carrier(lay, over)
    try:
        first = Layout(original, aliases=lay.aliases)
    except LayoutError:
        return carrier(lay, over)
    stock = first.find(overlay)
    node = carrier(first, stock) if stock is not None else None
    if node is None:
        return None
    rel = node.off - stock.body
    return next((n for n in lay.nodes(over) if n.off - over.body == rel and n.kind == 0x1E), None)


def absolute(lay: Layout, over: Asset, off: int) -> tuple[float, float]:
    nodes, parent, _k = tree(lay, over)
    by_off = {n.off: n for n in nodes}
    x = y = 0.0
    up = parent.get(off)
    while up is not None:
        x += by_off[up].x
        y += by_off[up].y
        up = parent.get(up)
    return x, y


def _place(lay: Layout, over: Asset, node: Node, h: int, d: dict) -> None:
    p = node.off
    struct.pack_into("<I", lay.data, p + 0x30, h)
    struct.pack_into("<H", lay.data, p + 0x52, 0)
    lay.data[p:p + 3] = b"\xff\xff\xff"
    lay.fade(over, node, 255)
    w, hh = d["size"]
    lay.data[p + 0x22:p + 0x26] = struct.pack("<HH", 0x80, 0x80)
    if "x" in d or "y" in d:
        ax, ay = absolute(lay, over, p)
        lay.move(over, node, d["x"] - ax if "x" in d else None, d["y"] - ay if "y" in d else None)
    old_w, old_h = struct.unpack_from("<ff", lay.base, p + 0x10)
    struct.pack_into("<ff", lay.data, p + 0x10, float(w), float(hh))
    ratio = {7: w / old_w if old_w else 1.0, 8: hh / old_h if old_h else 1.0}
    for prop, keys_at, count in lay.channels(over).get(p, []):
        if prop in ratio:
            for i in range(count):
                at = keys_at + 8 * i + 4
                struct.pack_into("<f", lay.data, at, struct.unpack_from("<f", lay.base, at)[0] * ratio[prop])
    nodes, parent, _k = tree(lay, over)
    by_off = {n.off: n for n in nodes}
    up = parent.get(p)
    while up is not None:      # nothing on the way clips the design
        u = by_off[up]
        if u.kind == 0x0F:
            v = struct.unpack_from("<I", lay.data, u.off + 0x4C)[0]
            struct.pack_into("<I", lay.data, u.off + 0x4C, v & ~0x100)
        up = parent.get(up)


def _hide(lay: Layout, over: Asset, node: Node, keep: set[int], backdrop: bool = False) -> None:
    """Every piece beside the way down to the carrier hidden (with its alpha keys), but those holding `keep`, and
    with `backdrop` (a card) the screen's own top-level pieces: its backdrop and shade stay."""
    nodes, parent, kids = tree(lay, over)
    path = set()
    up = node.off
    while up is not None:
        path.add(up)
        up = parent.get(up)
    root = nodes[0].off if nodes else None
    for off in sorted(path):
        if backdrop and off == root:
            continue
        for k in kids.get(off, []):
            if k.off in path or any(x.off in keep for x in _subtree(k, kids)):
                continue
            lay.fade(over, k, 0)


def find_overlay(d: dict) -> str:
    return d.get("replaces") or SCOREBUG


__all__ = ["build", "lang_bytes", "lang_rows", "carrier", "free_textures", "tokens", "rule_query", "check",
           "CompileError", "LayoutError", "Result", "find_overlay"]
