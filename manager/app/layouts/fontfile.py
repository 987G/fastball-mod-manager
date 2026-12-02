"""Font files (.ttf, .otf): the letters' outlines and metrics, read with the standard library.

An sfnt file (OpenType spec) is a table directory: TrueType fonts keep outlines in `glyf` (quadratic curves; points
on and off the curve, an implied on-curve point between two off ones; composite glyphs made of other glyphs moved and
scaled), OpenType-CFF fonts in `CFF ` (Type 2 charstrings: cubic curves, subroutines, hints skipped). Both give a
glyph's advance in `hmtx` and map characters to glyphs in `cmap` (formats 4, 6 and 12 read). `head` has the units per
em, the H's top gives the cap height (else `OS/2`'s) and `name` the family.

Outlines come out as closed polylines in font units (y up), curves cut into short straight pieces (FLAT units long at
most), which is what app/tex/sdf.py draws. Collections (.ttc), WOFF and anything else are refused with one sentence.

Written from the OpenType specification and Adobe's Type 2 charstring format; no third-party code.
"""
from __future__ import annotations

import bisect
import math
import struct
from dataclasses import dataclass, field


class FontError(ValueError):
    """A font file the manager can't use: one plain sentence."""


BAD = "This file is not a font the manager can read; pick a .ttf or .otf file."
MAX_POINTS = 20000          # points in one glyph (after composites and curves): more is "too detailed"
MAX_PARTS = 2000            # composite parts visited for one glyph
MAX_OPS = 200000            # charstring operators run for one glyph
MAX_STACK = 48              # Type 2's argument stack
MAX_GROUPS = 200000         # cmap format 12 groups
COMPLEX = "This font is too complicated for the manager to read."
DETAILED = "This font's letters are too detailed to draw into the game."
MAX_DEPTH = 8               # composite glyphs inside composite glyphs
MAX_CALLS = 10              # nested charstring subroutine calls (Type 2's own limit)
STEPS = 16                  # pieces a curve is cut into at most (fewer when it is nearly straight)


@dataclass
class Glyph:
    advance: float
    contours: list[list[tuple[float, float]]] = field(default_factory=list)   # closed polylines, font units

    def bbox(self) -> tuple[float, float, float, float] | None:
        pts = [p for c in self.contours for p in c]
        if not pts:
            return None
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return min(xs), min(ys), max(xs), max(ys)


def _u16(b, at):
    return struct.unpack_from(">H", b, at)[0]


def _i16(b, at):
    return struct.unpack_from(">h", b, at)[0]


def _u32(b, at):
    return struct.unpack_from(">I", b, at)[0]


class _TooComplex(Exception):
    pass


class _TooDetailed(Exception):
    pass


def _pieces(bend: float, tol: float) -> int:
    """How many straight pieces keep a curve within `tol` of itself (bend: its second difference)."""
    return max(1, min(STEPS, math.ceil(math.sqrt(bend / (4 * tol))) if bend > 0 else 1))


def _quad(p0, p1, p2, out, tol=2.0):
    n = _pieces(math.hypot(p0[0] - 2 * p1[0] + p2[0], p0[1] - 2 * p1[1] + p2[1]), tol)
    for i in range(1, n + 1):
        t = i / n
        a, b, c = (1 - t) ** 2, 2 * (1 - t) * t, t * t
        out.append((a * p0[0] + b * p1[0] + c * p2[0], a * p0[1] + b * p1[1] + c * p2[1]))


def _cubic(p0, p1, p2, p3, out, tol=2.0):
    bend = max(math.hypot(p0[0] - 2 * p1[0] + p2[0], p0[1] - 2 * p1[1] + p2[1]),
               math.hypot(p1[0] - 2 * p2[0] + p3[0], p1[1] - 2 * p2[1] + p3[1]))
    n = _pieces(1.5 * bend, tol)
    for i in range(1, n + 1):
        t = i / n
        a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3
        out.append((a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]))


def _tt_contour(pts: list[tuple[float, float, bool]], tol: float = 2.0) -> list[tuple[float, float]]:
    """One TrueType contour (points with on-curve flags) as a polyline."""
    if not pts:
        return []
    if not any(on for _x, _y, on in pts):   # all off: start between the first two
        x0, y0, _ = pts[0]
        x1, y1, _ = pts[1 % len(pts)]
        pts = [((x0 + x1) / 2, (y0 + y1) / 2, True)] + pts[1:] + [pts[0]]
    k = next(i for i, p in enumerate(pts) if p[2])
    pts = pts[k:] + pts[:k]
    start = (pts[0][0], pts[0][1])
    out = [start]
    ctrl = None
    for x, y, on in pts[1:] + [pts[0]]:
        if on:
            if ctrl is None:
                out.append((x, y))
            else:
                _quad(out[-1], ctrl, (x, y), out, tol)
                ctrl = None
        else:
            if ctrl is not None:
                mid = ((ctrl[0] + x) / 2, (ctrl[1] + y) / 2)
                _quad(out[-1], ctrl, mid, out, tol)
            ctrl = (x, y)
    if len(out) > 1 and out[-1] == out[0]:
        out.pop()
    return out


class Font:
    """One font opened for reading."""

    def __init__(self, data: bytes):
        self.data = bytes(data)
        tag = self.data[:4]
        if tag == b"ttcf":
            raise FontError("This is a font collection; pick one .ttf or .otf font file instead.")
        if tag in (b"wOFF", b"wOF2"):
            raise FontError("This is a web font (WOFF); pick a .ttf or .otf font file instead.")
        if tag not in (b"\x00\x01\x00\x00", b"true", b"OTTO"):
            raise FontError(BAD)
        try:
            n = _u16(self.data, 4)
            self.tables = {}
            for i in range(n):
                t, _sum, off, length = struct.unpack_from(">4sIII", self.data, 12 + 16 * i)
                if off + length > len(self.data):
                    raise FontError(BAD)
                self.tables[t] = (off, length)
            self._head()
            self._metrics()
            self._cmap()
            if b"glyf" in self.tables and b"loca" in self.tables:
                self._outlines = "glyf"
                self._loca()
            elif b"CFF " in self.tables:
                self._outlines = "cff"
                self._cff = _Cff(self.table(b"CFF "))
            elif b"CFF2" in self.tables:
                raise FontError("This font stores its letters in a form the manager can't read (a variable CFF2 "
                                "font); pick a static .otf or a .ttf.")
            else:
                raise FontError("This font stores its letters in a form the manager can't read; pick another "
                                ".ttf or .otf.")
            self._tol = self.units / 500
            self.family = self._family()
        except FontError:
            raise
        except (struct.error, IndexError, ValueError, KeyError, ZeroDivisionError, OverflowError, RecursionError):
            raise FontError(BAD) from None
        self._cache: dict[int, Glyph] = {}

    def table(self, tag: bytes) -> bytes:
        off, length = self.tables[tag]
        return self.data[off:off + length]

    # ---- tables ------------------------------------------------------------------------------------------------
    def _head(self):
        if b"head" not in self.tables:
            raise FontError(BAD)
        head = self.table(b"head")
        self.units = _u16(head, 18)
        if not 16 <= self.units <= 16384:
            raise FontError(BAD)
        self._long_loca = _i16(head, 50) == 1

    def _metrics(self):
        hhea, hmtx = self.table(b"hhea"), self.table(b"hmtx")
        self._n_hmetrics = _u16(hhea, 34)
        self._hmtx = hmtx
        self.num_glyphs = _u16(self.table(b"maxp"), 4)

    def advance(self, gid: int) -> int:
        k = min(gid, self._n_hmetrics - 1)
        return _u16(self._hmtx, 4 * k) if k >= 0 and 4 * k + 2 <= len(self._hmtx) else 0

    def _cmap(self):
        """Picks the character map (Unicode first, then a symbol font's) and reads its tables, not every code in it:
        a code is looked up when asked for (_lookup)."""
        cmap = self.table(b"cmap")
        subs = {}
        for i in range(_u16(cmap, 2)):
            pid, eid, off = struct.unpack_from(">HHI", cmap, 4 + 8 * i)
            subs[(pid, eid)] = off
        self._symbol = False
        for key in ((3, 10), (0, 6), (0, 4), (3, 1), (0, 3), (0, 2), (0, 1), (0, 0), (1, 0), (3, 0)):
            if key in subs and self._read_cmap(cmap, subs[key]):
                self._symbol = key == (3, 0)
                return
        raise FontError("This font has no list of its characters the manager can read.")

    def _read_cmap(self, cmap: bytes, off: int) -> bool:
        """Keeps what _lookup needs of one subtable; False when it is a format not read or maps nothing."""
        fmt = _u16(cmap, off)
        if fmt == 4:
            segs = _u16(cmap, off + 6) // 2
            ends, starts = off + 14, off + 16 + 2 * segs
            self._f4 = (list(struct.unpack_from(f">{segs}H", cmap, ends)),
                        list(struct.unpack_from(f">{segs}H", cmap, starts)),
                        list(struct.unpack_from(f">{segs}H", cmap, starts + 2 * segs)),
                        list(struct.unpack_from(f">{segs}H", cmap, starts + 4 * segs)), starts + 4 * segs, cmap)
            self._kind = 4
            return any(e != 0xFFFF for e in self._f4[0])
        if fmt == 12:
            n = _u32(cmap, off + 12)
            if n > MAX_GROUPS:
                raise FontError(COMPLEX)
            groups = sorted(struct.unpack_from(">III", cmap, off + 16 + 12 * i) for i in range(n))
            self._f12 = ([g[0] for g in groups], groups)
            self._kind = 12
            return n > 0
        if fmt == 6:
            first, count = _u16(cmap, off + 6), _u16(cmap, off + 8)
            self._f6 = (first, struct.unpack_from(f">{count}H", cmap, off + 10))
            self._kind = 6
            return count > 0
        if fmt == 0:
            self._f0 = bytes(cmap[off + 6:off + 6 + 256])
            self._kind = 0
            return len(self._f0) == 256
        return False

    def _lookup(self, c: int) -> int:
        try:
            if self._kind == 4:
                ends, starts, deltas, ranges, ranges_at, cmap = self._f4
                k = bisect.bisect_left(ends, c)
                if k >= len(ends) or starts[k] > c:
                    return 0
                if ranges[k] == 0:
                    return (c + deltas[k]) & 0xFFFF
                g = _u16(cmap, ranges_at + 2 * k + ranges[k] + 2 * (c - starts[k]))
                return (g + deltas[k]) & 0xFFFF if g else 0
            if self._kind == 12:
                starts, groups = self._f12
                k = bisect.bisect_right(starts, c) - 1
                if k < 0:
                    return 0
                start, end, g = groups[k]
                return g + c - start if c <= end else 0
            if self._kind == 6:
                first, ids = self._f6
                return ids[c - first] if 0 <= c - first < len(ids) else 0
            if self._kind == 0:
                return self._f0[c] if c < 256 else 0
        except (struct.error, IndexError):
            return 0
        return 0

    def _family(self) -> str:
        if b"name" not in self.tables:
            return ""
        name = self.table(b"name")
        count, strings = _u16(name, 2), _u16(name, 4)
        found = {}
        for i in range(count):
            pid, eid, lang, nid, length, off = struct.unpack_from(">6H", name, 6 + 12 * i)
            if nid not in (1, 4, 16):
                continue
            raw = name[strings + off:strings + off + length]
            if pid in (0, 3):
                text = raw.decode("utf-16-be", errors="replace")
            elif pid == 1:
                text = raw.decode("mac_roman", errors="replace")
            else:
                continue
            if nid not in found or (pid == 3 and lang == 0x409):
                found[nid] = text.strip()
        return found.get(16) or found.get(1) or found.get(4) or ""

    def _loca(self):
        loca = self.table(b"loca")
        if self._long_loca:
            self._offsets = list(struct.unpack_from(f">{len(loca) // 4}I", loca))
        else:
            self._offsets = [2 * v for v in struct.unpack_from(f">{len(loca) // 2}H", loca)]
        self._glyf = self.table(b"glyf")

    # ---- glyphs ------------------------------------------------------------------------------------------------
    def gid(self, char: str) -> int:
        if len(char) != 1:
            return 0
        g = self._lookup(ord(char))
        if not g and self._symbol and ord(char) < 0x100:   # a symbol font keeps its letters at U+F000 and up
            g = self._lookup(0xF000 + ord(char))
        return g if 0 < g < self.num_glyphs else 0

    def has(self, char: str) -> bool:
        return self.gid(char) != 0

    def glyph(self, char: str) -> Glyph | None:
        """The character's outline and advance, or None when the font doesn't have it."""
        gid = self.gid(char)
        if not gid:
            return None
        if gid not in self._cache:
            try:
                if self._outlines == "glyf":
                    self._parts = 0
                    contours = [_tt_contour(c, self._tol) for c in self._tt_points(gid, 0)]
                    if sum(len(c) for c in contours) > MAX_POINTS:
                        raise _TooDetailed
                else:
                    contours = self._cff.outline(gid, self._tol)
            except _TooComplex:
                raise FontError(COMPLEX) from None
            except _TooDetailed:
                raise FontError(DETAILED) from None
            except (struct.error, IndexError, ValueError, KeyError, OverflowError, RecursionError, ZeroDivisionError):
                raise FontError(f"The letter {char} in this font can't be read.") from None
            self._cache[gid] = Glyph(self.advance(gid), [c for c in contours if len(c) >= 2])
        return self._cache[gid]

    def _tt_points(self, gid: int, depth: int) -> list[list[tuple[float, float, bool]]]:
        self._parts += 1
        if self._parts > MAX_PARTS:
            raise _TooComplex
        if depth > MAX_DEPTH or gid + 1 >= len(self._offsets):
            raise ValueError("glyph")
        start, end = self._offsets[gid], self._offsets[gid + 1]
        if end <= start:
            return []
        g = self._glyf[start:end]
        n = _i16(g, 0)
        if n >= 0:
            return self._tt_simple(g, n)
        out, at = [], 10
        while True:
            flags, part = _u16(g, at), _u16(g, at + 2)
            at += 4
            if flags & 0x0001:
                a, b = _i16(g, at), _i16(g, at + 2)
                at += 4
            else:
                a, b = struct.unpack_from(">bb", g, at)
                at += 2
            xx, xy, yx, yy = 1.0, 0.0, 0.0, 1.0
            if flags & 0x0008:
                xx = yy = _i16(g, at) / 16384
                at += 2
            elif flags & 0x0040:
                xx, yy = _i16(g, at) / 16384, _i16(g, at + 2) / 16384
                at += 4
            elif flags & 0x0080:
                xx, xy, yx, yy = (_i16(g, at + 2 * k) / 16384 for k in range(4))
                at += 8
            dx, dy = (a, b) if flags & 0x0002 else (0, 0)   # point matching (not x/y offsets) is left unmoved
            for c in self._tt_points(part, depth + 1):
                out.append([(x * xx + y * yx + dx, x * xy + y * yy + dy, on) for x, y, on in c])
            if sum(len(c) for c in out) > MAX_POINTS:
                raise _TooDetailed
            if not flags & 0x0020:
                return out

    @staticmethod
    def _tt_simple(g: bytes, n: int) -> list[list[tuple[float, float, bool]]]:
        ends = [_u16(g, 10 + 2 * i) for i in range(n)]
        count = ends[-1] + 1 if ends else 0
        if count > MAX_POINTS:
            raise _TooDetailed
        at = 10 + 2 * n
        at += 2 + _u16(g, at)
        flags = []
        while len(flags) < count:
            f = g[at]
            at += 1
            flags.append(f)
            if f & 0x08:
                flags += [f] * g[at]
                at += 1
        flags = flags[:count]

        def coords(short, same):
            nonlocal at
            out, v = [], 0
            for f in flags:
                if f & short:
                    d = g[at]
                    at += 1
                    v += d if f & same else -d
                elif not f & same:
                    v += _i16(g, at)
                    at += 2
                out.append(v)
            return out
        xs = coords(0x02, 0x10)
        ys = coords(0x04, 0x20)
        out, s = [], 0
        for e in ends:
            out.append([(xs[i], ys[i], bool(flags[i] & 1)) for i in range(s, e + 1)])
            s = e + 1
        return out

    def cap_height(self) -> float:
        """The height of a capital in font units: the top of H (or of I, E, T), else OS/2's cap height."""
        for ch in "HIET":
            g = self.glyph(ch)
            box = g.bbox() if g else None
            if box and box[3] > 0:
                return float(box[3])
        if b"OS/2" in self.tables:
            os2 = self.table(b"OS/2")
            if _u16(os2, 0) >= 2 and len(os2) >= 90 and _i16(os2, 88) > 0:
                return float(_i16(os2, 88))
        return self.units * 0.7


# ---- CFF ------------------------------------------------------------------------------------------------------------

def _index(b: bytes, at: int) -> tuple[list[bytes], int]:
    count = _u16(b, at)
    if count == 0:
        return [], at + 2
    size = b[at + 2]
    if not 1 <= size <= 4:
        raise ValueError("index")
    offs = [int.from_bytes(b[at + 3 + i * size:at + 3 + (i + 1) * size], "big") for i in range(count + 1)]
    base = at + 2 + (count + 1) * size
    items = [b[base + offs[i]:base + offs[i + 1]] for i in range(count)]
    return items, base + offs[-1]


def _dict(b: bytes) -> dict[int, list[float]]:
    out, stack, i = {}, [], 0
    while i < len(b):
        v = b[i]
        if v <= 21:
            op = v
            i += 1
            if v == 12:
                op = 1200 + b[i]
                i += 1
            out[op] = stack
            stack = []
        elif v == 28:
            stack.append(_i16(b, i + 1))
            i += 3
        elif v == 29:
            stack.append(struct.unpack_from(">i", b, i + 1)[0])
            i += 5
        elif v == 30:   # a real number: nibbles
            text, i = "", i + 1
            while True:
                byte = b[i]
                i += 1
                done = False
                for nib in (byte >> 4, byte & 15):
                    if nib == 15:
                        done = True
                        break
                    text += ("0", "1", "2", "3", "4", "5", "6", "7", "8", "9", ".", "E", "E-", "", "-")[nib]
                if done:
                    break
            try:
                stack.append(float(text))
            except ValueError:
                stack.append(0.0)
        elif 32 <= v <= 246:
            stack.append(v - 139)
            i += 1
        elif 247 <= v <= 250:
            stack.append((v - 247) * 256 + b[i + 1] + 108)
            i += 2
        elif 251 <= v <= 254:
            stack.append(-(v - 251) * 256 - b[i + 1] - 108)
            i += 2
        else:
            i += 1
    return out


def _bias(n: int) -> int:
    return 107 if n < 1240 else 1131 if n < 33900 else 32768


class _Cff:
    def __init__(self, b: bytes):
        self.b = b
        at = b[2]
        _names, at = _index(b, at)
        tops, at = _index(b, at)
        _strings, at = _index(b, at)
        self.gsubrs, _ = _index(b, at)
        top = _dict(tops[0])
        if top.get(1206, [2])[0] != 2:
            raise FontError("This font's letter shapes are in a form the manager can't read.")
        self.charstrings, _ = _index(b, int(top[17][0]))
        self.fds = None
        if 1230 in top:   # CID-keyed: a private dict per font dict
            fdarray, _ = _index(b, int(top[1236][0]))
            self.fds = [self._private(_dict(fd)) for fd in fdarray]
            self.select = self._fdselect(int(top[1237][0]), len(self.charstrings))
        else:
            self.private = self._private(top)

    def _private(self, d: dict) -> list[bytes]:
        if 18 not in d or len(d[18]) < 2:
            return []
        size, off = int(d[18][0]), int(d[18][1])
        priv = _dict(self.b[off:off + size])
        if 19 in priv:
            subrs, _ = _index(self.b, off + int(priv[19][0]))
            return subrs
        return []

    def _fdselect(self, at: int, n: int) -> list[int]:
        fmt = self.b[at]
        if fmt == 0:
            return list(self.b[at + 1:at + 1 + n])
        if fmt == 3:
            ranges = _u16(self.b, at + 1)
            out = [0] * n
            for r in range(ranges):
                first, fd = _u16(self.b, at + 3 + 3 * r), self.b[at + 5 + 3 * r]
                nxt = _u16(self.b, at + 6 + 3 * r)
                for g in range(first, min(nxt, n)):
                    out[g] = fd
            return out
        raise ValueError("fdselect")

    def outline(self, gid: int, tol: float = 2.0) -> list[list[tuple[float, float]]]:
        subrs = self.private if self.fds is None else self.fds[self.select[gid]]
        run = _Charstring(self.gsubrs, subrs, tol)
        run.run(self.charstrings[gid], 0)
        run.close()
        return run.contours


class _End(Exception):
    pass


class _Charstring:
    def __init__(self, gsubrs, subrs, tol=2.0):
        self.gsubrs, self.subrs, self.tol = gsubrs, subrs, tol
        self.ops = 0
        self.stack: list[float] = []
        self.contours: list[list[tuple[float, float]]] = []
        self.cur: list[tuple[float, float]] | None = None
        self.x = self.y = 0.0
        self.stems = 0
        self.width_done = False
        self.points = 0

    def close(self):
        if self.cur:
            if len(self.cur) > 1 and self.cur[-1] == self.cur[0]:
                self.cur.pop()
            self.contours.append(self.cur)
        self.cur = None

    def _move(self, dx, dy):
        self.close()
        self.x += dx
        self.y += dy
        self.cur = [(self.x, self.y)]

    def _line(self, dx, dy):
        self.x += dx
        self.y += dy
        if self.cur is None:
            self.cur = [(self.x, self.y)]
        else:
            self.cur.append((self.x, self.y))
        self._count(1)

    def _curve(self, a, b, c, d, e, f):
        p0 = (self.x, self.y)
        p1 = (p0[0] + a, p0[1] + b)
        p2 = (p1[0] + c, p1[1] + d)
        p3 = (p2[0] + e, p2[1] + f)
        if self.cur is None:
            self.cur = [p0]
        before = len(self.cur)
        _cubic(p0, p1, p2, p3, self.cur, self.tol)
        self.x, self.y = p3
        self._count(len(self.cur) - before)

    def _count(self, n):
        self.points += n
        if self.points > MAX_POINTS:
            raise _TooDetailed

    def _width(self, odd: bool):
        """Drops the optional width the first stack-clearing operator may carry: one argument more than the operator
        takes (`odd`: it takes an odd number)."""
        if not self.width_done:
            self.width_done = True
            if self.stack and (len(self.stack) % 2 == 1) != odd:
                self.stack.pop(0)

    def run(self, code: bytes, depth: int):
        if depth > MAX_CALLS:
            raise ValueError("subrs")
        i, s = 0, self.stack
        try:
            while i < len(code):
                v = code[i]
                i += 1
                self.ops += 1
                if self.ops > MAX_OPS:
                    raise _TooComplex
                if len(s) >= MAX_STACK and (v >= 32 or v == 28):
                    raise ValueError("stack")
                if v >= 32 or v == 28:
                    if v <= 246 and v != 28:
                        s.append(v - 139)
                    elif v <= 250 and v != 28:
                        s.append((v - 247) * 256 + code[i] + 108)
                        i += 1
                    elif v <= 254 and v != 28:
                        s.append(-(v - 251) * 256 - code[i] - 108)
                        i += 1
                    elif v == 28:
                        s.append(_i16(code, i))
                        i += 2
                    else:
                        s.append(struct.unpack_from(">i", code, i)[0] / 65536)
                        i += 4
                    continue
                if v in (1, 3, 18, 23):              # stems
                    self._width(False)
                    self.stems += len(s) // 2
                    s.clear()
                elif v in (19, 20):                  # hintmask, cntrmask (vstems implied)
                    self._width(False)
                    self.stems += len(s) // 2
                    s.clear()
                    i += (self.stems + 7) // 8
                elif v == 21:
                    self._width(False)
                    self._move(s[-2], s[-1])
                    s.clear()
                elif v == 22:
                    self._width(True)
                    self._move(s[-1], 0)
                    s.clear()
                elif v == 4:
                    self._width(True)
                    self._move(0, s[-1])
                    s.clear()
                elif v == 5:
                    for k in range(0, len(s) - 1, 2):
                        self._line(s[k], s[k + 1])
                    s.clear()
                elif v in (6, 7):
                    horiz = v == 6
                    for a in s:
                        self._line(a, 0) if horiz else self._line(0, a)
                        horiz = not horiz
                    s.clear()
                elif v == 8:
                    for k in range(0, len(s) - 5, 6):
                        self._curve(*s[k:k + 6])
                    s.clear()
                elif v == 24:                        # rcurveline
                    k = 0
                    while k + 6 <= len(s) - 2:
                        self._curve(*s[k:k + 6])
                        k += 6
                    self._line(s[k], s[k + 1])
                    s.clear()
                elif v == 25:                        # rlinecurve
                    k = 0
                    while k + 2 <= len(s) - 6:
                        self._line(s[k], s[k + 1])
                        k += 2
                    self._curve(*s[k:k + 6])
                    s.clear()
                elif v == 26:                        # vvcurveto
                    k, dx1 = 0, 0
                    if len(s) % 2:
                        dx1, k = s[0], 1
                    while k + 4 <= len(s):
                        self._curve(dx1, s[k], s[k + 1], s[k + 2], 0, s[k + 3])
                        dx1 = 0
                        k += 4
                    s.clear()
                elif v == 27:                        # hhcurveto
                    k, dy1 = 0, 0
                    if len(s) % 2:
                        dy1, k = s[0], 1
                    while k + 4 <= len(s):
                        self._curve(s[k], dy1, s[k + 1], s[k + 2], s[k + 3], 0)
                        dy1 = 0
                        k += 4
                    s.clear()
                elif v in (30, 31):                  # vhcurveto, hvcurveto
                    horiz = v == 31
                    k = 0
                    while k + 4 <= len(s):
                        last = len(s) - k == 5
                        a, b, c, d = s[k:k + 4]
                        e = s[k + 4] if last else 0
                        if horiz:
                            self._curve(a, 0, b, c, e, d)
                        else:
                            self._curve(0, a, b, c, d, e)
                        horiz = not horiz
                        k += 5 if last else 4
                    s.clear()
                elif v == 10 or v == 29:             # callsubr, callgsubr
                    subrs = self.subrs if v == 10 else self.gsubrs
                    n = int(s.pop()) + _bias(len(subrs))
                    self.run(subrs[n], depth + 1)
                elif v == 11:                        # return
                    return
                elif v == 14:                        # endchar
                    self._width(False)
                    self.close()
                    s.clear()
                    raise _End
                elif v == 12:
                    op = code[i]
                    i += 1
                    self._flex(op, s)
                    s.clear()
                else:
                    s.clear()
        except _End:
            if depth:
                raise
        return

    def _flex(self, op, s):
        if op == 35 and len(s) >= 12:
            self._curve(*s[0:6])
            self._curve(*s[6:12])
        elif op == 34 and len(s) >= 7:       # hflex
            dx1, dx2, dy2, dx3, dx4, dx5, dx6 = s[:7]
            self._curve(dx1, 0, dx2, dy2, dx3, 0)
            self._curve(dx4, 0, dx5, -dy2, dx6, 0)
        elif op == 36 and len(s) >= 9:       # hflex1
            dx1, dy1, dx2, dy2, dx3, dx4, dx5, dy5, dx6 = s[:9]
            self._curve(dx1, dy1, dx2, dy2, dx3, 0)
            self._curve(dx4, 0, dx5, dy5, dx6, -(dy1 + dy2 + dy5))
        elif op == 37 and len(s) >= 11:      # flex1
            d = s[:11]
            dx = d[0] + d[2] + d[4] + d[6] + d[8]
            dy = d[1] + d[3] + d[5] + d[7] + d[9]
            self._curve(*d[0:6])
            if abs(dx) > abs(dy):
                self._curve(d[6], d[7], d[8], d[9], d[10], -dy)
            else:
                self._curve(d[6], d[7], d[8], d[9], -dx, d[10])


def family_of(data: bytes) -> str:
    """Only the family name of a font file ("" when it can't be read): cheap, for finding a font by its name."""
    try:
        f = Font.__new__(Font)
        f.data = bytes(data)
        if f.data[:4] not in (b"\x00\x01\x00\x00", b"true", b"OTTO"):
            return ""
        f.tables = {}
        for i in range(min(_u16(f.data, 4), 256)):
            t, _sum, off, length = struct.unpack_from(">4sIII", f.data, 12 + 16 * i)
            f.tables[t] = (off, length)
        return f._family()
    except (struct.error, IndexError, ValueError):
        return ""


def read(data: bytes) -> Font:
    """The font in `data`; FontError (one sentence) when it can't be used."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 12:
        raise FontError(BAD)
    return Font(data)
