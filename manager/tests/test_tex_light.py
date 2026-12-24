"""The stadiums' lighting textures (tx12.LIGHT, BC6H): the decoder and encoder (app/tex/bc6h.py), the EXR files their
light travels in (app/tex/exr.py), putting one in a pack, the worker's jobs, the checks before Play, and the TEXTURES
screen. Every block, picture and pack is made here; no game data."""
import dataclasses
import importlib.util
import io
import struct
import tempfile
import time
import unittest
import zlib
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from app import config, gamefiles, layer, share, textures, texworker
from app.tex import exr, png, replace, tx12
from tests.fixtures import PackFixture
from tests.test_gamefiles import make_game
from tests.test_share import ShareCase
from tests.test_tex_tx12 import make_pack, mip_size, periodic_blocks, rand, spec, stored

HAVE_NUMPY = importlib.util.find_spec("numpy") is not None
HAVE_PIL = importlib.util.find_spec("PIL") is not None
if HAVE_NUMPY:
    import numpy as np
    from app.tex import bc6h, pixels
needs_numpy = unittest.skipUnless(HAVE_NUMPY, "the texture worker needs numpy")

LIGHT, BC1 = 0x15, 0x0D
MAPS = "NSW/STADIUMS/NYY/FLUX_LIGHTMAPS.TEX"
WEIGHTS3 = [0, 9, 18, 27, 37, 46, 55, 64]
WEIGHTS4 = [0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64]


def bits_of(fields):
    """[(value, bits), ...] lowest bit first -> 16 bytes."""
    word, at = 0, 0
    for value, n in fields:
        word |= (value & ((1 << n) - 1)) << at
        at += n
    assert at == 128, at
    return word.to_bytes(16, "little")


def spread(x, bits):
    """The specification's unquantize, unsigned."""
    if bits >= 15 or x == 0:
        return x
    return 0xFFFF if x == (1 << bits) - 1 else ((x << 15) + 0x4000) >> (bits - 1)


def between(a, b, w):
    return ((((64 - w) * a + w * b + 32) >> 6) * 31) >> 6


def light(w, h, seed=1):
    """A made-up lit wall: a lamp's falloff from 0 to a few hundred over a tint, as half float bits."""
    y, x = np.mgrid[0:h, 0:w]
    d = np.hypot(x - w * 0.6, y - h * 0.3) / max(w, h)
    base = 300 * np.exp(-6 * d) + 0.02 + np.random.default_rng(seed).random((h, w)) * 0.01
    return np.stack([base, base * 0.8, base * 0.5], 2).astype(np.float16).view(np.uint16)


def packed_layer(pic):
    """A layer as the game stores it."""
    h, w = pic.shape[:2]
    return bc6h.encode_over(w, h, bytes(mip_size(LIGHT, w, h)), pic)[0]


def maps_pack(path, size=(32, 16)):
    """atlas_0_a (two layers), atlas_0_b (one), and a sign that takes a PNG."""
    w, h = size
    a = packed_layer(light(w, h, 1)) + packed_layer(light(w, h, 2))
    b = packed_layer(light(8, 8, 3))
    s = rand(4, mip_size(BC1, 8, 8))
    path.parent.mkdir(parents=True, exist_ok=True)
    return make_pack(path, [spec("atlas_0_a", LIGHT, w, h, 1, [(0, 1, stored(a))], data=a, layers=2),
                            spec("atlas_0_b", LIGHT, 8, 8, 1, [(0, 1, stored(b))], data=b),
                            spec("sign", BC1, 8, 8, 1, [(0, 1, stored(s))], data=s)])


@needs_numpy
class Blocks(unittest.TestCase):
    def test_mode_with_plain_endpoints(self):
        # mode 3: two 10-bit endpoints, 4-bit places, texel 0's one bit short
        r0, g0, b0, r1, g1, b1 = 0, 1023, 500, 700, 3, 501
        block = bits_of([(3, 5)] + [(v, 10) for v in (r0, g0, b0, r1, g1, b1)] + [(0, 3)] + [(k, 4) for k in range(1, 16)])
        got = bc6h.decode_blocks(np.frombuffer(block, np.uint8)[None])[0]
        for k in range(16):
            want = [between(spread(a, 10), spread(b, 10), WEIGHTS4[k]) for a, b in ((r0, r1), (g0, g1), (b0, b1))]
            self.assertEqual(got[k].tolist(), want, k)
        self.assertEqual(int(got.max()), bc6h.HALF_MAX)            # the largest code is the largest half float

    def test_mode_with_differences(self):
        # mode 15: 16-bit first endpoint, its top bits stored highest first; the second is 4 signed bits away
        r0, g0, b0 = 0x8001, 0x1234, 0xFFFE
        dr, dg, db = -8, 7, 3                                      # blue runs past the top and wraps
        fields = [(15, 5)] + [(v & 1023, 10) for v in (r0, g0, b0)]
        for v, d in ((r0, dr), (g0, dg), (b0, db)):
            fields += [(d, 4)] + [(v >> bit, 1) for bit in range(15, 9, -1)]
        block = bits_of(fields + [(0, 3)] + [(15, 4)] * 15)
        got = bc6h.decode_blocks(np.frombuffer(block, np.uint8)[None])[0]
        self.assertEqual(got[0].tolist(), [(v * 31) >> 6 for v in (r0, g0, b0)])
        self.assertEqual(got[5].tolist(), [((v + d & 0xFFFF) * 31) >> 6 for v, d in ((r0, dr), (g0, dg), (b0, db))])

    def test_mode_with_two_subsets(self):
        # mode 30: 6-bit endpoints for two halves of the block; partition 13: rows 0-1 and rows 2-3, anchor 15
        r, g, b = (1, 62, 20, 40), (63, 0, 33, 34), (5, 6, 48, 9)
        bit = lambda v, k: ((v >> k) & 1, 1)                       # noqa: E731
        fields = [(30, 5), (r[0], 6), bit(g[3], 4), bit(b[3], 0), bit(b[3], 1), bit(b[2], 4), (g[0], 6), bit(g[2], 5),
                  bit(b[2], 5), bit(b[3], 2), bit(g[2], 4), (b[0], 6), bit(g[3], 5), bit(b[3], 3), bit(b[3], 5),
                  bit(b[3], 4), (r[1], 6), (g[2], 4), (g[1], 6), (g[3], 4), (b[1], 6), (b[2], 4), (r[2], 6), (r[3], 6),
                  (13, 5)]
        places = [k % 4 for k in range(16)]
        fields += [(p, 2 if k in (0, 15) else 3) for k, p in enumerate(places)]
        got = bc6h.decode_blocks(np.frombuffer(bits_of(fields), np.uint8)[None])[0]
        for k, p in enumerate(places):
            s = 0 if k < 8 else 2
            want = [between(spread(c[s], 6), spread(c[s + 1], 6), WEIGHTS3[p]) for c in (r, g, b)]
            self.assertEqual(got[k].tolist(), want, k)

    def test_every_mode_reads_every_bit_once_and_kept_back_modes_are_black(self):
        for mode, fields in bc6h._FIELDS.items():
            delta, two, bits, db = bc6h._MODES[mode]
            want = {(c, 0, b) for c in range(3) for b in range(bits)}
            want |= {(c, e, b) for c in range(3) for e in range(1, 4 if two else 2) for b in range(db[c])}
            self.assertEqual((len(fields), set(fields)), (len(want), want), mode)
            self.assertEqual(bc6h._mode_bits(mode) + len(fields), 77 if two else 65, mode)
        odd = np.full((4, 16), 255, np.uint8)
        odd[:, 0] = [19, 23, 27, 31]
        self.assertFalse(bc6h.decode_blocks(odd).any())

    @unittest.skipUnless(HAVE_PIL, "Pillow is not installed (an extra reference only)")
    def test_decode_matches_pillow_in_the_range_it_shows(self):
        from PIL import Image
        rng = np.random.default_rng(5)
        modes = np.array(list(bc6h._MODES))[np.arange(4096) % 14]
        blocks = rng.integers(0, 256, (4096, 16), dtype=np.uint8)
        blocks[:, 0] = np.where(modes < 2, blocks[:, 0] & 0xFC, blocks[:, 0] & 0xE0) | modes
        head = b"DDS " + struct.pack("<7I44x", 124, 0x81007, 256, 256, 65536, 0, 1)
        head += struct.pack("<2I4s5I5I5I", 32, 4, b"DX10", 0, 0, 0, 0, 0, 0x1000, 0, 0, 0, 0, 95, 3, 0, 1, 0)
        theirs = np.asarray(Image.open(io.BytesIO(head + blocks.tobytes())).convert("RGB")).astype(float)
        mine = bc6h.decode_blocks(blocks).reshape(64, 64, 4, 4, 3).transpose(0, 2, 1, 3, 4).reshape(256, 256, 3)
        mine = np.clip(mine.view(np.float16).astype(float), 0, 1) * 255
        self.assertLess(np.abs(mine - theirs).max(), 1.5)

    def test_encode(self):
        rng = np.random.default_rng(6)
        flat = np.repeat(rng.integers(0, bc6h.HALF_MAX + 1, (500, 1, 3)), 16, 1).astype(np.uint16)
        flat[0], flat[1] = 0, bc6h.HALF_MAX
        np.testing.assert_array_equal(bc6h.decode_blocks(bc6h.encode_blocks(flat)), flat)      # one colour: exact
        pic = light(64, 64)
        new = pic.reshape(16, 4, 16, 4, 3).transpose(0, 2, 1, 3, 4).reshape(-1, 16, 3)
        back = bc6h.decode_blocks(bc6h.encode_blocks(new))
        a, b = new.copy().view(np.float16).astype(float), back.view(np.float16).astype(float)
        self.assertLess(np.abs(a / b - 1).max(), 0.06)             # every texel within 6 %, dim and bright alike
        self.assertLess(np.abs(a / b - 1).mean(), 0.01)
        # a block from black to the brightest there is: no endpoint runs over
        edge = np.zeros((1, 16, 3), np.uint16)
        edge[0, 8:] = bc6h.HALF_MAX
        np.testing.assert_array_equal(bc6h.decode_blocks(bc6h.encode_blocks(edge)), edge)

    def test_unchanged_blocks_keep_their_bytes(self):
        w, h = 48, 40                                              # a height with a block height of its own (10 rows)
        old = rand(9, mip_size(LIGHT, w, h))
        pic = bc6h.decode(w, h, old)
        self.assertEqual(pic.shape, (h, w, 3))
        width_bytes, rows = pixels.layout(LIGHT, w, h)
        same, n = bc6h.encode_over(w, h, old, pic)
        self.assertEqual((pixels.deswizzle(same, width_bytes, rows), n), (pixels.deswizzle(old, width_bytes, rows), 0))
        pic[5, 9] = 0x4000 - pic[5, 9] % 100                       # one texel, in block row 1, column 2
        new, n = bc6h.encode_over(w, h, old, pic)
        self.assertEqual(n, 1)
        a, b = (np.frombuffer(pixels.deswizzle(d, width_bytes, rows), np.uint8).reshape(rows, -1, 16) for d in (old, new))
        self.assertEqual(np.argwhere((a != b).any(2)).tolist(), [[1, 2]])
        # a side that is not whole blocks: what lies past the edge is nobody's change
        old = rand(10, mip_size(LIGHT, 6, 5))
        self.assertEqual(bc6h.encode_over(6, 5, old, bc6h.decode(6, 5, old))[1], 0)

    def test_every_other_block_and_black_ones(self):
        old = rand(11, mip_size(LIGHT, 64, 48))
        whole = bc6h.decode(64, 48, old).reshape(12, 4, 16, 4, 3).transpose(0, 2, 1, 3, 4)
        some = bc6h.decode(64, 48, old, every=3)
        self.assertEqual(some.shape, (16, 24, 3))
        np.testing.assert_array_equal(some.reshape(4, 4, 6, 4, 3).transpose(0, 2, 1, 3, 4), whole[::3, ::3])
        # blocks passed over as black are black by the long way too, and one with any light is not passed over
        blocks = np.zeros((6, 16), np.uint8)
        blocks[0, 0], blocks[1, 0], blocks[1, 8:] = 3, 3, 254
        blocks[2, 9:] = 0xE0                                       # mode 0: only its partition and places are set
        blocks[3, 0], blocks[3, 8] = 3, 1                          # the second endpoint's highest blue bit
        blocks[4, 9] = 0x08                                        # mode 0: a bit of the fourth endpoint
        blocks[5, 0] = 7
        for k in range(6):
            bits = np.unpackbits(blocks[k:k + 1], axis=1, bitorder="little")
            mode = int(blocks[k, 0]) if blocks[k, 0] & 3 > 1 else 0
            np.testing.assert_array_equal(bc6h.decode_blocks(blocks[k:k + 1])[0], bc6h._decode_mode(bits, mode)[0], k)

    def test_toned(self):
        pic = np.zeros((10, 100, 3), np.float16)
        pic[:, :, 1] = 50.0
        pic[0, 0] = 60000.0                                        # one glint does not darken the rest
        out = bc6h.toned(pic.view(np.uint16))
        self.assertEqual((out.shape, out.dtype), ((10, 100, 4), np.uint8))
        self.assertEqual((out[0, 0].tolist(), out[5, 5].tolist()), ([255] * 4, [0, 255, 0, 255]))
        dim = bc6h.toned((pic / 1000).view(np.uint16))
        self.assertEqual(dim[5, 5].tolist(), [0, 255, 0, 255])     # as visible as the bright one
        self.assertEqual(bc6h.toned(np.zeros((4, 4, 3), np.uint16))[0, 0].tolist(), [0, 0, 0, 255])


def foreign_exr(channels, packing=0, data=None, window=None, version=2, lines=None, cut=0):
    """An EXR as another program may write it. channels: {name: (h, w) array of float32, float16 or uint32}."""
    names = sorted(channels)
    h, w = channels[names[0]].shape
    x0, y0 = data or (0, 0)
    box = struct.pack("<4i", x0, y0, x0 + w - 1, y0 + h - 1)
    kinds = {"float16": 1, "float32": 2, "uint32": 0}
    chlist = b"".join(n.encode() + b"\0" + struct.pack("<iB3xii", kinds[channels[n].dtype.name], 0, 1, 1)
                      for n in names) + b"\0"

    def attribute(name, kind, value):
        return name + b"\0" + kind + b"\0" + struct.pack("<i", len(value)) + value
    head = struct.pack("<II", 20000630, version) + attribute(b"channels", b"chlist", chlist)
    head += attribute(b"comments", b"string", b"made elsewhere") + attribute(b"compression", b"compression", bytes([packing]))
    head += attribute(b"dataWindow", b"box2i", box)
    head += attribute(b"displayWindow", b"box2i", struct.pack("<4i", *window) if window else box) + b"\0"
    step = lines or {3: 16}.get(packing, 1)
    chunks = []
    for y in range(0, h, step):
        raw = b"".join(channels[n][r].tobytes() for r in range(y, min(h, y + step)) for n in names)
        if packing:
            woven = raw[0::2] + raw[1::2]
            steps = bytes([woven[0]]) + bytes((b - a + 128) & 255 for a, b in zip(woven, woven[1:]))
            if packing == 1:                                       # RLE: literal runs, and one real run when there is one
                small = b"".join(bytes([256 - len(steps[i:i + 100])]) + steps[i:i + 100] for i in range(0, len(steps), 100))
                if len(set(steps[1:])) == 1 and len(steps) <= 128:
                    small = bytes([255, steps[0], len(steps) - 2, steps[1]])
            else:
                small = zlib.compress(steps)
            raw = small if len(small) < len(raw) else raw
        chunks.append(struct.pack("<ii", y0 + y, len(raw)) + raw)
    at, table = len(head) + 8 * len(chunks), []
    for c in chunks:
        table.append(at)
        at += len(c)
    out = head + struct.pack(f"<{len(table)}Q", *table) + b"".join(chunks)
    return out[:len(out) - cut]


@needs_numpy
class Exr(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "a.exr"

    def read(self, data):
        self.path.write_bytes(data)
        w, h, pic = exr.read(self.path)
        self.assertEqual(exr.read_size(self.path), (w, h))
        return pic

    def why(self, data):
        self.path.write_bytes(data)
        with self.assertRaises(exr.ExrError) as cm:
            exr.read(self.path)
        return str(cm.exception)

    def test_round_trip_is_exact(self):
        rng = np.random.default_rng(1)
        for w, h in ((1, 1), (37, 16), (20, 35)):
            for pic in (rng.integers(0, exr.HALF_MAX + 1, (h, w, 3), dtype=np.uint16), light(w, h)):
                with self.subTest(w=w, h=h):
                    exr.write(self.path, pic)
                    self.assertEqual(exr.read_size(self.path), (w, h))
                    np.testing.assert_array_equal(exr.read(self.path)[2], pic)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["a.exr"])
        with self.assertRaises(exr.ExrError):
            exr.write(self.path, np.zeros((4, 4, 4), np.uint16))

    def test_reads_other_programs_files(self):
        pic = light(33, 20)
        real = pic.view(np.float16)
        for packing in (0, 1, 2, 3):
            for kind in (np.float16, np.float32):
                channels = {c: real[..., k].astype(kind) for k, c in enumerate("RGB")}
                channels["A"] = np.ones((20, 33), np.float32)
                with self.subTest(packing=packing, kind=kind.__name__):
                    np.testing.assert_array_equal(self.read(foreign_exr(channels, packing)), pic)
        flat = {c: np.full((3, 9), 0, np.float16) for c in "RGB"}
        self.assertFalse(self.read(foreign_exr(flat, 1)).any())    # RLE with a real run
        # the channels of a program that names its layer
        named = {f"View.Combined.{c}": real[..., k].astype(np.float32) for k, c in enumerate("RGB")}
        np.testing.assert_array_equal(self.read(foreign_exr(named, 3)), pic)
        # only the part that is not empty stored: the rest is black
        part = self.read(foreign_exr({c: real[..., k].copy() for k, c in enumerate("RGB")}, 3, (4, 2), (0, 0, 39, 23)))
        self.assertEqual(part.shape, (24, 40, 3))
        np.testing.assert_array_equal(part[2:22, 4:37], pic)
        self.assertEqual((int(part[:2].max()), int(part[:, :4].max()), int(part[:, 37:].max())), (0, 0, 0))

    def test_values_the_light_cannot_hold(self):
        odd = np.array([[np.nan, -3.0, np.inf, 1e9, -np.inf, 0.5]], np.float32)
        got = self.read(foreign_exr({c: odd for c in "RGB"})).view(np.float16)
        self.assertEqual(got[0, :, 0].tolist(), [0.0, 0.0, 65504.0, 65504.0, 0.0, 0.5])

    def test_refused_in_plain_words(self):
        good = {c: np.ones((20, 6), np.float16) for c in "RGB"}
        self.assertEqual(self.why(b"\x89PNG\r\n\x1a\n" + bytes(40)), exr.NOT_EXR)
        self.assertEqual(self.why(foreign_exr(good, 4, lines=32)), exr.PACKED)
        self.assertIn("tiled", self.why(foreign_exr(good, version=2 | 0x200)))
        self.assertIn("several parts", self.why(foreign_exr(good, version=2 | 0x1000)))
        self.assertIn("red, green and blue", self.why(foreign_exr({"Y": good["R"]})))
        self.assertIn("1 to 8192", self.why(foreign_exr(good, window=(0, 0, 9000, 5))))
        many = {f"extra{n:03}": good["R"] for n in range(40)}       # each one costs memory for the whole picture
        self.assertIn("too many channels", self.why(foreign_exr({**good, **many})))
        whole = foreign_exr(good, 3)
        for n in range(0, len(whole), 7):                          # cut anywhere: always one of our sentences
            self.assertIn(self.why(whole[:n]), (exr.NOT_EXR, exr.CUT))
        bad = bytearray(whole)
        bad[-20:] = bytes(20)
        self.assertEqual(self.why(bytes(bad)), exr.CUT)


@needs_numpy
class LitPacks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "FLUX_LIGHTMAPS.TEX"
        self.raw = maps_pack(self.path)
        self.pack = tx12.Pack.read(self.path)

    def job(self, items):
        with redirect_stdout(io.StringIO()):
            return texworker.pictures({"job": "pictures", "pack": str(self.path), "items": items})

    def test_export_put_back_gives_the_games_texture(self):
        a = self.pack.entries[0]
        files = [{"exr": str(self.dir / f"a{k}.exr"), "png": str(self.dir / f"a{k}.png")} for k in (1, 2)]
        self.assertEqual(self.job([{"index": 0, "layers": files}]), {})
        new = None
        for k, f in enumerate(files, 1):
            new, changed = replace.lit_entry(self.pack, a, exr.read(f["exr"])[2], k, new)
            self.assertEqual(changed, 0)
            self.assertEqual(png.read_size(f["png"]), (32, 16))
        out = self.dir / "OUT.TEX"
        tx12.write(self.pack, {0: new}, out)
        back = tx12.Pack.read(out)
        self.assertEqual(back.unpacked(back.entries[0]), self.pack.unpacked(a))
        self.assertEqual((back.entries[0].layers, back.entries[0].mips, back.entries[0].size), (2, 1, a.size))
        self.assertEqual((back.entries[0].raw[0x48:0x50], back.layouts), (a.raw[0x48:0x50], self.pack.layouts))
        self.assertEqual(back.entries[0].raw[0x120:0x124] + back.entries[0].raw[0x128:], a.raw[0x120:0x124] + a.raw[0x128:])
        self.assertEqual([back.unpacked(e) for e in back.entries[1:]], [self.pack.unpacked(e) for e in self.pack.entries[1:]])

    def test_one_layer_changed_leaves_the_other(self):
        pic = np.full((16, 32, 3), 0x5000, np.uint16)
        exr.write(self.dir / "new.exr", pic)
        job = {"pack": str(self.path), "out": str(self.dir / "OUT.TEX"),
               "replace": [{"name": "atlas_0_a", "exr": str(self.dir / "new.exr"), "layer": 2}]}
        with redirect_stdout(io.StringIO()):
            notes = texworker.build(job)
        self.assertEqual(notes, ["atlas_0_a layer 2: 32 of its 4x4 blocks changed"])
        back = tx12.Pack.read(self.dir / "OUT.TEX")
        old, new = self.pack.unpacked(self.pack.entries[0]), back.unpacked(back.entries[0])
        half = len(old) // 2
        self.assertEqual(new[:half], old[:half])
        np.testing.assert_array_equal(bc6h.decode(32, 16, new[half:]), pic)

    def test_big_texture_keeps_the_packed_blocks_nothing_changed_in(self):
        # 2048x2048, one layer: 4 MiB in eight linked LZ4 blocks, each but the first starting inside the one before
        data, packed = periodic_blocks(bytes(bc6h.encode_blocks(np.full((16, 16, 3), 0x3C00, np.uint16)).tobytes()), 1 << 22)
        path, out = self.dir / "BIG.TEX", self.dir / "OUT.TEX"
        make_pack(path, [spec("atlas_0_b", LIGHT, 2048, 2048, 1, [(0, 1, (10, packed))], data=data)])
        pack = tx12.Pack.read(path)
        self.assertEqual(pack.unpacked(pack.entries[0]), data)
        for spot, grown in (((1 << 20) + 5, 1), ((3 << 19) - 100, 2), (0, 1), (len(data) - 1, 1)):
            new = bytearray(data)                                  # one byte: its block, and the next when that reads it
            new[spot] ^= 1
            tx12.write(pack, {0: tx12.NewEntry(LIGHT, [(2048, 2048, bytes(new))], None, (0, 0, 0, 0))}, out)
            back = tx12.Pack.read(out)
            self.assertEqual(back.unpacked(back.entries[0]), bytes(new))
            self.assertEqual(back.entries[0].chunks[0].stored * 2 // (1 << 20), grown, spot)

    def test_write_refuses_another_size_or_layer_count(self):
        size = mip_size(LIGHT, 32, 16)
        for new in (tx12.NewEntry(LIGHT, [(32, 16, bytes(size))], None, (0, 0, 0, 0)),
                    tx12.NewEntry(LIGHT, [(64, 32, bytes(size * 8))], None, (0, 0, 0, 0), 2)):
            with self.assertRaisesRegex(tx12.TexError, "size and layers of the game's own"):
                tx12.write(self.pack, {0: new}, self.dir / "OUT.TEX")
        self.assertFalse((self.dir / "OUT.TEX").exists())

    def test_drawn_layers(self):
        both, two, small, mine = (self.dir / f"{n}.png" for n in ("both", "two", "small", "mine"))
        exr.write(self.dir / "m.exr", light(32, 16, 8))
        raw = self.dir / "b.dds"
        got = self.job([{"index": 0, "png": str(both)}, {"index": 0, "png": str(two), "layer": 2},
                        {"index": 0, "png": str(small), "max": 16}, {"index": 1, "raw": str(raw)},
                        {"index": 0, "png": str(mine), "view": str(self.dir / "m.exr")},
                        {"index": 1, "png": str(self.dir / "no.png"), "layer": 2}])
        self.assertEqual(got, {"1": "atlas_0_b has no layer 2."})
        self.assertEqual([png.read_size(p) for p in (both, two, small, mine)], [(32, 32), (32, 16), (16, 16), (32, 16)])
        self.assertEqual(png.read(both)[2][32 * 16 * 4:], png.read(two)[2])
        self.assertEqual(struct.unpack_from("<I", raw.read_bytes(), 128)[0], 95)      # BC6H, unsigned

    def test_light_problem(self):
        a, b, sign = self.pack.entries
        p = replace.light_problem
        self.assertEqual([p(a, True, 1), p(a, True, 2, (32, 16)), p(b, True), p(b, True, 1), p(sign, False)], [None] * 5)
        self.assertEqual(p(a, False), "is a lighting texture and takes an EXR picture, not a PNG")
        self.assertEqual(p(sign, True), "takes a PNG, not an EXR picture")
        for which in (None, 3):
            self.assertIn("must end in __layer1 to __layer2", p(a, True, which))
        self.assertIn("one layer", p(b, True, 2))
        self.assertEqual(p(b, True, None, (16, 8)), "needs a picture of exactly 8x8, and this one is 16x8")
        self.assertEqual([replace.slot(n) for n in ("atlas_0_a__layer2", "atlas_0_a", "a__layer0", "a__layer2_view")],
                         [("atlas_0_a", 2), ("atlas_0_a", None), ("a__layer0", None), ("a__layer2_view", None)])


@needs_numpy
class LightInTheLayer(PackFixture):
    def setUp(self):
        super().setUp()
        self.raw = maps_pack(self.romfs / MAPS)
        with self.tsv.open("ab") as f:
            f.write(f"{len(self.raw)}\t999\t/{MAPS}\r\n".encode())

    def exr_bytes(self, pic):
        path = self.settings.state / "x.exr"
        path.parent.mkdir(parents=True, exist_ok=True)
        exr.write(path, pic)
        return path.read_bytes()

    def sync(self, *ids):
        by_id = {m.id: m for m in self.all_mods()}
        layer.sync(self.settings, [by_id[i] for i in ids], lambda line: None)

    def test_each_layer_is_a_picture_of_its_own(self):
        one, two, three = (np.full((16, 32, 3), v, np.uint16) for v in (0x3C00, 0x4400, 0x5000))
        self.pack("a", {f"{MAPS}/atlas_0_a__layer1.exr": self.exr_bytes(one),
                        f"{MAPS}/ATLAS_0_A__Layer2.EXR": self.exr_bytes(two)}, sub="textures")
        self.pack("b", {f"{MAPS}/atlas_0_a__layer2.exr": self.exr_bytes(three)}, sub="textures")
        target = layer.targets(self.all_mods())[layer.packs.key(MAPS)]
        self.assertEqual([p.detail for p in target.parts], ["atlas_0_a__layer2", "atlas_0_a__layer1", "atlas_0_a__layer2"])
        self.assertEqual(layer.texture_changes(self.settings, target, "a"),
                         [{"name": "atlas_0_a__layer1", "note": "same size"}, {"name": "atlas_0_a__layer2", "note": "same size"}])
        self.sync("a", "b")
        got = tx12.Pack.read(self.romfs / MAPS)
        data, size = got.unpacked(got.entries[0]), mip_size(LIGHT, 32, 16)
        np.testing.assert_array_equal(bc6h.decode(32, 16, data[:size]), one)
        np.testing.assert_array_equal(bc6h.decode(32, 16, data[size:]), three)      # the later mod's
        self.sync()
        self.assertEqual((self.romfs / MAPS).read_bytes(), self.raw)

    def test_refused_before_anything_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            png.write(Path(tmp) / "x.png", 32, 16, bytes(32 * 16 * 4))
            picture = (Path(tmp) / "x.png").read_bytes()
        good = self.exr_bytes(light(32, 16))
        cases = {"atlas_0_a.png": (picture, f"replaces atlas_0_a in {MAPS}, which is a lighting texture and takes an EXR "
                                            "picture, not a PNG."),
                 "atlas_0_a.exr": (good, f"replaces atlas_0_a in {MAPS}, which has 2 layers, so its picture's name must "
                                         "end in __layer1 to __layer2."),
                 "atlas_0_b.exr": (good, f"replaces atlas_0_b in {MAPS}, which needs a picture of exactly 8x8, and this "
                                         "one is 32x16."),
                 "sign.exr": (good, f"replaces sign in {MAPS}, which takes a PNG, not an EXR picture."),
                 "nope__layer1.exr": (good, f"replaces nope, which {MAPS} does not have."),
                 "atlas_0_a__layer1.exr": (picture, f"has a picture {MAPS}/atlas_0_a__layer1.exr the manager can't use: "
                                                    "this is not an EXR picture.")}
        for k, (name, (data, text)) in enumerate(cases.items()):
            with self.subTest(name=name):
                self.pack(f"m{k}", {f"{MAPS}/{name}": data}, sub="textures")
                with mock.patch("app.layer._run_worker") as worker, self.assertRaises(layer.LayerError) as cm:
                    self.sync(f"m{k}")
                worker.assert_not_called()
                self.assertEqual(str(cm.exception), f"m{k} {text}")
        self.assertEqual((self.romfs / MAPS).read_bytes(), self.raw)


@needs_numpy
class LightOnTheScreen(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.game = make_game(self.root, {MAPS: maps_pack(self.root / "x.TEX")})
        self.settings = dataclasses.replace(config.Settings(), game=self.game, mods=self.root / "mods",
                                            state=self.root / "state")
        gamefiles.forget()
        self.mine = self.root / "mods" / "My Stadiums" / "textures"
        p = mock.patch.object(textures, "exports_root", return_value=self.root / "exports")
        p.start()
        self.addCleanup(p.stop)
        self.pics = textures.Pictures()

    def wait(self, st):
        for _ in range(600):
            st = self.pics.status(st["job"])
            if not st["running"]:
                self.assertEqual((st["error"], st["failed"]), (None, {}))
                return st
            time.sleep(0.05)
        self.fail("the pictures job never finished")

    def exr(self, pic):
        path = self.root / "in.exr"
        exr.write(path, pic)
        return path

    def test_shown_exported_and_put_in(self):
        rows = textures.pack(self.settings, MAPS, self.mine)["entries"]
        self.assertEqual([(e["light"], e["layers"], e["drawable"], e["writable"], e["format"]) for e in rows],
                         [(True, 2, True, False, "BC6H"), (True, 1, True, False, "BC6H"), (False, 1, True, True, "BC1")])
        self.assertEqual(sorted(self.wait(self.pics.thumbs(self.settings, MAPS))["ready"]), [0, 1, 2])
        self.wait(self.pics.one(self.settings, MAPS, "layer2", 0))
        self.assertEqual(png.read_size(self.pics.picture(self.settings, MAPS, "layer2", 0)), (32, 16))
        self.wait(self.pics.export(self.settings, MAPS, None))
        folder = self.root / "exports" / "NSW_STADIUMS_NYY_FLUX_LIGHTMAPS"
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         ["atlas_0_a__layer1.exr", "atlas_0_a__layer1_view.png", "atlas_0_a__layer2.exr",
                          "atlas_0_a__layer2_view.png", "atlas_0_b.exr", "atlas_0_b__view.png", "sign.png"])
        # the exported file goes in under the name it has
        got = textures.replace(self.settings, self.mine, MAPS, "atlas_0_a", folder / "atlas_0_a__layer2.exr", 2)
        self.assertEqual(got["saved"], f"textures/{MAPS}/atlas_0_a__layer2.exr")
        self.assertEqual(textures.replace(self.settings, self.mine, MAPS, "atlas_0_b", folder / "atlas_0_b.exr", 1)["saved"],
                         f"textures/{MAPS}/atlas_0_b.exr")
        rows = textures.pack(self.settings, MAPS, self.mine)["entries"]
        self.assertEqual([(e["in_mod"], e["layers_in_mod"]) for e in rows], [(True, [2]), (True, [1]), (False, [])])
        mine = textures.mine(self.mine, MAPS, "atlas_0_a", 2)
        self.assertIsNone(textures.mine(self.mine, MAPS, "atlas_0_a", 1))
        self.assertIsNone(textures.mine(self.mine, MAPS, "atlas_0_a"))
        self.wait(self.pics.one(self.settings, MAPS, "mine2", 0, mine))
        first = self.pics.picture(self.settings, MAPS, "mine2", 0).read_bytes()
        flat = np.zeros((16, 32, 3), np.uint16)
        textures.replace(self.settings, self.mine, MAPS, "atlas_0_a", self.exr(flat), 2)
        self.wait(self.pics.one(self.settings, MAPS, "mine2", 0, mine))              # drawn again, not the kept one
        self.assertNotEqual(self.pics.picture(self.settings, MAPS, "mine2", 0).read_bytes(), first)
        self.assertFalse(textures.put_back(self.mine, MAPS, "atlas_0_a", 1))
        self.assertTrue(textures.put_back(self.mine, MAPS, "atlas_0_a", 2))
        self.assertTrue(textures.put_back(self.mine, MAPS, "atlas_0_b"))
        self.assertFalse((self.mine / "NSW").exists())

    def test_refused(self):
        picture = self.root / "x.png"
        png.write(picture, 32, 16, bytes(32 * 16 * 4))
        for name, upload, which, text in (
                ("atlas_0_a", picture, 2, textures.TAKES_EXR),
                ("atlas_0_a", self.exr(light(16, 16)), 2, "atlas_0_a needs a picture of exactly 32x16, and this one is 16x16.")):
            with self.assertRaises(textures.TextureError) as cm:
                textures.replace(self.settings, self.mine, MAPS, name, upload, which)
            self.assertEqual(str(cm.exception), text)
        with self.assertRaises(textures.TextureError):
            textures.replace(self.settings, self.mine, MAPS, "sign", self.exr(light(8, 8)))
        with self.assertRaises(textures.TextureError):
            self.pics.one(self.settings, MAPS, "mine1", 0)
        self.assertIsNone(self.pics.picture(self.settings, MAPS, "layer9x", 0))
        self.assertFalse(self.mine.exists())


class SharedLight(ShareCase):
    def test_share_zip_carries_exr_pictures(self):
        mod = self.make("Dome", {f"textures/{MAPS}/atlas_0_b.exr": b"v/1\x01"})
        self.assertIn(f"Dome/textures/{MAPS}/atlas_0_b.exr", self.names(share.pack(mod, self.settings)["path"]))


@needs_numpy
class PartOfAPicture(unittest.TestCase):
    """An EXR that stores only a part of its picture (the data window) changes only that part of the texture."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        maps_pack(self.dir / "FLUX.TEX", (64, 32))
        self.pack = tx12.Pack.read(self.dir / "FLUX.TEX")
        self.entry = self.pack.find("atlas_0_a")[0]
        size = self.entry.levels[0].size
        self.old = bc6h.decode(64, 32, self.pack.unpacked(self.entry)[size:])       # layer 2

    def test_write_stores_only_the_part(self):
        pic = light(64, 32, 7)
        exr.write(self.dir / "a.exr", pic, box=(16, 8, 40, 21))
        w, h, got = exr.read(self.dir / "a.exr")
        self.assertEqual((w, h, exr.stored(self.dir / "a.exr")), (64, 32, (16, 8, 40, 21)))
        np.testing.assert_array_equal(got[8:21, 16:40], pic[8:21, 16:40])
        self.assertFalse(got[:8].any() or got[21:].any() or got[:, :16].any() or got[:, 40:].any())
        exr.write(self.dir / "b.exr", pic)
        self.assertIsNone(exr.stored(self.dir / "b.exr"))

    def test_the_rest_keeps_the_games_light(self):
        pic = np.zeros((32, 64, 3), np.uint16)
        pic[...] = np.float16(5).view(np.uint16)
        box = (17, 8, 40, 20)
        entry, changed = replace.lit_entry(self.pack, self.entry, pic, 2, box=box)
        size = self.entry.levels[0].size
        self.assertEqual(entry.levels[0][2][:size], self.pack.unpacked(self.entry)[:size])     # layer 1 untouched
        got = bc6h.decode(64, 32, entry.levels[0][2][size:])
        self.assertEqual(changed, 6 * 3)
        np.testing.assert_array_equal(got[8:20, 20:40], pic[8:20, 20:40])
        far = np.ones((32, 64), bool)
        far[8:20, 16:40] = False
        np.testing.assert_array_equal(got[far], self.old[far])

    def test_play_puts_only_the_part_in(self):
        """The texture worker, as Play runs it."""
        pic = np.zeros((32, 64, 3), np.uint16)
        exr.write(self.dir / "p.exr", pic, box=(0, 0, 8, 8))
        texworker.build({"pack": str(self.dir / "FLUX.TEX"), "out": str(self.dir / "OUT.TEX"),
                       "replace": [{"name": "atlas_0_a", "exr": str(self.dir / "p.exr"), "layer": 2}]})
        out = tx12.Pack.read(self.dir / "OUT.TEX")
        size = self.entry.levels[0].size
        got = bc6h.decode(64, 32, out.unpacked(out.find("atlas_0_a")[0])[size:])
        self.assertFalse(got[:8, :8].any())
        np.testing.assert_array_equal(got[8:], self.old[8:])
        np.testing.assert_array_equal(got[:, 8:], self.old[:, 8:])


if __name__ == "__main__":
    unittest.main()
