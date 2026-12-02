"""The SADPCM codec (app/audio/sadpcm.py, numpy): a hand-made frame, channel turns, encode/decode, padding, speed."""
import struct
import time
import unittest
from importlib.util import find_spec

HAS_NUMPY = find_spec("numpy") is not None
if HAS_NUMPY:
    import numpy as np
    from app.audio import sadpcm


def frame(headers, codes):
    """One 96-byte frame: headers [(first, second, filter, shift)] x4 (12-bit sample values), codes[group][i] x40."""
    head = b"".join(struct.pack("<I", (s2 & 0xFFF) | ((s1 & 0xFFF) << 12) | (f << 24) | (sh << 28))
                    for s1, s2, f, sh in headers)
    nibbles = [codes[k % 4][k // 4] & 15 for k in range(160)]
    return head + bytes((nibbles[i] << 4) | nibbles[i + 1] for i in range(0, 160, 2))


def unclipped_decode(data):
    """A plain one-channel decoder that never clips its history (rounding the prediction as ours does)."""
    out = []
    for k in range(len(data) // 96):
        fr = data[k * 96:(k + 1) * 96]
        heads = struct.unpack("<4I", fr[:16])
        nib = []
        for byte in fr[16:]:
            nib += [byte >> 4, byte & 15]
        for g, hd in enumerate(heads):
            s1, s2 = (hd >> 12) & 0xFFF, hd & 0xFFF
            s1, s2 = (s1 - 4096 if s1 > 2047 else s1) * 16, (s2 - 4096 if s2 > 2047 else s2) * 16
            k0, k1 = sadpcm.FILTERS[(hd >> 24) & 15]
            sh = hd >> 28
            group, a, b = [s1, s2], s2, s1
            for i in range(40):
                c = nib[4 * i + g]
                c = c - 16 if c > 7 else c
                y = int(np.rint(k0 * a + k1 * b)) + c * (1 << sh)
                group.append(y)
                b, a = a, y
            out += group
    return np.array(out)


@unittest.skipUnless(HAS_NUMPY, "numpy is not installed")
class SadpcmTest(unittest.TestCase):
    def test_filters_are_the_sixteen_pairs(self):
        self.assertEqual(len(sadpcm.FILTERS), 16)
        self.assertEqual(sadpcm.FILTERS[2], (1.796875, -0.8125))
        self.assertEqual(sadpcm.FILTERS[15], (0.109375, -0.234375))

    def test_decode_known_frame(self):
        codes = [[1] * 40, [-1] * 40, [0] * 40, [7] * 40]
        data = frame([(100, 200, 1, 2), (-5, -3, 0, 0), (0, 0, 0, 0), (1, 2, 5, 4)], codes)
        out = sadpcm.decode(data, 1)
        self.assertEqual(out.shape, (1, 168))
        want = [1600, 3200]
        a, b = 3200, 1600
        for _ in range(40):
            y = round(0.9375 * a) + (1 << 2)
            want.append(y)
            a, b = y, a
        self.assertEqual(out[0, :42].tolist(), want)
        self.assertEqual(out[0, 42:84].tolist(), [-80, -48] + [-1] * 40)
        self.assertEqual(out[0, 84:126].tolist(), [0] * 42)
        g = [16, 32]
        a = 32
        for _ in range(40):
            a = int(np.rint(0.46875 * a)) + (7 << 4)
            g.append(a)
        self.assertEqual(out[0, 126:].tolist(), g)

    def test_channels_take_turns_by_frame(self):
        quiet = frame([(0, 0, 0, 0)] * 4, [[0] * 40] * 4)
        loud = frame([(10, 10, 0, 0)] * 4, [[3] * 40] * 4)
        out = sadpcm.decode(loud + quiet + loud + quiet, 2)
        self.assertEqual(out.shape, (2, 336))
        self.assertTrue((out[1] == 0).all())
        self.assertEqual(int(out[0, 2]), 3)

    def test_round_trip_tone(self):
        n = 48000
        t = np.arange(n) / 48000
        tone = np.stack([np.sin(2 * np.pi * 440 * t) * 12000, np.sin(2 * np.pi * 97 * t) * 8000
                         + np.sin(2 * np.pi * 3100 * t) * 3000]).round().astype(np.int16)
        data = sadpcm.encode(tone)
        back = sadpcm.decode(data, 2)[:, :n].astype(np.float64)
        err = np.sqrt(((back - tone) ** 2).mean()) / np.sqrt((tone.astype(np.float64) ** 2).mean())
        self.assertLess(err, 0.01)

    def test_loud_input_never_needs_the_decoder_to_clip(self):
        """Every sample the encoder writes is in range before any clipping, so a decoder that saturates differently
        (or not at all) decodes the same thing."""
        rng = np.random.default_rng(2)
        t = np.arange(48000 * 2) / 48000
        x = sum(np.sin(2 * np.pi * f * t + rng.uniform(0, 6)) * a for f, a in [(55, 1), (110, .7), (880, .3), (3300, .2)])
        for gain in (1.0, 1.5, 3.0):
            y = np.clip(x / np.abs(x).max() * 32767 * gain, -32768, 32767)[None].round().astype(np.int16)
            data = sadpcm.encode(y)
            ours = sadpcm.decode(data, 1)[0]
            free = unclipped_decode(data)
            self.assertTrue((free >= -32768).all() and (free <= 32767).all(), gain)
            self.assertTrue((ours == free).all(), gain)

    def test_encode_pads_to_block(self):
        pcm = np.zeros((4, 170), np.int16)
        data = sadpcm.encode(pcm, block=16)
        self.assertEqual(len(data), 96 * 4 * 16)
        self.assertEqual(sadpcm.frames_for(170, 4, 16), 16 * 4)
        self.assertEqual(len(sadpcm.encode(np.zeros((1, 168 * 17), np.int16), block=16)), 96 * 32)
        self.assertEqual(len(sadpcm.encode(np.zeros((1, 1), np.int16), block=1)), 96)

    def test_three_minutes_stereo_is_quick(self):
        rng = np.random.default_rng(1)
        n = 48000 * 180
        noise = np.cumsum(rng.normal(0, 300, (2, n)), axis=1)
        pcm = np.clip(noise - np.convolve(noise[0], np.ones(64) / 64, "same")[None], -30000, 30000).astype(np.int16)
        start = time.perf_counter()
        data = sadpcm.encode(pcm)
        back = sadpcm.decode(data, 2)
        took = time.perf_counter() - start
        self.assertEqual(back.shape[1] >= n, True)
        self.assertLess(took, 30, f"encode+decode of 3 minutes of stereo took {took:.1f} s")


if __name__ == "__main__":
    unittest.main()
