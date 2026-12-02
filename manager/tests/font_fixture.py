"""Tiny font files built by hand for the font tests: a TrueType (glyf) font and a CFF (OpenType) font with a few
glyphs, and a FONTS.NSW-like font table. Nothing here comes from a real font."""
import struct

from tests.layout_fixture import make_layout

SQUARE = [[(100, 0, True), (500, 0, True), (500, 700, True), (100, 700, True)]]   # an "H"-height box
# a ring: outer box clockwise, inner box the other way (a hole, nonzero winding)
RING = [[(50, 0, True), (50, 600, True), (550, 600, True), (550, 0, True)],
        [(150, 100, True), (450, 100, True), (450, 500, True), (150, 500, True)]]
# a bump: one off-curve point between two on-curve ones (a quadratic curve)
BUMP = [[(0, 0, True), (600, 0, True), (300, 600, False)]]


def _table_dir(tag: bytes, tables: dict[bytes, bytes]) -> bytes:
    tags = sorted(tables)
    n = len(tags)
    head = tag + struct.pack(">HHHH", n, 16, 4, n * 16 - 16)
    at = 12 + 16 * n
    dir_, body = b"", b""
    for t in tags:
        data = tables[t]
        dir_ += t + struct.pack(">III", 0, at + len(body), len(data))
        body += data + bytes(-len(data) % 4)
    return head + dir_ + body


def _name(family: str) -> bytes:
    recs, strings = [], b""
    for nid, text in ((1, family), (4, family + " Regular")):
        raw = text.encode("utf-16-be")
        recs.append(struct.pack(">HHHHHH", 3, 1, 0x409, nid, len(raw), len(strings)))
        strings += raw
    return struct.pack(">HHH", 0, len(recs), 6 + 12 * len(recs)) + b"".join(recs) + strings


def _cmap4(codes: dict[int, int]) -> bytes:
    segs = sorted(codes.items()) + [(0xFFFF, 0)]
    n = len(segs)
    ends = b"".join(struct.pack(">H", c) for c, _g in segs)
    starts = b"".join(struct.pack(">H", c) for c, _g in segs)
    deltas = b"".join(struct.pack(">h", ((g - c + 0x8000) % 0x10000) - 0x8000 if c != 0xFFFF else 1)
                      for c, g in segs)
    ranges = bytes(2 * n)
    body = struct.pack(">HHHH", 2 * n, 0, 0, 0) + ends + b"\0\0" + starts + deltas + ranges
    sub = struct.pack(">HHH", 4, 6 + len(body), 0) + body
    return struct.pack(">HHHHI", 0, 1, 3, 1, 12) + sub


def _cmap12(codes: dict[int, int]) -> bytes:
    groups = b"".join(struct.pack(">III", c, c, g) for c, g in sorted(codes.items()))
    sub = struct.pack(">HHIII", 12, 0, 16 + len(groups), 0, len(codes)) + groups
    return struct.pack(">HHHHI", 0, 1, 3, 10, 12) + sub


def _common(glyphs, units, family, cap, n, cmap12, xmin=0, ymin=0, xmax=1000, ymax=1000, loc=1):
    codes = {ord(ch): i + 1 for i, ch in enumerate(glyphs)}
    head = struct.pack(">IIIIHHQQhhhhHHhhh", 0x10000, 0x10000, 0, 0x5F0F3CF5, 0, units, 0, 0,
                       xmin, ymin, xmax, ymax, 0, 8, 2, loc, 0)
    hhea = struct.pack(">IhhhHhhhhhhhhhhhH", 0x10000, 800, -200, 0, 1000, 0, 0, 1000, 1, 0, 0, 0, 0, 0, 0, 0, n)
    hmtx = struct.pack(">Hh", 500, 0) + b"".join(struct.pack(">Hh", adv, 0) for adv, _c in glyphs.values())
    os2 = struct.pack(">HhHHH", 2, 500, 400, 5, 0) + bytes(76) + struct.pack(">hhHHH", 500, cap, 0, 32, 0)
    return {b"head": head, b"hhea": hhea, b"hmtx": hmtx, b"OS/2": os2, b"name": _name(family),
            b"cmap": _cmap12(codes) if cmap12 else _cmap4(codes)}


def _simple(contours) -> bytes:
    pts = [p for c in contours for p in c]
    if not pts:
        return b""
    ends, k = [], 0
    for c in contours:
        k += len(c)
        ends.append(k - 1)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    out = struct.pack(">hhhhh", len(contours), min(xs), min(ys), max(xs), max(ys))
    out += b"".join(struct.pack(">H", e) for e in ends) + struct.pack(">H", 0)
    out += bytes(1 if on else 0 for _x, _y, on in pts)
    px = py = 0
    xd, yd = b"", b""
    for x, y, _on in pts:
        xd += struct.pack(">h", x - px)
        yd += struct.pack(">h", y - py)
        px, py = x, y
    return out + xd + yd


def make_ttf(glyphs: dict[str, tuple[int, list]], units=1000, family="Test Sans", cap=700, cmap12=False,
             composite: dict[str, list[tuple[str, int, int]]] | None = None) -> bytes:
    """glyphs: {char: (advance, contours of (x, y, on curve))}; composite: {char: [(part char, dx, dy)]} (its
    advance from glyphs, which then lists it with no contours)."""
    order = list(glyphs)
    index = {ch: i + 1 for i, ch in enumerate(order)}
    datas = [b""]
    for ch in order:
        if composite and ch in composite:
            parts = composite[ch]
            body = struct.pack(">hhhhh", -1, 0, 0, 0, 0)
            for k, (part, dx, dy) in enumerate(parts):
                flags = 0x0001 | 0x0002 | (0x0020 if k < len(parts) - 1 else 0)
                body += struct.pack(">HHhh", flags, index[part], dx, dy)
            datas.append(body)
        else:
            datas.append(_simple(glyphs[ch][1]))
    glyf, loca = b"", []
    for d in datas:
        loca.append(len(glyf))
        glyf += d + bytes(-len(d) % 4)
    loca.append(len(glyf))
    n = len(datas)
    tables = _common(glyphs, units, family, cap, n, cmap12)
    tables[b"maxp"] = struct.pack(">IH", 0x10000, n) + bytes(26)
    tables[b"glyf"] = glyf
    tables[b"loca"] = b"".join(struct.pack(">I", o) for o in loca)
    return _table_dir(b"\x00\x01\x00\x00", tables)


def tables_of(data: bytes) -> dict[bytes, bytes]:
    """{tag: bytes} of an sfnt built here."""
    n = struct.unpack_from(">H", data, 4)[0]
    out = {}
    for i in range(n):
        tag, _s, off, length = struct.unpack_from(">4sIII", data, 12 + 16 * i)
        out[tag] = data[off:off + length]
    return out


def rebuild(data: bytes, replace: dict[bytes, bytes | None], tag: bytes = b"\x00\x01\x00\x00") -> bytes:
    """The font with some tables replaced (None: taken out)."""
    t = tables_of(data)
    for k, v in replace.items():
        if v is None:
            t.pop(k, None)
        else:
            t[k] = v
    return _table_dir(tag, t)


def cmap12(groups: list[tuple[int, int, int]]) -> bytes:
    body = b"".join(struct.pack(">III", *g) for g in groups)
    sub = struct.pack(">HHIII", 12, 0, 16 + len(body), 0, len(groups)) + body
    return struct.pack(">HHHHI", 0, 1, 3, 10, 12) + sub


# ---- CFF --------------------------------------------------------------------------------------------------------

def _index(items: list[bytes]) -> bytes:
    if not items:
        return struct.pack(">H", 0)
    offs, at = [1], 1
    for it in items:
        at += len(it)
        offs.append(at)
    return struct.pack(">HB", len(items), 4) + b"".join(struct.pack(">I", o) for o in offs) + b"".join(items)


def _num(v: int) -> bytes:
    if -107 <= v <= 107:
        return bytes([v + 139])
    return bytes([28]) + struct.pack(">h", v)


def _dict_int(v: int) -> bytes:
    return bytes([29]) + struct.pack(">i", v)


def _charstring(contours, width=None) -> bytes:
    out = b""
    x = y = 0
    first = True
    for c in contours:
        sx, sy, _ = c[0]
        args = [sx - x, sy - y]
        if first and width is not None:
            args = [width] + args
        first = False
        out += b"".join(_num(a) for a in args) + bytes([21])
        x, y = sx, sy
        for px, py, _on in c[1:]:
            out += _num(px - x) + _num(py - y) + bytes([5])
            x, y = px, py
    if first and width is not None:
        out += _num(width)
    return out + bytes([14])


def make_otf(glyphs: dict[str, tuple[int, list]], units=1000, family="Test Serif", cap=700, widths=False,
             raw: dict[str, bytes] | None = None, gsubr_list: list[bytes] | None = None) -> bytes:
    """A CFF OpenType font: glyphs {char: (advance, contours of (x, y, on curve) all on curve)}; widths=True also
    puts each advance into its charstring (the optional first argument). raw: {char: its charstring as bytes};
    gsubr_list: the global subroutines."""
    order = list(glyphs)
    charstrings = [_charstring([], 500 if widths else None)]
    for ch in order:
        adv, contours = glyphs[ch]
        charstrings.append(raw[ch] if raw and ch in raw else _charstring(contours, adv if widths else None))
    n = len(charstrings)
    private = b""            # an empty Private DICT
    head = bytes([1, 0, 4, 4])
    names = _index([family.replace(" ", "").encode()])
    strings, gsubrs, cs = _index([]), _index(gsubr_list or []), _index(charstrings)

    def top(cs_at, priv_at):
        return _index([_dict_int(cs_at) + bytes([17]) + _dict_int(len(private)) + _dict_int(priv_at) + bytes([18])])
    size = len(head) + len(names) + len(top(0, 0)) + len(strings) + len(gsubrs)
    cs_at = size
    priv_at = cs_at + len(cs)
    cff = head + names + top(cs_at, priv_at) + strings + gsubrs + cs + private
    tables = _common(glyphs, units, family, cap, n, False)
    tables[b"maxp"] = struct.pack(">IH", 0x5000, n)
    tables[b"CFF "] = cff
    return _table_dir(b"OTTO", tables)


# ---- a FONTS.NSW-like font table ------------------------------------------------------------------------------------

SHEET = 0xEC0C1D0F   # name hash of "english"
CHARS = [chr(c) for c in range(0x20, 0x7F)] + ["Á", "É", "á", "™", "□"]


def font_body(fonts: list[dict]) -> bytes:
    """The FONTS asset body: fonts = [{"pad", "space", "glyphs": {char: (x, y, w, h, bottom, left, right)}}];
    every font lists every char of CHARS (a char it lacks has a zero rect), in CHARS order."""
    count = len(fonts)
    table_at = 0x40 + count * 0x30
    body = bytearray(table_at + count * len(CHARS) * 0x28)
    struct.pack_into("<13Q", body, 0, *([0] * 13))
    for i, f in enumerate(fonts):
        rec = 0x40 + i * 0x30
        t = table_at + i * len(CHARS) * 0x28
        struct.pack_into("<HHBBHBB6x4fI4xQ", body, rec, 0x20, 0x41, f.get("space", 20), f["pad"], len(CHARS), i, 0,
                         1.0, 1.5, 0.5, 2.6, f.get("sheet", SHEET), t)
        for k, ch in enumerate(CHARS):
            g = t + k * 0x28
            body[g:g + 4] = ch.encode("utf-8").ljust(4, b"\0")
            r = f["glyphs"].get(ch)
            if r:
                x, y, w, h, bottom, left, right = r
                struct.pack_into("<4fHHhhh", body, g + 4, x / 4096, y / 4096, (x + w) / 4096, (y + h) / 4096,
                                 w, h, bottom, left, right)
    return bytes(body)


def fonts_nsw(fonts: list[dict]) -> bytes:
    return make_layout([("fonts", font_body(fonts), 0)], tables=1)


def stock_font(pad=4, cap=58, caps_only=False) -> dict:
    """A game font whose capitals are `cap` px tall inside rects `pad` wide on each side, stacked on row 0."""
    glyphs, x, y = {}, 0, 0
    for ch in CHARS:
        if ch == " ":
            continue
        if caps_only and ch.upper() != ch and ch.upper() in glyphs:
            glyphs[ch] = glyphs[ch.upper()]
            continue
        if x + 40 + 2 * pad > 4096:
            x, y = 0, y + cap + 2 * pad + 2
        glyphs[ch] = (x, y, 40 + 2 * pad, cap + 2 * pad, -pad, 2, 2)
        x += 40 + 2 * pad + 2
    return {"pad": pad, "glyphs": glyphs, "space": 20}
