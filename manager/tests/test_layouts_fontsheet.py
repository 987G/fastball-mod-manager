"""The game's font table (FONTS.NSW) and where imported letters go on the font sheet, on synthetic tables."""
import math
import struct
import unittest

from app.layouts import fontfile, fontsheet
from tests.font_fixture import CHARS, SQUARE, fonts_nsw, make_ttf, stock_font

ALL = {ch: (600, SQUARE) for ch in CHARS if ch != " "}
ALL[" "] = (300, [])


def font(glyphs=None, **kw):
    return fontfile.read(make_ttf(glyphs or ALL, **kw))


class ReadTest(unittest.TestCase):
    def test_read_records(self):
        sheet = fontsheet.read(fonts_nsw([stock_font(pad=4), stock_font(pad=0, caps_only=True)]))
        self.assertEqual(len(sheet.fonts), 2)
        f0, f1 = sheet.fonts
        self.assertEqual((f0.pad, f1.pad, f0.space), (4, 0, 20))
        self.assertEqual([g.char for g in f0.glyphs], CHARS)
        h = f0.glyph("H")
        self.assertEqual((h.w, h.h, h.bottom), (48, 66, -4))
        self.assertEqual(fontsheet.cap_px(f0), 58)
        self.assertFalse(fontsheet.caps_only(f0))
        self.assertTrue(fontsheet.caps_only(f1))
        self.assertEqual(fontsheet.replaceable(sheet), [0, 1])

    def test_not_a_font_table(self):
        from tests.layout_fixture import make_layout
        with self.assertRaises(fontsheet.SheetError):
            fontsheet.read(make_layout([("fonts", bytes(0x80), 0)], tables=1))


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.nsw = fonts_nsw([stock_font(pad=4), stock_font(pad=3, caps_only=True)])

    def test_plan_cap_height(self):
        p = fontsheet.plan(self.nsw, [(0, font(), "Box")])
        g = p.find(0, "H")
        s = 58 / 700
        self.assertEqual(g.h, 58 + 8)
        self.assertEqual(g.w, math.ceil(500 * s) - math.floor(100 * s) + 8)
        self.assertEqual((g.bottom, g.left), (-4, math.floor(100 * s) - 4))
        self.assertEqual(g.left + g.w + g.right, round(600 * s))
        self.assertGreaterEqual(g.y, fontsheet.FREE_TOP)
        ys = [y for c in g.contours for y in c[1::2]]
        self.assertAlmostEqual(min(ys), 4, delta=1)          # the ink starts `pad` pixels into the rect
        self.assertAlmostEqual(max(ys), 4 + 58, delta=1)
        self.assertEqual(p.space[0], round(300 * s))

    def test_plan_keeps_missing(self):
        p = fontsheet.plan(self.nsw, [(0, font({"H": (600, SQUARE)}), "Only H")])
        self.assertEqual([g.char for g in p.placed], ["H"])
        self.assertTrue(any("Only H" in n and "game's own" in n for n in p.notes))
        self.assertNotIn(0, p.space)

    def test_caps_only_font(self):
        p = fontsheet.plan(self.nsw, [(1, font(), "Box")])
        big, small = p.find(1, "H"), p.find(1, "h")
        self.assertIs(big, small)                            # small letters show the capitals, as before
        self.assertIsNotNone(p.find(1, "á"))

    def test_bad_number(self):
        for n in (2, 38, -1):
            with self.assertRaises(fontsheet.SheetError):
                fontsheet.plan(self.nsw, [(n, font(), "Box")])

    def test_write_table_roundtrip(self):
        p = fontsheet.plan(self.nsw, [(0, font(), "Box")])
        out = fontsheet.write(self.nsw, p)
        self.assertEqual(len(out), len(self.nsw))
        sheet = fontsheet.read(out)
        h, g = sheet.fonts[0].glyph("H"), p.find(0, "H")
        self.assertEqual((h.x, h.y, h.w, h.h, h.bottom, h.left, h.right), (g.x, g.y, g.w, g.h, g.bottom, g.left,
                                                                            g.right))
        self.assertEqual(h.kern, (0, 0))
        self.assertEqual(sheet.fonts[0].space, p.space[0])
        old = fontsheet.read(self.nsw)
        self.assertEqual(sheet.fonts[1], old.fonts[1])        # the other font untouched
        rec = old.fonts[0].glyph(" ")
        self.assertEqual(sheet.fonts[0].glyph(" "), rec)     # the space keeps its empty rect

    def test_plan_too_many_fonts(self):
        nsw = fonts_nsw([stock_font(pad=4) for _ in range(30)])
        f = font()
        with self.assertRaisesRegex(fontsheet.SheetError, "don't all fit"):
            fontsheet.plan(nsw, [(n, f, f"F{n}") for n in range(30)])

    def test_room_counts(self):
        nsw = fonts_nsw([stock_font(pad=4, cap=100) for _ in range(12)])
        f = font()
        empty = fontsheet.room(nsw, [], 0, f)
        self.assertTrue(2 < empty < 9, empty)
        self.assertEqual(fontsheet.room(nsw, [(1, f, "a"), (2, f, "b")], 0, f), empty - 2)

    def test_out_of_range_metrics_refused(self):
        f = font({"H": (1000, [[(0, 0, True), (1, 0, True), (1, 1, True), (0, 1, True)]])})   # 58 times bigger
        with self.assertRaisesRegex(fontsheet.SheetError, "too large"):
            fontsheet.plan(self.nsw, [(0, f, "Wide")])

    def test_kept_letters_lose_their_kerning(self):
        import struct as st
        body = bytearray(self.nsw)
        sheet = fontsheet.read(self.nsw)
        g = sheet.fonts[0].glyph("Z")
        st.pack_into("<HQ", body, sheet.body + sheet.fonts[0].table + g.index * fontsheet.LETTER + 0x1E, 3, 0x40)
        p = fontsheet.plan(bytes(body), [(0, font({"H": (600, SQUARE)}), "Only H")])
        out = fontsheet.read(fontsheet.write(bytes(body), p))
        self.assertEqual(out.fonts[0].glyph("Z").kern, (0, 0))          # the game's Z kept, its pairs gone
        self.assertEqual((out.fonts[0].glyph("Z").x, out.fonts[0].glyph("Z").w), (g.x, g.w))

    def test_job_shape(self):
        p = fontsheet.plan(self.nsw, [(0, font(), "Box")])
        job = fontsheet.job(p)
        self.assertEqual(job["sheet"], "english")
        self.assertEqual(job["top"], fontsheet.FREE_TOP)
        one = job["glyphs"][0]
        self.assertEqual(set(one), {"x", "y", "w", "h", "pad", "contours"})
        self.assertEqual(len({(g["x"], g["y"]) for g in job["glyphs"]}), len(job["glyphs"]))


if __name__ == "__main__":
    unittest.main()
