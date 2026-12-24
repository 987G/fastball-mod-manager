"""TX12 texture packs: table, levels, chunks, LZ4 and stored data, byte-identical rewrite, replaced entries.

Every pack here is written by hand by make_pack() below, from the layout in app/tex/tx12.py's docstring (worked
out from the game's packs); no game data is used.
"""
import hashlib
import importlib.util
import os
import random
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.tex import tx12
from app.tex.xxh64 import xxh64

BLOCKS = {0x02: (1, 1, 4), 0x05: (4, 4, 8), 0x06: (4, 4, 16), 0x0D: (4, 4, 8), 0x07: (4, 4, 16), 0x13: (4, 4, 8),
          0x14: (4, 4, 16), 0x15: (4, 4, 16), 0x16: (4, 4, 16), 0x59: (6, 6, 16)}
KIB = 1024
MIB = 1024 * KIB


def block_height(rows, top_rows=None):
    """GOBs per block, written out the way the tegra_swizzle crate has NVN's rule (block_height_mip0, then
    mip_block_height for a smaller mip)."""
    top = rows if top_rows is None else top_rows
    bh = next((b for b, need in ((16, 128), (8, 64), (4, 32), (2, 16)) if top + top // 2 >= need), 1)
    while rows <= (bh // 2) * 8 and bh > 1:
        bh //= 2
    return bh


def mip_size(fmt, w, h, top=None):
    """Tegra block-linear size of one mip: GOBs of 64 bytes x 8 rows, blocks up to 16 GOBs tall. top: mip 0's
    height, for a smaller mip."""
    bx, by, bpb = BLOCKS[fmt]
    cols, rows = -(-w // bx), -(-h // by)
    bh = block_height(rows, top and -(-top // by))
    return -(-cols * bpb // 64) * -(-rows // (8 * bh)) * bh * 512


def dims(w, h, m):
    return max(1, w >> m), max(1, h >> m)


def chain(fmt, w, h, mips):
    return [mip_size(fmt, *dims(w, h, m), h) for m in range(mips)]


def layout_body(fmt, w, h, mips):
    """A layout record after its 8-byte hash."""
    bx, by, bpb = BLOCKS[fmt]
    out = bytearray(struct.pack("<8xI12x", mips))
    off = 0
    for m in range(mips):
        mw, mh = dims(w, h, m)
        by_blocks = -(-mw // bx) * -(-mh // by) * bpb
        by_texels = mw * mh * bpb // (bx * by) if bx in (1, 4) else by_blocks
        out += struct.pack("<IIHHHHHHIII", off, by_texels, mw, mh, 1, 1, -(-mw // 4), -(-mh // 4), by_blocks, 1, 0)
        off += by_blocks
    return bytes(out)


def stock_layout_hash(body):
    """How the game's own packs file a layout (49 of 49 stock layouts checked): XXH64 of its mip records (after the
    record's 0x20-byte head, i.e. body[0x18:]) with seed 0xba5701."""
    mips = struct.unpack_from("<I", body, 8)[0]
    return struct.pack("<Q", xxh64(body[0x18:0x18 + 0x20 * mips], 0xba5701))


def ext(out, n):
    while n >= 255:
        out.append(255)
        n -= 255
    out.append(n)


def lz4_block(seqs):
    """An LZ4 block written by hand: seqs = [(literals, offset, match length), ..., (last literals, 0, 0)]."""
    out = bytearray()
    for lit, off, ml in seqs:
        m = ml - 4 if ml else 0
        out.append((min(len(lit), 15) << 4) | min(m, 15))
        if len(lit) >= 15:
            ext(out, len(lit) - 15)
        out += lit
        if ml:
            out += struct.pack("<H", off)
            if m >= 15:
                ext(out, m - 15)
    return bytes(out)


def lz4_expand(seqs):
    """What those sequences stand for, one byte at a time (the test's own reference)."""
    out = bytearray()
    for lit, off, ml in seqs:
        out += lit
        for _ in range(ml):
            out.append(out[-off])
    return bytes(out)


def literal_block(data):
    return lz4_block([(data, 0, 0)])


def periodic_blocks(period, total):
    """Linked 512 KiB LZ4 blocks (the game's chunks over 2 MiB) of a pattern repeating every len(period) bytes;
    every block after the first starts with a match reaching back into the block before it."""
    data = (period * (total // len(period) + 1))[:total]
    out = bytearray()
    for start in range(0, total, 512 * KIB):
        end = min(start + 512 * KIB, total)
        lead = period if start == 0 else b""
        body = end - start - len(lead) - 12
        blk = lz4_block([(lead, len(period), body), (data[end - 12:end], 0, 0)])
        out += struct.pack("<I", len(blk)) + blk
    return data, bytes(out + struct.pack("<I", 0))


def stored(data):
    return 0, data


def lz4_literals(data):
    return 1, literal_block(data)


def spec(name, fmt, w, h, mips, chunks, preview=None, average=None, data=None, layers=1):
    """One entry of make_pack: chunks = [(first mip, mip count, (method, stored bytes))]; preview = (w, h, (method,
    stored bytes)); data = the unpacked texture the chunks stand for (kept for the test's checks);
    layers: a one-mip texture's, its data back to back."""
    return dict(name=name, fmt=fmt, w=w, h=h, mips=mips, chunks=chunks, preview=preview, average=average, data=data,
                layers=layers)


def make_pack(path, specs, trailer=b"", slack=0, stale=b""):
    """Writes a TX12 pack by hand. slack: spare bytes after the layout block (a pack a tool rewrote); stale: unused
    data before the first entry's (old data a rewrite left behind); trailer: bytes after the data."""
    layouts, order = {}, []

    def layout(fmt, w, h, mips):
        key = layout_body(fmt, w, h, mips)
        if key not in layouts:
            layouts[key] = stock_layout_hash(key)
            order.append(key)
        return layouts[key]

    table, data, unpacked = bytearray(), bytearray(stale), 0
    entry_data = []
    for s in specs:
        e = bytearray(0x140)
        e[:len(s["name"])] = s["name"].encode()
        sizes = chain(s["fmt"], s["w"], s["h"], s["mips"])
        blob, rel = bytearray(), []
        pieces = list(s["chunks"]) + ([(0, 1, s["preview"][2])] if s["preview"] else [])
        for first, count, (method, payload) in pieces:
            rel.append(len(blob))
            blob += payload + bytes(-len(payload) % 16)
        for k, (first, count, (method, payload)) in enumerate(s["chunks"]):
            mw, mh = dims(s["w"], s["h"], first)
            un = sum(sizes[first:first + count]) * s["layers"]
            unpacked += un
            struct.pack_into("<8s8sIHHHHI", e, 0x40 + 0x20 * k, hashlib.md5(b"%s%d" % (e[:64], k)).digest()[:8],
                             layout(s["fmt"], mw, mh, s["mips"] - first), sum(sizes[first:]) * s["layers"], mw, mh, 1,
                             s["layers"], s["mips"] - first)
            struct.pack_into("<IIIIBBBB", e, 0xc0 + 0x14 * k, un, len(payload), rel[k], sum(sizes[:first]), method,
                             first, count, 9 + k)
        if s["preview"]:
            pw, ph, (method, payload) = s["preview"]
            struct.pack_into("<8s8sIHHHHI", e, 0xa0, b"preview!", bytes(8), mip_size(s["fmt"], pw, ph), pw, ph,
                             1, 1, 1)
            struct.pack_into("<IIIIBBBB", e, 0xfc, mip_size(s["fmt"], pw, ph), len(payload), rel[-1], 0, method,
                             0, 1, 5)
        if s["average"]:
            struct.pack_into("<4f", e, 0x110, *s["average"])
            e[0x120:0x124] = bytes([0, 0x08 | (s["average"][3] < 1), 0x02, 0])
        else:
            e[0x120:0x124] = bytes([0, 0, 0x40, 0])
        struct.pack_into("<IIHBB", e, 0x124, 0, 0x200, s["fmt"], 2 if s["layers"] == 1 else 7, 0)
        e[0x130:0x138] = bytes([len(s["chunks"]), 0xFF, 1, 0, 1, 1, 3, 0x40 if s["preview"] else 0])
        entry_data.append((e, blob))
        table += e
    count = len(specs)
    lay = bytearray()
    for key in order:
        lay += layouts[key] + key
    gap = 0x10 + len(lay) + slack
    start = 0x30 + count * 0x140 + gap
    for i, (e, blob) in enumerate(entry_data):
        struct.pack_into("<I", table, i * 0x140 + 0x124, start + len(data))
        data += blob
    head = b"TX12NSW\0" + struct.pack("<IIIII", 0xC, len(data), unpacked, count, gap) + bytes(4)
    head += bytes.fromhex("1122334455667788") + bytes(8)
    block = struct.pack("<II8x", len(order), gap) + lay + bytes(slack)
    out = head + table + block + data + trailer
    Path(path).write_bytes(out)
    return out


def rand(seed, n):
    return random.Random(seed).randbytes(n)


class PackTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def mixed_pack(self, **kw):
        """Three entries the way the game stores them: a BC3 jersey with three chunks and a preview, a BC1 swatch in
        one stored chunk, an RGBA8 palette; plus a second 'swatch' (names repeat in the game's packs)."""
        js = chain(0x07, 512, 256, 9)
        jersey = rand(1, sum(js))
        jersey_chunks = [(0, 1, lz4_literals(jersey[:js[0]])),
                         (1, 1, stored(jersey[js[0]:js[0] + js[1]])),
                         (2, 7, lz4_literals(jersey[js[0] + js[1]:]))]
        preview = rand(2, mip_size(0x07, 32, 16))
        sw = rand(3, sum(chain(0x0D, 8, 4, 3)))
        pal = rand(4, mip_size(0x02, 32, 1))
        sw2 = rand(5, len(sw))
        specs = [spec("jersey-color", 0x07, 512, 256, 9, jersey_chunks, (32, 16, stored(preview)),
                      (0.25, 0.5, 0.75, 1.0), jersey),
                 spec("Swatch", 0x0D, 8, 4, 3, [(0, 3, stored(sw))], data=sw),
                 spec("colorpalette", 0x02, 32, 1, 1, [(0, 1, lz4_literals(pal))], data=pal),
                 spec("swatch", 0x0D, 8, 4, 3, [(0, 3, lz4_literals(sw2))], data=sw2)]
        path = self.dir / "MIXED.TEX"
        raw = make_pack(path, specs, **kw)
        return path, raw, specs, preview


class TestTx12(PackTest):
    def test_block_height_is_nvns(self):
        # rows of blocks -> GOBs per block of a mip 0: the thresholds, and the heights the old rule (the smallest
        # power of two covering the rows) got wrong: 160, 300 and 144 pixels of BC7, 40 pixels, 17 rows of RGBA8
        for rows, block in ((1, 1), (8, 1), (10, 1), (11, 2), (16, 2), (17, 2), (21, 2), (22, 4), (32, 4), (36, 4),
                            (40, 4), (42, 4), (43, 8), (64, 8), (75, 8), (85, 8), (86, 16), (128, 16), (512, 16)):
            with self.subTest(rows=rows):
                self.assertEqual(tx12.block_gobs(rows), block)
        # a height that is a power of two keeps what it had, at every mip
        for top in (4, 8, 16, 32, 64, 128, 256, 512, 1024):
            for m in range(top.bit_length()):
                rows = top >> m
                with self.subTest(top=top, rows=rows):
                    self.assertEqual(tx12.block_gobs(rows, top), min(16, max(1, rows // 8)))
        # a smaller mip starts from mip 0's block: 20 rows under a 40-row mip 0 stay at 4 (alone they would get 2)
        self.assertEqual(tx12.block_gobs(20, 40), 4)
        self.assertEqual(tx12.block_gobs(20), 2)
        self.assertEqual([tx12.block_gobs(r, 75) for r in (75, 38, 19, 10, 5, 3, 2, 1)], [8, 8, 4, 2, 1, 1, 1, 1])
        for top in range(1, 600):
            for m in range(top.bit_length()):
                rows = max(1, top >> m)
                self.assertEqual(tx12.block_gobs(rows, top), block_height(rows, top), (rows, top))

    def test_mip_size_same_bytes_as_before(self):
        # the block height changes where a mip's bytes go, never how many there are: a pack reads as it did
        def old(fmt, w, h):
            bx, by, bpb = BLOCKS[fmt]
            cols, rows = -(-w // bx), -(-h // by)
            gobs, bh = -(-rows // 8), 1
            while bh < gobs and bh < 16:
                bh *= 2
            return -(-cols * bpb // 64) * -(-rows // (8 * bh)) * bh * 512
        for fmt in (0x02, 0x0D, 0x16):
            for w, h in ((1200, 160), (1600, 300), (1024, 144), (256, 256), (33, 17), (40, 600), (5, 3)):
                for m in range(max(w, h).bit_length()):
                    mw, mh = dims(w, h, m)
                    with self.subTest(fmt=fmt, w=w, h=h, m=m):
                        self.assertEqual(tx12.mip_size(fmt, mw, mh, h), old(fmt, mw, mh))
                        self.assertEqual(tx12.mip_size(fmt, mw, mh, h), mip_size(fmt, mw, mh, h))

    def test_reads_table_levels_chunks(self):
        path, raw, specs, _ = self.mixed_pack()
        pack = tx12.Pack.read(path)
        self.assertEqual([e.name for e in pack.entries], ["jersey-color", "Swatch", "colorpalette", "swatch"])
        jersey = pack.entries[0]
        self.assertEqual((jersey.index, jersey.fmt), (0, 0x07))
        self.assertEqual([(lv.width, lv.height) for lv in jersey.levels],
                         [dims(512, 256, m) for m in range(9)])
        self.assertEqual([lv.size for lv in jersey.levels], chain(0x07, 512, 256, 9))
        self.assertEqual([(c.first_level, c.level_count, c.lz4, c.unpacked_offset) for c in jersey.chunks],
                         [(0, 1, True, 0), (1, 1, False, 128 * KIB), (2, 7, True, 160 * KIB)])
        self.assertEqual(jersey.chunks[1].stored, 32 * KIB)
        first_stored = len(specs[0]["chunks"][0][2][1])
        self.assertEqual(jersey.chunks[1].offset, -(-first_stored // 16) * 16)
        self.assertEqual((jersey.preview.width, jersey.preview.height), (32, 16))
        self.assertEqual(jersey.raw, raw[0x30:0x30 + 0x140])
        self.assertEqual((jersey.width, jersey.height, jersey.mips), (512, 256, 9))
        self.assertEqual(jersey.average, (0.25, 0.5, 0.75, 1.0))
        swatch = pack.entries[1]
        self.assertEqual((swatch.fmt, len(swatch.chunks), swatch.preview, swatch.average), (0x0D, 1, None, None))
        self.assertEqual([lv.size for lv in swatch.levels], [512, 512, 512])
        self.assertEqual([e.index for e in pack.find("SWATCH")], [1, 3])
        self.assertEqual(pack.find("nothing"), [])
        self.assertEqual(tx12.read_table(path), pack.entries)

    def test_read_table_never_reads_the_data(self):
        path, raw, specs, _ = self.mixed_pack()
        start = 0x30 + 4 * 0x140 + struct.unpack_from("<I", raw, 0x18)[0]
        path.write_bytes(raw[:start] + bytes(len(raw) - start))        # data zeroed: LZ4 chunks can't decode
        entries = tx12.read_table(path)
        self.assertEqual(len(entries), 4)
        with self.assertRaises(tx12.TexError):
            tx12.Pack.read(path).unpacked(entries[0])

    def test_unknown_format_still_reads(self):
        data = rand(7, 4 * KIB)
        path = self.dir / "ODD.TEX"
        make_pack(path, [spec("strange", 0x07, 64, 64, 1, [(0, 1, stored(data))])])
        raw = bytearray(path.read_bytes())
        struct.pack_into("<H", raw, 0x30 + 0x12c, 0x77)
        path.write_bytes(raw)
        entry = tx12.read_table(path)[0]
        self.assertEqual((entry.fmt, entry.width, entry.height, entry.size), (0x77, 64, 64, 4 * KIB))
        self.assertEqual(tx12.Pack.read(path).unpacked(entry), data)

    def test_unpacks_lz4_and_stored_chunks(self):
        seqs = [(b"0123456789abcdef" * 2, 16, 40),            # a match overlapping its own output
                (b"x", 1, 300),                              # a run: offset 1, long match (length bytes)
                (rand(9, 700), 333, 19),                     # long literals (several length bytes)
                (b"", 1024, 4),
                (rand(10, 2048 - 32 - 40 - 1 - 300 - 700 - 19 - 4), 0, 0)]
        data = lz4_expand(seqs)
        self.assertEqual(len(data), 2048)
        self.assertEqual(mip_size(0x16, 64, 32), 2048)
        rest = rand(11, sum(chain(0x16, 64, 32, 3)[1:]))
        path = self.dir / "LZ.TEX"
        make_pack(path, [spec("lz", 0x16, 64, 32, 3, [(0, 1, (1, lz4_block(seqs))), (1, 2, stored(rest))],
                              preview=(4, 4, (1, literal_block(b"p" * 512))))])
        pack = tx12.Pack.read(path)
        entry = pack.entries[0]
        self.assertEqual(pack.unpacked(entry), data + rest)
        self.assertEqual(pack.preview(entry), b"p" * 512)
        self.assertEqual(tx12.lz4_decompress(lz4_block(seqs), 2048), data)
        with self.assertRaises(tx12.TexError):
            tx12.lz4_decompress(lz4_block(seqs)[:-5], 2048)          # cut short
        with self.assertRaises(tx12.TexError):
            tx12.lz4_decompress(lz4_block([(b"ab", 9, 8), (b"12345", 0, 0)]), 15)   # reaches before the start

    @unittest.skipUnless(importlib.util.find_spec("lz4"), "lz4 module not installed")
    def test_lz4_module_and_pure_python_agree(self):
        import lz4.block
        data = rand(12, 300) * 50
        packed = lz4.block.compress(data, store_size=False)
        self.assertEqual(tx12.lz4_decompress(packed, len(data)), data)

    def test_big_chunk_in_512k_blocks(self):
        period = rand(13, 4096)
        data, packed = periodic_blocks(period, 4 * MIB)
        path = self.dir / "BIG.TEX"
        make_pack(path, [spec("big", 0x16, 2048, 2048, 1, [(0, 1, (10, packed))])])
        pack = tx12.Pack.read(path)
        entry = pack.entries[0]
        self.assertEqual(entry.chunks[0].unpacked, 4 * MIB)
        self.assertEqual(pack.unpacked(entry), data)

        big = rand(14, mip_size(0x16, 2048, 1024))                   # 2 MiB: one stored chunk
        bigger = rand(15, mip_size(0x16, 2048, 2048))                # 4 MiB: 512 KiB blocks
        out = self.dir / "OUT.TEX"
        tx12.write(pack, {0: tx12.NewEntry(0x16, [(2048, 2048, bigger)], None, (0.5, 0.5, 0.5, 1.0))}, out)
        back = tx12.Pack.read(out)
        chunk = back.entries[0].chunks[0]
        self.assertEqual((chunk.unpacked, chunk.lz4, chunk.method), (4 * MIB, True, 10))
        at = back.entries[0].data_offset + chunk.offset
        blob = back.data[at:at + chunk.stored]
        pos, blocks = 0, []
        while True:
            n = struct.unpack_from("<I", blob, pos)[0]
            pos += 4
            if not n:
                break
            blocks.append(tx12.lz4_decompress(blob[pos:pos + n], 512 * KIB))
            pos += n
        self.assertEqual(pos, chunk.stored)
        self.assertEqual(len(blocks), 8)
        self.assertEqual(b"".join(blocks), bigger)
        self.assertEqual(back.unpacked(back.entries[0]), bigger)

        tx12.write(pack, {0: tx12.NewEntry(0x16, [(2048, 1024, big)], None, (0.5, 0.5, 0.5, 1.0))}, out)
        chunk = tx12.read_table(out)[0].chunks[0]
        self.assertEqual((chunk.unpacked, chunk.stored, chunk.method), (2 * MIB, 2 * MIB, 0))

    def test_rewrite_without_changes_is_identical(self):
        period = rand(16, 4096)
        data, packed = periodic_blocks(period, 3 * MIB)
        for n, kw in enumerate([{}, {"slack": 0x7d0, "stale": rand(17, 4096), "trailer": bytes(32) * 4}]):
            path = self.dir / f"SAME{n}.TEX"
            specs = self.mixed_pack()[2] + [spec("big", 0x16, 2048, 1536, 1, [(0, 1, (10, packed))])]
            original = make_pack(path, specs, **kw)
            out = self.dir / f"SAME{n}.OUT"
            tx12.write(tx12.Pack.read(path), {}, out)
            self.assertEqual(out.read_bytes(), original)

    def test_replace_one_entry_others_untouched(self):
        path, raw, specs, _ = self.mixed_pack(stale=rand(18, 256), trailer=b"T" * 64)
        pack = tx12.Pack.read(path)
        sw = rand(19, sum(chain(0x0D, 8, 4, 3)))
        new = tx12.NewEntry(0x0D, [(8, 4, sw[:512]), (4, 2, sw[512:1024]), (2, 1, sw[1024:])], None,
                            (0.1, 0.2, 0.3, 1.0))
        out = self.dir / "OUT.TEX"
        tx12.write(pack, {1: new}, out)
        back = tx12.Pack.read(out)
        for i in (0, 2, 3):
            self.assertEqual(back.entries[i].raw, pack.entries[i].raw)
            self.assertEqual(back.unpacked(back.entries[i]), specs[i]["data"])
        self.assertEqual(back.preview(back.entries[0]), pack.preview(pack.entries[0]))
        old_end = len(raw) - 64
        self.assertEqual(back.data[0x30 + 4 * 0x140:old_end], raw[0x30 + 4 * 0x140:old_end])  # layouts, old data
        self.assertEqual(back.data[-64:], b"T" * 64)
        self.assertEqual(back.unpacked(back.entries[1]), sw)
        self.assertGreaterEqual(back.entries[1].data_offset, old_end)

    def test_replaced_entry_reads_back(self):
        path, raw, specs, _ = self.mixed_pack(stale=rand(20, 512))
        pack = tx12.Pack.read(path)
        sizes = chain(0x07, 1024, 512, 10)                           # 2x the jersey, one mip more
        mips = [(*dims(1024, 512, m), rand(30 + m, sizes[m])) for m in range(10)]
        mips[9] = (2, 1, mips[9][2][:16])                            # a short last mip is padded with zeros
        preview = rand(40, mip_size(0x07, 32, 16))
        out = self.dir / "OUT.TEX"
        tx12.write(pack, {0: tx12.NewEntry(0x07, mips, (32, 16, preview), (0.25, 0.375, 0.625, 0.5))}, out)
        back = tx12.Pack.read(out)
        e = back.entries[0]
        self.assertEqual((e.name, e.fmt, e.width, e.height, e.mips), ("jersey-color", 0x07, 1024, 512, 10))
        self.assertEqual([lv.size for lv in e.levels], sizes)
        self.assertEqual([(c.first_level, c.level_count, c.method) for c in e.chunks],
                         [(0, 1, 0), (1, 1, 0), (2, 8, 0)])                     # 512 KiB, 128 KiB, the rest
        whole = b"".join(d for _, _, d in mips[:9]) + mips[9][2] + bytes(sizes[9] - 16)
        self.assertEqual(back.unpacked(e), whole)
        self.assertEqual(back.preview(e), preview)
        self.assertEqual(e.average, (0.25, 0.375, 0.625, 0.5))
        self.assertEqual(e.raw[0x121] & 1, 1)                                   # average alpha below 1
        self.assertEqual(e.raw[0x130], 3)
        self.assertEqual(e.raw[0x137] & 0x40, 0x40)
        self.assertEqual([e.raw[0xc0 + 0x14 * k + 19] for k in range(4)], [9, 10, 11, 5])   # tags kept
        self.assertEqual(e.raw[0x40:0x48], hashlib.md5(whole, usedforsecurity=False).digest()[:8])
        self.assertEqual(e.raw[0x128:0x12c] + e.raw[0x12e:0x130] + e.raw[0x132:0x137],
                         pack.entries[0].raw[0x128:0x12c] + pack.entries[0].raw[0x12e:0x130]
                         + pack.entries[0].raw[0x132:0x137])
        # every slot's layout is in the layout block and says what the game's tool writes
        gap = struct.unpack_from("<I", back.data, 0x18)[0]
        block = back.data[0x30 + 4 * 0x140:][:gap]
        count, size = struct.unpack_from("<II", block, 0)
        self.assertEqual(size, gap)
        found, pos = {}, 0x10
        for _ in range(count):
            mc = struct.unpack_from("<I", block, pos + 16)[0]
            found[block[pos:pos + 8]] = block[pos + 8:pos + 0x20 + 0x20 * mc]
            pos += 0x20 + 0x20 * mc
        for k, first in enumerate((0, 1, 2)):
            slot_hash = e.raw[0x48 + 0x20 * k:0x50 + 0x20 * k]
            body = found[slot_hash]
            self.assertEqual(body, layout_body(0x07, *dims(1024, 512, first), 10 - first))
        # the game files a layout under XXH64 of its records and looks the slots up by the stored value: every
        # layout (the new ones too) must carry exactly that hash, non-zero and each once
        for h, body in found.items():
            self.assertEqual(h, stock_layout_hash(body))
            self.assertTrue(any(h))
        self.assertEqual(len(found), count)
        for i in (1, 2, 3):                                            # moved by the bigger layout block, same bytes
            self.assertEqual(back.entries[i].raw[:0x124] + back.entries[i].raw[0x128:],
                             pack.entries[i].raw[:0x124] + pack.entries[i].raw[0x128:])
            self.assertEqual(back.unpacked(back.entries[i]), specs[i]["data"])
        stored_total, unpacked_total = struct.unpack_from("<II", back.data, 0x0c)
        self.assertEqual(len(back.data), 0x30 + 4 * 0x140 + gap + stored_total)
        self.assertEqual(unpacked_total, sum(c.unpacked for x in back.entries for c in x.chunks))

    def test_growing_layout_block_keeps_an_empty_entrys_offset(self):
        """An entry with no data at offset 0 keeps offset 0 when a new layout moves every entry's data along."""
        data = rand(80, mip_size(0x07, 64, 64))
        path = self.dir / "EMPTY.TEX"
        raw = bytearray(make_pack(path, [spec("tile", 0x07, 64, 64, 1, [(0, 1, stored(data))], data=data),
                                         spec("blank", 0x07, 64, 64, 1, [])]))
        struct.pack_into("<I", raw, 0x30 + 0x140 + 0x124, 0)
        path.write_bytes(raw)
        pack = tx12.Pack.read(path)
        self.assertEqual((pack.entries[1].data_offset, pack.entries[1].chunks), (0, []))
        sizes = chain(0x07, 128, 128, 1)
        out = self.dir / "OUT.TEX"
        tx12.write(pack, {0: tx12.NewEntry(0x07, [(128, 128, rand(81, sizes[0]))], None, (1, 1, 1, 1))}, out)
        back = tx12.Pack.read(out)
        self.assertGreater(struct.unpack_from("<I", back.data, 0x18)[0], pack.gap)   # the layout block grew
        self.assertEqual(back.entries[1].data_offset, 0)
        self.assertEqual(back.entries[1].raw, pack.entries[1].raw)
        self.assertEqual(back.unpacked(back.entries[0]), rand(81, sizes[0]))

    def test_stock_built_layouts_verify(self):
        """A pack whose layouts are filed the stock way: layout_hash() gives back every stored hash."""
        path, _, _, _ = self.mixed_pack()
        pack = tx12.Pack.read(path)
        self.assertGreaterEqual(len(pack.layouts), 5)
        for h, body in pack.layouts:
            self.assertEqual(tx12.layout_hash(body), h)

    def test_2x_replacement_layout_hash_is_xxh64_of_its_records(self):
        path, raw, _, _ = self.mixed_pack()
        pack = tx12.Pack.read(path)
        sizes = chain(0x07, 1024, 512, 10)
        out = self.dir / "OUT.TEX"
        tx12.write(pack, {0: tx12.NewEntry(0x07, [(*dims(1024, 512, m), rand(60 + m, sizes[m]))
                                                  for m in range(10)], None, (1, 1, 1, 1))}, out)
        back = tx12.Pack.read(out)
        bodies = dict(back.layouts)
        top = back.entries[0].raw[0x48:0x50]                   # slot 0: the 1024x512 layout the pack never had
        self.assertNotIn(top, dict(pack.layouts))
        records = bodies[top][0x18:]
        self.assertEqual(len(records), 10 * 0x20)
        self.assertEqual(top, struct.pack("<Q", xxh64(records, 0xba5701)))

    def test_layout_hash_clash_or_zero_refuses(self):
        path, raw, _, _ = self.mixed_pack()
        pack = tx12.Pack.read(path)
        sizes = chain(0x07, 1024, 512, 10)
        new = tx12.NewEntry(0x07, [(*dims(1024, 512, m), rand(70 + m, sizes[m])) for m in range(10)], None,
                            (1, 1, 1, 1))
        out = self.dir / "OUT.TEX"
        for value in (pack.layouts[0][0], bytes(8)):           # a hash the pack already uses for another layout; 0
            with self.subTest(value=value.hex()), mock.patch.object(tx12, "layout_hash", return_value=value):
                with self.assertRaises(tx12.TexError) as cm:
                    tx12.write(pack, {0: new}, out)
                self.assertIn("jersey-color", str(cm.exception))
                self.assertFalse(out.exists())
                self.assertEqual(list(self.dir.glob("OUT*")), [])

    def test_same_size_keeps_layout_block(self):
        path, raw, specs, _ = self.mixed_pack(slack=0x40)
        pack = tx12.Pack.read(path)
        js = chain(0x07, 512, 256, 9)
        new = tx12.NewEntry(0x07, [(*dims(512, 256, m), rand(50 + m, js[m])) for m in range(9)], None,
                            (1.0, 1.0, 1.0, 1.0))
        out = self.dir / "OUT.TEX"
        tx12.write(pack, {0: new}, out)
        back = tx12.Pack.read(out)
        gap = struct.unpack_from("<I", raw, 0x18)[0]
        self.assertEqual(back.data[0x30 + 4 * 0x140:][:gap], raw[0x30 + 4 * 0x140:][:gap])
        e = back.entries[0]
        self.assertEqual(e.raw[0x48:0x50], pack.entries[0].raw[0x48:0x50])
        self.assertEqual((e.preview, e.raw[0x137] & 0x40, e.raw[0x121] & 1), (None, 0, 0))
        self.assertEqual(e.raw[0xa0:0xc0] + e.raw[0xfc:0x110], bytes(0x34))

    def test_bad_magic_refuses(self):
        path, raw, _, _ = self.mixed_pack()
        cases = {"magic": b"TX13NSW\0" + raw[8:], "version": raw[:8] + b"\x0d" + raw[9:],
                 "short table": raw[:0x30 + 0x100], "short data": raw[:-100], "header only": raw[:0x20]}
        for label, data in cases.items():
            with self.subTest(label):
                path.write_bytes(data)
                with self.assertRaises(tx12.TexError) as cm:
                    tx12.Pack.read(path)
                self.assertIn("MIXED.TEX", str(cm.exception))
                if label != "short data":
                    with self.assertRaises(tx12.TexError):
                        tx12.read_table(path)
        with self.assertRaises(tx12.TexError):
            tx12.read_table(self.dir / "missing.TEX")

    def test_huge_mip_count_does_not_hang(self):
        path = self.dir / "MIPS.TEX"
        make_pack(path, [spec("odd", 0x07, 64, 64, 1, [(0, 1, stored(rand(60, 4 * KIB)))])])
        raw = bytearray(path.read_bytes())
        for mips in (0xFFFFFFFF, 8):                   # 64x64 has at most 7 mips
            struct.pack_into("<I", raw, 0x30 + 0x5c, mips)
            path.write_bytes(raw)
            entry = tx12.read_table(path)[0]
            self.assertEqual((entry.mips, entry.levels), (mips, [tx12.Level(64, 64, 4 * KIB)]))
        self.assertEqual((tx12.max_mips(64, 64), tx12.max_mips(4096, 256), tx12.max_mips(1 << 20, 1)), (7, 13, 16))

    def test_refuses_formats_it_cannot_change(self):
        path = self.dir / "ODD.TEX"
        specs = [spec(f"t{fmt:x}", fmt, 16, 16, 1, [(0, 1, stored(rand(61, mip_size(fmt, 16, 16))))])
                 for fmt in (0x59, 0x14, 0x15, 0x07)]
        make_pack(path, specs)
        pack = tx12.Pack.read(path)
        self.assertEqual([pack.unpacked(e) for e in pack.entries], [s["chunks"][0][2][1] for s in specs])
        out = self.dir / "OUT.TEX"
        for index, fmt in ((0, 0x59), (1, 0x14), (2, 0x07), (3, 0x15), (3, 0x59), (0, 0x07)):
            new = tx12.NewEntry(fmt, [(16, 16, bytes(mip_size(fmt, 16, 16)))], None, (0, 0, 0, 1))
            with self.subTest(index=index, fmt=fmt):
                with self.assertRaises(tx12.TexError) as cm:
                    tx12.write(pack, {index: new}, out)
                self.assertEqual(str(cm.exception), "This texture uses a format the manager can't change yet.")
        self.assertFalse(out.exists())
        self.assertEqual([tx12.writable(f) for f in (0x59, 0x14, 0x15, 0x07, 0x77)], [False] * 3 + [True, False])
        self.assertIn(0x59, tx12.FORMATS)                                      # still read

    def test_preview_over_32_refused(self):
        path, raw, specs, _ = self.mixed_pack()
        pack = tx12.Pack.read(path)
        js = chain(0x07, 512, 256, 9)
        mips = [(*dims(512, 256, m), bytes(js[m])) for m in range(9)]
        out = self.dir / "OUT.TEX"
        for pw, ph in ((64, 32), (32, 33), (0, 16)):
            new = tx12.NewEntry(0x07, mips, (pw, ph, b""), (1, 1, 1, 1))
            with self.subTest(size=(pw, ph)), self.assertRaises(tx12.TexError):
                tx12.write(pack, {0: new}, out)
        self.assertFalse(out.exists())
        tx12.write(pack, {0: tx12.NewEntry(0x07, mips, (32, 32, b""), (1, 1, 1, 1))}, out)
        self.assertEqual(tx12.read_table(out)[0].preview, tx12.Level(32, 32, mip_size(0x07, 32, 32)))

    def test_write_syncs_before_replacing(self):
        path, raw, _, _ = self.mixed_pack()
        calls = []
        real_fsync, real_replace = os.fsync, os.replace
        with mock.patch.object(tx12.os, "fsync", side_effect=lambda fd: (calls.append("fsync"), real_fsync(fd))), \
                mock.patch.object(tx12.os, "replace", side_effect=lambda a, b: (calls.append("replace"),
                                                                                real_replace(a, b))):
            tx12.write(tx12.Pack.read(path), {}, self.dir / "OUT.TEX")
        self.assertEqual(calls, ["fsync", "replace"])
        self.assertEqual((self.dir / "OUT.TEX").read_bytes(), raw)

    def test_failed_write_leaves_nothing(self):
        path, raw, _, _ = self.mixed_pack()
        pack = tx12.Pack.read(path)
        out = self.dir / "OUT.TEX"
        wrong = tx12.NewEntry(0x0D, [(8, 4, bytes(513))], None, (0, 0, 0, 1))        # bigger than the mip
        bad_dims = tx12.NewEntry(0x0D, [(8, 4, bytes(512)), (8, 2, bytes(512))], None, (0, 0, 0, 1))
        astc = tx12.NewEntry(0x77, [(8, 4, bytes(512))], None, (0, 0, 0, 1))
        for new in (wrong, bad_dims, astc):
            with self.assertRaises(tx12.TexError):
                tx12.write(pack, {1: new}, out)
            self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["MIXED.TEX"])


if __name__ == "__main__":
    unittest.main()
