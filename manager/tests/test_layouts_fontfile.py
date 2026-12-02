"""Font files: outlines and metrics from tiny TrueType and CFF fonts built by tests/font_fixture.py."""
import unittest

from app.layouts import fontfile
from tests.font_fixture import BUMP, RING, SQUARE, make_otf, make_ttf


def area(poly):
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1])) / 2


class TrueTypeTest(unittest.TestCase):
    def test_truetype_square_and_curve(self):
        f = fontfile.read(make_ttf({"H": (600, SQUARE), "o": (700, BUMP), " ": (250, [])}, family="Tiny Sans"))
        self.assertEqual(f.units, 1000)
        self.assertEqual(f.family, "Tiny Sans")
        h = f.glyph("H")
        self.assertEqual(h.advance, 600)
        self.assertEqual(h.bbox(), (100, 0, 500, 700))
        o = f.glyph("o")
        box = o.bbox()
        self.assertEqual((box[0], box[2]), (0, 600))
        self.assertAlmostEqual(box[3], 300, delta=3)     # a quadratic's peak is half its control point's height
        self.assertGreater(len(o.contours[0]), 4)        # the curve was cut into pieces
        self.assertEqual(f.glyph(" ").contours, [])
        self.assertEqual(f.glyph(" ").advance, 250)
        self.assertIsNone(f.glyph("Z"))
        self.assertFalse(f.has("Z"))
        self.assertEqual(f.cap_height(), 700)

    def test_ring_keeps_both_contours(self):
        f = fontfile.read(make_ttf({"O": (600, RING)}))
        outer, inner = f.glyph("O").contours
        self.assertLess(area(outer) * area(inner), 0)     # wound opposite ways: a hole

    def test_composite_glyph(self):
        f = fontfile.read(make_ttf({"I": (300, SQUARE), "Í": (300, [])}, composite={"Í": [("I", 0, 0), ("I", 0, 800)]}))
        g = f.glyph("Í")
        self.assertEqual(len(g.contours), 2)
        self.assertEqual(g.bbox(), (100, 0, 500, 1500))

    def test_cmap_format_12(self):
        f = fontfile.read(make_ttf({"H": (600, SQUARE), "™": (900, SQUARE)}, cmap12=True))
        self.assertTrue(f.has("™"))
        self.assertEqual(f.glyph("™").advance, 900)

    def test_cap_height_from_h_before_os2(self):
        self.assertEqual(fontfile.read(make_ttf({"H": (600, SQUARE)}, cap=0)).cap_height(), 700)
        self.assertEqual(fontfile.read(make_ttf({"H": (600, SQUARE)}, cap=350)).cap_height(), 700)
        self.assertEqual(fontfile.read(make_ttf({"x": (600, SQUARE)}, cap=350)).cap_height(), 350)


class CffTest(unittest.TestCase):
    def test_cff_square(self):
        for widths in (False, True):
            f = fontfile.read(make_otf({"H": (600, SQUARE), "O": (650, RING)}, widths=widths))
            self.assertEqual(f.family, "Test Serif")
            self.assertEqual(f.glyph("H").bbox(), (100, 0, 500, 700))
            self.assertEqual(f.glyph("H").advance, 600)
            outer, inner = f.glyph("O").contours
            self.assertEqual(len(outer), 4)
            self.assertLess(area(outer) * area(inner), 0)


class RefusalTest(unittest.TestCase):
    def test_refuses_collection(self):
        with self.assertRaisesRegex(fontfile.FontError, "collection"):
            fontfile.read(b"ttcf" + bytes(40))

    def test_refuses_woff(self):
        with self.assertRaisesRegex(fontfile.FontError, "web font"):
            fontfile.read(b"wOFF" + bytes(40))

    def test_refuses_garbage(self):
        for data in (b"", b"hello world, not a font", b"\x00\x01\x00\x00" + bytes(8),
                     make_ttf({"H": (600, SQUARE)})[:60]):
            with self.assertRaises(fontfile.FontError):
                fontfile.read(data)


# ---- hostile and broken files (fix wave): each is one FontError sentence, quickly ------------------------------

import struct  # noqa: E402
import time  # noqa: E402

from tests import font_fixture as ff  # noqa: E402


def _composite_bomb(fan=30, levels=9, self_ref=False):
    """Glyph k (k >= 2) is `fan` copies of glyph k - 1; glyph 1 is empty, so no points ever count."""
    base = make_ttf({"H": (600, SQUARE)}, cmap12=True)
    glyphs = [b"", b""]
    for lvl in range(2, levels + 1):
        comp = struct.pack(">hhhhh", -1, 0, 0, 0, 0)
        for k in range(fan):
            flags = 0x0002 | (0x0020 if k < fan - 1 else 0)
            comp += struct.pack(">HHbb", flags, lvl if self_ref else lvl - 1, 0, 0)
        glyphs.append(comp + bytes(-len(comp) % 4))
    body, offs = b"", []
    for g in glyphs:
        offs.append(len(body))
        body += g
    offs.append(len(body))
    t = ff.tables_of(base)
    head = bytearray(t[b"head"])
    struct.pack_into(">h", head, 50, 1)
    maxp = bytearray(t[b"maxp"])
    struct.pack_into(">H", maxp, 4, len(glyphs))
    hmtx = t[b"hmtx"] + struct.pack(">Hh", 600, 0) * len(glyphs)
    hhea = bytearray(t[b"hhea"])
    struct.pack_into(">H", hhea, 34, len(glyphs))
    return ff.rebuild(base, {b"glyf": body, b"loca": b"".join(struct.pack(">I", o) for o in offs),
                             b"head": bytes(head), b"maxp": bytes(maxp), b"hmtx": hmtx, b"hhea": bytes(hhea),
                             b"cmap": ff.cmap12([(ord("H"), ord("H"), levels)])})


class HostileTest(unittest.TestCase):
    def quick(self, fn, limit=2.0):
        t = time.monotonic()
        try:
            out = fn()
        finally:
            self.assertLess(time.monotonic() - t, limit)
        return out

    def test_composite_fan_out_refused(self):
        f = fontfile.read(_composite_bomb())
        with self.assertRaisesRegex(fontfile.FontError, "too complicated"):
            self.quick(lambda: f.glyph("H"))

    def test_self_referencing_composite_refused(self):
        f = fontfile.read(_composite_bomb(fan=2, levels=3, self_ref=True))
        with self.assertRaises(fontfile.FontError):
            self.quick(lambda: f.glyph("H"))

    def test_cff_subroutine_fan_out_refused(self):
        call = lambda i: ff._num(i - 107) + bytes([29])           # callgsubr i (bias 107)
        subrs = [call(i + 1) * 1000 + bytes([11]) for i in range(9)] + [bytes([11])]
        data = make_otf({"H": (600, SQUARE)}, raw={"H": call(0) + bytes([14])}, gsubr_list=subrs)
        f = fontfile.read(data)
        with self.assertRaisesRegex(fontfile.FontError, "too complicated"):
            self.quick(lambda: f.glyph("H"))

    def test_cff_stack_overflow_refused(self):
        data = make_otf({"H": (600, SQUARE)}, raw={"H": ff._num(1) * 600 + bytes([5, 14])})
        with self.assertRaises(fontfile.FontError):
            fontfile.read(data).glyph("H")

    def test_huge_cmap_reads_quickly(self):
        data = ff.rebuild(make_ttf({"H": (600, SQUARE)}), {b"cmap": ff.cmap12([(0, 0x10FFFF, 1)] * 100000)})
        def go():
            try:
                f = fontfile.read(data)
                [f.has(c) for c in "HAZ™"]
            except fontfile.FontError:
                pass
        self.quick(go)

    def test_cmap_format_4_wide_ranges_quickly(self):
        segs = 3000
        ends = b"".join(struct.pack(">H", 0xFFFE) for _ in range(segs - 1)) + struct.pack(">H", 0xFFFF)
        starts = b"".join(struct.pack(">H", 0x20) for _ in range(segs - 1)) + struct.pack(">H", 0xFFFF)
        deltas = b"".join(struct.pack(">h", 1) for _ in range(segs))
        body = struct.pack(">HHHH", 2 * segs, 0, 0, 0) + ends + b"\0\0" + starts + deltas + bytes(2 * segs)
        sub = struct.pack(">HHH", 4, (6 + len(body)) & 0xFFFF, 0) + body
        data = ff.rebuild(make_ttf({"H": (600, SQUARE)}), {b"cmap": struct.pack(">HHHHI", 0, 1, 3, 1, 12) + sub})
        self.quick(lambda: fontfile.read(data).has("A"))

    def test_too_detailed_letter_named_so(self):
        many = [[(x % 1000, (x // 1000) * 5 + (x % 2), True) for x in range(25000)] + [(0, 700, True)]]
        f = fontfile.read(make_ttf({"H": (600, many)}))
        with self.assertRaisesRegex(fontfile.FontError, "too detailed"):
            f.glyph("H")

    def test_broken_tables_one_sentence(self):
        good = make_ttf({"H": (600, SQUARE)})
        t = ff.tables_of(good)
        cases = {"no hmtx": {b"hmtx": None}, "short loca": {b"loca": t[b"loca"][:4]},
                 "short glyf": {b"glyf": t[b"glyf"][:6]}, "short head": {b"head": t[b"head"][:20]},
                 "short cmap": {b"cmap": t[b"cmap"][:10]}, "no maxp": {b"maxp": None}}
        for what, repl in cases.items():
            with self.subTest(what):
                try:
                    f = fontfile.read(ff.rebuild(good, repl))
                    f.glyph("H")
                    f.cap_height()
                except fontfile.FontError as err:
                    self.assertTrue(str(err).endswith("."), str(err))

    def test_cff2_only_named_so(self):
        good = make_otf({"H": (600, SQUARE)})
        data = ff.rebuild(good, {b"CFF ": None, b"CFF2": b"\x02\x00\x05\x00\x00"}, tag=b"OTTO")
        with self.assertRaisesRegex(fontfile.FontError, "variable"):
            fontfile.read(data)

    def test_family_names_of_every_kind(self):
        import struct as st
        def name_table(recs):
            strings, rows = b"", []
            for pid, eid, lang, nid, raw in recs:
                rows.append(st.pack(">6H", pid, eid, lang, nid, len(raw), len(strings)))
                strings += raw
            return st.pack(">HHH", 0, len(rows), 6 + 12 * len(rows)) + b"".join(rows) + strings
        good = make_ttf({"H": (600, SQUARE)})
        mac = fontfile.read(ff.rebuild(good, {b"name": name_table([(1, 0, 0, 1, "Café".encode("mac_roman"))])}))
        self.assertEqual(mac.family, "Café")
        odd = fontfile.read(ff.rebuild(good, {b"name": name_table([(3, 1, 0x409, 1, b"\xd8\x00")])}))
        self.assertIsInstance(odd.family, str)
        self.assertEqual(fontfile.family_of(ff.rebuild(good, {b"name": name_table([(3, 1, 0x409, 1,
                                                                                   "Шрифт".encode("utf-16-be"))])})),
                         "Шрифт")

    def test_symbol_encoded_font_reads(self):
        good = make_ttf({"H": (600, SQUARE)})
        segs = [(0xF048, 0xF048, 1), (0xFFFF, 0xFFFF, 0)]
        ends = b"".join(struct.pack(">H", e) for _s, e, _g in segs)
        starts = b"".join(struct.pack(">H", s) for s, _e, _g in segs)
        deltas = b"".join(struct.pack(">h", ((g - s + 0x8000) % 0x10000) - 0x8000 if g else 1) for s, _e, g in segs)
        body = struct.pack(">HHHH", 4, 0, 0, 0) + ends + b"\0\0" + starts + deltas + bytes(4)
        sub = struct.pack(">HHH", 4, 6 + len(body), 0) + body
        f = fontfile.read(ff.rebuild(good, {b"cmap": struct.pack(">HHHHI", 0, 1, 3, 0, 12) + sub}))
        self.assertEqual(f.glyph("H").bbox(), (100, 0, 500, 700))


if __name__ == "__main__":
    unittest.main()
