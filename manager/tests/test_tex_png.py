"""PNG reader/writer: every non-interlaced PNG kind reads, interlaced is refused plainly."""
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from app.tex import png


def chunk(kind, data):
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def filter_row(ftype, row, prev, bpp):
    out = bytearray([ftype])
    for i, x in enumerate(row):
        a = row[i - bpp] if i >= bpp else 0
        b = prev[i]
        c = prev[i - bpp] if i >= bpp else 0
        pred = (0, a, b, (a + b) // 2, paeth(a, b, c))[ftype]
        out.append((x - pred) & 255)
    return bytes(out)


def make_png(w, h, ctype, depth, rows, filters=(0,), plte=None, trns=None, interlace=0):
    """rows: list of raw row bytes (already packed for the colour type/depth)."""
    bpp = max(1, ({0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype] * depth) // 8)
    raw = b""
    prev = bytes(len(rows[0]))
    for n, row in enumerate(rows):
        raw += filter_row(filters[n % len(filters)], row, prev, bpp)
        prev = row
    out = b"\x89PNG\r\n\x1a\n"
    out += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, depth, ctype, 0, 0, interlace))
    if plte:
        out += chunk(b"PLTE", plte)
    if trns:
        out += chunk(b"tRNS", trns)
    out += chunk(b"IDAT", zlib.compress(raw))
    return out + chunk(b"IEND", b"")


class PngTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dir = Path(self._t.name)
        self.addCleanup(self._t.cleanup)

    def put(self, data, name="a.png"):
        p = self.dir / name
        p.write_bytes(data)
        return p

    def test_round_trip_rgba(self):
        rgba = bytes((x * 7 + y * 13 + c * 31) & 255 for y in range(5) for x in range(3) for c in range(4))
        p = self.dir / "r.png"
        png.write(p, 3, 5, rgba)
        self.assertEqual(png.read(p), (3, 5, rgba))
        self.assertEqual(png.read_size(p), (3, 5))

    def test_read_reports_progress(self):
        """A long picture reports its rows as it goes (about every 256), so the texture worker can keep talking;
        the picture read is the same with or without the callback."""
        w, h = 3, 700
        rgb = [bytes((x * 30 + y + k) & 255 for x in range(w) for k in range(3)) for y in range(h)]
        path = self.put(make_png(w, h, 2, 8, rgb, (4,)))
        seen = []
        got = png.read(path, progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(got, png.read(path))
        self.assertGreaterEqual(len(seen), 2)
        self.assertTrue(all(total == seen[0][1] for _, total in seen))
        self.assertEqual([d for d, _ in seen], sorted(d for d, _ in seen))
        self.assertLessEqual(max(b - a for a, b in zip([0] + [d for d, _ in seen], [d for d, _ in seen])), 256)

    def test_write_rejects_wrong_length(self):
        with self.assertRaises(png.PngError):
            png.write(self.dir / "x.png", 2, 2, b"\0" * 15)

    def test_reads_every_color_type_and_filter(self):
        w, h = 4, 5
        for f in range(5):
            filt = (f,)
            # gray 8
            g = [bytes((x * 40 + y * 9) & 255 for x in range(w)) for y in range(h)]
            exp = b"".join(bytes((v, v, v, 255)) for r in g for v in r)
            self.assertEqual(png.read(self.put(make_png(w, h, 0, 8, g, filt)))[2], exp, f"gray f{f}")
            # RGB 8
            c = [bytes((x * 30 + y * 5 + k * 17) & 255 for x in range(w) for k in range(3)) for y in range(h)]
            exp = b"".join(bytes(r[i:i + 3]) + b"\xff" for r in c for i in range(0, len(r), 3))
            self.assertEqual(png.read(self.put(make_png(w, h, 2, 8, c, filt)))[2], exp, f"rgb f{f}")
            # gray+alpha 8
            ga = [bytes((x * 20 + y + k * 50) & 255 for x in range(w) for k in range(2)) for y in range(h)]
            exp = b"".join(bytes((r[i], r[i], r[i], r[i + 1])) for r in ga for i in range(0, len(r), 2))
            self.assertEqual(png.read(self.put(make_png(w, h, 4, 8, ga, filt)))[2], exp, f"ga f{f}")
            # RGBA 8
            rg = [bytes((x * 11 + y * 3 + k * 70) & 255 for x in range(w) for k in range(4)) for y in range(h)]
            self.assertEqual(png.read(self.put(make_png(w, h, 6, 8, rg, filt)))[2], b"".join(rg), f"rgba f{f}")
            # RGBA 16 -> high byte
            r16 = [b"".join(struct.pack(">H", (x * 5000 + y * 700 + k * 9000) & 0xFFFF)
                            for x in range(w) for k in range(4)) for y in range(h)]
            exp = b"".join(r[i] .to_bytes(1, "big") for r in r16 for i in range(0, len(r), 2))
            self.assertEqual(png.read(self.put(make_png(w, h, 6, 16, r16, filt)))[2], exp, f"rgba16 f{f}")
        # mixed filters per row
        rg = [bytes((x * 11 + y * 3 + k * 70) & 255 for x in range(w) for k in range(4)) for y in range(h)]
        self.assertEqual(png.read(self.put(make_png(w, h, 6, 8, rg, (0, 1, 2, 3, 4))))[2], b"".join(rg))

    def test_palette_with_trns_and_low_depths(self):
        plte = bytes([255, 0, 0, 0, 255, 0, 0, 0, 255, 9, 9, 9])
        trns = bytes([10, 200])  # entries 2,3 opaque
        # 2-bit: row of 4 pixels indexes 0,1,2,3 -> 0b00011011
        rows = [bytes([0b00011011]), bytes([0b11100100])]
        data = png.read(self.put(make_png(4, 2, 3, 2, rows, (0,), plte, trns)))
        want = [(255, 0, 0, 10), (0, 255, 0, 200), (0, 0, 255, 255), (9, 9, 9, 255)]
        want = want + list(reversed(want))
        self.assertEqual(data[2], b"".join(bytes(p) for p in want))
        # 1-bit gray, width 3 (padding bits ignored)
        data = png.read(self.put(make_png(3, 1, 0, 1, [bytes([0b10100000])])))
        self.assertEqual(data[2], b"".join(bytes((v, v, v, 255)) for v in (255, 0, 255)))
        # 4-bit gray scales to 0..255
        data = png.read(self.put(make_png(2, 1, 0, 4, [bytes([0x0F])])))
        self.assertEqual(data[2], bytes([0, 0, 0, 255, 255, 255, 255, 255]))
        # 8-bit palette
        data = png.read(self.put(make_png(2, 1, 3, 8, [bytes([1, 0])], (0,), plte, trns)))
        self.assertEqual(data[2], bytes([0, 255, 0, 200, 255, 0, 0, 10]))

    def test_gray_and_rgb_trns_color_key(self):
        data = png.read(self.put(make_png(2, 1, 0, 8, [bytes([5, 6])], (0,), None, struct.pack(">H", 5))))
        self.assertEqual(data[2], bytes([5, 5, 5, 0, 6, 6, 6, 255]))
        key = struct.pack(">HHH", 1, 2, 3)
        data = png.read(self.put(make_png(2, 1, 2, 8, [bytes([1, 2, 3, 4, 5, 6])], (0,), None, key)))
        self.assertEqual(data[2], bytes([1, 2, 3, 0, 4, 5, 6, 255]))

    def test_refuses_adam7(self):
        p = self.put(make_png(2, 2, 6, 8, [bytes(8), bytes(8)], interlace=1))
        with self.assertRaises(png.PngError) as cm:
            png.read(p)
        self.assertEqual(str(cm.exception), "This picture is interlaced; save it again without interlacing.")
        with self.assertRaises(png.PngError) as cm:   # Play's checks read only the size: refused there too
            png.read_size(p)
        self.assertEqual(str(cm.exception), "This picture is interlaced; save it again without interlacing.")

    def test_refuses_bad_crc_and_truncated(self):
        good = make_png(2, 2, 6, 8, [bytes(8), bytes(8)])
        bad = bytearray(good)
        bad[-20] ^= 0xFF  # inside IDAT data/crc region
        with self.assertRaises(png.PngError):
            png.read(self.put(bytes(bad)))
        with self.assertRaises(png.PngError):
            png.read(self.put(good[:-15], "t.png"))
        with self.assertRaises(png.PngError):
            png.read(self.put(b"not a png at all", "n.png"))
        with self.assertRaises(png.PngError):
            png.read(self.dir / "missing.png")

    def test_read_size_reads_only_header(self):
        good = make_png(7, 3, 6, 8, [bytes(28)] * 3)
        cut = good[:8 + 25]  # signature + IHDR chunk only
        self.assertEqual(png.read_size(self.put(cut)), (7, 3))

    def test_refuses_over_max_side(self):
        data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", png.MAX_SIDE + 1, 1, 8, 6, 0, 0, 0))
        p = self.put(data)
        with self.assertRaises(png.PngError):
            png.read(p)
        with self.assertRaises(png.PngError):
            png.read_size(p)
        self.assertEqual(png.MAX_SIDE, 16384)

    def test_sixteen_bit_gray_rgb_ga_and_trns(self):
        w, h = 3, 2

        def pack(vals):
            return b"".join(struct.pack(">H", v) for v in vals)
        gv = [[0x1234, 0xFF00, 0x00FF], [0x8001, 0x7FFF, 0xABCD]]
        exp = b"".join(bytes((v >> 8,) * 3 + (255,)) for r in gv for v in r)
        self.assertEqual(png.read(self.put(make_png(w, h, 0, 16, [pack(r) for r in gv], (1,))))[2], exp)
        vals = [[(x * 9000 + k * 4000 + y * 100) & 0xFFFF for x in range(w) for k in range(3)] for y in range(h)]
        exp = b"".join(bytes((v[i] >> 8, v[i + 1] >> 8, v[i + 2] >> 8, 255)) for v in vals for i in range(0, 9, 3))
        self.assertEqual(png.read(self.put(make_png(w, h, 2, 16, [pack(v) for v in vals], (4,))))[2], exp)
        vals = [[(x * 7000 + k * 20000 + y) & 0xFFFF for x in range(w) for k in range(2)] for y in range(h)]
        exp = b"".join(bytes((v[i] >> 8, v[i] >> 8, v[i] >> 8, v[i + 1] >> 8)) for v in vals for i in range(0, 6, 2))
        self.assertEqual(png.read(self.put(make_png(w, h, 4, 16, [pack(v) for v in vals], (3,))))[2], exp)
        # 16-bit tRNS: a match needs the full 16-bit value
        row = pack([0x1234, 0x1200])
        d = png.read(self.put(make_png(2, 1, 0, 16, [row], (0,), None, struct.pack(">H", 0x1234))))
        self.assertEqual(d[2], bytes([0x12, 0x12, 0x12, 0, 0x12, 0x12, 0x12, 255]))
        key = struct.pack(">HHH", 0x0102, 0x0304, 0x0506)
        row = pack([0x0102, 0x0304, 0x0506, 0x0102, 0x0304, 0x0507])
        d = png.read(self.put(make_png(2, 1, 2, 16, [row], (0,), None, key)))
        self.assertEqual(d[2], bytes([1, 3, 5, 0, 1, 3, 5, 255]))

    def test_low_depth_with_row_filters(self):
        rows = [bytes([0b00011011, 0b11100100]) for _ in range(5)]
        plte = bytes(range(0, 24))
        for f in range(1, 5):
            d = png.read(self.put(make_png(8, 5, 3, 2, rows, (f,), plte)))
            idx = [0, 1, 2, 3, 3, 2, 1, 0]
            exp = b"".join(plte[i * 3:i * 3 + 3] + b"\xff" for i in idx) * 5
            self.assertEqual(d[2], exp, f"filter {f}")

    def test_idat_split_across_chunks(self):
        good = make_png(2, 2, 6, 8, [bytes(range(8)), bytes(range(8, 16))])
        start = good.index(b"IDAT") - 4
        n = struct.unpack(">I", good[start:start + 4])[0]
        z = good[start + 8:start + 8 + n]
        parts = b"".join(chunk(b"IDAT", z[i:i + 3]) for i in range(0, len(z), 3))
        split = good[:start] + parts + chunk(b"IEND", b"")
        self.assertEqual(png.read(self.put(split))[2], bytes(range(16)))

    def test_palette_index_out_of_range(self):
        p = self.put(make_png(2, 1, 3, 8, [bytes([0, 5])], (0,), bytes([1, 2, 3])))
        with self.assertRaises(png.PngError) as cm:
            png.read(p)
        self.assertEqual(str(cm.exception), "This picture is damaged: a colour points past its palette.")

    def test_refuses_extra_decompressed_data(self):
        good = make_png(2, 1, 6, 8, [bytes(8)])
        start = good.index(b"IDAT") - 4
        body = zlib.compress(b"\0" + bytes(8) + b"\0" * 20)
        data = good[:start] + chunk(b"IDAT", body) + chunk(b"IEND", b"")
        with self.assertRaises(png.PngError):
            png.read(self.put(data))

    def test_refuses_over_max_pixels(self):
        data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8193, 8192, 8, 6, 0, 0, 0))
        p = self.put(data)
        for fn in (png.read, png.read_size):
            with self.assertRaises(png.PngError) as cm:
                fn(p)
            self.assertIn("too big", str(cm.exception))
        self.assertEqual(png.MAX_PIXELS, 8192 * 8192)

    def test_failed_write_leaves_no_part_file(self):
        target = self.dir / "dir.png"
        target.mkdir()
        with self.assertRaises(OSError):
            png.write(target, 1, 1, bytes(4))
        self.assertEqual([p.name for p in self.dir.iterdir()], ["dir.png"])


if __name__ == "__main__":
    unittest.main()
