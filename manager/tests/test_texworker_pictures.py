"""The texture worker's "pictures" job: textures drawn as PNGs for the TEXTURES screen (thumbnails, full size, the
uniform mask, the opaque colour) and raw exports of formats it can't draw. Synthetic packs only."""
import importlib.util
import struct
import tempfile
import unittest
from pathlib import Path

from app import texworker
from app.tex import png, tx12
from tests.test_tex_tx12 import chain, make_pack, rand, spec, stored

HAVE_NUMPY = importlib.util.find_spec("numpy") is not None
if HAVE_NUMPY:
    import numpy as np
    from app.tex import pixels

BC1, RGBA8, ASTC, BC5 = 0x0D, 0x02, 0x59, 0x14


def entry(name, fmt, w, h, mips, seed, data=None):
    data = data if data is not None else rand(seed, sum(chain(fmt, w, h, mips)))
    return spec(name, fmt, w, h, mips, [(0, mips, stored(data))], data=data)


def void_block(r, g, b, a):
    v = 0x1FC | (3 << 10) | (((1 << 52) - 1) << 12)
    for k, c in enumerate((r, g, b, a)):
        v |= (c * 257) << (64 + 16 * k)
    return v.to_bytes(16, "little")


@unittest.skipUnless(HAVE_NUMPY, "the texture worker needs numpy")
class PicturesJob(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.pack = self.dir / "P.TEX"
        # an ASTC 12x12 texture: four blocks of 6x6 (block-linear like every other format)
        blocks = void_block(10, 20, 30, 255) * 2 + void_block(200, 100, 50, 128) * 2
        astc_data = pixels.swizzle(blocks, *pixels.layout(ASTC, 12, 12))
        self.specs = [entry("rgba", RGBA8, 8, 4, 1, 1), entry("bc1", BC1, 64, 64, 7, 2),
                      entry("masked", RGBA8, 4, 4, 1, 3), entry("odd", BC5, 8, 8, 1, 4),
                      entry("stadium", ASTC, 12, 12, 1, 0, data=astc_data)]
        make_pack(self.pack, self.specs)

    def run_job(self, items):
        import io
        from contextlib import redirect_stdout
        with redirect_stdout(io.StringIO()):
            return texworker.pictures({"job": "pictures", "pack": str(self.pack), "items": items})

    def read(self, path):
        w, h, data = png.read(path)
        return np.frombuffer(data, np.uint8).reshape(h, w, 4)

    def test_full_png_matches_decode(self):
        out = self.dir / "full.png"
        self.assertEqual(self.run_job([{"index": 0, "png": str(out)}]), {})
        want = pixels.decode(RGBA8, 8, 4, self.specs[0]["data"])
        self.assertTrue((self.read(out) == want).all())

    def test_thumbnail_uses_small_mip(self):
        out = self.dir / "t.png"
        self.assertEqual(self.run_job([{"index": 1, "png": str(out), "max": 16}]), {})
        pic = self.read(out)
        self.assertEqual(pic.shape[:2], (16, 16))
        # mip 2 of the chain (64 -> 32 -> 16), decoded as it is stored
        sizes = chain(BC1, 64, 64, 7)
        data = self.specs[1]["data"][sizes[0] + sizes[1]:]
        self.assertTrue((pic == pixels.decode(BC1, 16, 16, data)).all())

    def test_mask_and_rgb_split(self):
        mask, rgb = self.dir / "m.png", self.dir / "c.png"
        self.assertEqual(self.run_job([{"index": 2, "mask": str(mask), "rgb": str(rgb)}]), {})
        want = pixels.decode(RGBA8, 4, 4, self.specs[2]["data"])
        m, c = self.read(mask), self.read(rgb)
        self.assertTrue((m[..., 0] == want[..., 3]).all() and (m[..., 3] == 255).all())
        self.assertTrue((c[..., :3] == want[..., :3]).all() and (c[..., 3] == 255).all())

    def test_astc_texture_drawn(self):
        out = self.dir / "s.png"
        self.assertEqual(self.run_job([{"index": 4, "png": str(out)}]), {})
        pic = self.read(out)
        self.assertEqual(tuple(pic[0, 0]), (10, 20, 30, 255))
        self.assertEqual(tuple(pic[11, 11]), (200, 100, 50, 128))

    def test_raw_export_for_unknown_codec(self):
        out, raw = self.dir / "x.png", self.dir / "x.dds"
        failed = self.run_job([{"index": 3, "png": str(out), "raw": str(raw)}])
        self.assertIn("3", failed)
        self.assertFalse(out.exists())
        data = raw.read_bytes()
        self.assertEqual(data[:4], b"DDS ")
        self.assertEqual(data[84:88], b"DX10")
        self.assertEqual(struct.unpack_from("<I", data, 128)[0], 83)      # BC5
        self.assertEqual(len(data), 148 + 2 * 2 * 16)                      # 8x8 = 2x2 blocks of 16 bytes
        astc_raw = self.dir / "s.astc"
        self.assertEqual(self.run_job([{"index": 4, "raw": str(astc_raw)}]), {})
        head = astc_raw.read_bytes()[:16]
        self.assertEqual(head[:4], bytes.fromhex("13aba15c"))
        self.assertEqual(tuple(head[4:7]), (6, 6, 1))
        self.assertEqual(int.from_bytes(head[7:10], "little"), 12)

    def test_one_bad_entry_does_not_stop_the_rest(self):
        a, b = self.dir / "a.png", self.dir / "b.png"
        failed = self.run_job([{"index": 3, "png": str(a)}, {"index": 99, "png": str(a)},
                               {"index": 0, "png": str(b)}])
        self.assertEqual(set(failed), {"3", "99"})
        self.assertTrue(b.exists())

    def test_main_prints_lines_and_answer(self):
        import io
        import json
        from contextlib import redirect_stdout
        job = self.dir / "job.json"
        job.write_text(json.dumps({"job": "pictures", "pack": str(self.pack),
                                   "items": [{"index": 0, "png": str(self.dir / "o.png")}]}), encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = texworker.main(["texworker.py", str(job)])
        lines = buf.getvalue().splitlines()
        self.assertEqual(rc, 0)
        self.assertIn("picture 0", lines)
        self.assertEqual(json.loads(lines[-1]), {"ok": True, "failed": {}})


if __name__ == "__main__":
    unittest.main()
