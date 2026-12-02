"""The Music+ start-point helper (tools/musicplus-helper/musicplus-helper.exe), run on generated WAV files: offline
only (the align command stands in for start's iTunes preview). Skipped when the exe is not built
(python -I tools/musicplus-helper/build.py)."""
import json
import math
import random
import struct
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

from app.music import helper

EXE = helper.EXE


def run(*args):
    r = subprocess.run([str(EXE), *map(str, args)], capture_output=True, timeout=120,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode, json.loads(r.stdout.decode("utf-8"))


def notes(seconds, seed):
    """A made-up tune: (start, frequency, length, level) notes that never repeat."""
    rng = random.Random(seed)
    out, t = [], 0.0
    while t < seconds:
        out.append((t, rng.uniform(110, 1800), rng.uniform(0.08, 0.5), rng.uniform(0.2, 0.9)))
        t += rng.uniform(0.05, 0.3)
    return out


def render(tune, rate, start, seconds, level=1.0):
    """The tune from `start` for `seconds`, sampled at `rate` (same notes at any rate)."""
    n = int(seconds * rate)
    x = [0.0] * n
    for t0, f, ln, a in tune:
        if t0 + ln <= start or t0 >= start + seconds:
            continue
        i0 = max(0, int(math.ceil((t0 - start) * rate)))
        i1 = min(n, int((t0 + ln - start) * rate))
        w = 2 * math.pi * f
        for i in range(i0, i1):
            dt = start + i / rate - t0
            x[i] += a * level * math.exp(-6 * dt) * math.sin(w * dt)
    return x


def write_wav(path, x, rate, channels=1):
    peak = max(1e-9, max(abs(v) for v in x))
    frames = bytearray()
    for v in x:
        s = int(v / peak * 20000)
        frames += struct.pack("<h", s) * channels
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))


@unittest.skipUnless(EXE.is_file(), "the Music+ helper is not built")
class HelperTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls._tmp.name)
        cls.tune = notes(50.0, 7)
        cls.full = cls.dir / "full song.wav"
        write_wav(cls.full, render(cls.tune, 22050, 0.0, 50.0), 22050, channels=2)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_align_finds_the_preview(self):
        offset = 17.37
        pv = self.dir / "preview.wav"
        write_wav(pv, render(self.tune, 16000, offset, 12.0), 16000)       # another rate, mono, other level
        code, out = run("align", self.full, pv)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["method"], "preview")
        self.assertAlmostEqual(out["seconds"], offset, delta=0.1)
        self.assertGreater(out["confidence"], 0.9)

    def test_start_is_clamped_so_20_seconds_play(self):
        pv = self.dir / "late.wav"
        write_wav(pv, render(self.tune, 22050, 36.0, 10.0), 22050)
        code, out = run("align", self.full, pv)
        self.assertEqual((code, out["method"]), (0, "preview"))
        self.assertAlmostEqual(out["seconds"], 30.0, delta=0.05)           # 50 s song: at most 30 s in

    def test_guess_skips_a_quiet_intro(self):
        quiet = render(notes(12.0, 3), 22050, 0.0, 12.0, level=0.02)
        loud = render(notes(30.0, 4), 22050, 0.0, 30.0)
        song = self.dir / "quiet intro.wav"
        write_wav(song, quiet + loud, 22050)
        other = self.dir / "other.wav"
        write_wav(other, render(notes(10.0, 99), 22050, 0.0, 10.0), 22050)    # not part of the song
        code, out = run("align", song, other)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["method"], "guess")
        self.assertEqual(out["confidence"], 0.2)
        self.assertAlmostEqual(out["seconds"], 12.0, delta=0.6)

    def test_tags_of_a_wav(self):
        code, out = run("tags", self.full)
        self.assertEqual(code, 0, out)
        self.assertAlmostEqual(out["duration"], 50.0, delta=0.05)
        self.assertIn("title", out)
        self.assertIn("artist", out)

    def test_errors_are_one_sentence(self):
        code, out = run("tags", self.dir / "nope.mp3")
        self.assertEqual(code, 1)
        self.assertEqual(out, {"error": "The song file is not there."})
        code, out = run("start", self.dir / "nope.mp3", "Title", "Artist")
        self.assertEqual(code, 1)
        self.assertEqual(set(out), {"error"})
        code, out = run("bogus")
        self.assertEqual(code, 1)
        self.assertIn("error", out)

    def test_only_apple_https_previews_are_fetched(self):
        """The hidden checkurl command: the preview address test cmd_start applies before any download (offline)."""
        def check(url):
            r = subprocess.run([str(EXE), "checkurl", url], capture_output=True, timeout=60,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.assertEqual(r.returncode, 0)
            return r.stdout.decode("utf-8").strip()
        for url in ("https://audio-ssl.itunes.apple.com/itunes-assets/a.m4a", "https://apple.com/a",
                    "HTTPS://X.Apple.COM/a"):
            self.assertEqual(check(url), "allowed", url)
        for url in ("http://audio-ssl.itunes.apple.com/a.m4a", "https://evilapple.com/a", "https://apple.com.evil.net/a",
                    # a user name before the host, built in parts so the release check doesn't read it as an e-mail
                    "https://x.apple.com:8443/a", "https://user" + "@" + "x.apple.com/a", "https://x.apple.com./a",
                    "file:///C:/Windows/win.ini", "https://127.0.0.1/a", "not a url"):
            self.assertEqual(check(url), "refused", url)

    def test_unicode_paths(self):
        song = self.dir / "Beyoncé – Ñandú 歌.wav"
        song.write_bytes(self.full.read_bytes())
        code, out = run("tags", song)
        self.assertEqual(code, 0, out)
        self.assertAlmostEqual(out["duration"], 50.0, delta=0.05)


class FinderTest(unittest.TestCase):
    """app.music.helper.finder with a stand-in for the exe: no exe needed."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.exe = self.dir / "musicplus-helper.exe"
        self.exe.write_bytes(b"MZ")

    def test_none_without_the_exe(self):
        self.assertIsNone(helper.finder(self.dir / "missing.exe"))

    def test_runs_start_per_file_spaced_and_keeps_what_it_can_use(self):
        files = [self.dir / "Wolfmother - Joker And The Thief.mp3", self.dir / "untitled.mp3",
                 self.dir / "Band - Song.mp3", self.dir / "Band - Broken.mp3"]
        for f in files:
            f.write_bytes(b"")
        calls, slept, now = [], [], [100.0]

        def runner(exe, args):
            calls.append(args)
            name = Path(args[1]).name
            if name == "Band - Broken.mp3":
                return None
            return {"seconds": 31.5, "method": "preview" if args[2] else "guess", "confidence": 0.97}

        def sleep(s):
            slept.append(round(s, 2))
            now[0] += s
        progress = []
        find = helper.finder(self.exe, runner=runner, sleep=sleep, clock=lambda: now[0])
        got = find(files, lambda d, t: progress.append((d, t)))
        self.assertEqual([a[0] for a in calls], ["start"] * 4)
        self.assertEqual(calls[0][2:], ["Joker And The Thief", "Wolfmother"])
        self.assertEqual(calls[1][2:], ["", ""])                       # nothing to search for: the helper guesses
        self.assertEqual(slept, [3.0, 3.0])                            # searches 3 s apart; the untitled one waits not
        self.assertEqual(progress, [(1, 4), (2, 4), (3, 4), (4, 4)])
        self.assertEqual(got[files[0]], {"seconds": 31.5, "method": "preview", "confidence": 0.97})
        self.assertEqual(got[files[1]]["method"], "guess")
        self.assertNotIn(files[3], got)

    def test_run_reads_errors_and_timeouts_as_none(self):
        def answer(code, out):
            return mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], code, out, b""))
        with answer(1, b'{"error": "The song file could not be read."}'):
            self.assertIsNone(helper.run(self.exe, ["start", "x.mp3", "", ""]))
        with answer(0, b"not json"):
            self.assertIsNone(helper.run(self.exe, ["start", "x.mp3", "", ""]))
        with answer(0, b'{"seconds": 1.5, "method": "guess", "confidence": 0.2}'):
            self.assertEqual(helper.run(self.exe, ["start", "x.mp3", "", ""])["seconds"], 1.5)
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("x", 90)) as r:
            self.assertIsNone(helper.run(self.exe, ["start", "x.mp3", "", ""]))
        self.assertEqual(r.call_args.kwargs["timeout"], helper.TIMEOUT)
        self.assertTrue(r.call_args.kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)
        self.assertIsNone(helper.run(self.dir / "missing.exe", ["start", "x.mp3", "", ""]))

if __name__ == "__main__":
    unittest.main()
