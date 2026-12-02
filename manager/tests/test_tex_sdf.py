"""Drawing imported letters: the distance field, plain coverage, and the worker's fonts job on a synthetic pack."""
import json
import tempfile
import unittest
from pathlib import Path

try:
    import numpy as np
except ImportError:
    np = None

from app.tex import tx12

BOX = [[4.0, 4.0, 16.0, 4.0, 16.0, 20.0, 4.0, 20.0]]           # x 4..16, y 4..20 inside a 20 x 24 rect


@unittest.skipUnless(np, "numpy is not installed")
class SdfTest(unittest.TestCase):
    def test_sdf_values_across_edge(self):
        from app.tex import sdf
        a = sdf.draw(20, 24, BOX, 4)
        self.assertEqual(a.shape, (24, 20))
        row = a[12].astype(int)
        # pixel centres 0.5 .. 3.5 are 3.5 .. 0.5 outside the edge at x = 4; 32 a pixel with padding 4
        self.assertEqual(list(row[:6]), [16, 48, 80, 112, 144, 176])
        self.assertEqual(row[10], 255)                     # deep inside
        self.assertEqual(a[0, 0], 0)                       # far outside

    def test_coverage_mode(self):
        from app.tex import sdf
        a = sdf.draw(20, 24, [[4.5, 4.0, 16.0, 4.0, 16.0, 20.0, 4.5, 20.0]], 0)
        row = a[12].astype(int)
        self.assertEqual(row[3], 0)
        self.assertIn(row[4], (127, 128))                  # half covered
        self.assertEqual(row[5], 255)

    def test_nonzero_winding_hole(self):
        from app.tex import sdf
        outer = [2.0, 2.0, 2.0, 22.0, 18.0, 22.0, 18.0, 2.0]        # one way round
        inner = [6.0, 6.0, 14.0, 6.0, 14.0, 18.0, 6.0, 18.0]        # the other way: a hole
        a = sdf.draw(20, 24, [outer, inner], 2)
        self.assertEqual(a[12, 10], 0)                     # the middle of the hole
        self.assertEqual(a[12, 3], 128 + 96)               # 1.5 px inside the outer edge, 64 a pixel
        same = [6.0, 6.0, 6.0, 18.0, 14.0, 18.0, 14.0, 6.0]         # the same way: no hole
        b = sdf.draw(20, 24, [outer, same], 2)
        self.assertEqual(b[12, 10], 255)

    def test_memory_bounded_on_detailed_letters(self):
        import math
        import tracemalloc
        from app.tex import sdf
        n = 5000
        ring = [v for k in range(n) for v in (20 + 15 * math.cos(2 * math.pi * k / n), 20 + 15 * math.sin(2 * math.pi * k / n))]
        tracemalloc.start()
        try:
            a = sdf.draw(40, 40, [ring], 4)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(a[20, 20], 255)
        self.assertLess(peak, 120 * 1024 * 1024)


def _bc7_pack(path, w, h):
    from tests.test_tex_tx12 import make_pack, spec, stored
    size = tx12.mip_size(0x16, w, h)
    return make_pack(path, [spec("english", 0x16, w, h, 1, [(0, 1, stored(bytes(range(256)) * (size // 256)))]),
                            spec("symbols", 0x16, 16, 16, 1, [(0, 1, stored(bytes(tx12.mip_size(0x16, 16, 16))))])])


@unittest.skipUnless(np, "numpy is not installed")
class WorkerFontsTest(unittest.TestCase):
    def test_worker_fonts_job_changes_bottom_quarter_only(self):
        from app import texworker
        from app.tex import pixels
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            _bc7_pack(tmp / "FONTS.TEX", 64, 64)
            job = {"pack": str(tmp / "FONTS.TEX"), "out": str(tmp / "out.TEX"), "replace": [],
                   "fonts": {"sheet": "english", "top": 32,
                             "glyphs": [{"x": 8, "y": 36, "w": 20, "h": 24, "pad": 4, "contours": BOX}]}}
            (tmp / "job.json").write_text(json.dumps(job), encoding="utf-8")
            self.assertEqual(texworker.main(["texworker.py", str(tmp / "job.json")]), 0)
            old, new = tx12.Pack.read(tmp / "FONTS.TEX"), tx12.Pack.read(tmp / "out.TEX")
            e0, e1 = old.find("english")[0], new.find("english")[0]
            lin0 = pixels.deswizzle(old.unpacked(e0), *pixels.layout(0x16, 64, 64))
            lin1 = pixels.deswizzle(new.unpacked(e1), *pixels.layout(0x16, 64, 64))
            half = len(lin0) // 2
            self.assertEqual(lin0[:half], lin1[:half])     # rows above `top` are the same blocks
            pic = pixels.decode(0x16, 64, 64, new.unpacked(e1))
            self.assertGreater(int(pic[36 + 12, 8 + 10, 3]), 240)     # inside the letter
            self.assertLess(int(pic[36 + 12, 8 + 0, 3]), 40)          # its padding
            self.assertEqual(int(pic[62, 60, 3]), 0)                  # the rest of the free rows: empty
            self.assertEqual(new.find("symbols")[0].raw[:0x40], old.find("symbols")[0].raw[:0x40])

    def test_worker_refuses_glyph_outside_free_rows(self):
        from app import texworker
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            _bc7_pack(tmp / "FONTS.TEX", 64, 64)
            job = {"pack": str(tmp / "FONTS.TEX"), "out": str(tmp / "out.TEX"), "replace": [],
                   "fonts": {"sheet": "english", "top": 32,
                             "glyphs": [{"x": 8, "y": 20, "w": 20, "h": 24, "pad": 4, "contours": BOX}]}}
            (tmp / "job.json").write_text(json.dumps(job), encoding="utf-8")
            self.assertEqual(texworker.main(["texworker.py", str(tmp / "job.json")]), 1)
            self.assertFalse((tmp / "out.TEX").exists())


if __name__ == "__main__":
    unittest.main()
