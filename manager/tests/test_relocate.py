"""Finding a code patch site again in another game version (app/relocate.py), on made-up words."""
import struct
import unittest

from app import relocate

ADRP_X8 = 0x90000008          # adrp x8, <page>
ADD_X8 = 0x91000108           # add x8, x8, #0
BL = 0x94000000               # bl <somewhere>
SITE = 0x1E210813             # fmul s19, s0, s1 (the site's original word)


def text_of(words) -> bytes:
    return struct.pack(f"<{len(words)}I", *words)


def body(seed: int) -> list[int]:
    """Plain (not place-dependent) words, different for each seed."""
    return [0x1E200800 + seed * 64 + i for i in range(8)]


class MaskTests(unittest.TestCase):
    def test_signature_masks_branches(self):
        before = body(1)
        after = body(2)
        a = before[:3] + [BL | 0x123] + before[4:] + [SITE] + after
        b = before[:3] + [BL | 0x456] + before[4:] + [SITE] + after
        self.assertEqual(relocate.signature(text_of(a), 32), relocate.signature(text_of(b), 32))
        c = before[:3] + [0x1E200001] + before[4:] + [SITE] + after   # a different plain word
        self.assertNotEqual(relocate.signature(text_of(a), 32), relocate.signature(text_of(c), 32))

    def test_adrp_pair_masked(self):
        # an ADRP's page and the low 12 bits an ADD adds to its register both move with the data
        a = body(1)[:6] + [ADRP_X8 | (5 << 5), ADD_X8 | (0x4ba << 10)] + [SITE] + body(2)
        b = body(1)[:6] + [ADRP_X8 | (9 << 5), ADD_X8 | (0x4b9 << 10)] + [SITE] + body(2)
        self.assertEqual(relocate.signature(text_of(a), 32), relocate.signature(text_of(b), 32))
        # the same ADD on a register no ADRP set keeps its number
        c = body(1)[:6] + [0x1E200001, 0x91000129 | (0x10 << 10)] + [SITE] + body(2)
        d = body(1)[:6] + [0x1E200001, 0x91000129 | (0x20 << 10)] + [SITE] + body(2)
        self.assertNotEqual(relocate.signature(text_of(c), 32), relocate.signature(text_of(d), 32))

    def test_window_must_fit(self):
        self.assertIsNone(relocate.signature(text_of(body(1) + [SITE]), 32))
        self.assertIsNone(relocate.signature(text_of(body(1) + [SITE] + body(2)), 30))

    def test_pc_relative(self):
        for word in (BL, 0x14000010, 0x54000041, 0x34000041, 0x36000041, 0x58000041, ADRP_X8, 0x10000008):
            self.assertTrue(relocate.pc_relative(word), hex(word))
        for word in (SITE, ADD_X8, 0x39400102, 0x52800022):
            self.assertFalse(relocate.pc_relative(word), hex(word))


class FindTests(unittest.TestCase):
    def setUp(self):
        self.old = body(1) + [SITE] + body(2) + body(3)
        self.sig = relocate.signature(text_of(self.old), 32)

    def test_find_after_code_moved(self):
        # the new version has 12 words in front of the function and a branch whose distance changed
        moved = body(4) + body(5)[:4] + body(1)[:5] + [BL | 0x777] + body(1)[6:] + [SITE] + body(2) + body(3)
        old = body(1)[:5] + [BL | 0x111] + body(1)[6:] + [SITE] + body(2) + body(3)
        sig = relocate.signature(text_of(old), 32)
        self.assertEqual(relocate.find(text_of(moved), SITE, sig), [12 * 4 + 32])

    def test_two_matches_not_found(self):
        twice = self.old + self.old
        self.assertEqual(len(relocate.find(text_of(twice), SITE, self.sig)), 2)

    def test_changed_neighbour_not_found(self):
        changed = body(1) + [SITE] + [0x1E200001] + body(2)[1:] + body(3)
        self.assertEqual(relocate.find(text_of(changed), SITE, self.sig), [])

    def test_unaligned_word_not_taken(self):
        text = b"\0\0" + text_of(self.old)
        self.assertEqual(relocate.find(text, SITE, self.sig), [])

    def test_site_key(self):
        self.assertEqual(relocate.site_key("some_set", "main", 0x123450, SITE), "some_set|main|123450|1e210813")


if __name__ == "__main__":
    unittest.main()
