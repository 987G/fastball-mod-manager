"""Replacing one texture with a mod's PNG the way Mod the Show Manager's mods expect: the size rule (the same size;
exactly 2x, 4x or 8x larger up to 8192 a side; anything else fitted), the alpha-mask rule, the format, the mips, the
loading preview and the average colour.

Packs are made in the test (tests/test_tex_tx12.py's make_pack, pictures encoded with app/tex/pixels.py); no game
data. Each new entry is written into its pack with tx12.write, read back and decoded: every mip must be exactly what
its format keeps of the picture it should hold (so the encoding, block-linear layout, chunks and write lose nothing),
and level 0 within the codec's error bound of that picture (tests/test_tex_pixels.py's, measured on level-0-sized
pictures: a small mip or a preview has detail across its 4x4 blocks no block format keeps that well). Skipped where
numpy is missing, except describe(), which the manager uses without numpy.
"""
import dataclasses
import importlib.util
import struct
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from app.tex import png as png_mod
from app.tex import replace, tx12
from tests.test_tex_tx12 import PackTest, make_pack, mip_size, rand, spec, stored

HAVE_NUMPY = importlib.util.find_spec("numpy") is not None
if HAVE_NUMPY:
    import numpy as np
    from app.tex import pixels
    from tests.test_tex_pixels import mean_abs, synthetic

RGBA8, BC1_UI, BC3_B, BC1, BC3, BC4, BC7 = 0x02, 0x05, 0x06, 0x0D, 0x07, 0x13, 0x16
LIMITS = {RGBA8: 0, BC1_UI: 8, BC3_B: 8, BC1: 8, BC3: 8, BC4: 4, BC7: 4}   # mean abs error a channel (Task 3's)
REFUSED = "This texture uses a format the manager can't change yet."
KIB, MIB = 1024, 1024 * 1024
ROOT = Path(__file__).resolve().parents[1]


def other(w, h, alpha=True, seed=0):
    """A picture unlike synthetic()'s: its colours inverted (alpha left as it is)."""
    img = synthetic(w, h, alpha=alpha, seed=seed)
    img[..., :3] = 255 - img[..., :3]
    return img


def ramp(w, h, alpha=True, seed=0):
    """Colours changing along the long side only (red down, green up, alpha up), light noise: a picture whose 4x4
    blocks a block format keeps well at any size, its previews and fitted copies too."""
    t = np.linspace(0.0, 1.0, max(w, h))
    t = np.broadcast_to(t[None, :] if w >= h else t[:, None], (h, w))
    img = np.stack([255 * (1 - t), 255 * t, np.full((h, w), 99.0), 64 + 128 * t], -1)
    img += np.random.default_rng(seed).normal(0, 1, (h, w, 4))
    if not alpha:
        img[..., 3] = 255
    return np.clip(np.round(img), 0, 255).astype(np.uint8)


def blocks(fmt, pic):
    """One picture as the game stores a mip of `fmt` (our encoder, block-linear)."""
    h, w = pic.shape[:2]
    return pixels.swizzle(pixels.encode(fmt, pic), *pixels.layout(fmt, w, h))


def kept(fmt, pic):
    """What `fmt` keeps of a picture: encoded and decoded again."""
    h, w = pic.shape[:2]
    return pixels.decode(fmt, w, h, pixels.encode(fmt, pic), linear=True)


def original(name, fmt, img, count, preview=None):
    """A make_pack entry holding img's first `count` mips in `fmt`, chunked the game's way, with the pack's average
    colour and, when preview = (w, h), a loading preview that size."""
    h, w = img.shape[:2]
    levels = [blocks(fmt, pic) for pic in pixels.mips(img, count)]
    chunks = [(first, n, stored(b"".join(levels[first:first + n])))
              for first, n in tx12.chunk_plan([len(d) for d in levels])]
    pv = None if preview is None else (*preview, stored(blocks(fmt, pixels.stand_in(img, *preview))))
    return spec(name, fmt, w, h, count, chunks, pv, pixels.average(img), b"".join(levels))


class DescribeTest(PackTest):
    """The note the manager shows for a replaced texture: standard library only."""

    def entry(self, w, h):
        path = self.dir / "D.TEX"
        make_pack(path, [spec("t", BC1, w, h, 1, [(0, 1, stored(rand(1, mip_size(BC1, w, h))))])])
        return tx12.read_table(path)[0]

    def test_describe_wording(self):
        cases = {(64, 32): {(64, 32): "same size", (128, 64): "2x larger", (256, 128): "4x larger",
                            (512, 256): "8x larger", (1024, 512): "fitted to 64x32", (128, 32): "fitted to 64x32",
                            (64, 64): "fitted to 64x32", (32, 16): "fitted to 64x32", (192, 96): "fitted to 64x32",
                            (100, 50): "fitted to 64x32"},
                 (1024, 4): {(8192, 32): "8x larger", (16384, 64): "fitted to 1024x4"},
                 (1125, 4): {(9000, 32): "fitted to 1125x4", (4500, 16): "4x larger"},
                 (4, 1125): {(32, 9000): "fitted to 4x1125"},
                 (4096, 4096): {(8192, 8192): "2x larger", (16384, 16384): "fitted to 4096x4096"}}
        for size, pngs in cases.items():
            entry = self.entry(*size)
            for png, note in pngs.items():
                with self.subTest(texture=size, png=png):
                    self.assertEqual(replace.describe(entry, *png), note)

    def test_describe_needs_no_numpy(self):
        path = self.dir / "D.TEX"
        make_pack(path, [spec("t", BC1, 64, 32, 1, [(0, 1, stored(rand(2, mip_size(BC1, 64, 32))))])])
        code = ("import sys\n"
                "sys.path.insert(0, sys.argv[2])\n"
                "sys.modules['numpy'] = None\n"           # import numpy now fails, as in the manager's Python
                "from app.tex import replace, tx12\n"
                "entry = tx12.read_table(sys.argv[1])[0]\n"
                "print(replace.describe(entry, 128, 64))\n")
        done = subprocess.run([sys.executable, "-c", code, str(path), str(ROOT)], cwd=ROOT, capture_output=True,
                              text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "2x larger"), done.stderr)


class Checks(PackTest):
    """Writing a new entry into its pack and checking what reads back (no tests of its own)."""

    def pack(self, *specs):
        path = self.dir / "TEST.TEX"
        make_pack(path, list(specs))
        return tx12.Pack.read(path)

    def written(self, pack, index, new):
        """The pack with the new entry written in, read back: (pack, entry)."""
        out = self.dir / "OUT.TEX"
        tx12.write(pack, {index: new}, out)
        back = tx12.Pack.read(out)
        return back, back.entries[index]

    def decoded(self, back, e):
        """Every mip of the entry as it reads back from the pack, decoded."""
        data, at, out = back.unpacked(e), 0, []
        for lv in e.levels:
            out.append(pixels.decode(e.fmt, lv.width, lv.height, data[at:]))
            at += lv.size
        return out

    def assert_holds(self, fmt, got, want, what=""):
        """A decoded picture is `want` within its format's error bound."""
        self.assertEqual(got.shape, want.shape, what)
        limit = LIMITS[fmt]
        if fmt == BC4:                                     # one channel: red
            err = mean_abs(got[..., :1], want[..., :1])
        elif fmt in (BC1, BC1_UI):                         # colour where seen; alpha one bit
            seen = want[..., 3] >= 128
            np.testing.assert_array_equal(got[..., 3], np.where(seen, 255, 0), what)
            err = mean_abs(got[seen][:, :3], want[seen][:, :3]) if seen.any() else np.zeros(3)
        else:
            err = mean_abs(got, want)
        self.assertTrue((err <= limit).all(), f"{what}: mean abs error {err} over {limit}")

    def assert_round_trip(self, pack, index, new, want0, count):
        """Written into the pack, read back and decoded, the entry holds want0's chain of `count` mips: each exactly
        what the format keeps of it, level 0 within the format's error bound."""
        back, e = self.written(pack, index, new)
        got = self.decoded(back, e)
        self.assertEqual(len(got), count)
        for m, (g, w) in enumerate(zip(got, pixels.mips(want0, count))):
            np.testing.assert_array_equal(g, kept(e.fmt, w), f"{e.fmt:#x} mip {m}")
        self.assert_holds(e.fmt, got[0], want0, f"{e.fmt:#x} level 0")
        return back, e


@unittest.skipUnless(HAVE_NUMPY, "numpy is not installed (only the worker's Python needs it)")
class ReplaceTest(Checks):

    def test_same_size_keeps_format_and_levels(self):
        img = synthetic(128, 64, seed=1)
        png = other(128, 64, seed=2)
        for fmt in LIMITS:
            with self.subTest(fmt=hex(fmt)):
                pack = self.pack(original("Wall-Sign", fmt, img, 4))      # 4 of 8 mips: the count is kept
                entry = pack.entries[0]
                self.assertEqual(replace.describe(entry, 128, 64), "same size")
                new = replace.new_entry(pack, entry, png)
                self.assertEqual(new.fmt, fmt)
                self.assertEqual([(w, h) for w, h, _ in new.levels], [(lv.width, lv.height) for lv in entry.levels])
                self.assertEqual([len(d) for _, _, d in new.levels], [lv.size for lv in entry.levels])
                self.assertIsNone(new.preview)
                self.assertEqual(new.avg_rgba, pixels.average(png))
                back, e = self.assert_round_trip(pack, 0, new, png, 4)
                self.assertEqual((e.name, e.fmt, e.width, e.height, e.mips), ("Wall-Sign", fmt, 128, 64, 4))
                np.testing.assert_allclose(e.average, pixels.average(png), atol=1e-6)

    def test_4x_larger_entry_and_chunks(self):
        # BC7 128x64, every mip, a preview -> 512x256 with two more mips; mip 0 (128 KiB) a chunk of its own
        pack = self.pack(original("Jersey-Color", BC7, synthetic(128, 64, seed=3), 8, preview=(32, 16)))
        entry = pack.entries[0]
        png = other(512, 256, seed=4)
        self.assertEqual(replace.describe(entry, 512, 256), "4x larger")
        new = replace.new_entry(pack, entry, png)
        self.assertEqual([(w, h) for w, h, _ in new.levels], [tx12.mip_dims(512, 256, m) for m in range(10)])
        self.assertEqual(new.preview[:2], (32, 16))
        back, e = self.assert_round_trip(pack, 0, new, png, 10)
        self.assertEqual((e.fmt, e.width, e.height, e.mips), (BC7, 512, 256, 10))
        self.assertEqual([(c.first_level, c.level_count, c.method) for c in e.chunks], [(0, 1, 0), (1, 9, 0)])
        self.assertEqual(e.chunks[0].unpacked, 128 * KIB)
        # RGBA8 256x256 with 3 mips -> 1024x1024 with 5: mip 0 (4 MiB) in 512 KiB LZ4 blocks, mip 1 (1 MiB) alone
        pack = self.pack(original("Banner", RGBA8, synthetic(256, 256, seed=5), 3))
        png = other(1024, 1024, seed=6)
        self.assertEqual(replace.describe(pack.entries[0], 1024, 1024), "4x larger")
        new = replace.new_entry(pack, pack.entries[0], png)
        back, e = self.assert_round_trip(pack, 0, new, png, 5)
        self.assertEqual([(c.first_level, c.level_count, c.method) for c in e.chunks],
                         [(0, 1, tx12.LZ4_BLOCKS), (1, 1, 0), (2, 3, 0)])
        self.assertEqual((e.chunks[0].unpacked, e.chunks[1].unpacked), (4 * MIB, MIB))
        np.testing.assert_array_equal(self.decoded(back, e)[0], png)

    def test_one_mip_original_stays_one_mip(self):
        # menu art has no mip chain: made larger, it still has none
        for fmt in (BC7, RGBA8):
            pack = self.pack(original("Menu-Art", fmt, synthetic(64, 32, seed=20), 1))
            entry = pack.entries[0]
            for scale in (2, 4):
                with self.subTest(fmt=hex(fmt), scale=scale):
                    png = other(64 * scale, 32 * scale, seed=21)
                    self.assertEqual(replace.describe(entry, 64 * scale, 32 * scale), f"{scale}x larger")
                    new = replace.new_entry(pack, entry, png)
                    self.assertEqual(len(new.levels), 1)
                    self.assertEqual(new.levels[0][:2], (64 * scale, 32 * scale))
                    back, e = self.assert_round_trip(pack, 0, new, png, 1)
                    self.assertEqual((e.width, e.height, e.mips, len(e.chunks)), (64 * scale, 32 * scale, 1, 1))

    def test_other_size_is_fitted(self):
        pack = self.pack(original("Sign", BC3, synthetic(128, 64, seed=7), 8))
        entry = pack.entries[0]
        # 3x: not 2, 4 or 8 -> each 3x3 square's average, rounded
        png = other(384, 192, seed=8)
        self.assertEqual(replace.describe(entry, 384, 192), "fitted to 128x64")
        want = np.floor(png.reshape(64, 3, 128, 3, 4).mean((1, 3)) + 0.5).astype(np.uint8)
        new = replace.new_entry(pack, entry, png)
        self.assertEqual([(w, h) for w, h, _ in new.levels], [tx12.mip_dims(128, 64, m) for m in range(8)])
        self.assertEqual(new.avg_rgba, pixels.average(want))
        self.assert_round_trip(pack, 0, new, want, 8)
        # 2x one way only, 16x, smaller, any size: fitted the same way, the original's 8 mips (a ramp: synthetic()'s
        # wave, 16 times smaller, would change across every 4x4 block)
        for size in ((256, 64), (2048, 1024), (64, 32), (200, 100)):
            with self.subTest(png=size):
                self.assertEqual(replace.describe(entry, *size), "fitted to 128x64")
                png = ramp(*size, seed=9)
                new = replace.new_entry(pack, entry, png)
                self.assertEqual(new.levels[0][:2], (128, 64))
                self.assert_round_trip(pack, 0, new, pixels.resize(png, 128, 64), 8)

    def test_opaque_png_keeps_original_alpha(self):
        img = synthetic(128, 64, alpha=True, seed=10)             # alpha a gradient: a mask the game shows through
        for fmt in (RGBA8, BC3, BC7, BC1):
            pack = self.pack(original("Jersey-Color", fmt, img, 8))
            entry = pack.entries[0]
            old = pixels.decode(fmt, 128, 64, pack.unpacked(entry))
            for scale in (1, 2, 4):
                with self.subTest(fmt=hex(fmt), scale=scale):
                    png = other(128 * scale, 64 * scale, alpha=False, seed=11)
                    # read-only, as the worker makes it from the PNG's bytes: new_entry must not write into it
                    frozen = np.frombuffer(png.tobytes(), np.uint8).reshape(png.shape)
                    new = replace.new_entry(pack, entry, frozen)
                    want = png.copy()
                    want[..., 3] = pixels.resize(old, 128 * scale, 64 * scale)[..., 3]
                    count = 8 + scale.bit_length() - 1
                    back, e = self.assert_round_trip(pack, 0, new, want, count)
                    self.assertEqual(new.avg_rgba, pixels.average(want))
                    got = self.decoded(back, e)[0]
                    if scale == 1 and fmt == RGBA8:                 # exact: the very alpha the original held
                        np.testing.assert_array_equal(got[..., 3], img[..., 3])
                    self.assertLess(got[..., 3].mean(), 160)        # the mask, not an opaque picture
                    self.assertTrue((frozen == png).all())

    def test_png_with_alpha_replaces_alpha(self):
        img = synthetic(128, 64, alpha=True, seed=12)
        opaque_but_one = other(128, 64, alpha=False, seed=13)
        opaque_but_one[5, 7, 3] = 254                             # one texel not quite opaque: the PNG's alpha
        own_mask = other(128, 64, alpha=True, seed=14)[::-1].copy()   # a mask running the other way
        for fmt in (RGBA8, BC3, BC7):
            pack = self.pack(original("Jersey-Color", fmt, img, 8))
            for name, png in (("opaque but one", opaque_but_one), ("own mask", own_mask)):
                with self.subTest(fmt=hex(fmt), png=name):
                    new = replace.new_entry(pack, pack.entries[0], png)
                    back, e = self.assert_round_trip(pack, 0, new, png, 8)
                    got = self.decoded(back, e)[0]
                    if fmt == RGBA8:
                        np.testing.assert_array_equal(got[..., 3], png[..., 3])
                    if png is opaque_but_one:
                        self.assertGreaterEqual(int(got[..., 3].min()), 250)

    def test_9000_wide_is_fitted_not_8x(self):
        for (w, h), (pw, ph), note, size, count in (((1024, 4), (8192, 32), "8x larger", (8192, 32), 5),
                                                    ((1125, 4), (9000, 32), "fitted to 1125x4", (1125, 4), 2),
                                                    ((4, 1125), (32, 9000), "fitted to 4x1125", (4, 1125), 2)):
            with self.subTest(png=(pw, ph)):
                pack = self.pack(original("Ribbon", BC1, synthetic(w, h, alpha=False, seed=15), 2))
                entry = pack.entries[0]
                self.assertEqual(replace.describe(entry, pw, ph), note)
                png = ramp(pw, ph, alpha=False, seed=16)
                new = replace.new_entry(pack, entry, png)
                self.assertEqual((new.levels[0][:2], len(new.levels)), (size, count))
                want = png if size == (pw, ph) else pixels.resize(png, *size)
                back, e = self.assert_round_trip(pack, 0, new, want, count)
                self.assertEqual((e.width, e.height, e.mips), (*size, count))

    def test_preview_regenerated(self):
        img = synthetic(128, 64, seed=17)
        pack = self.pack(original("Logo", BC3, img, 8, preview=(32, 16)),
                         original("Logo-Small", BC3, img, 8, preview=(16, 8)),
                         original("Plain", BC3, img, 8))
        for index, scale, size in ((0, 1, (32, 16)), (0, 2, (32, 16)), (1, 1, (16, 8)), (1, 4, (16, 8)),
                                   (2, 1, None)):
            with self.subTest(entry=pack.entries[index].name, scale=scale):
                entry = pack.entries[index]
                png = ramp(128 * scale, 64 * scale, seed=18)
                new = replace.new_entry(pack, entry, png)
                back, e = self.written(pack, index, new)
                if size is None:                                  # the original had none: none made
                    self.assertIsNone(new.preview)
                    self.assertIsNone(e.preview)
                    self.assertEqual(e.raw[0x137] & 0x40, 0)
                    continue
                self.assertEqual(new.preview[:2], size)
                self.assertEqual(len(new.preview[2]), mip_size(BC3, *size))
                self.assertEqual((e.preview.width, e.preview.height), size)
                got = pixels.decode(BC3, *size, back.preview(e))
                want = pixels.stand_in(png, *size)
                np.testing.assert_array_equal(got, kept(BC3, want))
                self.assert_holds(BC3, got, want, "preview")
                was = pixels.decode(BC3, *size, pack.preview(entry))
                self.assertGreater(mean_abs(got, was)[:3].mean(), 40, "the old preview was kept")

    def test_refuses_what_tx12_cannot_write(self):
        path = self.dir / "ODD.TEX"
        make_pack(path, [spec(f"t{fmt:x}", fmt, 16, 16, 1, [(0, 1, stored(rand(3, mip_size(fmt, 16, 16))))])
                         for fmt in (0x59, 0x14, 0x15)])
        odd = tx12.Pack.read(path)
        img = synthetic(16, 16, seed=19)
        pack = self.pack(original("lightmap", BC7, img, 1))
        entry = pack.entries[0]
        for e in odd.entries + [dataclasses.replace(entry, fmt=0x77)]:
            with self.subTest(fmt=hex(e.fmt)):
                with self.assertRaises(tx12.TexError) as cm:
                    replace.new_entry(odd, e, img)
                self.assertEqual(str(cm.exception), REFUSED)
        raw = bytearray(entry.raw)
        struct.pack_into("<H", raw, 0x5a, 2)                      # two layers
        with self.assertRaises(tx12.TexError) as cm:
            replace.new_entry(pack, dataclasses.replace(entry, raw=bytes(raw)), img)
        self.assertEqual(str(cm.exception), "lightmap in TEST.TEX is a layered texture the manager can't change.")
        for bad in (img[..., :3], img.astype(np.float32)):
            with self.assertRaises(tx12.TexError):
                replace.new_entry(pack, entry, bad)


UNIFORM = "NSW/UNIFORMS/MLB/NYY/HOME/UNIFORM.TEX"


class NormalPairsTest(unittest.TestCase):
    """Which colour pictures get their normal's old logo taken out: standard library only (the manager decides it
    when it makes the worker's job)."""

    def test_pairs_only_in_uniform_packs(self):
        self.assertEqual(replace.normal_pairs(UNIFORM, ["jersey-color", "logo"]), {"jersey-color": "jersey-normal"})
        self.assertEqual(replace.normal_pairs(UNIFORM.lower(), ["Tshirt-Color"]), {"Tshirt-Color": "tshirt-normal"})
        self.assertEqual(replace.normal_pairs("NSW/UNIFORMS/TEAM.TEX", ["jersey-color"]), {})
        self.assertEqual(replace.normal_pairs("NSW/UNIFORMS/X/UNIFORM2.TEX", ["jersey-color"]), {})
        self.assertEqual(replace.normal_pairs(UNIFORM, ["jersey-colors", "jersey-normal", "color"]), {})

    def test_own_normal_means_no_pair(self):
        self.assertEqual(replace.normal_pairs(UNIFORM, ["jersey-color", "Jersey-Normal", "letters-color"]),
                         {"letters-color": "letters-normal"})


@unittest.skipUnless(HAVE_NUMPY, "numpy is not installed (only the worker's Python needs it)")
class StitchTest(Checks):
    """A jersey colour picture whose old logo is gone: the logo's shine goes from the normal map too (MTSM [D])."""

    LOGO = (slice(8, 16), slice(16, 32))                          # rows, columns: whole 4x4 blocks

    def jersey(self, seed=30):
        """(colour, normal) originals, 64x32: the colour a ramp with a yellow logo; the normal plain fabric (140, 120,
        240) with shine 190, the logo's stitching bumpy with shine 30 (the fabric around a cleared logo is what fills
        it: tests/test_cleared_spot_takes_the_fabric_around_it)."""
        colour = ramp(64, 32, alpha=False, seed=seed)
        colour[self.LOGO] = (250, 220, 10, 255)
        normal = np.zeros((32, 64, 4), np.uint8)
        normal[...] = (140, 120, 240, 190)
        normal[self.LOGO] = other(64, 32, alpha=True, seed=seed + 1)[self.LOGO]
        normal[self.LOGO + (3,)] = 30
        return colour, normal

    def uniform(self, colour, normal):
        """A UNIFORM.TEX: the jersey's colour (BC3, 7 mips), its normal (BC3, 6 mips) and a logo; read back."""
        path = self.dir / "UNIFORM.TEX"
        make_pack(path, [original("jersey-color", BC3, colour, 7), original("jersey-normal", BC3, normal, 6),
                         original("logo", BC3, colour, 1)])
        return tx12.Pack.read(path)

    def flat_where(self, normal, mask):
        """The normal flattened where mask is set: each channel the median of the rest (the fabric's own value),
        halves up; (128, 128, 255) and the alpha's median of all when the mask covers everything."""
        want = normal.copy()
        med = lambda v: int(np.floor(np.median(v) + 0.5))
        if (~mask).any():
            rest = normal[~mask]
            want[mask] = tuple(med(rest[:, k]) for k in range(4))
        else:
            want[mask] = (128, 128, 255, med(normal[..., 3]))
        return want

    def test_cleared_spot_takes_the_fabric_around_it(self):
        """A jersey whose panels differ (left (132, 130, 255, 0), right (118, 144, 250, 0): plain fabric tilted a little
        differently): a logo cleared on each panel takes that panel's own fabric, not one value for the whole
        jersey."""
        colour, _ = self.jersey(seed=90)
        normal = np.zeros((32, 64, 4), np.uint8)
        normal[:, :32] = (132, 130, 255, 0)
        normal[:, 32:] = (118, 144, 250, 0)
        left, right = (slice(8, 16), slice(8, 20)), (slice(16, 24), slice(44, 56))
        for spot in (left, right):
            normal[spot] = (90, 170, 120, 200)                          # the stitching
            colour[spot] = (250, 220, 10, 255)
        pack = self.uniform(colour, normal)
        c, n = pack.entries[0], pack.entries[1]
        old = pixels.decode(BC3, 64, 32, pack.unpacked(c))
        png = old.copy()
        for spot in (left, right):
            png[spot] = (30, 60, 200, 255)                              # painted over
        back, e = self.written(pack, 1, replace.flattened_normal(pack, c, n, png))
        got = pixels.decode(BC3, 64, 32, back.unpacked(e)).astype(int)
        self.assertTrue((np.abs(got[left] - (132, 130, 255, 0)) <= 4).all(), got[left][0, 0])
        self.assertTrue((np.abs(got[right] - (118, 144, 250, 0)) <= 4).all(), got[right][0, 0])

    def test_stitching_rim_left_around_the_spot_is_not_copied_in(self):
        """On a real jersey the cleared spot (where the colour changed) stops a texel or two inside the stitching, so
        the texels just around it are the stitching's rim (shiny, tilted), not fabric. The fill takes only texels that
        look like plain fabric (near the texture's fabric median), so the spot gets the fabric, not the rim."""
        colour, _ = self.jersey(seed=95)
        normal = np.zeros((32, 64, 4), np.uint8)
        normal[...] = (132, 130, 255, 0)
        normal[6:18, 14:34] = (100, 160, 132, 150)                  # the stitching, 2 texels wider than the spot
        spot = (slice(8, 16), slice(16, 32))
        colour[spot] = (250, 220, 10, 255)
        pack = self.uniform(colour, normal)
        c, n = pack.entries[0], pack.entries[1]
        old = pixels.decode(BC3, 64, 32, pack.unpacked(c))
        png = old.copy()
        png[spot] = (30, 60, 200, 255)
        back, e = self.written(pack, 1, replace.flattened_normal(pack, c, n, png))
        got = pixels.decode(BC3, 64, 32, back.unpacked(e)).astype(int)
        self.assertTrue((np.abs(got[spot] - (132, 130, 255, 0)) <= 6).all(), got[spot][0, 0])
        # nothing plain anywhere near: the fabric median
        pic = np.zeros((16, 16, 4), np.uint8)
        pic[...] = (100, 160, 132, 150)
        pic[:2] = (132, 130, 255, 0)
        changed = np.zeros((16, 16), bool)
        changed[4:12, 4:12] = True
        from app.tex import replace as rp
        rp._fill_from_around(pic, changed, fabric=(132, 130, 255, 0))
        self.assertTrue((np.abs(pic[changed].astype(int) - (132, 130, 255, 0)) <= 6).all(), pic[8, 8])

    def test_nearly_cleared_jersey_fills_fast(self):
        """A 2048x1024 jersey cleared everywhere but an 8-texel border fills in well under 2 s, with the border's
        fabric."""
        import time
        from app.tex import replace as rp
        pic = np.zeros((1024, 2048, 4), np.uint8)
        pic[...] = (132, 130, 255, 0)
        changed = np.ones((1024, 2048), bool)
        changed[8:-8, 8:-8] = True
        changed[:8], changed[-8:], changed[:, :8], changed[:, -8:] = False, False, False, False
        pic[changed] = (90, 170, 120, 200)
        t = time.perf_counter()
        rp._fill_from_around(pic, changed)
        self.assertLess(time.perf_counter() - t, 2.0)
        self.assertTrue((np.abs(pic[changed].astype(int) - (132, 130, 255, 0)) <= 1).all())

    def test_flattened_normal_uses_fabric_value(self):
        # a game-like jersey normal: plain fabric (132, 130, 255, 0), the sewn logo bumpy with blue 132 and shine 150
        colour, _ = self.jersey(seed=80)
        normal = np.zeros((32, 64, 4), np.uint8)
        normal[...] = (132, 130, 255, 0)
        normal[self.LOGO] = (110, 150, 132, 150)
        pack = self.uniform(colour, normal)
        c, n = pack.entries[0], pack.entries[1]
        old = pixels.decode(BC3, 64, 32, pack.unpacked(c))
        png = old.copy()
        png[self.LOGO] = ramp(64, 32, alpha=False, seed=80)[self.LOGO]     # the logo painted out
        new = replace.flattened_normal(pack, c, n, png)
        back, e = self.written(pack, 1, new)
        got = pixels.decode(BC3, 64, 32, back.unpacked(e))
        fabric = np.array((132, 130, 255, 0))
        self.assertTrue((np.abs(got[self.LOGO].astype(int) - fabric) <= 3).all(), got[self.LOGO][0, 0])

    def test_removed_logo_flattens_normal_there_only(self):
        colour, normal = self.jersey()
        pack = self.uniform(colour, normal)
        c, n = pack.entries[0], pack.entries[1]
        old = pixels.decode(BC3, 64, 32, pack.unpacked(c))           # the colour as exported from the game
        was = pixels.decode(BC3, 64, 32, pack.unpacked(n))
        png = old.copy()
        png[self.LOGO] = ramp(64, 32, alpha=False, seed=30)[self.LOGO]   # the logo painted out
        png[:4, :, 0] = np.clip(old[:4, :, 0].astype(int) + 20, 0, 255)  # a slight retint: under the threshold
        mask = np.zeros((32, 64), bool)
        mask[self.LOGO] = True
        want = self.flat_where(was, mask)
        self.assertEqual(int(want[10, 20, 3]), int(np.floor(np.median(was[~mask][:, 3]) + 0.5)))
        self.assertGreater(int(want[10, 20, 3]), 150)                    # the jersey's shine, not the logo's
        new = replace.flattened_normal(pack, c, n, png)
        self.assertEqual(new.fmt, BC3)
        self.assertEqual([(w, h) for w, h, _ in new.levels], [(lv.width, lv.height) for lv in n.levels])
        back, e = self.assert_round_trip(pack, 1, new, want, 6)
        got = pixels.decode(BC3, 64, 32, back.unpacked(e))
        self.assertTrue((np.abs(got[mask].astype(int) - want[10, 20].astype(int)) <= 4).all())
        self.assertLess(mean_abs(got[~mask], was[~mask]).max(), 4)        # elsewhere as it was
        # a colour changed everywhere: flat everywhere, the alpha the normal's overall median
        new = replace.flattened_normal(pack, c, n, 255 - old)
        self.assert_round_trip(pack, 1, new, self.flat_where(was, np.ones((32, 64), bool)), 6)

    def test_sizes_differ_compared_at_the_normals_size(self):
        # the colour PNG 2x larger (128x64) over a 64x32 BC3 colour; the normal BC7 at half size (32x16)
        colour, normal = self.jersey(seed=40)
        path = self.dir / "UNIFORM.TEX"
        make_pack(path, [original("jersey-color", BC3, colour, 7),
                         original("jersey-normal", BC7, pixels.resize(normal, 32, 16), 6)])
        pack = tx12.Pack.read(path)
        c, n = pack.entries
        old = pixels.decode(BC3, 64, 32, pack.unpacked(c))
        was = pixels.decode(BC7, 32, 16, pack.unpacked(n))
        png = old.copy()
        png[self.LOGO] = ramp(64, 32, alpha=False, seed=40)[self.LOGO]
        png = np.repeat(np.repeat(png, 2, 0), 2, 1)
        mask = np.zeros((16, 32), bool)
        mask[4:8, 8:16] = True
        self.assert_round_trip(pack, 1, replace.flattened_normal(pack, c, n, png), self.flat_where(was, mask), 6)

    def worker(self, path, items):
        """texworker.build on a job for the pack at `path`: (notes, the pack it wrote)."""
        from app import texworker
        out = self.dir / "OUT.TEX"
        with mock.patch("builtins.print"):
            notes = texworker.build({"pack": str(path), "out": str(out), "replace": items})
        return notes, tx12.Pack.read(out)

    def picture(self, name, pic):
        path = self.dir / name
        png_mod.write(path, pic.shape[1], pic.shape[0], pic.tobytes())
        return str(path)

    def test_worker_rebuilds_the_normal_it_is_asked_for(self):
        colour, normal = self.jersey(seed=50)
        pack = self.uniform(colour, normal)
        old = pixels.decode(BC3, 64, 32, pack.unpacked(pack.entries[0]))
        png = old.copy()
        png[self.LOGO] = (20, 40, 60, 255)
        notes, back = self.worker(self.dir / "UNIFORM.TEX", [{"name": "jersey-color", "png": self.picture("c.png", png),
                                                              "normal": "jersey-normal"}])
        self.assertEqual(notes, ["jersey-color: same size", "jersey-normal: old logo taken out of the shine"])
        got = pixels.decode(BC3, 64, 32, back.unpacked(back.entries[1]))
        was = pixels.decode(BC3, 64, 32, pack.unpacked(pack.entries[1]))
        mask = np.zeros((32, 64), bool)
        mask[self.LOGO] = True
        fabric = self.flat_where(was, mask)[10, 20].astype(int)
        self.assertTrue((np.abs(got[self.LOGO].astype(int) - fabric) <= 4).all())
        self.assertEqual(back.entries[2].raw, pack.entries[2].raw)                   # the logo entry untouched

    def test_own_normal_left_alone(self):
        colour, normal = self.jersey(seed=60)
        pack = self.uniform(colour, normal)
        old = pixels.decode(BC3, 64, 32, pack.unpacked(pack.entries[0]))
        png = old.copy()
        png[self.LOGO] = (20, 40, 60, 255)
        own = np.full((32, 64, 4), (100, 150, 200, 77), np.uint8)                   # the mod's own normal
        names = ["jersey-color", "jersey-normal"]
        pairs = replace.normal_pairs(UNIFORM, names)
        self.assertEqual(pairs, {})
        items = [{"name": "jersey-color", "png": self.picture("c.png", png)},
                 {"name": "jersey-normal", "png": self.picture("n.png", own)}]
        items = [dict(item, **({"normal": pairs[item["name"]]} if item["name"] in pairs else {})) for item in items]
        notes, back = self.worker(self.dir / "UNIFORM.TEX", items)
        self.assertEqual(notes, ["jersey-color: same size", "jersey-normal: same size"])
        got = pixels.decode(BC3, 64, 32, back.unpacked(back.entries[1]))
        self.assert_holds(BC3, got, own, "the mod's own normal")

    def test_unchanged_colour_keeps_normal_bytes(self):
        colour, normal = self.jersey(seed=70)
        pack = self.uniform(colour, normal)
        c, n = pack.entries[0], pack.entries[1]
        old = pixels.decode(BC3, 64, 32, pack.unpacked(c))
        retint = np.clip(old.astype(int) + (24, -24, 24, 0), 0, 255).astype(np.uint8)   # 24 at most: not a change
        for label, png in (("exported as it is", old), ("retinted by 24", retint)):
            with self.subTest(label):
                self.assertIsNone(replace.flattened_normal(pack, c, n, png))
                notes, back = self.worker(self.dir / "UNIFORM.TEX",
                                          [{"name": "jersey-color", "png": self.picture("c.png", png),
                                            "normal": "jersey-normal"}])
                self.assertEqual(notes, ["jersey-color: same size"])
                self.assertEqual(back.entries[1].raw, n.raw)
                self.assertEqual(back.unpacked(back.entries[1]), pack.unpacked(n))

    def test_normal_it_cannot_change_is_left_alone(self):
        colour, normal = self.jersey(seed=80)
        pack = self.uniform(colour, normal)
        c, n = pack.entries[0], pack.entries[1]
        png = 255 - pixels.decode(BC3, 64, 32, pack.unpacked(c))
        for odd in (dataclasses.replace(n, fmt=0x59), dataclasses.replace(c, fmt=0x59)):
            with self.subTest(fmt=hex(odd.fmt), name=odd.name):
                args = (odd, n) if odd.name == "jersey-color" else (c, odd)
                self.assertIsNone(replace.flattened_normal(pack, *args, png))


if __name__ == "__main__":
    unittest.main()
