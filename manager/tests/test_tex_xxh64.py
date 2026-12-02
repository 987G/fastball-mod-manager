"""XXH64 (app/tex/xxh64.py) against published test vectors: the xxHash project's own sanity checks (a generated
buffer, seeds 0 and PRIME32_1) and the python-xxhash README's examples."""
import unittest

from app.tex.xxh64 import xxh64

PRIME32 = 2654435761
PRIME64 = 11400714785074694797


def sanity_buffer(n):
    """xxHash's test buffer: byte i is the top byte of PRIME32 * PRIME64**i (64-bit)."""
    out, gen = bytearray(), PRIME32
    for _ in range(n):
        out.append(gen >> 56)
        gen = (gen * PRIME64) & ((1 << 64) - 1)
    return bytes(out)


class TestXxh64(unittest.TestCase):
    def test_sanity_buffer_vectors(self):
        buf = sanity_buffer(222)
        cases = [(0, 0, 0xEF46DB3751D8E999), (0, PRIME32, 0xAC75FDA2929B17EF),
                 (1, 0, 0xE934A84ADB052768), (1, PRIME32, 0x5014607643A9B4C3),
                 (4, 0, 0x9136A0DCA57457EE), (14, 0, 0x8282DCC4994E35C8), (14, PRIME32, 0xC3BD6BF63DEB6DF0),
                 (222, 0, 0xB641AE8CB691C174), (222, PRIME32, 0x20CB8AB7AE10C14A)]
        for n, seed, want in cases:
            with self.subTest(n=n, seed=seed):
                self.assertEqual(xxh64(buf[:n], seed), want)

    def test_string_vectors(self):
        cases = [(b"", 0, 0xEF46DB3751D8E999), (b"a", 0, 0xD24EC4F1A98C6E5B), (b"abc", 0, 0x44BC2CF5AD770999),
                 (b"Nobody inspects the spammish repetition", 0, 0xFBCEA83C8A378BF1),
                 (b"xxhash", 0, 0x32DD38952C4BC720), (b"xxhash", 20141025, 0xB559B98D844E0635)]
        for data, seed, want in cases:
            with self.subTest(data=data, seed=seed):
                self.assertEqual(xxh64(data, seed), want)

    def test_takes_bytearray_and_memoryview(self):
        self.assertEqual(xxh64(bytearray(b"abc")), xxh64(memoryview(b"abc")))


if __name__ == "__main__":
    unittest.main()
