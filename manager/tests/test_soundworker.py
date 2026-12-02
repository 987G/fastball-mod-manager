"""The sound worker (app/soundworker.py, numpy): decoding to WAV and making a replacement XVAG from a WAV."""
import io
import json
import tempfile
import unittest
import wave
from contextlib import redirect_stdout
from importlib.util import find_spec
from pathlib import Path

from app import soundworker
from app.audio import xvag
from tests import audio_fixtures as fx

HAS_NUMPY = find_spec("numpy") is not None
if HAS_NUMPY:
    import numpy as np
    from app.audio import sadpcm


def tone(channels, n, rate, freq=440.0, level=9000):
    t = np.arange(n) / rate
    return np.stack([np.sin(2 * np.pi * freq * (c + 1) * t) * level for c in range(channels)]).round().astype(np.int16)


@unittest.skipUnless(HAS_NUMPY, "numpy is not installed")
class SoundWorkerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def run_job(self, job):
        path = self.tmp / "job.json"
        path.write_text(json.dumps(job), encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            code = soundworker.main(["soundworker.py", str(path)])
        lines = out.getvalue().splitlines()
        return code, json.loads(lines[-1]), lines

    def stream(self, pcm, rate=48000, **kw):
        return fx.xvag(sadpcm.encode(pcm), channels=pcm.shape[0], samples=pcm.shape[1], rate=rate, **kw)

    def test_wav_job_writes_pcm(self):
        pcm = tone(2, 5000, 48000)
        src = self.tmp / "A.XVAG"
        src.write_bytes(b"\0" * 2048 + self.stream(pcm))
        code, result, lines = self.run_job({"job": "wav", "source": str(src), "offset": 2048,
                                            "out": str(self.tmp / "o.wav")})
        self.assertEqual(code, 0, result)
        self.assertEqual((result["channels"], result["rate"]), (2, 48000))
        self.assertIn("progress 3 3", lines)
        with wave.open(str(self.tmp / "o.wav")) as w:
            self.assertEqual((w.getnchannels(), w.getframerate(), w.getnframes()), (2, 48000, 5000))
            got = np.frombuffer(w.readframes(5000), "<i2").reshape(-1, 2).T.astype(float)
        self.assertLess(np.abs(got - pcm).mean(), 200)
        self.assertFalse(list(self.tmp.glob("*.part")))

    def test_atrac9_source_refused_by_wav_job(self):
        src = self.tmp / "B.XVAG"
        src.write_bytes(fx.xvag(bytes(200), channels=1, codec=fx.ATRAC9))
        code, result, _ = self.run_job({"job": "wav", "source": str(src), "out": str(self.tmp / "o.wav")})
        self.assertEqual((code, result["ok"]), (1, False))
        self.assertIn("SADPCM", result["error"])
        self.assertFalse((self.tmp / "o.wav").exists())

    def test_replace_job_resamples_and_matches_channels(self):
        orig = self.tmp / "R.XVAG"
        orig.write_bytes(fx.xvag(bytes(96 * 4 * 16), channels=4, rate=48000,
                                 extra=[(b"cues", b"sustain\0"), (b"cpan", fx.CPAN), (b"md5 ", fx.MD5)]))
        pcm = tone(2, 22050, 44100, 300)
        wav_path = self.tmp / "in.wav"
        wav_path.write_bytes(fx.wav(np.ascontiguousarray(pcm.T).tobytes(), 2, 44100, 16))
        out = self.tmp / "new.xvag"
        code, result, _ = self.run_job({"job": "replace", "original": str(orig), "offset": 0, "wav": str(wav_path),
                                        "out": str(out)})
        self.assertEqual(code, 0, result)
        self.assertIn("2 channels made 4", result["note"])
        self.assertIn("44100 Hz made 48000 Hz", result["note"])
        data = out.read_bytes()
        x = xvag.parse(data)
        self.assertEqual((x.channels, x.rate, x.codec, x.samples), (4, 48000, fx.SADPCM, 24000))
        self.assertEqual([t for t, _ in x.chunks], [b"fmat", b"cues", b"cpan", b"md5 ", b"0000"])
        self.assertEqual(len(data), x.length)
        self.assertEqual((x.data_size // 96 // 4) % 16, 0)
        back = sadpcm.decode(data[x.data_offset:], 4)[:, :24000].astype(float)
        want = tone(2, 24000, 48000, 300).astype(float)
        for c in range(4):     # left in 0 and 2, right in 1 and 3
            self.assertLess(np.abs(back[c, 100:-100] - want[c % 2, 100:-100]).mean(), 300)

    def test_replace_job_from_more_channels_and_8_bit_and_float(self):
        orig = self.tmp / "M.XVAG"
        orig.write_bytes(fx.xvag(bytes(96 * 16), channels=1, codec=fx.ATRAC9, rate=48000))
        frames = bytes([128, 128, 200, 56] * 480)
        (self.tmp / "a.wav").write_bytes(fx.wav(frames, 2, 48000, 8))
        code, result, _ = self.run_job({"job": "replace", "original": str(orig), "wav": str(self.tmp / "a.wav"),
                                        "out": str(self.tmp / "o.xvag")})
        self.assertEqual(code, 0, result)
        x = xvag.parse((self.tmp / "o.xvag").read_bytes())
        self.assertEqual((x.channels, x.codec, x.samples), (1, fx.SADPCM, 960))
        self.assertNotIn(b"a9in", dict(x.chunks))
        f32 = (np.ones(100, "<f4") * 0.5).tobytes()
        (self.tmp / "f.wav").write_bytes(fx.wav(f32, 1, 48000, 32, tag=3))
        code, result, _ = self.run_job({"job": "replace", "original": str(orig), "wav": str(self.tmp / "f.wav"),
                                        "out": str(self.tmp / "f.xvag")})
        self.assertEqual(code, 0, result)
        data = (self.tmp / "f.xvag").read_bytes()
        x = xvag.parse(data)
        self.assertAlmostEqual(float(sadpcm.decode(data[x.data_offset:], 1)[0, 50]), 16384, delta=200)

    def test_replace_job_refuses_bad_wav(self):
        orig = self.tmp / "R.XVAG"
        orig.write_bytes(fx.xvag(bytes(96 * 16), channels=1))
        (self.tmp / "bad.wav").write_bytes(b"MP3 or something")
        code, result, _ = self.run_job({"job": "replace", "original": str(orig), "wav": str(self.tmp / "bad.wav"),
                                        "out": str(self.tmp / "o.xvag")})
        self.assertEqual((code, result["ok"]), (1, False))
        self.assertIn("WAV", result["error"])
        self.assertFalse((self.tmp / "o.xvag").exists())

    def test_replace_job_refuses_broken_float_samples(self):
        orig = self.tmp / "R.XVAG"
        orig.write_bytes(fx.xvag(bytes(96 * 16), channels=1))
        f32 = np.array([0.1, np.nan, 0.2, np.inf] * 50, "<f4").tobytes()
        (self.tmp / "n.wav").write_bytes(fx.wav(f32, 1, 48000, 32, tag=3))
        code, result, _ = self.run_job({"job": "replace", "original": str(orig), "wav": str(self.tmp / "n.wav"),
                                        "out": str(self.tmp / "o.xvag")})
        self.assertEqual((code, result["error"]), (1, "That WAV holds broken samples, so it can't be used."))
        self.assertFalse((self.tmp / "o.xvag").exists())

    def test_replace_job_says_progress_while_encoding(self):
        orig = self.tmp / "R.XVAG"
        orig.write_bytes(fx.xvag(bytes(96 * 16), channels=1))
        pcm = tone(1, 48000 * 20, 48000)
        (self.tmp / "l.wav").write_bytes(fx.wav(pcm.tobytes(), 1, 48000, 16))
        code, result, lines = self.run_job({"job": "replace", "original": str(orig), "wav": str(self.tmp / "l.wav"),
                                            "out": str(self.tmp / "o.xvag")})
        self.assertEqual(code, 0, result)
        self.assertGreater(len([x for x in lines if x.startswith("encoding ")]), 2)

    def test_bankpcm_job_resamples_and_matches_channels(self):
        src = self.tmp / "in.wav"
        src.write_bytes(fx.wav(np.ascontiguousarray(tone(1, 22050, 44100).T).astype("<i2").tobytes(), 1, 44100, 16))
        out = self.tmp / "out.wav"
        code, result, _ = self.run_job({"job": "bankpcm", "wav": str(src), "channels": 2, "out": str(out)})
        self.assertEqual((code, result["ok"]), (0, True), result)
        with wave.open(str(out)) as w:
            self.assertEqual((w.getnchannels(), w.getframerate(), w.getsampwidth(), w.getnframes()), (2, 48000, 2, 24000))
            a = np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, 2)
        self.assertTrue(np.array_equal(a[:, 0], a[:, 1]))
        self.assertIn("1 channel made 2", result["note"])
        self.assertIn("44100 Hz made 48000 Hz", result["note"])
        self.assertAlmostEqual(result["seconds"], 0.5)

    def test_bankpcm_job_refuses_long_and_bad_wavs(self):
        bad = self.tmp / "bad.wav"
        bad.write_bytes(b"not a wav")
        code, result, _ = self.run_job({"job": "bankpcm", "wav": str(bad), "channels": 1, "out": str(self.tmp / "o")})
        self.assertEqual((code, result["ok"]), (1, False))
        long = self.tmp / "long.wav"
        long.write_bytes(fx.wav(bytes(2 * 8000 * 61), 1, 8000, 16))
        code, result, _ = self.run_job({"job": "bankpcm", "wav": str(long), "channels": 1, "out": str(self.tmp / "o")})
        self.assertIn("60 seconds", result["error"])
        self.assertFalse((self.tmp / "o").exists())

    def test_unreadable_job(self):
        code, result, _ = self.run_job({"job": "dance"})
        self.assertEqual((code, result["ok"]), (1, False))


if __name__ == "__main__":
    unittest.main()
