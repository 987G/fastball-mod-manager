"""The game's fonts (NSW/UI/ART/FONTS/FONTS.NSW + FONTS.TEX) and where an imported font's letters go.

FONTS.NSW is one layout asset ("fonts"). Its body holds, from +0x40, one 0x30-byte record per game font (a text box's
font number is the record's place): +0x04 u8 the space's advance in pixels, +0x05 u8 the padding around each letter
(0, 2, 3 or 4), +0x06 u16 how many letters, +0x20 u32 the name hash of the texture the letters are on ("english" for
fonts 0-37, "symbols" for 38), +0x28 u64 where its letter table starts. A letter (0x28 bytes): +0x00 the character's
UTF-8 bytes, +0x04 four floats u0 v0 u1 v1 (its rect on the texture, in parts of its size), +0x14 u16 width and
height (padding included), +0x18 i16 bottom (from the baseline up), i16 left (pen to rect), i16 right (rect to the
next pen), +0x1E u16 kerning pairs and +0x20 u64 where they are. The space has an empty rect.

The "english" texture (4096 a side, BC7) holds each letter as a signed distance field in alpha: 128 on the edge,
128 / padding more per pixel inside, the ink starting `padding` pixels into the rect; a font with padding 0 is plain
coverage. Its bottom quarter (rows FREE_TOP and down) is empty: imported letters go there.

An imported font takes a game font's place (plan): scaled so its H is as tall as that font's H, with that font's
padding; each letter of that font's table the imported font has gets a new rect (packed in rows into the free
quarter, the tallest first), the others keep the game's letter. A game font that shows capitals for small letters
keeps doing so. A replaced font loses its kerning pairs (they were made for the game's letters). write() puts a plan into the table; job() is what the texture worker
draws (app/tex/sdf.py). Standard library only.
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field

from .assh import Layout, LayoutError, name_hash
from .fontfile import Font

FONTS_NSW = "NSW/UI/ART/FONTS/FONTS.NSW"
FONTS_TEX = "NSW/UI/ART/FONTS/FONTS.TEX"
SHEET = "english"
SIZE = 4096                # the sheet's side
FREE_TOP = 3072            # the first free row
GAP = 2                    # pixels between imported letters
RECORD, LETTER, FIRST = 0x30, 0x28, 0x40
MAX_FONTS = 64
MAX_LETTERS = 512
MAX_SIDE = 1024            # a letter's rect, pixels


class SheetError(ValueError):
    """A font table that can't be read, or fonts that don't fit: one plain sentence."""


@dataclass(frozen=True)
class GlyphRec:
    index: int
    char: str
    x: int
    y: int
    w: int
    h: int
    bottom: int
    left: int
    right: int
    kern: tuple[int, int]


@dataclass(frozen=True)
class FontRec:
    number: int
    at: int            # body offset of the record
    space: int
    pad: int
    sheet: int         # name hash of its texture
    table: int         # body offset of its letters
    glyphs: tuple[GlyphRec, ...]

    def glyph(self, char: str) -> GlyphRec | None:
        return next((g for g in self.glyphs if g.char == char), None)


@dataclass
class Sheet:
    body: int          # file offset of the asset body
    size: int
    fonts: list[FontRec]


def _char(raw: bytes) -> str:
    try:
        return raw.rstrip(b"\0").decode("utf-8")
    except UnicodeDecodeError:
        return ""


def read(nsw: bytes) -> Sheet:
    """The font table of a FONTS.NSW; SheetError when it isn't one."""
    bad = SheetError("The game's font file can't be read, so fonts can't be imported.")
    try:
        lay = Layout(nsw)
    except (LayoutError, struct.error, ValueError):
        raise bad from None
    asset = lay.by_hash.get(name_hash("fonts")) or (lay.assets[0] if len(lay.assets) == 1 else None)
    if asset is None:
        raise bad
    b, size = asset.body, asset.size
    data = lay.data
    fonts: list[FontRec] = []
    try:
        first_table = None
        for i in range(MAX_FONTS):
            at = FIRST + i * RECORD
            if first_table is not None and at >= first_table:
                break
            if at + RECORD > size:
                raise bad
            space, pad, count = struct.unpack_from("<BBH", data, b + at + 4)
            sheet, table = struct.unpack_from("<I4xQ", data, b + at + 0x20)
            if not (0 < count <= MAX_LETTERS and table + count * LETTER <= size and pad <= 32):
                raise bad
            first_table = table if first_table is None else min(first_table, table)
            glyphs = []
            for k in range(count):
                g = b + table + k * LETTER
                u0, v0, u1, v1 = struct.unpack_from("<4f", data, g + 4)
                w, h, bottom, left, right, pairs, where = struct.unpack_from("<HHhhhHQ", data, g + 0x14)
                glyphs.append(GlyphRec(k, _char(bytes(data[g:g + 4])), round(u0 * SIZE), round(v0 * SIZE), w, h,
                                       bottom, left, right, (pairs, where)))
            fonts.append(FontRec(i, at, space, pad, sheet, table, tuple(glyphs)))
    except struct.error:
        raise bad from None
    if not fonts:
        raise bad
    return Sheet(b, size, fonts)


def replaceable(sheet: Sheet) -> list[int]:
    """The game fonts an imported font can take the place of: those drawn from the "english" texture."""
    return [f.number for f in sheet.fonts if f.sheet == name_hash(SHEET)]


def cap_px(f: FontRec) -> int:
    """How tall a capital of the game font is, in sheet pixels (its H's rect less the padding)."""
    for ch in "HEIA":
        g = f.glyph(ch)
        if g and g.h > 2 * f.pad:
            return g.h - 2 * f.pad
    return 40


def caps_only(f: FontRec) -> bool:
    """Whether the game font shows capitals for small letters (its a is its A)."""
    a, big = f.glyph("a"), f.glyph("A")
    return bool(a and big and (a.x, a.y, a.w, a.h) == (big.x, big.y, big.w, big.h) and a.w)


# ---- the plan ---------------------------------------------------------------------------------------------------

@dataclass(eq=False)
class Placed:
    """One imported letter: its rect on the sheet and its metrics; contours in the rect's own pixels (x right, y
    down), as flat [x0, y0, x1, y1, ...] lists."""
    number: int
    char: str                  # the imported font's character drawn
    records: list[int]         # the game font's letters (by place) that show it
    w: int
    h: int
    bottom: int
    left: int
    right: int
    pad: int
    contours: list[list[float]]
    x: int = 0
    y: int = 0


@dataclass
class Plan:
    placed: list[Placed] = field(default_factory=list)
    space: dict[int, int] = field(default_factory=dict)       # game font -> the new space advance
    notes: list[str] = field(default_factory=list)
    fonts: dict[int, str] = field(default_factory=dict)       # game font -> the imported font's name
    _by: dict = field(default_factory=dict)

    def find(self, number: int, char: str) -> Placed | None:
        return self._by.get((number, char))


def _letters(rec: FontRec, font: Font, name: str, notes: list[str]) -> tuple[list[Placed], int | None]:
    """The imported font's letters for one game font (not yet on the sheet) and its space advance."""
    s = cap_px(rec) / max(1.0, font.cap_height())
    pad = rec.pad
    shared = caps_only(rec)
    made: dict[str, Placed] = {}
    missing = []
    for g in rec.glyphs:
        ch = g.char
        if not ch or ch == " ":
            continue
        src = ch.upper() if shared and ch.upper() != ch and len(ch.upper()) == 1 else ch
        if src in made:
            made[src].records.append(g.index)
            continue
        glyph = font.glyph(src)
        box = glyph.bbox() if glyph else None
        if box is None:
            missing.append(ch)
            continue
        x0, y0 = math.floor(box[0] * s), math.floor(box[1] * s)
        x1, y1 = math.ceil(box[2] * s), math.ceil(box[3] * s)
        w, h = x1 - x0 + 2 * pad, y1 - y0 + 2 * pad
        if not (0 < w <= MAX_SIDE and 0 < h <= MAX_SIDE):
            raise SheetError(f"{name}'s letter {src} is too large to draw into the game's font sheet.")
        left, bottom = x0 - pad, y0 - pad
        right = round(glyph.advance * s) - (left + w)
        if not all(-0x8000 <= v <= 0x7FFF for v in (left, bottom, right)):
            raise SheetError(f"{name}'s letter {src} is too large to draw into the game's font sheet.")
        contours = [[v for x, y in c for v in (x * s - x0 + pad, (y1 + pad) - y * s)] for c in glyph.contours]
        made[src] = Placed(rec.number, src, [g.index], w, h, bottom, left, right, pad, contours)
    if missing:
        shown = " ".join(missing[:6]) + (" …" if len(missing) > 6 else "")
        notes.append(f"{name} has no {shown}, so game font {rec.number} keeps the game's own letters for those.")
    space = font.glyph(" ")
    return list(made.values()), (max(1, min(255, round(space.advance * s))) if space else None)


def _pack(letters: list[Placed]) -> bool:
    """Shelf-packs the letters into the free quarter (sets x, y); False when they don't all fit."""
    x, y, row = 0, FREE_TOP, 0
    for p in sorted(letters, key=lambda p: (-p.h, p.number, p.char)):
        if x + p.w > SIZE:
            x, y, row = 0, y + row + GAP, 0
        if y + p.h > SIZE:
            return False
        p.x, p.y = x, y
        x += p.w + GAP
        row = max(row, p.h)
    return True


def _check(sheet: Sheet, imports) -> dict[int, FontRec]:
    ok = {f.number: f for f in sheet.fonts if f.number in replaceable(sheet)}
    for number, _font, _name in imports:
        if number not in ok:
            raise SheetError(f"Game font {number} is not one an imported font can replace.")
    return ok


def plan(nsw: bytes, imports: list[tuple[int, Font, str]]) -> Plan:
    """Where every imported font's letters go: imports = [(game font number, font, its name)], one per number
    (a later one for the same number wins). SheetError when a number can't be replaced or they don't all fit."""
    sheet = read(nsw)
    recs = _check(sheet, imports)
    chosen = {n: (f, name) for n, f, name in imports}
    out = Plan()
    for number in sorted(chosen):
        f, name = chosen[number]
        letters, space = _letters(recs[number], f, name, out.notes)
        out.placed += letters
        out.fonts[number] = name
        if space is not None:
            out.space[number] = space
        for p in letters:
            for i in p.records:
                out._by[(number, recs[number].glyphs[i].char)] = p
    if not _pack(out.placed):
        raise SheetError("These imported fonts don't all fit in the game's font sheet; take one out and try again.")
    return out


def room(nsw: bytes, imports: list[tuple[int, Font, str]], number: int, font: Font) -> int:
    """How many more fonts like `font` (in place of game font `number`) would still fit beside `imports` (0-9)."""
    sheet = read(nsw)
    recs = _check(sheet, imports + [(number, font, "")])
    base = []
    for n, f, name in {n: (n, f, name) for n, f, name in imports if n != number}.values():
        base += _letters(recs[n], f, name, [])[0]
    one = _letters(recs[number], font, "", [])[0]
    k = 0
    while k < 9:
        trial = base + [Placed(**{**p.__dict__, "number": 1000 + j}) for j in range(k + 1) for p in one]
        if not _pack(trial):
            break
        k += 1
    return k


def write(nsw: bytes, p: Plan) -> bytes:
    """The FONTS.NSW with the plan's letters in its table (the rest as it was); SheetError when the table differs
    from the one planned on (a letter missing)."""
    sheet = read(nsw)
    out = bytearray(nsw)
    recs = {f.number: f for f in sheet.fonts}
    for g in p.placed:
        rec = recs.get(g.number)
        if rec is None:
            raise SheetError("The game's font file is not the one the fonts were planned on.")
        for i in g.records:
            if i >= len(rec.glyphs):
                raise SheetError("The game's font file is not the one the fonts were planned on.")
            at = sheet.body + rec.table + i * LETTER
            struct.pack_into("<4fHHhhhHQ", out, at + 4, g.x / SIZE, g.y / SIZE, (g.x + g.w) / SIZE,
                             (g.y + g.h) / SIZE, g.w, g.h, g.bottom, g.left, g.right, 0, 0)
    for number in p.fonts:   # kerning pairs were made for the game's letters: none on a replaced font
        rec = recs[number]
        for g in rec.glyphs:
            struct.pack_into("<HQ", out, sheet.body + rec.table + g.index * LETTER + 0x1E, 0, 0)
    for number, space in p.space.items():
        out[sheet.body + recs[number].at + 4] = space
    return bytes(out)


def job(p: Plan) -> dict:
    """What the texture worker draws: {"sheet", "top", "glyphs": [{"x", "y", "w", "h", "pad", "contours"}]}."""
    return {"sheet": SHEET, "top": FREE_TOP,
            "glyphs": [{"x": g.x, "y": g.y, "w": g.w, "h": g.h, "pad": g.pad,
                        "contours": [[round(v, 3) for v in c] for c in g.contours]} for g in p.placed]}
