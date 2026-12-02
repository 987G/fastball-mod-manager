import os
import struct
import tempfile
import unittest
from pathlib import Path

from app import nso
from tests.nso_fixtures import make_nso, words


class NsoTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        nso.forget()

    def write(self, name: str, data: bytes) -> Path:
        path = self.root / name
        path.write_bytes(data)
        return path

    def test_reads_compressed_and_plain_text(self):
        text = words(0xD503201F, 0x52800021, 0x11111111) * 20
        for compressed in (True, False):
            with self.subTest(compressed=compressed):
                path = self.write(f"main{compressed}", make_nso(text, compressed))
                self.assertEqual(nso.text_segment(path.read_bytes()), text)
                self.assertEqual(nso.words(path, [0, 4, 8, 12]),
                                 {0: 0xD503201F, 4: 0x52800021, 8: 0x11111111, 12: 0xD503201F})

    def test_offsets_outside_text_are_none(self):
        path = self.write("main", make_nso(words(1, 2, 3)))
        self.assertEqual(nso.words(path, [8, 12, 2, 0x10000]), {8: 3, 12: None, 2: None, 0x10000: None})

    def test_bad_magic_refused(self):
        path = self.write("main", b"MZ" + bytes(0x200))
        with self.assertRaises(nso.NsoError):
            nso.words(path, [0])
        with self.assertRaises(nso.NsoError):
            nso.words(self.root / "missing", [0])

    def test_short_or_damaged_block_refused(self):
        data = bytearray(make_nso(words(1, 2, 3, 4)))
        struct.pack_into("<I", data, 0x18, 0x1000)   # the text claims more bytes than its block holds
        with self.assertRaises(nso.NsoError):
            nso.text_segment(bytes(data))

    def test_match_copy_decoded(self):
        # literals "ABCD", then a match 4 back of length 12 (overlapping: ABCD repeated), then literal "EF"
        block = bytes([0x48]) + b"ABCD" + bytes([4, 0]) + bytes([0x20]) + b"EF"
        nso_bytes = make_nso(b"x" * 18, text_block=block)
        self.assertEqual(nso.text_segment(nso_bytes), b"ABCD" * 4 + b"EF")

    def test_cache_follows_stamp(self):
        path = self.write("main", make_nso(words(7)))
        self.assertEqual(nso.words(path, [0]), {0: 7})
        path.write_bytes(make_nso(words(9, 9)))
        os.utime(path, ns=(1, 1))
        self.assertEqual(nso.words(path, [0]), {0: 9})


if __name__ == "__main__":
    unittest.main()
