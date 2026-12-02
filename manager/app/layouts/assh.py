"""Reading and editing the game's screen layout files (the IFF0ASSH ".NSW" files behind scorebugs and tickers).

What such a file holds, in short:

* A 0x20-byte header: the tag, the file's own length at 0x0C, how many directory tables there are at 0x10 and where
  their 16-byte headers start at 0x18. Each table header gives a row count, an opaque type word and where its rows
  are; each row names one asset by a 32-bit name hash and points at that asset's chunk. Rows are kept in hash order.
* After the directory, one chunk per asset: the tag VOIDASS0, the asset's hash, its body length, then the body.
  Every offset inside a body is measured from the body's first byte, so a body can be copied anywhere unchanged.
* A body starts with 13 section offsets. Section 0 is a tree of drawable nodes (groups, images, text and so on),
  section 1 the animations: entries -> tracks (one per animated node) -> channels (one per property) -> keys, and a
  key holds the property's absolute value at its frame.

The editor works on a mutable copy (`data`) and keeps a reference copy (`base`) of the file as opened, so moving a
piece always recomputes its animation keys from the original values instead of piling shifts on top of each other.

This module was written from a written description of the file format only; it contains no third-party code.
"""
from __future__ import annotations

import math
import re
import struct
from dataclasses import dataclass, field

MAGIC = b"IFF0ASSH"
CHUNK = b"VOIDASS0"
NO_NAME = 0x80000000

# Animated property numbers.
P_X, P_Y, P_W, P_H, P_ALPHA = 0, 1, 7, 8, 11

_HEADER_LEN = 0x20
_DIR_ENTRY = 16          # a table header and a table row are both 16 bytes
_CHUNK_HEAD = 16
_SECTION_TABLE = 0x68    # 13 u64 section offsets
_NODE_HEAD = 0x2C
_MIN_NODE = 0x40
_MAX_DEPTH = 64
_MAX_ANIMATIONS = 4096
_MAX_WORK = 8_000_000    # animation tracks and channels read plus keys written by one layout's edits (the game's
                         # busiest layouts need about 2.5 million)
_COORD_LIMIT = 20000.0
_FULL_SCREEN = (1920.0, 1080.0)

# How long a node is, by kind: an int is a fixed length; a (offset, fmt) pair names the field holding the length.
_U32, _U16 = "<I", "<H"
_NODE_LENGTH: dict[int, int | tuple[int, str]] = {
    0x01: 0x58, 0x04: 0x90, 0x06: 0x50, 0x0D: 0x40, 0x12: 0x40, 0x18: 0x50,
    0x1B: 0x78, 0x22: 0x80, 0x23: 0x88, 0x25: 0x98,
    0x0E: (0x30, _U32), 0x07: (0x30, _U32), 0x09: (0x30, _U32), 0x10: (0x30, _U32), 0x13: (0x30, _U32),
    0x15: (0x30, _U32), 0x1D: (0x30, _U32), 0x1F: (0x30, _U32), 0x20: (0x30, _U32), 0x21: (0x30, _U32),
    0x24: (0x30, _U32),
    0x1A: (0x38, _U32),
    0x02: (0x48, _U32), 0x03: (0x48, _U32), 0x05: (0x48, _U32), 0x0C: (0x48, _U32), 0x0F: (0x48, _U32),
    0x14: (0x48, _U32), 0x17: (0x48, _U32),
    0x19: (0x48, _U16),
    0x08: (0x50, _U32),
    0x1E: (0x50, _U16),
    0x11: (0x58, _U32), 0x26: (0x58, _U32),
    0x1C: (0x6C, _U32),
    0x0A: (0x78, _U32), 0x0B: (0x78, _U32),
    0x16: (0xA0, _U32),
}

# Containers: where their first child starts, either a fixed offset (int) or the u32 field at that offset (str key).
_FIRST_CHILD: dict[int, tuple[str, int]] = {}
for _k in (0x02, 0x03, 0x05, 0x0F, 0x10, 0x13, 0x14, 0x17, 0x1D, 0x1F, 0x20, 0x21, 0x24):
    _FIRST_CHILD[_k] = ("field", 0x38)
_FIRST_CHILD[0x0C] = ("field", 0x30)
_FIRST_CHILD[0x1C] = ("field", 0x48)
_FIRST_CHILD[0x11] = ("fixed", 0x68)
_FIRST_CHILD[0x26] = ("fixed", 0x68)
del _k

_WORD_RUN = re.compile(rb"[A-Za-z][A-Za-z0-9_]{3,}")


class LayoutError(ValueError):
    """A layout file that can't be read, or an edit that doesn't fit it; the message is a sentence for the user."""


def _too_much() -> LayoutError:
    return LayoutError("This screen layout has more animation than the manager can handle.")


def name_hash(name: str) -> int:
    """The 32-bit identifier the game uses for asset, texture and animation names (case-insensitive)."""
    h = 0
    for byte in name.lower().encode("latin-1", errors="replace"):
        value = byte | 0xFFFFFF00 if byte & 0x80 else byte
        h = ((h << 8) | (h >> 24)) & 0xFFFFFFFF
        h ^= value
    return h | NO_NAME


@dataclass
class Asset:
    off: int            # file offset of the VOIDASS0 chunk
    hash: int
    size: int           # body length
    seen: str = ""
    alias: str = ""     # the name read before (Layout.aliases), when it differs from `seen`

    @property
    def body(self) -> int:
        return self.off + _CHUNK_HEAD


@dataclass
class Node:
    off: int
    kind: int
    x: float
    y: float
    w: float
    h: float
    size: int
    depth: int
    problem: bool = False


@dataclass
class _Table:
    header_at: int      # file offset of this table's 16-byte header
    rows_at: int
    rows: list[tuple[int, int]] = field(default_factory=list)   # (hash, chunk offset) in stored order


def _u32(buf, at: int) -> int:
    return struct.unpack_from("<I", buf, at)[0]


def _u64(buf, at: int) -> int:
    return struct.unpack_from("<Q", buf, at)[0]


def _read_directory(buf) -> list[_Table]:
    """The directory tables of a whole file, checked against the file's length."""
    n = len(buf)
    if n < _HEADER_LEN or bytes(buf[:8]) != MAGIC:
        raise LayoutError("This is not one of the game's screen layout files.")
    damaged = LayoutError("This screen layout file's directory is damaged.")
    count, first = _u32(buf, 0x10), _u32(buf, 0x18)
    if _u32(buf, 0x0C) != n or not 1 <= count <= 16 or first + _DIR_ENTRY * count > n:
        raise damaged
    tables = []
    for t in range(count):
        at = first + _DIR_ENTRY * t
        rows, _type, rows_at = struct.unpack_from("<IIQ", buf, at)
        if rows_at + _DIR_ENTRY * rows > n:
            raise damaged
        table = _Table(at, rows_at)
        for r in range(rows):
            h, _zero, chunk = struct.unpack_from("<IIQ", buf, rows_at + _DIR_ENTRY * r)
            if chunk + _CHUNK_HEAD > n or bytes(buf[chunk:chunk + 8]) != CHUNK:
                raise damaged
            if chunk + _CHUNK_HEAD + _u32(buf, chunk + 12) > n:
                raise damaged
            table.rows.append((h, chunk))
        tables.append(table)
    return tables


_TEXT_SECTION = 12   # the last section offset: the asset's text (its strings), its name among them


def _old_name(body: bytes) -> str:
    """The first name-like word anywhere in the body: how assets were named before the text section was read (and
    how Mod the Show Manager names them), kept as a second name (Layout.aliases)."""
    for match in _WORD_RUN.finditer(body):
        word = match.group().decode("ascii")
        if len(word) <= 40 and word[0].isupper() and not word.isupper():
            return word
    return ""


def _seen_name(body: bytes) -> str:
    """The first word in an asset's text (section 12) that looks like a mixed-case name (how MTSM recipes refer to
    it); "" for an asset without text. Only the text section is read: the nodes and keys before it are numbers,
    which an edit can turn into bytes that read as letters (a scaled scorebug once read as "AbUSB")."""
    if len(body) < _SECTION_TABLE:
        return ""
    start = _u64(body, 8 * _TEXT_SECTION)
    if not 0 < start < len(body):
        return ""
    for match in _WORD_RUN.finditer(body, start):
        word = match.group().decode("ascii")
        if len(word) <= 40 and word[0].isupper() and not word.isupper():
            return word
    return ""


class TooBig(LayoutError):
    """A resize would put a piece where the reader no longer finds it (_COORD_LIMIT)."""


class TooManyCopies(LayoutError):
    """A resize would copy more shared pieces into one file than MAX_SCALED_COPIES."""


MAX_SCALED_COPIES = 128   # copies resize_overlay may make in one file (a theme's scorebug needs about 50-60)


class _TreeWalker:
    """Lists the nodes of one asset's tree depth-first, using an explicit stack of child regions."""

    def __init__(self, buf):
        self.buf = buf

    def plausible(self, p: int, end: int) -> bool:
        buf = self.buf
        if p < 0 or p + _NODE_HEAD > end or p + _NODE_HEAD > len(buf):
            return False
        for v in struct.unpack_from("<5f", buf, p + 4):
            if not math.isfinite(v) or abs(v) >= _COORD_LIMIT:
                return False
        if buf[p + 0x29] > 1 or (buf[p + 0x26] & 0x3F) not in _NODE_LENGTH:
            return False
        sx, sy = struct.unpack_from("<HH", buf, p + 0x22)
        return 1 <= sx <= 0x800 and 1 <= sy <= 0x800

    def _field(self, at: int, fmt: str, limit: int) -> int:
        width = struct.calcsize(fmt)
        if at + width > min(limit, len(self.buf)):
            return 0
        return struct.unpack_from(fmt, self.buf, at)[0]

    def _length(self, p: int, kind: int, end: int) -> tuple[int, bool]:
        """(node length, damaged?) for a node at p inside a region ending at `end`."""
        rule = _NODE_LENGTH[kind]
        length = rule if isinstance(rule, int) else self._field(p + rule[0], rule[1], end)
        if length >= _MIN_NODE and p + length <= end:
            return length, False
        q = p + 0x50
        while q < end and not self.plausible(q, end):
            q += 4
        return (q - p if q < end else end - p), True

    def _children(self, p: int, kind: int, length: int) -> tuple[int, int] | None:
        """Where a container's children begin and end, or None."""
        how, at = _FIRST_CHILD[kind]
        start = at if how == "fixed" else self._field(p + at, _U32, p + length)
        if start < _NODE_HEAD or start >= length:
            return None
        end = p + length
        first = p + start
        if not self.plausible(first, end) and end - first >= 16:
            alt = self._field(first + 8, _U32, end)
            if start < alt < length and self.plausible(p + alt, end):
                first = p + alt
        return first, end

    def _make(self, p: int, end: int, depth: int, out: list[Node]) -> tuple[Node, tuple[int, int] | None]:
        kind = self.buf[p + 0x26] & 0x3F
        length, damaged = self._length(p, kind, end)
        x, y, _z, w, h = struct.unpack_from("<5f", self.buf, p + 4)
        node = Node(p, kind, x, y, w, h, length, depth, damaged)
        out.append(node)
        kids = None
        if kind in _FIRST_CHILD and depth < _MAX_DEPTH:
            kids = self._children(p, kind, length)
        return node, kids

    def walk(self, start: int, end: int) -> list[Node]:
        out: list[Node] = []
        if not self.plausible(start, end):
            return out
        _root, kids = self._make(start, end, 0, out)
        # Each stack entry is a child region being scanned: [next position, region end, depth of its children].
        stack = [[kids[0], kids[1], 1]] if kids else []
        while stack:
            cursor = stack[-1]
            pos, region_end, depth = cursor
            while pos < region_end and not self.plausible(pos, region_end):
                pos += 4
            if pos >= region_end:
                stack.pop()
                continue
            node, kids = self._make(pos, region_end, depth, out)
            cursor[0] = pos + node.size
            if kids:
                stack.append([kids[0], kids[1], depth + 1])
        return out


def _animation_index(buf, body: int, size: int,
                     limit: int = _MAX_WORK) -> tuple[dict[int, list[tuple[int, int, int]]], int]:
    """Every animation channel in one body, by the animated node's file offset: (property, first key offset, keys);
    and how many tracks and channels that took. LayoutError when it would take more than `limit`."""
    found: dict[int, list[tuple[int, int, int]]] = {}
    if size < _SECTION_TABLE:
        return found, 0
    s1 = _u64(buf, body + 8)
    if s1 == 0 or s1 + 16 > size:
        return found, 0
    first_tracks = _u64(buf, body + s1)
    entries = (first_tracks - s1) // 16 if s1 < first_tracks <= size else 0
    work = 0
    for e in range(min(entries, _MAX_ANIMATIONS)):
        tracks_at, track_count, _frames = struct.unpack_from("<QHH", buf, body + s1 + 16 * e)
        if tracks_at == 0 or tracks_at + 24 * track_count > size:
            continue
        work += track_count
        if work > limit:
            raise _too_much()
        for t in range(track_count):
            chans_at, node_at, _ffff, _last, chan_count = struct.unpack_from("<QQHHH", buf, body + tracks_at + 24 * t)
            work += chan_count
            if work > limit:
                raise _too_much()
            for c in range(chan_count):
                at = chans_at + 16 * c
                if at + 16 > size:
                    break
                keys_at, _last, key_count, prop = struct.unpack_from("<QHBB", buf, body + at)
                if keys_at + 8 * key_count > size:
                    continue
                found.setdefault(body + node_at, []).append((prop, body + keys_at, key_count))
    return found, work


class Layout:
    """One screen layout file opened for reading and editing."""

    def __init__(self, data: bytes, aliases: dict[int, str] | None = None):
        """aliases: {asset hash: its old name} carried from the layout this one was made from (the game's own file);
        without it they are read from `data` (the old naming rule, _old_name), which an edit may have changed."""
        tables = _read_directory(data)   # raises before anything is kept
        self.data = bytearray(data)
        self.base = bytearray(data)
        self.work = 0   # animation work spent so far (_MAX_WORK); a caller may carry it over to a new Layout
        self.copies: list[tuple[int, str]] = []   # (source hash, name) of each clone() made, in order
        self._aliases = dict(aliases) if aliases is not None else None
        self._index(tables)
        if self._aliases is None:
            # an old name that is some asset's real name is dropped: the real name wins (GAME.NSW's Gameplay_Wheel is
            # one asset's name and another's old one), so no old name leads anywhere the old reader didn't
            real = {a.seen.lower() for a in self.assets if a.seen}
            self._aliases = {}
            for a in self.assets:
                old = _old_name(bytes(self.data[a.body:a.body + a.size]))
                if old and old != a.seen and old.lower() not in real:
                    self._aliases[a.hash] = old
            self._index(tables)

    @property
    def aliases(self) -> dict[int, str]:
        """{asset hash: its old name} for the assets whose old name differs from their name (pass to a Layout made
        from this one's bytes so old names keep finding them)."""
        return dict(self._aliases or {})

    # ---- directory ------------------------------------------------------------------------------------------------

    def _index(self, tables: list[_Table] | None = None) -> None:
        tables = tables if tables is not None else _read_directory(self.data)
        self._tables = tables
        self._animations: dict[int, dict[int, list[tuple[int, int, int]]]] = {}   # asset body -> channels
        by_off: dict[int, int] = {}
        for table in tables:
            for h, chunk in table.rows:
                by_off[chunk] = h
        self.assets = []
        for chunk in sorted(by_off):
            size = _u32(self.data, chunk + 12)
            body = chunk + _CHUNK_HEAD
            self.assets.append(Asset(chunk, by_off[chunk], size, _seen_name(bytes(self.data[body:body + size])),
                                     (self._aliases or {}).get(by_off[chunk], "")))
        self.by_hash = {a.hash: a for a in self.assets}

    def bytes(self) -> bytes:
        return bytes(self.data)

    def find(self, name: str) -> Asset | None:
        wanted = name.lower()
        for asset in self.assets:
            if asset.seen and asset.seen.lower() == wanted:
                return asset
        for asset in self.assets:            # then the old name (recipes and saves made with it keep working)
            if asset.alias and asset.alias.lower() == wanted:
                return asset
        return self.by_hash.get(name_hash(name))

    # ---- reading --------------------------------------------------------------------------------------------------

    def nodes(self, asset: Asset) -> list[Node]:
        body, size = asset.body, asset.size
        if size < _SECTION_TABLE:
            return []
        s0, s1 = _u64(self.data, body), _u64(self.data, body + 8)
        if s0 == 0:
            return []
        start = body + s0
        end = body + s1 if s1 else body + size
        if start + _NODE_HEAD > end or end > body + size:
            return []
        return _TreeWalker(self.data).walk(start, end)

    def frame(self, asset: Asset) -> Node | None:
        for node in self.nodes(asset)[1:]:
            if node.w > 0 and node.h > 0 and (node.w, node.h) != _FULL_SCREEN:
                return node
        return None

    def channels(self, asset: Asset) -> dict[int, list[tuple[int, int, int]]]:
        found = self._animations.get(asset.body)
        if found is None:
            found, spent = _animation_index(self.data, asset.body, asset.size, _MAX_WORK - self.work)
            self._spend(spent)
            self._animations[asset.body] = found
        return found

    def _spend(self, work: int) -> None:
        self.work += work
        if self.work > _MAX_WORK:
            raise _too_much()

    # ---- pieces, queries, actions and keys (the SCOREBOARDS sandbox) ---------------------------------------------

    def detail(self, asset: Asset, node: Node) -> dict:
        """What a node draws: colour (R, G, B, A), scale, flags, and by kind its texture hash (None: a plain box),
        mask, slot query, text fields, switch query and looks (file offsets of the looks' nodes, None for an empty
        look), instance asset and argument queries, group colour query and clipping. Query values are offsets in
        the asset body (0: none), for tokens()."""
        d, p, end = self.data, node.off, node.off + node.size
        body_end = asset.body + asset.size

        def u(fmt, at, default=0):
            if at < p or at + struct.calcsize(fmt) > min(end, body_end):
                return default
            return struct.unpack_from(fmt, d, at)[0]
        out = {"colour": tuple(d[p:p + 4]), "scale": (u("<H", p + 0x22) / 128.0, u("<H", p + 0x24) / 128.0),
               "flip": d[p + 0x26] >> 6, "flags": d[p + 0x27]}
        k = node.kind
        if k in (0x18, 0x01, 0x19, 0x04):
            if k == 0x18 and u("<B", p + 0x4A) == 1:
                out["texture"], out["slot"] = None, u("<Q", p + 0x30)
            else:
                t = u("<I", p + 0x30)
                out["texture"] = None if t in (0, NO_NAME) else t
                out["slot"] = 0
            m = u("<I", p + 0x38) if k == 0x18 else 0
            out["mask"] = None if m in (0, NO_NAME) else m
        elif k == 0x22:
            base, drawn = u("<H", p + 0x58), u("<H", p + 0x60)
            word = u("<I", p + 0x70)
            out.update(outline=tuple(d[p + 0x40:p + 0x44]), lang=u("<I", p + 0x4C), size=(drawn or base) / 16.0,
                       font=word & 0x3F, align=(word >> 18) & 3)
        elif k == 0x1C:
            count = min(u("<H", p + 0x70), 64)   # u16; the u16 after it is another field
            looks = []
            for i in range(count):
                rel = u("<Q", p + 0x78 + 8 * i)
                looks.append(p + rel if 0 < rel < node.size else None)
            out.update(query=u("<Q", p + 0x30), looks=looks)
        elif k == 0x1E:
            count = min(u("<H", p + 0x52), 16)
            out.update(asset=u("<I", p + 0x30), args=[u("<Q", p + 0x58 + 8 * i) for i in range(count)])
        elif k == 0x0F:
            out.update(query=u("<Q", p + 0x40), clip=bool(u("<I", p + 0x4C) & 0x100))
        return out

    def tokens(self, asset: Asset, at: int, limit: int = 256) -> list[int]:
        """The token list of the query record at body offset `at` (u32 tokens, last word first); [] when there is
        none or it doesn't fit the body."""
        if at <= 0 or at + 16 > asset.size:
            return []
        off, count = struct.unpack_from("<QQ", self.data, asset.body + at)
        count &= 0xFFFF
        if not 0 < count <= limit or off + 4 * count > asset.size:
            return []
        return list(struct.unpack_from(f"<{count}I", self.data, asset.body + off))

    def _section(self, asset: Asset, i: int) -> int:
        return _u64(self.data, asset.body + 8 * i) if asset.size >= _SECTION_TABLE else 0

    def animation_count(self, asset: Asset) -> int:
        s1 = self._section(asset, 1)
        if s1 == 0 or s1 + 16 > asset.size:
            return 0
        first = _u64(self.data, asset.body + s1)
        return min((first - s1) // 16, _MAX_ANIMATIONS) if s1 < first <= asset.size else 0

    def actions(self, asset: Asset) -> dict[int, list[int]]:
        """{action name hash: [animation entries it plays]} from section 8 (the game starts them by name)."""
        s8, s1 = self._section(asset, 8), self._section(asset, 1)
        count = self.animation_count(asset)
        entries = {s1 + 16 * i: i for i in range(count)}
        found: dict[int, list[int]] = {}
        if s8 == 0:
            return found
        body, size, d = asset.body, asset.size, self.data
        for row in range(512):
            at = s8 + 24 * row
            if at + 24 > size:
                break
            block, name = struct.unpack_from("<QI", d, body + at)
            if not name & NO_NAME or not 0 < block < size - 16:
                break
            if struct.unpack_from("<H", d, body + block)[0] == 0x3E:   # a call: the block is where it points
                block = _u64(d, body + block + 8)
                if not 0 < block < size - 16:
                    found.setdefault(name, [])
                    continue
            length = min(_u64(d, body + block + 8) & 0xFFFFFFFF, 4096, size - block)
            plays = []
            for rec in range(block + 16, block + length - 15, 16):
                op = d[body + rec]
                target = _u64(d, body + rec + 8)
                if op == 0x2A and target in entries and entries[target] not in plays:
                    plays.append(entries[target])
            found.setdefault(name, plays)
        return found

    def animation(self, asset: Asset, index: int) -> dict | None:
        """Animation entry `index`: {"frames", "tracks": [(node file offset, property, [(frame, value)...])...]};
        alpha keys are 0..255. None when there is no such entry."""
        if not 0 <= index < self.animation_count(asset):
            return None
        d, body, size = self.data, asset.body, asset.size
        s1 = self._section(asset, 1)
        tracks_at, count, frames = struct.unpack_from("<QHH", d, body + s1 + 16 * index)
        tracks = []
        if tracks_at == 0 or tracks_at + 24 * count > size:
            return {"frames": frames, "tracks": tracks}
        self._spend(count)
        for t in range(count):
            chans_at, node_at, _ff, _last, chan_count = struct.unpack_from("<QQHHH", d, body + tracks_at + 24 * t)
            self._spend(chan_count)
            for c in range(chan_count):
                at = chans_at + 16 * c
                if at + 16 > size:
                    break
                keys_at, _l, key_count, prop = struct.unpack_from("<QHBB", d, body + at)
                if keys_at + 8 * key_count > size:
                    continue
                self._spend(key_count)
                keys = []
                for k in range(key_count):
                    kat = body + keys_at + 8 * k
                    frame = struct.unpack_from("<H", d, kat)[0]
                    value = float(d[kat + 2]) if prop == P_ALPHA else struct.unpack_from("<f", d, kat + 4)[0]
                    keys.append((frame, value))
                tracks.append((body + node_at, prop, keys))
        return {"frames": frames, "tracks": tracks}

    # ---- edits ----------------------------------------------------------------------------------------------------

    def move(self, asset: Asset, node: Node, x: float | None, y: float | None) -> None:
        current_x, current_y = struct.unpack_from("<ff", self.data, node.off + 4)
        new = {P_X: current_x if x is None else float(x), P_Y: current_y if y is None else float(y)}
        rest = dict(zip((P_X, P_Y), struct.unpack_from("<ff", self.base, node.off + 4)))
        struct.pack_into("<ff", self.data, node.off + 4, new[P_X], new[P_Y])
        node.x, node.y = struct.unpack_from("<ff", self.data, node.off + 4)
        for prop, keys_at, count in self.channels(asset).get(node.off, []):
            if prop not in new:
                continue
            self._spend(count)
            shift = new[prop] - rest[prop]
            for i in range(count):
                at = keys_at + 8 * i + 4
                struct.pack_into("<f", self.data, at, struct.unpack_from("<f", self.base, at)[0] + shift)

    def shift(self, asset: Asset, node: Node, dx: float, dy: float) -> None:
        """Moves a piece by (dx, dy) from where it is now, its x/y animation keys with it (from the base)."""
        x, y = struct.unpack_from("<ff", self.data, node.off + 4)
        self.move(asset, node, x + dx if dx else None, y + dy if dy else None)

    def resize(self, asset: Asset, node: Node, factor: float) -> None:
        """Width and height times `factor`, and the width/height keys of its animations in the same proportion to
        the base."""
        w, h = struct.unpack_from("<ff", self.data, node.off + 0x10)
        bw, bh = struct.unpack_from("<ff", self.base, node.off + 0x10)
        nw, nh = w * factor, h * factor
        struct.pack_into("<ff", self.data, node.off + 0x10, nw, nh)
        node.w, node.h = nw, nh
        ratio = {P_W: nw / bw if bw else factor, P_H: nh / bh if bh else factor}
        for prop, keys_at, count in self.channels(asset).get(node.off, []):
            if prop not in ratio:
                continue
            self._spend(count)
            for i in range(count):
                at = keys_at + 8 * i + 4
                struct.pack_into("<f", self.data, at, struct.unpack_from("<f", self.base, at)[0] * ratio[prop])

    def tint(self, node: Node, rgb) -> None:
        self.data[node.off:node.off + 3] = bytes(rgb)

    def alpha(self, node: Node, a: int) -> None:
        self.data[node.off + 3] = max(0, min(255, int(a)))

    def fade(self, asset: Asset, node: Node, a: int) -> None:
        """The piece's alpha set to `a`, and its alpha animation keys rescaled from the base by the same factor
        (new / base alpha; 0 when hidden), so a piece that fades in stays as faded or hidden as it was set."""
        a = max(0, min(255, int(a)))
        self.alpha(node, a)
        base = self.base[node.off + 3]
        factor = a / base if base else (0.0 if a == 0 else None)
        if factor is None:
            return
        for prop, keys_at, count in self.channels(asset).get(node.off, []):
            if prop != P_ALPHA:
                continue
            self._spend(count)
            for i in range(count):
                at = keys_at + 8 * i + 2
                self.data[at] = max(0, min(255, round(self.base[at] * factor)))

    def texture(self, node: Node, h: int) -> None:
        """An image or sprite draws texture `h` (a name hash) instead."""
        if node.kind in (0x18, 0x01) and not (node.kind == 0x18 and self.data[node.off + 0x4A] == 1):
            struct.pack_into("<I", self.data, node.off + 0x30, h)

    def text_style(self, node: Node, size: float | None = None, font: int | None = None, align: int | None = None,
                   outline=None) -> None:
        """A text box's drawn size (px), font number, alignment (0 left, 1 centre, 2 right) and outline (R, G, B, A)."""
        if node.kind != 0x22:
            return
        p = node.off
        if size is not None:   # only the size the game draws with: +0x60 when set, else the base at +0x58
            v = max(16, min(0xFFFF, round(size * 16)))
            at = p + 0x60 if struct.unpack_from("<H", self.data, p + 0x60)[0] else p + 0x58
            struct.pack_into("<H", self.data, at, v)
        word = struct.unpack_from("<I", self.data, p + 0x70)[0]
        if font is not None:
            word = (word & ~0x3F) | (font & 0x3F)
        if align is not None:
            word = (word & ~(3 << 18)) | ((align & 3) << 18)
        struct.pack_into("<I", self.data, p + 0x70, word)
        if outline is not None:
            self.data[p + 0x40:p + 0x44] = bytes(outline)

    def scale(self, node: Node, s: float) -> None:
        v = min(1024, max(16, round(128 * s)))
        struct.pack_into("<HH", self.data, node.off + 0x22, v, v)

    def _subtree(self, asset: Asset, node: Node) -> list[Node]:
        """The node and everything under it, in tree order."""
        nodes = self.nodes(asset)
        at = next(i for i, n in enumerate(nodes) if n.off == node.off)
        out = [nodes[at]]
        for n in nodes[at + 1:]:
            if n.depth <= node.depth:
                break
            out.append(n)
        return out

    def resize_overlay(self, asset: Asset, node: Node, s: float) -> None:
        """The overlay at `node` drawn `s` times its size, its place kept. The game ignores a group's own scale
        (+0x22: a scorebug frame scaled there kept its size on two themes in test games), so the sizes themselves
        change: the node's width and height (and their keys), and for every piece under it its place, size, x / y /
        width / height keys and text size. An instance (0x1E) is pointed at a scaled copy of the asset it shows
        (named after that asset's hash and the factor, made once), so other overlays showing the asset keep its
        size. Done on `data`; the asset and node objects passed in are stale afterwards (copies grow the file)."""
        if s == 1:
            return
        tag = f"{s:.6g}".replace(".", "p")
        # 1. a copy for every asset an instance under the node shows, nested ones too, made before anything moves
        names: dict[int, str] = {}
        todo = self._instances(self._subtree(asset, node))
        while todo:
            h = todo.pop()
            if h in names or h not in self.by_hash:
                continue
            names[h] = f"scaled_{h:08x}_{tag}"
            todo += self._instances(self.nodes(self.by_hash[h]))
        fresh_names = [n for n in names.values() if name_hash(n) not in self.by_hash]
        if len(self.copies) + len(fresh_names) > MAX_SCALED_COPIES:
            raise TooManyCopies("A resize would copy too many shared pieces.")
        # nothing is written when any place or size would end up past what the reader takes (TooBig)
        reach = [self._subtree(asset, node)] + [self.nodes(self.by_hash[h]) for h in names]
        for group in reach:
            for n in group:
                values = struct.unpack_from("<5f", self.data, n.off + 4)
                if n.off == node.off:                 # the overlay's own place is kept
                    values = values[3:]
                if any(abs(v * s) >= _COORD_LIMIT for v in values):
                    raise TooBig("A piece would end up past the layout's limits.")
        top = asset.hash
        index = next(i for i, n in enumerate(self.nodes(asset)) if n.off == node.off)
        made = {h: name_hash(name) for h, name in names.items()}
        fresh = []
        for h, name in sorted(names.items()):
            if made[h] not in self.by_hash:
                self.clone(h, name)
                fresh.append(made[h])
        for copy in fresh:
            a = self.by_hash[copy]
            self._scale_nodes(a, self.nodes(a), s, None, made)
        # 2. the overlay itself
        asset = self.by_hash[top]
        nodes = self.nodes(asset)
        self._scale_nodes(asset, self._subtree(asset, nodes[index]), s, nodes[index].off, made)

    def _instances(self, nodes: list[Node]) -> list[int]:
        return [_u32(self.data, n.off + 0x30) for n in nodes if n.kind == 0x1E]

    def _scale_nodes(self, asset: Asset, nodes: list[Node], s: float, keep_place: int | None,
                     made: dict[int, int]) -> None:
        """Each node's place (not the node at `keep_place`), size and text size times s, with their keys; instances
        pointed at their scaled copies."""
        channels = self.channels(asset)
        for n in nodes:
            fixed = n.off == keep_place
            x, y, _z, w, h = struct.unpack_from("<5f", self.data, n.off + 4)
            if not fixed:
                struct.pack_into("<ff", self.data, n.off + 4, x * s, y * s)
            struct.pack_into("<ff", self.data, n.off + 0x10, w * s, h * s)
            if n.kind == 0x22:
                for at in (n.off + 0x58, n.off + 0x60):
                    v = struct.unpack_from("<H", self.data, at)[0]
                    if v:
                        struct.pack_into("<H", self.data, at, max(16, min(0xFFFF, round(v * s))))
            if n.kind == 0x1E and _u32(self.data, n.off + 0x30) in made:
                struct.pack_into("<I", self.data, n.off + 0x30, made[_u32(self.data, n.off + 0x30)])
            for prop, keys_at, count in channels.get(n.off, []):
                if prop not in ((P_W, P_H) if fixed else (P_X, P_Y, P_W, P_H)):
                    continue
                self._spend(count)
                for i in range(count):
                    at = keys_at + 8 * i + 4
                    struct.pack_into("<f", self.data, at, struct.unpack_from("<f", self.data, at)[0] * s)

    def clone(self, src_hash: int, name: str) -> Asset:
        h = name_hash(name)
        if h in self.by_hash:
            raise LayoutError(f"The layout already has something called {name}.")
        src = self.by_hash.get(src_hash)
        if src is None:
            raise LayoutError(f"The layout has no asset {src_hash & 0xFFFFFFFF:08x} to copy.")
        owner = max(i for i, t in enumerate(self._tables) if any(c == src.off for _h, c in t.rows))
        slot = sum(1 for row_hash, _c in self._tables[owner].rows if row_hash < h)
        self.data = _add_asset(self.data, self._tables, owner, slot, h, src)
        self.base = _add_asset(self.base, self._tables, owner, slot, h, src)
        self._index()
        self.copies.append((src_hash, name))
        return self.by_hash[h]

    def append_asset(self, name: str, body: bytes, beside: Asset) -> Asset:
        """A new asset `name` with this body, its row in the directory table that holds `beside` (the table of the
        assets other overlays show as copies), its chunk at the end of the file."""
        h = name_hash(name)
        if h in self.by_hash:
            raise LayoutError(f"The layout already has something called {name}.")
        owner = max(i for i, t in enumerate(self._tables) if any(c == beside.off for _h, c in t.rows))
        slot = sum(1 for row_hash, _c in self._tables[owner].rows if row_hash < h)
        chunk = CHUNK + struct.pack("<II", h, len(body)) + bytes(body)
        self.data = _add_chunk(self.data, self._tables, owner, slot, h, chunk)
        self.base = _add_chunk(self.base, self._tables, owner, slot, h, chunk)
        self._index()
        return self.by_hash[h]

    def apply_runs(self, runs) -> None:
        decoded = []
        for off, text in runs:
            try:
                chunk = bytes.fromhex(text)
            except (TypeError, ValueError):
                raise LayoutError("A style's bytes go past the end of the layout.") from None
            if off < 0 or off + len(chunk) > len(self.data):
                raise LayoutError("A style's bytes go past the end of the layout.")
            decoded.append((off, chunk))
        for off, chunk in decoded:
            self.data[off:off + len(chunk)] = chunk
        self._animations.clear()   # the bytes the channels were read from may have changed


def _add_asset(buf: bytearray, tables: list[_Table], owner: int, slot: int, h: int, src: Asset) -> bytearray:
    """A new file: a row for hash h inserted at `slot` of table `owner`, and a copy of src's chunk appended."""
    chunk = bytearray(buf[src.off:src.off + _CHUNK_HEAD + src.size])
    struct.pack_into("<I", chunk, 8, h)
    return _add_chunk(buf, tables, owner, slot, h, chunk)


def _add_chunk(buf: bytearray, tables: list[_Table], owner: int, slot: int, h: int, chunk: bytes) -> bytearray:
    """A new file: a row for hash h inserted at `slot` of table `owner`, and `chunk` (a whole VOIDASS0 chunk)
    appended."""
    old_len = len(buf)
    # Every chunk moves down by the inserted row, so every existing row's pointer grows by 16 first.
    patched = bytearray(buf)
    for table in tables:
        for r in range(len(table.rows)):
            at = table.rows_at + _DIR_ENTRY * r + 8
            struct.pack_into("<Q", patched, at, _u64(patched, at) + _DIR_ENTRY)
    for i, table in enumerate(tables):
        if i == owner:
            struct.pack_into("<I", patched, table.header_at, len(table.rows) + 1)
        elif i > owner:
            struct.pack_into("<Q", patched, table.header_at + 8, table.rows_at + _DIR_ENTRY)
    insert_at = tables[owner].rows_at + _DIR_ENTRY * slot
    row = struct.pack("<IIQ", h, 0, old_len + _DIR_ENTRY)
    out = patched[:insert_at] + row + patched[insert_at:] + chunk
    struct.pack_into("<I", out, 0x0C, len(out))
    return out
