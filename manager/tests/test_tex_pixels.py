"""Texture pixels (worker side, numpy): block-linear swizzle, BCn and RGBA8 decode and encode, mips, resize, the
loading preview and the average colour.

Every texture here is made up in the test (gradients, noise, hand-made blocks); no game data is used. Skipped where
numpy is missing (the public CI): only the worker, under the setup's Python, runs this code.
"""
import importlib.util
import io
import struct
import unittest

from app.tex import tx12
from tests.test_tex_tx12 import block_height

HAVE_NUMPY = importlib.util.find_spec("numpy") is not None
HAVE_PIL = importlib.util.find_spec("PIL") is not None
if HAVE_NUMPY:
    import numpy as np
    from app.tex import pixels

BC1, BC1_UI, BC3, BC3_B, BC4, BC7, RGBA8, ASTC = 0x0D, 0x05, 0x07, 0x06, 0x13, 0x16, 0x02, 0x59
REFUSED = "This texture uses a format the manager can't change yet."


def synthetic(w, h, alpha=True, noise=3.0, seed=7):
    """Gradients in every channel, a wave in blue, Gaussian noise on top: (h, w, 4) uint8."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w].astype(np.float64)
    r = 255 * x / max(1, w - 1)
    g = 255 * y / max(1, h - 1)
    b = 128 + 100 * np.sin(x / 9.0) * np.cos(y / 7.0)
    a = 255 * (x + y) / max(1, w + h - 2) if alpha else np.full_like(x, 255)
    img = np.stack([r, g, b, a], -1) + rng.normal(0, noise, (h, w, 4))
    if not alpha:
        img[..., 3] = 255
    return np.clip(np.round(img), 0, 255).astype(np.uint8)


def reference_swizzle(linear, width_bytes, rows, bh=None):
    """Byte by byte from the address formula (GOBs of 64 bytes x 8 rows, blocks of bh GOBs), as mods/rtts-equipment
    and Fastball's tools read the game's textures. bh: NVN's for a mip 0 unless given."""
    bh = bh or block_height(rows)
    gobs_x = -(-width_bytes // 64)
    size = gobs_x * -(-rows // (8 * bh)) * bh * 512
    out = bytearray(size)
    for y in range(rows):
        for x in range(width_bytes):
            xi, yi = x % 64, y % 8
            addr = ((y // (8 * bh)) * gobs_x * bh * 512 + (x // 64) * bh * 512 + ((y % (8 * bh)) // 8) * 512
                    + (xi // 32) * 256 + (yi // 2) * 64 + ((xi % 32) // 16) * 32 + (yi % 2) * 16 + xi % 16)
            out[addr] = linear[y * width_bytes + x]
    return bytes(out)


def mean_abs(a, b):
    return np.abs(a.astype(np.int32) - b.astype(np.int32)).reshape(-1, a.shape[-1]).mean(0)


def pack_bits(fields):
    """[(value, bits)] lowest bit first -> bytes (one BC7 block)."""
    v, pos = 0, 0
    for value, bits in fields:
        v |= (value & ((1 << bits) - 1)) << pos
        pos += bits
    assert pos == 128, pos
    return v.to_bytes(16, "little")


def pillow_decode(dxgi, w, h, blocks):
    """Pillow's own BCn decoder on a DDS made around the blocks: an independent reference."""
    from PIL import Image
    hdr = struct.pack("<4sIIIIIII", b"DDS ", 124, 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000, h, w, len(blocks), 0, 1)
    hdr += b"\0" * 44 + struct.pack("<II4sIIIII", 32, 0x4, b"DX10", 0, 0, 0, 0, 0) + struct.pack("<IIIII", 0x1000, 0, 0, 0, 0)
    hdr += struct.pack("<IIIII", dxgi, 3, 0, 1, 0)
    return np.asarray(Image.open(io.BytesIO(hdr + blocks)).convert("RGBA"))


@unittest.skipUnless(HAVE_NUMPY, "numpy is not installed (only the worker's Python needs it)")
class PixelsTest(unittest.TestCase):

    def test_swizzle_round_trip(self):
        rng = np.random.default_rng(1)
        # (format, width, height): one block, sub-GOB widths, every block height 1..16, odd sizes, RGBA8
        cases = [(BC7, 4, 4), (BC1, 4, 4), (BC1, 12, 20), (BC4, 124, 228), (BC7, 64, 36), (BC3, 256, 128),
                 (BC7, 2048, 1024), (BC1, 1024, 16), (BC4, 40, 600), (RGBA8, 32, 1), (RGBA8, 33, 17)]
        for fmt, w, h in cases:
            with self.subTest(fmt=fmt, w=w, h=h):
                width_bytes, rows = pixels.layout(fmt, w, h)
                f = tx12.FORMATS[fmt]
                self.assertEqual((width_bytes, rows), (-(-w // f.block_w) * f.block_bytes, -(-h // f.block_h)))
                linear = rng.integers(0, 256, width_bytes * rows, dtype=np.uint8).tobytes()
                tiled = pixels.swizzle(linear, width_bytes, rows)
                self.assertEqual(len(tiled), tx12.mip_size(fmt, w, h))
                self.assertEqual(pixels.deswizzle(tiled, width_bytes, rows), linear)
                if width_bytes * rows <= 64 * 1024:
                    self.assertEqual(tiled, reference_swizzle(linear, width_bytes, rows))
        # heights that are not a power of two: mip 0's block is NVN's (160 pixels of BC7: 4 GOBs, two bands of 32
        # rows, where the smallest power of two covering the rows gives one band of 64)
        for fmt, w, h in ((BC7, 1200, 160), (BC7, 1600, 300), (BC1, 1024, 144), (BC7, 64, 40), (RGBA8, 16, 17)):
            with self.subTest(fmt=fmt, w=w, h=h):
                width_bytes, rows = pixels.layout(fmt, w, h)
                linear = rng.integers(0, 256, width_bytes * rows, dtype=np.uint8).tobytes()
                tiled = pixels.swizzle(linear, width_bytes, rows)
                self.assertEqual(len(tiled), tx12.mip_size(fmt, w, h))
                self.assertEqual(pixels.block_gobs(fmt, h), block_height(rows))
                self.assertEqual(pixels.deswizzle(tiled, width_bytes, rows), linear)
                if width_bytes * rows <= 64 * 1024:
                    self.assertEqual(tiled, reference_swizzle(linear, width_bytes, rows))
        width_bytes, rows = pixels.layout(BC7, 64, 160)
        linear = rng.integers(0, 256, width_bytes * rows, dtype=np.uint8).tobytes()
        self.assertEqual(pixels.swizzle(linear, width_bytes, rows), reference_swizzle(linear, width_bytes, rows, 4))
        self.assertNotEqual(pixels.swizzle(linear, width_bytes, rows), reference_swizzle(linear, width_bytes, rows, 8))
        # a smaller mip is laid out from mip 0's block: 80 pixels under a 160-pixel mip 0 keep 4 GOBs
        width_bytes, rows = pixels.layout(BC7, 32, 80)
        linear = rng.integers(0, 256, width_bytes * rows, dtype=np.uint8).tobytes()
        self.assertEqual(pixels.block_gobs(BC7, 80, 160), 4)
        tiled = pixels.swizzle(linear, width_bytes, rows, pixels.block_gobs(BC7, 80, 160))
        self.assertEqual(tiled, reference_swizzle(linear, width_bytes, rows, 4))
        self.assertEqual(len(tiled), tx12.mip_size(BC7, 32, 80, 160))
        pic = synthetic(32, 80)
        stored = pixels.swizzle(pixels.encode(RGBA8, pic), *pixels.layout(RGBA8, 32, 80), pixels.block_gobs(RGBA8, 80, 160))
        self.assertTrue(np.array_equal(pixels.decode(RGBA8, 32, 80, stored, top=160), pic))
        # anything after the mip (the smaller mips of a chain) is ignored; less than the mip is refused
        linear = bytes(range(256)) * 2
        tiled = pixels.swizzle(linear, 64, 8)
        self.assertEqual(pixels.deswizzle(tiled + b"\x55" * 100, 64, 8), linear)
        with self.assertRaises(tx12.TexError):
            pixels.deswizzle(tiled[:-1], 64, 8)
        with self.assertRaises(tx12.TexError):
            pixels.swizzle(linear[:-1], 64, 8)

    def test_bc1_bc3_bc4_bc7_round_trip_error_below(self):
        limits = {BC1: 8, BC1_UI: 8, BC3: 8, BC3_B: 8, BC4: 4, BC7: 4}
        for w, h in ((128, 96), (130, 66)):               # 130 x 66: blocks cut by the edge
            for alpha in (False, True):
                img = synthetic(w, h, alpha=alpha)
                for fmt, limit in limits.items():
                    with self.subTest(w=w, h=h, alpha=alpha, fmt=hex(fmt)):
                        width_bytes, rows = pixels.layout(fmt, w, h)
                        data = pixels.encode(fmt, img)
                        self.assertIsInstance(data, bytes)
                        self.assertEqual(len(data), width_bytes * rows)
                        back = pixels.decode(fmt, w, h, pixels.swizzle(data, width_bytes, rows))
                        self.assertEqual(back.shape, (h, w, 4))
                        self.assertEqual(back.dtype, np.uint8)
                        np.testing.assert_array_equal(back, pixels.decode(fmt, w, h, data, linear=True))
                        if fmt == BC4:                    # one channel: red, shown grey and opaque
                            err = mean_abs(back[..., :1], img[..., :1])
                            np.testing.assert_array_equal(back[..., 1], back[..., 0])
                            np.testing.assert_array_equal(back[..., 2], back[..., 0])
                            self.assertTrue((back[..., 3] == 255).all())
                        elif fmt in (BC1, BC1_UI):        # colour, and one-bit alpha: texels under 128 cut out
                            seen = img[..., 3] >= 128
                            err = mean_abs(back[seen][:, :3], img[seen][:, :3])
                            np.testing.assert_array_equal(back[..., 3], np.where(seen, 255, 0))
                        else:
                            err = mean_abs(back, img)
                        self.assertTrue((err <= limit).all(), f"mean abs error {err} over {limit}")
                        if not alpha and fmt in (BC3, BC3_B, BC7):
                            self.assertTrue((back[..., 3] == 255).all(), "an opaque picture must stay opaque")
        img = synthetic(20, 12)
        self.assertEqual(pixels.encode(RGBA8, img), img.tobytes())
        np.testing.assert_array_equal(pixels.decode(RGBA8, 20, 12, pixels.swizzle(img.tobytes(), 80, 12)), img)

    def test_flat_and_extreme_blocks(self):
        """Solid colours, black and white, one-texel pictures: colour within the format's step (5/6-bit endpoints
        for BC1/BC3: 4), alpha and BC4 exact."""
        for colour in ((0, 0, 0, 255), (255, 255, 255, 255), (12, 200, 99, 255), (255, 0, 255, 0), (40, 90, 140, 77)):
            img = np.zeros((8, 8, 4), np.uint8) + np.array(colour, np.uint8)
            for fmt in (BC1, BC3, BC4, BC7):
                with self.subTest(colour=colour, fmt=hex(fmt)):
                    back = pixels.decode(fmt, 8, 8, pixels.encode(fmt, img), linear=True)
                    diff = np.abs(back.astype(int) - colour)
                    if fmt == BC4:
                        self.assertTrue((diff[..., 0] == 0).all())
                    elif fmt == BC1 and colour[3] < 128:
                        self.assertTrue((back == 0).all())
                    elif fmt == BC1:
                        self.assertTrue((diff[..., :3] <= 4).all(), back[0, 0])
                        self.assertTrue((back[..., 3] == 255).all())
                    else:                         # alpha 0 and 255 exact; BC7 may round other alphas by 1
                        self.assertTrue((diff[..., :3] <= (4 if fmt == BC3 else 2)).all(), back[0, 0])
                        exact = fmt == BC3 or colour[3] in (0, 255)
                        self.assertTrue((diff[..., 3] <= (0 if exact else 1)).all(), back[0, 0])
        # red rising while green falls: the colour line runs across the channels' own ranges
        ramp = np.zeros((16, 16, 4), np.uint8)
        ramp[..., 0] = np.arange(16)[None, :] * 16
        ramp[..., 1] = 255 - ramp[..., 0]
        ramp[..., 2] = 99                                  # a blue 5 bits can hold
        ramp[..., 3] = 255
        for fmt, limit in ((BC1, 3), (BC3, 3), (BC7, 2)):
            back = pixels.decode(fmt, 16, 16, pixels.encode(fmt, ramp), linear=True)
            err = mean_abs(back, ramp)
            self.assertTrue((err <= limit).all(), f"{hex(fmt)}: mean abs error {err} over {limit}")
        one = np.array([[[10, 20, 30, 40]]], np.uint8)
        for fmt in (BC1, BC3, BC4, BC7, RGBA8):
            self.assertEqual(pixels.decode(fmt, 1, 1, pixels.encode(fmt, one), linear=True).shape, (1, 1, 4))

    def test_decode_matches_reference(self):
        def one_block(fmt, block):
            return pixels.decode(fmt, 4, 4, pixels.swizzle(block, len(block), 1)).reshape(16, 4).tolist()

        # BC1, four colours (c0 > c1): red, blue, 2/3 red + 1/3 blue, 1/3 red + 2/3 blue; indices 0 1 2 3 repeated
        red_blue = struct.pack("<HHI", 0xF800, 0x001F, sum(k % 4 << 2 * k for k in range(16)))
        four = [[255, 0, 0, 255], [0, 0, 255, 255], [170, 0, 85, 255], [85, 0, 170, 255]]
        self.assertEqual(one_block(BC1, red_blue), four * 4)
        self.assertEqual(one_block(BC1_UI, red_blue), four * 4)
        # BC1, three colours (c0 <= c1): blue, red, half way, see-through black
        blue_red = struct.pack("<HHI", 0x001F, 0xF800, sum(k % 4 << 2 * k for k in range(16)))
        self.assertEqual(one_block(BC1, blue_red), [[0, 0, 255, 255], [255, 0, 0, 255], [127, 0, 127, 255],
                                                    [0, 0, 0, 0]] * 4)
        # BC4, eight values (a0 > a1) and six values plus 0 and 255 (a0 <= a1); indices 0..7 twice
        idx = sum((k % 8) << 3 * k for k in range(16))
        eight = struct.pack("<BB", 200, 100) + idx.to_bytes(6, "little")
        six = struct.pack("<BB", 100, 200) + idx.to_bytes(6, "little")
        v8 = [200, 100, 185, 171, 157, 142, 128, 114]
        v6 = [100, 200, 120, 140, 160, 180, 0, 255]
        self.assertEqual(one_block(BC4, eight), [[v, v, v, 255] for v in v8] * 2)
        self.assertEqual(one_block(BC4, six), [[v, v, v, 255] for v in v6] * 2)
        # BC3: the BC4-style alpha block, then a colour block read as four colours even when c0 <= c1
        for fmt in (BC3, BC3_B):
            got = one_block(fmt, eight + blue_red)
            self.assertEqual(got, [[*c, a] for c, a in zip([[0, 0, 255], [255, 0, 0], [85, 0, 170], [170, 0, 85]] * 4,
                                                            v8 * 2)])
        # BC7 mode 6: endpoints (127, 0, 63, 127) p 1 and (0, 127, 64, 0) p 0 -> (255, 1, 127, 255), (0, 254, 128, 0)
        weights = [0, 4, 9, 13, 17, 21, 26, 30, 34, 38, 43, 47, 51, 55, 60, 64]
        e0, e1 = (255, 1, 127, 255), (0, 254, 128, 0)
        fields = [(1 << 6, 7)]
        for c in range(4):
            fields += [((127, 0, 63, 127)[c], 7), ((0, 127, 64, 0)[c], 7)]
        fields += [(1, 1), (0, 1), (0, 3)] + [(k, 4) for k in range(1, 16)]
        want = [[((64 - w) * a + w * b + 32) >> 6 for a, b in zip(e0, e1)] for w in weights]
        self.assertEqual(one_block(BC7, pack_bits(fields)), want)
        # BC7 with no mode bit: transparent black
        self.assertEqual(one_block(BC7, bytes(16)), [[0, 0, 0, 0]] * 16)
        # RGBA8: bytes in order
        texels = bytes(range(64))
        self.assertEqual(pixels.decode(RGBA8, 4, 4, pixels.swizzle(texels, 16, 4)).reshape(16, 4).tolist(),
                         [list(texels[i:i + 4]) for i in range(0, 64, 4)])

    @unittest.skipUnless(HAVE_PIL, "Pillow is not installed (an extra reference only)")
    def test_decode_matches_pillow_on_random_blocks(self):
        rng = np.random.default_rng(3)
        w, h = 64, 64
        n = (w // 4) * (h // 4)
        for fmt, dxgi, size in ((BC1, 71, 8), (BC3, 77, 16), (BC4, 80, 8), (BC7, 98, 16)):
            with self.subTest(fmt=hex(fmt)):
                blocks = rng.integers(0, 256, (n, size), dtype=np.uint8)
                if fmt == BC7:
                    blocks[:, 0] |= (1 << (np.arange(n) % 8)).astype(np.uint8)   # every mode, none empty
                mine = pixels.decode(fmt, w, h, blocks.tobytes(), linear=True)
                theirs = pillow_decode(dxgi, w, h, blocks.tobytes())
                if fmt == BC4:
                    mine = mine[..., :3]
                    theirs = theirs[..., :3]
                np.testing.assert_array_equal(mine, theirs)

    def test_mips_halve_to_1x1(self):
        img = synthetic(100, 30)
        chain = pixels.mips(img, tx12.max_mips(100, 30))
        self.assertEqual([m.shape[:2] for m in chain],
                         [tx12.mip_dims(100, 30, k)[::-1] for k in range(len(chain))])
        self.assertEqual(chain[-1].shape, (1, 1, 4))
        np.testing.assert_array_equal(chain[0], img)
        # a 2x2 box, rounded: (10 + 20 + 30 + 41 + 2) // 4 = 25
        quad = np.zeros((2, 2, 4), np.uint8)
        quad[..., 0] = [[10, 20], [30, 41]]
        quad[..., 3] = 255
        self.assertEqual(pixels.mips(quad, 2)[1].tolist(), [[[25, 0, 0, 255]]])
        flat = np.full((64, 16, 4), 77, np.uint8)
        for m in pixels.mips(flat, 7):
            self.assertTrue((m == 77).all())
        self.assertEqual(len(pixels.mips(flat, 1)), 1)
        with self.assertRaises(tx12.TexError):
            pixels.mips(flat, 8)
        with self.assertRaises(tx12.TexError):
            pixels.mips(flat, 0)

    def test_colour_under_alpha_0_survives_smaller_copies(self):
        # normal maps keep data in red, green and blue where alpha is 0: every way a texture's picture is made smaller
        # (or larger) averages the channels on their own, never weighted by alpha
        img = synthetic(64, 48, seed=11)
        clear, half = img.copy(), img.copy()
        clear[..., 3] = 0
        half[:, ::2, 3] = 0
        opaque = img.copy()
        opaque[..., 3] = 255
        ways = {"mips": lambda p: pixels.mips(p, 7), "halved": lambda p: [pixels.resize(p, 32, 24)],
                "shrunk": lambda p: [pixels.resize(p, 37, 11)], "grown": lambda p: [pixels.resize(p, 90, 100)],
                "preview": lambda p: [pixels.stand_in(p)]}
        for name, way in ways.items():
            want = way(opaque)
            for pic in (clear, half):
                for got, w in zip(way(pic), want, strict=True):
                    with self.subTest(way=name, size=got.shape[:2]):
                        np.testing.assert_array_equal(got[..., :3], w[..., :3])
        # and through the encoders that have an alpha of their own: the colour is as good with alpha 0 as with 255
        for fmt in (0x02, 0x07, 0x16):
            off = []
            for pic in (opaque, clear):
                back = pixels.decode(fmt, 64, 48, pixels.encode(fmt, pic), linear=True)
                self.assertTrue((back[..., 3] == pic[0, 0, 3]).all())
                off.append(np.abs(back[..., :3].astype(int) - img[..., :3]).mean())
            with self.subTest(fmt=hex(fmt)):
                self.assertLessEqual(off[1], off[0] + 0.1)

    def test_resize_and_average(self):
        img = np.arange(4 * 4 * 4, dtype=np.uint8).reshape(4, 4, 4)
        half = pixels.resize(img, 2, 2)
        want = img.astype(float).reshape(2, 2, 2, 2, 4).mean((1, 3))
        np.testing.assert_array_equal(half, np.round(want).astype(np.uint8))
        self.assertEqual(pixels.resize(img, 4, 4).tolist(), img.tolist())
        # shrinking by a fraction keeps a flat picture flat and a ramp in order
        ramp = np.zeros((6, 90, 4), np.uint8)
        ramp[..., 0] = np.arange(90)[None, :] * 2
        ramp[..., 3] = 255
        small = pixels.resize(ramp, 37, 5)
        self.assertEqual(small.shape, (5, 37, 4))
        self.assertTrue((np.diff(small[0, :, 0].astype(int)) >= 0).all())
        self.assertTrue((small[..., 3] == 255).all())
        self.assertTrue((pixels.resize(np.full((30, 50, 4), 9, np.uint8), 7, 13) == 9).all())
        # growing: bilinear, corners kept, flat stays flat
        two = np.zeros((2, 2, 4), np.uint8)
        two[..., 0] = [[0, 100], [100, 200]]
        big = pixels.resize(two, 8, 8)
        self.assertEqual(big.shape, (8, 8, 4))
        self.assertEqual((big[0, 0, 0], big[7, 7, 0], big[0, 7, 0]), (0, 200, 100))
        self.assertTrue((np.diff(big[0, :, 0].astype(int)) >= 0).all())
        # the loading preview: 32x32 by default, any size up to 32 a side on request
        self.assertEqual(pixels.stand_in(synthetic(256, 256)).shape, (32, 32, 4))
        self.assertEqual(pixels.stand_in(synthetic(64, 32), 32, 16).shape, (16, 32, 4))
        self.assertTrue((pixels.stand_in(np.full((64, 64, 4), 200, np.uint8)) == 200).all())
        # average colour: floats 0..1, red green blue alpha
        avg = np.zeros((2, 2, 4), np.uint8)
        avg[..., 0] = [[255, 0], [0, 255]]
        avg[..., 1] = 51
        avg[..., 3] = [[255, 255], [0, 0]]
        self.assertEqual(pixels.average(avg), (0.5, 0.2, 0.0, 0.5))
        self.assertTrue(all(type(x) is float for x in pixels.average(avg)))
        with self.assertRaises(tx12.TexError):
            pixels.resize(img, 0, 4)
        with self.assertRaises(tx12.TexError):
            pixels.resize(img[..., :3], 2, 2)

    def test_astc_refused(self):
        img = synthetic(12, 12)
        for fmt in (ASTC, 0x14, 0x15, 0x99):
            with self.subTest(fmt=hex(fmt)):
                with self.assertRaises(tx12.TexError) as cm:
                    pixels.encode(fmt, img)
                self.assertEqual(str(cm.exception), REFUSED)
                with self.assertRaises(tx12.TexError) as cm:
                    pixels.decode(fmt, 12, 12, bytes(4096))
                self.assertEqual(str(cm.exception), REFUSED)
        with self.assertRaises(tx12.TexError):
            pixels.encode(BC7, img[..., :3])
        with self.assertRaises(tx12.TexError):
            pixels.encode(BC7, img.astype(np.float32))
        with self.assertRaises(tx12.TexError):
            pixels.decode(BC7, 12, 12, bytes(100))


if __name__ == "__main__":
    unittest.main()
