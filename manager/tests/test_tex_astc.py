"""ASTC decoding (app/tex/astc.py) on blocks built here bit by bit from the specification's layout."""
import unittest

from app.tex import astc


class Bits:
    """A 128-bit block written bit by bit (bit 0 = the lowest bit of byte 0)."""

    def __init__(self):
        self.value = 0

    def put(self, at, count, v):
        assert v < (1 << count)
        self.value |= v << at
        return self

    def weight(self, i, bits, v):
        """Weight i of `bits` bits, stored from the top of the block, bits reversed."""
        for k in range(bits):
            if (v >> k) & 1:
                self.value |= 1 << (127 - (i * bits + k))
        return self

    def bytes(self):
        return self.value.to_bytes(16, "little")


# block mode 0x42: a 4x4 weight grid of range 4 (two bits each), one plane
MODE_4X4_R4 = 0x42


def lum_block(v0, v1, weights):
    b = Bits().put(0, 11, MODE_4X4_R4).put(11, 2, 0).put(13, 4, 0)   # one partition, CEM 0
    b.put(17, 8, v0).put(25, 8, v1)                                  # two 8-bit endpoints (range 256)
    for i, w in enumerate(weights):
        b.weight(i, 2, w)
    return b.bytes()


class AstcTest(unittest.TestCase):
    def test_void_extent_is_constant(self):
        b = Bits().put(0, 9, 0x1FC).put(10, 2, 3).put(12, 52, (1 << 52) - 1)
        for k, c in enumerate((0x1234, 0x80FF, 0xFFFF, 0x4000)):
            b.put(64 + 16 * k, 16, c)
        texels = astc.decode_block(b.bytes(), 6, 6)
        self.assertEqual(texels, [(0x12, 0x80, 0xFF, 0x40)] * 36)

    def test_single_partition_luminance_block(self):
        self.assertEqual(astc.decode_block(lum_block(40, 200, [0] * 16)), [(40, 40, 40, 255)] * 36)
        self.assertEqual(astc.decode_block(lum_block(40, 200, [3] * 16)), [(200, 200, 200, 255)] * 36)
        # weight 1 of range 4 is 21/64 of the way: corners of the grid are corners of the block
        grid = [0] * 16
        grid[15] = 3
        texels = astc.decode_block(lum_block(0, 255, grid))
        self.assertEqual(texels[0], (0, 0, 0, 255))
        self.assertEqual(texels[35], (255, 255, 255, 255))
        mid = astc.decode_block(lum_block(0, 255, [1] * 16))
        self.assertEqual(mid[0][0], ((65535 * 21 + 32) >> 6) >> 8)

    def test_rgb_direct_block_endpoints(self):
        # CEM 8 (RGB direct): six 8-bit values r0 r1 g0 g1 b0 b1; 2x... grid 4x4 range 4 -> 32 weight bits;
        # 128 - 32 - 17 = 79 bits for 6 values: range 256 (48 bits)
        b = Bits().put(0, 11, MODE_4X4_R4).put(11, 2, 0).put(13, 4, 8)
        for k, v in enumerate((10, 250, 20, 240, 30, 230)):
            b.put(17 + 8 * k, 8, v)
        texels = astc.decode_block(b.bytes())
        self.assertEqual(texels[0], (10, 20, 30, 255))
        b2 = Bits().put(0, 11, MODE_4X4_R4).put(11, 2, 0).put(13, 4, 8)
        for k, v in enumerate((10, 250, 20, 240, 30, 230)):
            b2.put(17 + 8 * k, 8, v)
        for i in range(16):
            b2.weight(i, 2, 3)
        self.assertEqual(astc.decode_block(b2.bytes())[7], (250, 240, 230, 255))

    def test_two_partitions_split(self):
        # two partitions, same CEM 0 for both (class bits 00), seed 3; endpoints 0/0 and 255/255
        b = Bits().put(0, 11, MODE_4X4_R4).put(11, 2, 1).put(13, 10, 3).put(23, 6, 0)
        avail = 128 - 32 - 29
        self.assertGreaterEqual(avail, 32)
        for k, v in enumerate((0, 0, 255, 255)):
            b.put(29 + 8 * k, 8, v)
        texels = astc.decode_block(b.bytes())
        want = [(0, 0, 0, 255) if astc.partition_of(3, x, y, 0, 2, False) == 0 else (255, 255, 255, 255)
                for y in range(6) for x in range(6)]
        self.assertEqual(texels, want)
        self.assertEqual(len(set(texels)), 2)

    def test_reserved_block_is_magenta(self):
        self.assertEqual(astc.decode_block(bytes(16)), [astc.ERROR] * 36)   # mode 0 is reserved
        hdr = Bits().put(0, 9, 0x1FC).put(9, 1, 1).bytes()
        self.assertEqual(astc.decode_block(hdr), [astc.ERROR] * 36)

    def test_decode_crops_to_size(self):
        a = lum_block(50, 50, [0] * 16)
        b = lum_block(90, 90, [0] * 16)
        out = astc.decode(8, 7, a + b + b + a)      # 2x2 blocks for 8x7
        self.assertEqual(len(out), 8 * 7 * 4)
        self.assertEqual(out[0], 50)
        self.assertEqual(out[(0 * 8 + 6) * 4], 90)
        self.assertEqual(out[(6 * 8 + 0) * 4], 90)
        self.assertEqual(out[(6 * 8 + 7) * 4], 50)

    def test_trits_and_quints_tables_cover_every_value(self):
        self.assertEqual(len({t for t in astc._TRITS}), 243)
        self.assertEqual(len({q for q in astc._QUINTS}), 125)


if __name__ == "__main__":
    unittest.main()
