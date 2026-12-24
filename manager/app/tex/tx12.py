r"""The game's TX12NSW texture packs (*.TEX): read the table, unpack a texture, write a copy with some replaced.

Standard library only; the lz4 module is used when it is installed, a pure-Python LZ4 decoder otherwise. Builds on
what mods/rtts-equipment (render/tx12.py, live_bank.py) and mods/pitch-types (tools/frontend_tex.py) worked out.

Layout, settled on 20 of the game's packs (5,617 entries: a uniform's four packs, a stadium, bats, gloves, a UI
theme, logos and logo normal maps, fonts, scoreboard font, loading screens, lightmaps, face region masks, the menus'
FRONTEND.TEX as Pitching++ rewrote it) and on the game's chunk decoder (main 70005d5db0 and 70005d6000):

  header 0x30   +0x00 'TX12NSW\0'   +0x08 u32 version 0xc   +0x0c u32 data size   +0x10 u32 unpacked size of every
                main chunk (previews not counted)   +0x14 u32 entry count   +0x18 u32 layout block size   +0x1c u32 0
                +0x20 8-byte hash (unknown; kept: packs rewritten with it unchanged work in the game)   +0x28 8 zeros
  table         0x140 bytes per entry from 0x30; names repeat within a pack (THEME1 has two gradient_vertical)
    +0x00   name[64], NUL padded
    +0x40   4 slots of 0x20: 8-byte data hash, 8-byte layout hash, u32 size, u16 width, u16 height, u16 depth,
            u16 layers, u32 mips. Slot k < 3: the texture from mip k down (slot 0 the whole texture), one per main
            chunk. Slot 3: the loading preview, its own small texture (at most 32 a side, same format, layout hash 0)
    +0xc0   4 chunk records of 0x14, record k for slot k: u32 unpacked, u32 stored, u32 offset from the entry's
            data, u32 offset in the unpacked texture, u8 method, u8 first mip, u8 mip count, u8 tag (0..15, meaning
            unknown, kept). Methods: 0 stored, 1 one LZ4 block, 10 (every chunk over 2 MiB, never below) LZ4 blocks
            of 512 KiB unpacked, each led by its u32 packed size and free to refer back into the block before it,
            ended by a u32 0. The decoder also knows 2 and 7 (zlib); no pack uses them
    +0x110  4 floats: average red, green, blue, alpha (0..1) when +0x121 bit 3 is set (UI, stadium, font packs);
            zeros otherwise (uniforms, characters)
    +0x120  u8 0, u8 flags (bit 3: average present, bit 0: average alpha below 1), u8 0x02 or 0x42, u8 0;
            00 00 40 00 or zeros without an average
    +0x124  u32 the entry's data offset in the file
    +0x128  u32 0x200
    +0x12c  u16 format (FORMATS), u8 2 (2D) or 7 (array: lightmaps), u8 ?
    +0x130  u8 main chunk count (1..3), u8 0xff, u8 ?, u8 0
    +0x134  3 bytes (address modes?), u8 flags (bit 6: has a preview)
    +0x138  8 zeros
  layouts       right after the table, header +0x18 bytes: u32 count, u32 size (= header +0x18), 8 zeros, then per
                layout: 8-byte hash, 8 zeros, u32 mips, 12 zeros, and per mip 0x20 bytes: u32 offset (the sizes by
                blocks before it), u32 size by texels (w * h * block bytes / block texels, rounded down; by blocks
                for ASTC), u16 w, u16 h, u16 1, u16 1, u16 ceil(w / 4), u16 ceil(h / 4), u32 size by blocks
                (unpadded), u32 1, u32 0. The game looks every main slot's layout hash up here when it loads a pack;
                a missing one crashes it. Shipped packs have no spare bytes here; FRONTEND.TEX as Pitching++ wrote it
                does (data 4 KiB aligned)
  data          from the end of the layout block, header +0x0c bytes: each entry's chunks (main ones, then the
                preview), each 16-aligned, back to back; a rewrite leaves replaced data where it was, unused.
                Shipped packs end there; anything after it (live_bank.py wrote a trailer) is kept

An unpacked texture: its mips largest first, each Tegra X1 block-linear (GOBs of 64 bytes x 8 rows, in blocks up to
16 GOBs tall, the height chosen by block_gobs()) and padded to whole blocks; `layers` such chains back to back
(only one-mip arrays seen). Main chunks: mip 0 alone when it is 64 KiB or more, then mip 1 alone when it is too, the
rest together in the last (every entry seen but 40 ASTC ones, which keep one chunk whatever their size).

Hashes: the layout hash is XXH64 (seed 0xba5701) of the layout's mip records, the mips * 0x20 bytes after its 0x20-
byte head (layout_hash()): every layout of the stock packs checked matches (49 of 49: a uniform's UNIFORM.TEX, the
Yankees' park TEXTURES_COLOR.TEX and its scoreboard pack). The game depends on it: the bank loader
(main 70005cea40) registers each layout of the block (7000594d40), looking the stored hash up first and, when it is
not known yet, adding the layout under the XXH64 it computes itself; then it looks every main slot's layout hash up
and writes through what it found, so a new layout stored under any other value is a null write when the pack loads
(seen in the game 2026-11-30 with a md5 hash on a 2x jersey; the XXH64 value fixed it). A layout the pack already has
keeps its stored hash, which is why tools that only reuse layouts (Pitching++, the equipment mod) never met this.
The data hash is a 64-bit hash of the texture's bytes (equal data, equal hash) of an unknown kind (not md5,
sha1/256/512, blake2, xxh64 or FNV-1a). No check of it has been seen: write() gives replaced data md5[:8] (new data,
new hash, so nothing can take it for the old texture) and the game runs with it (three game runs, 2026-11-30;
Pitching++ and the equipment mod ship md5 too).
"""
import hashlib
import os
import struct
from dataclasses import dataclass
from pathlib import Path

from .xxh64 import xxh64

try:
    import lz4.block as _lz4
except ImportError:                       # the manager's own Python: pure-Python decoder below
    _lz4 = None

MAGIC = b"TX12NSW\0"
VERSION = 0xC
HEAD = 0x30
ENTRY = 0x140
SLOTS = 4
PREVIEW_SLOT = 3
STORED, LZ4, LZ4_BLOCKS = 0, 1, 10
OWN_CHUNK = 64 * 1024          # a first or second mip this big is a chunk of its own
BIG_CHUNK = 2 * 1024 * 1024    # chunks over this are 512 KiB LZ4 blocks
LZ4_BLOCK = 512 * 1024
LZ4_WINDOW = 64 * 1024
GOB = 512                      # 64 bytes x 8 rows


class TexError(ValueError):
    """A texture pack can't be read or written; the message is one plain sentence."""


@dataclass(frozen=True)
class Format:
    name: str
    block_w: int
    block_h: int
    block_bytes: int
    writable: bool = True      # False: read only, write() refuses to replace a texture of this format


FORMATS = {
    0x02: Format("RGBA8", 1, 1, 4),
    0x05: Format("BC1", 4, 4, 8),          # logo normal maps, UI pictures
    0x06: Format("BC3", 4, 4, 16),
    0x07: Format("BC3", 4, 4, 16),
    0x0D: Format("BC1", 4, 4, 8),
    0x13: Format("BC4", 4, 4, 8),
    0x14: Format("BC5?", 4, 4, 16, False),     # face region masks; 16-byte blocks, codec not confirmed
    0x15: Format("BC6H", 4, 4, 16, False),     # stadium lighting: takes an EXR (takes_light), never a PNG
    0x16: Format("BC7", 4, 4, 16),
    0x59: Format("ASTC 6x6", 6, 6, 16, False),
}
LIGHT = 0x15                   # BC6H, unsigned: light over its whole range (app/tex/bc6h.py)
MAX_MIPS = 16
MAX_PREVIEW = 32               # a loading preview's longest side


def writable(fmt):
    """Whether a PNG can be put in a texture of this format."""
    f = FORMATS.get(fmt)
    return f is not None and f.writable


def takes_light(entry):
    """Whether write() can put new light (LIGHT) in this entry: one mip and any number of layers, which is every one
    the game has."""
    return entry.fmt == LIGHT and entry.mips == 1 and entry.depth <= 1 and len(entry.levels) == 1 \
        and entry.size == entry.levels[0].size * max(1, entry.layers)


@dataclass
class Level:
    width: int
    height: int
    size: int


@dataclass
class Chunk:
    unpacked: int
    stored: int
    offset: int                 # from the entry's data offset
    unpacked_offset: int
    lz4: bool
    first_level: int
    level_count: int
    method: int = STORED        # STORED, LZ4 or LZ4_BLOCKS
    tag: int = 0


@dataclass
class Entry:
    """One texture of a pack. levels: one per mip, largest first (Level.size: its bytes in one layer's unpacked
    chain), or a single Level for the whole texture when the format is unknown. chunks: the main chunks; the
    loading preview is apart (preview, preview_chunk; None when the entry has none). raw: the 0x140 table bytes."""
    index: int
    name: str
    fmt: int
    levels: list
    chunks: list
    raw: bytes
    preview: Level | None = None
    preview_chunk: Chunk | None = None

    def _u(self, fmt, at):
        return struct.unpack_from(fmt, self.raw, at)[0]

    @property
    def size(self):
        return self._u("<I", 0x50)

    @property
    def width(self):
        return self._u("<H", 0x54)

    @property
    def height(self):
        return self._u("<H", 0x56)

    @property
    def depth(self):
        return self._u("<H", 0x58)

    @property
    def layers(self):
        return self._u("<H", 0x5a)

    @property
    def mips(self):
        return self._u("<I", 0x5c)

    @property
    def data_offset(self):
        return self._u("<I", 0x124)

    @property
    def average(self):
        """(r, g, b, a) floats when the pack keeps averages for this entry, else None."""
        return struct.unpack_from("<4f", self.raw, 0x110) if self.raw[0x121] & 0x08 else None


@dataclass
class NewEntry:
    """A replacement texture: levels = mips largest first, each (width, height, block-linear data); data shorter
    than the mip's padded size is padded with zeros. preview = (width, height, data) or None (the entry then has
    no loading preview). layers: a lighting texture's; its one level then holds the layers' data, one after another,
    each padded to its size."""
    fmt: int
    levels: list
    preview: tuple | None
    avg_rgba: tuple
    layers: int = 1


# ---- sizes ---------------------------------------------------------------------------------------------------------

def block_gobs(rows, top_rows=None):
    """GOBs per block for a mip of this many rows of blocks, the way NVN lays textures out (as the tegra_swizzle
    crate has it). Mip 0's comes from one and a half times its rows: 16 from 128, 8 from 64, 4 from 32, 2 from 16,
    else 1. A smaller mip starts from mip 0's (top_rows: mip 0's rows of blocks) and halves while half a block still
    covers its rows. For a height that is a power of two this is the smallest power of two covering the rows, at
    most 16; for others mip 0's block can be half that (160 pixels of BC7: 4, not 8)."""
    top = rows if top_rows is None else top_rows
    tall = top + top // 2
    block = 16 if tall >= 128 else 8 if tall >= 64 else 4 if tall >= 32 else 2 if tall >= 16 else 1
    while block > 1 and rows <= block * 4:
        block //= 2
    return block


def mip_size(fmt, width, height, top=None):
    """Bytes of one mip of `fmt`, Tegra block-linear, padded to whole blocks of GOBs. top: the height in pixels of
    the texture's mip 0, for a smaller mip (block_gobs); without it the mip is taken as a mip 0."""
    f = FORMATS.get(fmt)
    if f is None:
        raise TexError(f"Texture format {fmt:#x} is not one the manager knows.")
    cols, rows = -(-width // f.block_w), -(-height // f.block_h)
    block = block_gobs(rows, top and -(-top // f.block_h))
    return -(-cols * f.block_bytes // 64) * -(-rows // (8 * block)) * block * GOB


def mip_dims(width, height, mip):
    return max(1, width >> mip), max(1, height >> mip)


def chunk_plan(sizes):
    """The game's main chunks for mips of these sizes: [(first mip, mip count)]."""
    plan, first = [], 0
    while first < min(2, len(sizes) - 1) and sizes[first] >= OWN_CHUNK:
        plan.append((first, 1))
        first += 1
    return plan + [(first, len(sizes) - first)]


def max_mips(width, height):
    """The most mips a texture of this size can have: down to 1x1, and never more than MAX_MIPS."""
    return min(MAX_MIPS, max(width, height, 1).bit_length())


def _levels(fmt, width, height, mips, size, copies):
    # a damaged table can claim any mip count: past what the size allows, the texture stays one Level
    if fmt in FORMATS and width and height and 0 < mips <= max_mips(width, height):
        levels = [Level(*mip_dims(width, height, m), mip_size(fmt, *mip_dims(width, height, m), height))
                  for m in range(mips)]
        if sum(lv.size for lv in levels) * copies == size:
            return levels
    return [Level(width, height, size)]


# ---- LZ4 ------------------------------------------------------------------------------------------------------------

def _length(src, i, n):
    while True:
        c = src[i]
        i += 1
        n += c
        if c != 255:
            return n, i


def _lz4_into(out, src, limit):
    """Decodes one LZ4 block onto the end of `out`, whose bytes so far are the history the block may refer back
    into; `out` may not grow past `limit` bytes."""
    view = memoryview(src)
    end = len(src)
    i = 0
    try:
        while i < end:
            token = src[i]
            i += 1
            lit = token >> 4
            if lit == 15:
                lit, i = _length(src, i, lit)
            if i + lit > end or len(out) + lit > limit:
                raise IndexError
            out += view[i:i + lit]
            i += lit
            if i == end:
                return
            dist = src[i] | src[i + 1] << 8
            i += 2
            n = token & 15
            if n == 15:
                n, i = _length(src, i, n)
            n += 4
            at = len(out) - dist
            if not dist or at < 0 or len(out) + n > limit:
                raise IndexError
            if n <= dist:
                out += out[at:at + n]
            else:                                  # the match runs over its own output: repeat the pattern
                pattern = out[at:]
                out += pattern * (n // dist) + pattern[:n % dist]
    except IndexError:
        pass
    raise TexError("A texture's packed data is damaged.")


def lz4_decompress(src, size):
    """One LZ4 block to exactly `size` bytes (pure Python)."""
    out = bytearray()
    _lz4_into(out, src, size)
    if len(out) != size:
        raise TexError("A texture's packed data is damaged.")
    return bytes(out)


def _unlz4(src, size, history=None):
    """One block; history: the bytes before it (linked blocks), or None. Returns the block's bytes."""
    if _lz4 is not None:
        try:
            if history:
                return _lz4.decompress(src, uncompressed_size=size, dict=bytes(history[-LZ4_WINDOW:]))
            return _lz4.decompress(src, uncompressed_size=size)
        except Exception:                          # damaged, or a block shorter than `size`: the careful decoder
            pass
    out = bytearray(history[-LZ4_WINDOW:]) if history else bytearray()
    keep = len(out)
    _lz4_into(out, src, keep + size)
    return bytes(out[keep:])


def _unlz4_blocks(src, size):
    out = bytearray()
    pos = 0
    while True:
        if pos + 4 > len(src):
            raise TexError("A texture's packed data is damaged.")
        n = int.from_bytes(src[pos:pos + 4], "little")
        pos += 4
        if not n:
            break
        if pos + n > len(src) or len(out) >= size:
            raise TexError("A texture's packed data is damaged.")
        out += _unlz4(src[pos:pos + n], min(LZ4_BLOCK, size - len(out)), out)
        pos += n
    if len(out) != size:
        raise TexError("A texture's packed data is damaged.")
    return bytes(out)


def _literal_block(data):
    """One LZ4 block holding `data` as literals: what the game's decoder reads, without compressing."""
    n = len(data)
    if n < 15:
        return bytes([n << 4]) + data
    return bytes([0xF0]) + b"\xff" * ((n - 15) // 255) + bytes([(n - 15) % 255]) + data


def _packed(data):
    """(method, stored bytes) for a chunk the way the game stores one of its size: as it is up to 2 MiB, else in
    512 KiB LZ4 blocks (literal-only), each led by its size, then a 0."""
    if len(data) <= BIG_CHUNK:
        return STORED, data
    parts = []
    for at in range(0, len(data), LZ4_BLOCK):
        block = _literal_block(data[at:at + LZ4_BLOCK])
        parts += [struct.pack("<I", len(block)), block]
    return LZ4_BLOCKS, b"".join(parts) + struct.pack("<I", 0)


def _repacked(data, old, src):
    """data in linked LZ4 blocks like _packed, but each block that holds what it held in `old` (as long as data, packed
    as `src`), and follows the same 64 KiB, keeps its packed bytes: a small change in a big lighting texture then adds
    little to the pack."""
    parts, pos = [], 0
    for at in range(0, len(data), LZ4_BLOCK):
        n = int.from_bytes(src[pos:pos + 4], "little")
        since, end = max(0, at - LZ4_WINDOW), at + LZ4_BLOCK
        same = data[since:end] == old[since:end]
        block = src[pos + 4:pos + 4 + n] if same else _literal_block(data[at:end])
        parts += [struct.pack("<I", len(block)), block]
        pos += 4 + n
    return LZ4_BLOCKS, b"".join(parts) + struct.pack("<I", 0)


# ---- reading --------------------------------------------------------------------------------------------------------

def _damaged(name):
    return TexError(f"{name} is damaged or cut short.")


def _header(head, file_size, name):
    if head[:8] != MAGIC:
        raise TexError(f"{name} is not a texture pack.")
    if len(head) < HEAD:
        raise _damaged(name)
    version, stored, unpacked, count, gap = struct.unpack_from("<5I", head, 8)
    if version != VERSION:
        raise TexError(f"{name} is a kind of texture pack the manager doesn't know.")
    start = HEAD + count * ENTRY + gap
    if start + stored > file_size:
        raise _damaged(name)
    return count, gap, start, stored


def _entry(index, raw, start, end, name):
    tex = raw[:64].split(b"\0", 1)[0].decode("latin-1")
    fmt = struct.unpack_from("<H", raw, 0x12c)[0]
    size, width, height, depth, layers, mips = struct.unpack_from("<IHHHHI", raw, 0x50)
    offset = struct.unpack_from("<I", raw, 0x124)[0]
    chunks, preview, preview_chunk = [], None, None
    for k in range(SLOTS):
        unpacked, stored, rel, at, method, first, count, tag = struct.unpack_from("<IIIIBBBB", raw, 0xc0 + 0x14 * k)
        if not (unpacked or stored):
            continue
        if offset < start or offset + rel + stored > end:
            raise _damaged(name)
        chunk = Chunk(unpacked, stored, rel, at, method != STORED, first, count, method, tag)
        if k and first == 0:               # a record past the first starting at mip 0: the loading preview
            psize, pw, ph = struct.unpack_from("<IHH", raw, 0x50 + 0x20 * k)
            preview, preview_chunk = Level(pw, ph, psize), chunk
        else:
            chunks.append(chunk)
    levels = _levels(fmt, width, height, mips, size, max(1, depth) * max(1, layers))
    return Entry(index, tex, fmt, levels, chunks, bytes(raw), preview, preview_chunk)


def _entries(table, count, start, stored, name):
    return [_entry(i, table[i * ENTRY:(i + 1) * ENTRY], start, start + stored, name) for i in range(count)]


def read_table(path):
    """The entries of a pack from its header and table alone (no texture data is read)."""
    path = Path(path)
    try:
        with open(path, "rb") as f:
            file_size = os.fstat(f.fileno()).st_size
            head = f.read(HEAD)
            count, gap, start, stored = _header(head, file_size, path.name)
            table = f.read(count * ENTRY)
    except OSError:
        raise TexError(f"{path.name} can't be opened.") from None
    return _entries(table, count, start, stored, path.name)


def _layout_records(block, name):
    """[(hash, body)] of a layout block, and the bytes they use."""
    if len(block) < 0x10:
        raise _damaged(name)
    count = struct.unpack_from("<I", block, 0)[0]
    records, pos = [], 0x10
    for _ in range(count):
        if pos + 0x20 > len(block):
            raise _damaged(name)
        end = pos + 0x20 + 0x20 * struct.unpack_from("<I", block, pos + 16)[0]
        if end > len(block):
            raise _damaged(name)
        records.append((bytes(block[pos:pos + 8]), bytes(block[pos + 8:end])))
        pos = end
    return records, pos


class Pack:
    """A whole pack in memory. data: the file's bytes."""

    def __init__(self, path, data):
        self.path = Path(path)
        self.name = self.path.name
        self.data = data
        count, self.gap, self.start, self.stored = _header(data[:HEAD], len(data), self.name)
        self.entries = _entries(data[HEAD:HEAD + count * ENTRY], count, self.start, self.stored, self.name)
        self.layouts, self.layouts_used = _layout_records(data[HEAD + count * ENTRY:self.start], self.name)

    @classmethod
    def read(cls, path):
        path = Path(path)
        try:
            data = path.read_bytes()
        except OSError:
            raise TexError(f"{path.name} can't be opened.") from None
        return cls(path, data)

    def find(self, name):
        """Every entry of that name, any case."""
        low = name.lower()
        return [e for e in self.entries if e.name.lower() == low]

    def _chunk(self, entry, chunk):
        if chunk.method not in (STORED, LZ4, LZ4_BLOCKS):
            raise TexError(f"{entry.name} in {self.name} is packed in a way the manager can't read.")
        at = entry.data_offset + chunk.offset
        src = self.data[at:at + chunk.stored]
        try:
            if chunk.method == LZ4:
                src = _unlz4(src, chunk.unpacked)
            elif chunk.method == LZ4_BLOCKS:
                src = _unlz4_blocks(src, chunk.unpacked)
        except TexError:
            src = b""
        if len(src) != chunk.unpacked:
            raise TexError(f"{entry.name} in {self.name} is damaged.")
        return src

    def unpacked(self, entry):
        """The whole texture (every mip, every layer), block-linear, as the game unpacks it."""
        out = bytearray()
        for chunk in sorted(entry.chunks, key=lambda c: c.unpacked_offset):
            if chunk.unpacked_offset != len(out):
                raise TexError(f"{entry.name} in {self.name} is damaged.")
            out += self._chunk(entry, chunk)
        if len(out) != entry.size:
            raise TexError(f"{entry.name} in {self.name} is damaged.")
        return bytes(out)

    def preview(self, entry):
        """The loading preview's texture, or None."""
        return None if entry.preview_chunk is None else self._chunk(entry, entry.preview_chunk)


# ---- writing --------------------------------------------------------------------------------------------------------

def _layout_body(fmt, width, height, mips):
    """A layout record after its hash, as the game's tool writes it (checked on every layout of the sample)."""
    f = FORMATS[fmt]
    out = bytearray(struct.pack("<8xI12x", mips))
    offset = 0
    for m in range(mips):
        w, h = mip_dims(width, height, m)
        by_blocks = -(-w // f.block_w) * -(-h // f.block_h) * f.block_bytes
        if f.block_w == f.block_h and f.block_w in (1, 4):
            by_texels = w * h * f.block_bytes // (f.block_w * f.block_h)
        else:
            by_texels = by_blocks
        out += struct.pack("<IIHHHHHHIII", offset, by_texels, w, h, 1, 1, -(-w // 4), -(-h // 4), by_blocks, 1, 0)
        offset += by_blocks
    return bytes(out)


LAYOUT_SEED = 0xba5701


def layout_hash(body):
    """The 8 bytes the game files a layout under: XXH64 of its mip records with LAYOUT_SEED. `body` is a layout record
    after its hash (as Pack.layouts holds it): 8 zeros, u32 mips, 12 zeros, then mips * 0x20 bytes of records."""
    mips = struct.unpack_from("<I", body, 8)[0]
    return struct.pack("<Q", xxh64(body[0x18:0x18 + 0x20 * mips], LAYOUT_SEED))


def _md5(data):
    return hashlib.md5(data, usedforsecurity=False).digest()[:8]


class _Replacement:
    """One replaced entry, checked and laid out: its mips padded, chunks packed, table bytes but the offsets."""

    def __init__(self, pack, index, new):
        if not 0 <= index < len(pack.entries):
            raise TexError(f"{pack.name} has no texture number {index}.")
        old = self.old = pack.entries[index]
        light = takes_light(old) and new.fmt == LIGHT
        if not light and not (writable(old.fmt) and writable(new.fmt)):
            raise TexError("This texture uses a format the manager can't change yet.")
        if not light and (old.depth > 1 or old.layers > 1):
            raise TexError(f"{old.name} in {pack.name} is a layered texture the manager can't change.")
        self.layers = max(1, old.layers)
        if new.layers != self.layers or light and [tuple(v[:2]) for v in new.levels] != [(old.width, old.height)]:
            raise TexError(f"The new {old.name} must have the size and layers of the game's own.")
        if not new.levels:
            raise TexError(f"The new {old.name} has no pictures to put in.")
        width, height = new.levels[0][:2]
        if not (0 < width < 0x10000 and 0 < height < 0x10000):
            raise TexError(f"The new {old.name} is too big for a texture pack.")
        if len(new.levels) > max_mips(width, height) or len(new.avg_rgba) != 4:
            raise TexError(f"The new {old.name} can't be put in a texture pack.")
        mips = []
        for m, (w, h, data) in enumerate(new.levels):
            if (w, h) != mip_dims(width, height, m):
                raise TexError(f"The new {old.name}'s smaller copies don't halve in size.")
            mips.append(self._padded(old.name, new.fmt, w, h, data, height, self.layers))
        self.fmt, self.width, self.height, self.mips = new.fmt, width, height, mips
        self.sizes = [len(d) for d in mips]
        self.plan = chunk_plan(self.sizes)
        self.chunks = []                       # (method, stored bytes, unpacked, unpacked offset, first, count)
        for first, count in self.plan:
            chunk = b"".join(mips[first:first + count])
            was = old.chunks[0]
            if light and was.method == LZ4_BLOCKS and was.unpacked == len(chunk) > BIG_CHUNK:
                at = old.data_offset + was.offset
                method, payload = _repacked(chunk, pack.unpacked(old), pack.data[at:at + was.stored])
            else:
                method, payload = _packed(chunk)
            self.chunks.append((method, payload, sum(self.sizes[first:first + count]), sum(self.sizes[:first]),
                                first, count))
        self.preview = None
        if new.preview is not None:
            pw, ph, pdata = new.preview
            if not (0 < pw <= MAX_PREVIEW and 0 < ph <= MAX_PREVIEW):
                raise TexError(f"The new {old.name}'s loading preview must be at most {MAX_PREVIEW} pixels a side.")
            self.preview = (pw, ph, self._padded(old.name, new.fmt, pw, ph, pdata))
        self.avg = tuple(float(x) for x in new.avg_rgba)

    @staticmethod
    def _padded(name, fmt, w, h, data, top=None, layers=1):
        size = mip_size(fmt, w, h, top) * layers
        if len(data) > size:
            raise TexError(f"The new {name} has more data than its size holds.")
        return bytes(data) + bytes(size - len(data))

    def layouts(self):
        """(width, height, mips) of each main slot."""
        return [(*mip_dims(self.width, self.height, first), len(self.mips) - first) for first, _ in self.plan]

    def blob_and_raw(self, layout_hashes):
        """This entry's data (chunks 16-aligned) and its table bytes with offset 0."""
        old = self.old
        e = bytearray(old.raw)
        tags = [old.raw[0xc0 + 0x14 * k + 19] if any(old.raw[0xc0 + 0x14 * k:0xc0 + 0x14 * k + 8]) else 0
                for k in range(SLOTS)]
        e[0x40:0xc0] = bytes(0x80)
        e[0xc0:0x110] = bytes(0x50)
        blob = bytearray()
        for k, (method, payload, unpacked, at, first, count) in enumerate(self.chunks):
            w, h = mip_dims(self.width, self.height, first)
            struct.pack_into("<8s8sIHHHHI", e, 0x40 + 0x20 * k, _md5(b"".join(self.mips[first:])),
                             layout_hashes[k], sum(self.sizes[first:]), w, h, 1, self.layers, len(self.mips) - first)
            struct.pack_into("<IIIIBBBB", e, 0xc0 + 0x14 * k, unpacked, len(payload), len(blob), at, method,
                             first, count, tags[k])
            blob += payload + bytes(-len(payload) % 16)
        if self.preview:
            pw, ph, pdata = self.preview
            method, payload = _packed(pdata)
            k = PREVIEW_SLOT
            struct.pack_into("<8s8sIHHHHI", e, 0x40 + 0x20 * k, _md5(pdata), bytes(8), len(pdata), pw, ph, 1, 1, 1)
            struct.pack_into("<IIIIBBBB", e, 0xc0 + 0x14 * k, len(pdata), len(payload), len(blob), 0, method,
                             0, 1, tags[k])
            blob += payload + bytes(-len(payload) % 16)
            e[0x137] |= 0x40
        else:
            e[0x137] &= ~0x40 & 0xFF
        if e[0x121] & 0x08:                    # the pack keeps averages for this entry
            struct.pack_into("<4f", e, 0x110, *self.avg)
            e[0x121] = (e[0x121] & ~1 & 0xFF) | (self.avg[3] < 1.0)
        struct.pack_into("<H", e, 0x12c, self.fmt)
        e[0x130] = len(self.chunks)
        return bytes(blob), e

    def unpacked_change(self):
        return sum(c[2] for c in self.chunks) - sum(c.unpacked for c in self.old.chunks)


def write(pack, replaced, out):
    """Writes `pack` to `out` with the entries in `replaced` ({index: NewEntry}) replaced. Every other entry keeps its
    table bytes and its data bytes (only its data offset moves, when a new layout makes the layout block longer);
    replaced entries' new data goes after the old data, which stays where it was, unused. With nothing replaced the
    file comes out byte for byte the same. Refused before anything is written: a texture whose format is not
    writable() (ASTC 0x59, 0x14) or is layered, but for new light in a lighting texture (takes_light()), a preview
    over MAX_PREVIEW a side, mips that don't halve or hold too much. Written to a temporary file next to `out`, synced to disk, then put in its place."""
    out = Path(out)
    reps = {i: _Replacement(pack, i, new) for i, new in sorted(replaced.items())}

    count = len(pack.entries)
    known = {body: h for h, body in pack.layouts}
    taken = set(known.values())
    added, n_added, slot_hashes = bytearray(), 0, {}
    for i, rep in reps.items():
        hashes = []
        for w, h, mips in rep.layouts():
            body = _layout_body(rep.fmt, w, h, mips)
            if body not in known:
                new_hash = layout_hash(body)   # the game files it under this value, so no other will do
                if new_hash in taken or not any(new_hash):
                    raise TexError(f"The new {rep.old.name} needs a texture layout {pack.name} can't hold.")
                known[body] = new_hash
                taken.add(new_hash)
                added += new_hash + body
                n_added += 1
            hashes.append(known[body])
        slot_hashes[i] = hashes

    # the layout block: new layouts go in its spare bytes, or it grows and every entry's data moves along
    block = bytearray(pack.data[HEAD + count * ENTRY:pack.start])
    used = pack.layouts_used + len(added)
    gap = max(pack.gap, used)
    shift = gap - pack.gap
    if added:
        block[pack.layouts_used:used] = added
        block += bytes(gap - len(block))
        struct.pack_into("<II", block, 0, len(pack.layouts) + n_added, gap)
    table = bytearray(pack.data[HEAD:HEAD + count * ENTRY])
    if shift:   # only offsets into the data move: an entry with no data (offset 0) keeps its offset
        for i in range(count):
            at = i * ENTRY + 0x124
            offset = struct.unpack_from("<I", table, at)[0]
            if offset >= pack.start:
                struct.pack_into("<I", table, at, offset + shift)

    data_end = pack.start + pack.stored
    pad = -pack.stored % 16 if reps else 0
    start = pack.start + shift
    offset = start + pack.stored + pad
    tail, unpacked_change = [], 0
    for i, rep in reps.items():
        blob, raw = rep.blob_and_raw(slot_hashes[i])
        if offset + len(blob) >= 1 << 32:
            raise TexError(f"{pack.name} would grow past 4 GB with these textures.")
        struct.pack_into("<I", raw, 0x124, offset)
        table[i * ENTRY:(i + 1) * ENTRY] = raw
        tail.append(blob)
        offset += len(blob)
        unpacked_change += rep.unpacked_change()
    head = bytearray(pack.data[:HEAD])
    if reps:
        unpacked = struct.unpack_from("<I", head, 0x10)[0] + unpacked_change
        if offset + len(pack.data) - data_end >= 1 << 32 or not 0 <= unpacked < 1 << 32:
            raise TexError(f"{pack.name} would grow past 4 GB with these textures.")
        struct.pack_into("<III", head, 0x0c, offset - start, unpacked, count)
        struct.pack_into("<I", head, 0x18, gap)

    tmp = out.with_name(out.name + ".part")
    data = memoryview(pack.data)
    try:
        with open(tmp, "wb") as f:
            for part in (head, table, block, data[pack.start:data_end], bytes(pad), *tail, data[data_end:]):
                f.write(part)
            f.flush()
            os.fsync(f.fileno())               # on disk before it takes the game file's place
        os.replace(tmp, out)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise TexError(f"{out.name} can't be saved.") from None
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
