"""The audio file formats (app/audio): XVAG read/write, WAV and AT9 headers, SKX archives and banks."""
import struct
import tempfile
import unittest
from pathlib import Path

from app.audio import skx, wav, xvag
from tests import audio_fixtures as fx


class XvagTest(unittest.TestCase):
    def test_parse_fmat_and_chunks(self):
        blob = fx.xvag(bytes(96 * 4 * 16), channels=4, rate=47999)
        x = xvag.parse(blob)
        self.assertEqual((x.channels, x.codec, x.rate, x.block), (4, fx.SADPCM, 47999, 16))
        self.assertEqual(x.samples, 16 * 168)
        self.assertEqual(x.data_size, 96 * 4 * 16)
        self.assertEqual(x.data_offset + x.data_size, len(blob))
        self.assertEqual([t for t, _ in x.chunks], [b"fmat", b"cpan", b"md5 ", b"0000"])
        self.assertEqual(x.codec_name, "SADPCM")
        self.assertAlmostEqual(x.seconds, 16 * 168 / 47999)

    def test_parse_at_an_offset_in_a_bigger_file(self):
        blob = b"junk" * 10 + fx.xvag(bytes(96 * 2), channels=2)
        x = xvag.parse(blob, 40)
        self.assertEqual((x.channels, x.data_offset), (2, xvag.parse(blob[40:]).data_offset))

    def test_not_an_xvag_refused(self):
        for bad in (b"RIFF" + bytes(60), b"XVAG\xff\xff\x00\x00" + bytes(24), fx.xvag(b"")[:0x24]):
            with self.assertRaises(xvag.XvagError):
                xvag.parse(bad)
        no_fmat = b"XVAG" + struct.pack("<I", 0x28) + bytes(24) + fx.chunk(b"0000", b"")
        with self.assertRaises(xvag.XvagError):
            xvag.parse(no_fmat)

    def test_read_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "A.XVAG"
            path.write_bytes(b"\0" * 100 + fx.xvag(bytes(96 * 2), channels=1))
            self.assertEqual(xvag.read(path, 100).channels, 1)

    def test_write_keeps_chunks_and_updates_fmat(self):
        cues = fx.chunk(b"cues", b"x")[8:]
        orig = xvag.parse(fx.xvag(bytes(96 * 4 * 16), channels=4,
                                  extra=[(b"cues", b"sustain\0"), (b"cpan", fx.CPAN), (b"md5 ", fx.MD5)]))
        audio = bytes(range(96)) * 4 * 32
        new = xvag.build(orig, audio, 5000)
        x = xvag.parse(new)
        self.assertEqual((x.channels, x.codec, x.samples, x.data_size, x.block), (4, fx.SADPCM, 5000, len(audio), 16))
        self.assertEqual(dict(x.chunks)[b"cues"], b"sustain\0")
        self.assertEqual(dict(x.chunks)[b"cpan"], fx.CPAN)
        self.assertEqual(dict(x.chunks)[b"md5 "], fx.MD5)
        self.assertEqual(new[x.data_offset:], audio)
        self.assertEqual(len(new), x.data_offset + len(audio))
        self.assertEqual(struct.unpack_from("<II", new, 0x30), (5000, 5000))
        self.assertTrue(cues)

    def test_write_from_atrac9_drops_a9in(self):
        orig = xvag.parse(fx.xvag(bytes(64), channels=2, codec=fx.ATRAC9, block=1))
        self.assertIn(b"a9in", dict(orig.chunks))
        x = xvag.parse(xvag.build(orig, bytes(96 * 2 * 16), 168 * 16))
        self.assertNotIn(b"a9in", dict(x.chunks))
        self.assertEqual((x.codec, x.block), (fx.SADPCM, 16))
        self.assertEqual([t for t, _ in x.chunks], [b"fmat", b"cpan", b"md5 ", b"0000"])

    def test_atrac9_stream_made_sadpcm_gets_the_sadpcm_header(self):
        # the game's ATRAC9 streams carry header flags 0 and version 0x62 with a 40-byte fmat; its SADPCM streams
        # flags 2 (interleave padded) and version 0x61 with a 36-byte fmat ending 1, 1: a converted stream is made
        # like the SADPCM ones (the game's stream parser reads both; checked in a test game)
        orig = xvag.parse(fx.xvag(bytes(64), channels=2, codec=fx.ATRAC9, block=1, head="00000062",
                                  fmat_extra=bytes(4)))
        new = xvag.build(orig, bytes(96 * 2 * 16), 168 * 16)
        self.assertEqual(new[8:12], bytes.fromhex("02000061"))
        x = xvag.parse(new)
        fmat = dict(x.chunks)[b"fmat"]
        self.assertEqual(len(fmat), 36)
        self.assertEqual(struct.unpack_from("<9I", fmat), (2, fx.SADPCM, 168 * 16, 168 * 16, 16, 48000, 96 * 32, 1, 1))

    def test_sadpcm_stream_keeps_its_own_header(self):
        orig = xvag.parse(fx.xvag(bytes(96 * 16), channels=1, head="02000063", tail=(1, 1)))
        self.assertEqual(xvag.build(orig, bytes(96 * 16), 168)[8:12], bytes.fromhex("02000063"))

    def test_write_keeps_the_longer_fmat_of_archive_clips(self):
        orig = xvag.parse(fx.xvag(bytes(96), channels=1, fmat_extra=b"\x07\0\0\0"))
        x = xvag.parse(xvag.build(orig, bytes(96 * 16), 168))
        self.assertEqual(dict(x.chunks)[b"fmat"][36:], b"\x07\0\0\0")


class WavTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def put(self, name, data):
        path = self.tmp / name
        path.write_bytes(data)
        return path

    def test_wav_header_pcm_float_extensible(self):
        info = wav.read_header(self.put("a.wav", fx.wav(bytes(4 * 100), 2, 44100, 16)))
        self.assertEqual((info.kind, info.channels, info.rate, info.bits, info.frames), ("int", 2, 44100, 16, 100))
        info = wav.read_header(self.put("b.wav", fx.wav(bytes(4 * 10), 1, 8000, 32, tag=3)))
        self.assertEqual((info.kind, info.bits, info.frames), ("float", 32, 10))
        info = wav.read_header(self.put("c.wav", fx.wav(bytes(6 * 10), 2, 48000, 24, tag=0xFFFE, extensible_sub=1)))
        self.assertEqual((info.kind, info.bits, info.frames), ("int", 24, 10))
        data = self.put("d.wav", fx.wav(b"\x01\x02\x03\x04", 1, 8000, 16))
        info = wav.read_header(data)
        with open(data, "rb") as f:
            f.seek(info.data_offset)
            self.assertEqual(f.read(info.data_size), b"\x01\x02\x03\x04")

    def test_wav_refuses_other_codecs(self):
        for bad in (fx.wav(bytes(10), 1, 8000, 4, tag=2), fx.wav(bytes(10), 1, 8000, 16, tag=0xFFFE, extensible_sub=2),
                    b"RIFF\0\0\0\0AVI " + bytes(20), b"not a wav", fx.wav(b"", 1, 8000, 16),
                    fx.wav(bytes(10), 0, 8000, 16), fx.wav(bytes(10), 1, 0, 16)):
            with self.assertRaises(wav.WavError):
                wav.read_header(self.put("x.wav", bad))

    def test_write16(self):
        path = self.tmp / "o.wav"
        wav.write16(path, 22050, 2, b"\x01\x00\x02\x00" * 3)
        info = wav.read_header(path)
        self.assertEqual((info.kind, info.channels, info.rate, info.bits, info.frames), ("int", 2, 22050, 16, 3))
        import wave
        with wave.open(str(path)) as w:
            self.assertEqual((w.getnchannels(), w.getframerate(), w.getnframes()), (2, 22050, 3))

    def test_at9_info(self):
        info = wav.at9_info(self.put("a.at9", fx.at9(2, 48000, 9600)))
        self.assertEqual(info, {"codec": "ATRAC9", "channels": 2, "rate": 48000, "samples": 9600, "seconds": 0.2})
        with self.assertRaises(wav.WavError):
            wav.at9_info(self.put("b.at9", fx.wav(bytes(4), 1, 8000, 16)))


class SkxTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.clips = [fx.xvag(bytes(96 * 16), channels=1, rate=44100),
                      fx.xvag(bytes(5000), channels=2, codec=fx.ATRAC9, rate=48000),
                      fx.xvag(bytes(96 * 32), channels=1, rate=44100)]
        self.records = [(250, 1), (1, 8), (0, 0), (9, 2), (99, 0x0E), (77, 0x42)]
        self.names = [("[TIMER DELAY] 250 milliseconds.TIMER_DELAY", None), (r"PA SFX\CHARGE_01.wav", None),
                      (r"Players\Players\ALBERT_01.wav", "Crowd Chanting: Albert! Albert!"),
                      (r"Players\Players\CHIPPER_01.wav", "Chipper &amp; friends"), (r"React\R1.wav", None),
                      (r"Tutorials\Track Ball.wav", "Track the ball\u2019s trail")]

    def test_tbl_records_and_types(self):
        t = skx.read_tbl(fx.tbl(self.records, 1024))
        self.assertEqual((t.count, t.sector), (6, 1024))
        self.assertEqual(t.records, self.records)
        self.assertEqual([skx.kind_of(k) for _, k in t.records], ["pause", "clip", "empty", "clip", "script", "clip"])
        with self.assertRaises(skx.SkxError):
            skx.read_tbl(b"NOPE" + bytes(200))
        with self.assertRaises(skx.SkxError):
            skx.read_tbl(fx.tbl(self.records)[:0x70])

    def test_key_names_and_lines(self):
        names = skx.read_key(fx.key(self.names))
        self.assertEqual(names[2], (r"Players\Players\ALBERT_01.wav", "Crowd Chanting: Albert! Albert!"))
        self.assertEqual(names[3][1], "Chipper & friends")
        self.assertEqual(names[5][1], "Track the ball’s trail")
        self.assertIsNone(names[0][1])
        self.assertEqual(len(names), 6)
        self.assertEqual(skx.read_key(b"<not xml"), {})

    def test_walk_finds_each_clip(self):
        path = self.tmp / "A.SKX"
        path.write_bytes(fx.skx(self.clips, 2048))
        clips = skx.walk_clips(path, 2048)
        self.assertEqual([c.offset for c in clips], [2048, 4096, 10240])
        self.assertEqual([(c.codec, c.channels, c.rate) for c in clips],
                         [(fx.SADPCM, 1, 44100), (fx.ATRAC9, 2, 48000), (fx.SADPCM, 1, 44100)])
        self.assertEqual(clips[1].length, len(self.clips[1]))
        # a gap of empty sectors between clips is stepped over
        data = bytearray(fx.skx(self.clips[:1], 1024)) + bytes(1024 * 3) + fx.skx(self.clips[2:], 1024)[1024:]
        path.write_bytes(bytes(data))
        self.assertEqual([c.offset for c in skx.walk_clips(path, 1024)], [1024, 1024 * 6])

    def test_samples_match_clips_in_order(self):
        path = self.tmp / "A.SKX"
        path.write_bytes(fx.skx(self.clips))
        names = skx.read_key(fx.key(self.names))
        samples, problem = skx.archive_samples(skx.read_tbl(fx.tbl(self.records)), names, skx.walk_clips(path, 2048))
        self.assertIsNone(problem)
        self.assertEqual([s["kind"] for s in samples], ["pause", "clip", "empty", "clip", "script", "clip"])
        self.assertEqual([s.get("clip", {}).get("offset") for s in samples], [None, 2048, None, 4096, None, 10240])
        self.assertEqual(samples[0]["name"], "Pause of 250 ms")
        self.assertEqual((samples[1]["name"], samples[1]["folder"]), ("CHARGE_01", "PA SFX"))
        self.assertEqual((samples[3]["folder"], samples[3]["script"]), ("Players/Players", "Chipper & friends"))
        self.assertEqual(samples[0]["folder"], "Pauses")

    def test_clip_count_mismatch_is_said(self):
        path = self.tmp / "A.SKX"
        path.write_bytes(fx.skx(self.clips[:2]))
        samples, problem = skx.archive_samples(skx.read_tbl(fx.tbl(self.records)), {}, skx.walk_clips(path, 2048))
        self.assertIn("doesn't match", problem)
        self.assertNotIn("clip", samples[5])
        self.assertEqual(samples[5]["kind"], "clip")
        self.assertEqual(samples[1]["name"], "Sound 1")

    def test_bank_name(self):
        path = self.tmp / "B.BNK"
        path.write_bytes(fx.bank(b"BP07_BG"))
        self.assertEqual(skx.bank_name(path), "BP07_BG")
        path.write_bytes(b"nothing")
        self.assertIsNone(skx.bank_name(path))


if __name__ == "__main__":
    unittest.main()
