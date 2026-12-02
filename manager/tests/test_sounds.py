"""The SOUNDS screen's manager side (app/sounds.py): groups, archives, search, playing (worker or vgmstream), exports,
replacing a stream with a WAV and putting the original back. Synthetic game files only."""
import dataclasses
import struct
import tempfile
import time
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest import mock

from app import config, gamefiles, saving, sounds
from app.audio import xvag
from tests import audio_fixtures as fx
from tests.test_gamefiles import make_game

HAS_NUMPY = find_spec("numpy") is not None
if HAS_NUMPY:
    import numpy as np
    from app.audio import sadpcm

REACT = "NSW/AUDIO/BANK_STREAMS/REACTION_STREAMS/CROWD_CHEER_01.XVAG"
REACT9 = "NSW/AUDIO/BANK_STREAMS/REACTION_STREAMS/DUGOUT_9.XVAG"
CLAP = "NSW/AUDIO/BANK_STREAMS/REACTION_STREAMS/CLAPS_M_1.AT9"
CROWD = "NSW/AUDIO/BANK_STREAMS/CROWD_STREAMS/MAJORS_LOW_01.XVAG"
OTHER = "NSW/AUDIO/BANK_STREAMS/STADIUM_STREAMS/BIOMES/LOOPS/CITY_01.XVAG"
BANK = "NSW/AUDIO/BP00_BG.BNK"
ARCH = "NSW/AUDIO/UMPIRE"


def sadpcm_stream(channels=2, frames=16, rate=48000):
    if HAS_NUMPY:
        n = frames * 168
        t = np.arange(n) / rate
        pcm = np.stack([np.sin(2 * np.pi * 330 * (c + 1) * t) * 6000 for c in range(channels)]).astype(np.int16)
        return fx.xvag(sadpcm.encode(pcm), channels=channels, samples=n, rate=rate)
    return fx.xvag(bytes(96 * channels * frames), channels=channels, rate=rate)


def archive_files():
    clips = [sadpcm_stream(1, 16, 44100), sadpcm_stream(1, 32, 44100), fx.xvag(bytes(3000), 1, fx.ATRAC9)]
    records = [(250, 1), (1, 8), (2, 8), (0, 0), (3, 2)]
    names = [("[TIMER DELAY] 250 milliseconds.TIMER_DELAY", None), (r"Ump_A\Strike\STRIKE_01.wav", "Strike!"),
             (r"Ump_A\Ball\BALL_01.wav", "Ball one."), (r"Ump_A\Ball\BALL_02.wav", "Ball two."),
             (r"Ump_B\Out\OUT_01.wav", "He's out!")]
    return {ARCH + ".SKX": fx.skx(clips), ARCH + ".TBL": fx.tbl(records), ARCH + ".KEY": fx.key(names),
            ARCH + ".CTL": b"SCTL"}


def game_bank():
    return fx.bnk_file([fx.bnk_wave("Bat1_v3_07.wav", 0, 1, 100), fx.bnk_wave("Bat Crack Hard_01.wav", 1, 2, 4000),
                        fx.bnk_wave("Loop_Amb.wav", 1, 1, 4000, loop_start=0), fx.bnk_wave("GoBack.wav", 7, 1, 300),
                        fx.bnk_wave("Bad:Name.wav", 0, 1, 10),
                        fx.bnk_wave("Shower.wav", 1, 1, 4000, loop_start=100, loop_end=3000),
                        fx.bnk_wave("Stats In T1 .wav", 0, 1, 10), fx.bnk_wave(" Lead.wav", 0, 1, 10),
                        fx.bnk_wave("NoExt", 0, 1, 10),
                        fx.bnk_wave("Bench_01.wav", 0, 1, 10),
                        fx.bnk_wave("Bench_01.wav", 1, 1, 4000, loop_start=100, loop_end=3000)],
                       ["sfx_streams/thunder.at9"], name=b"BP00_BG")


def game_files():
    files = {REACT: sadpcm_stream(4), REACT9: fx.xvag(bytes(500), 2, fx.ATRAC9), CLAP: fx.at9(1, 48000, 4800),
             CROWD: sadpcm_stream(2, 32, 47999), OTHER: fx.xvag(bytes(500), 2, fx.ATRAC9), BANK: game_bank(),
             "NSW/AUDIO/MLBAUDIO.BUS": b"bus", "NSW/UI/A.TXT": b"x"}
    files.update(archive_files())
    return files


class SoundsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.game = make_game(self.root, game_files())
        self.settings = dataclasses.replace(config.Settings(), game=self.game, mods=self.root / "mods",
                                            state=self.root / "state", setup=None)
        gamefiles.forget()
        sounds.forget()
        self.exports = self.root / "exports"
        p = mock.patch("app.textures.exports_root", return_value=self.exports)
        p.start()
        self.addCleanup(p.stop)
        self.no_vgm = mock.patch.object(sounds, "_tools_vgmstream", return_value=self.root / "none" / "x.exe")
        self.no_vgm.start()
        self.addCleanup(self.no_vgm.stop)

    def test_catalog_groups(self):
        cat = sounds.catalog(self.settings)
        counts = {g["id"]: g["count"] for g in cat["groups"]}
        self.assertEqual(counts, {"banks": 1, "reactions": 3, "crowd": 1, "other": 1, "archives": 1})
        self.assertEqual(cat["archives"], [{"id": ARCH + ".SKX", "name": "UMPIRE", "label": "Umpire", "count": 5}])
        self.assertFalse(cat["vgmstream"]["found"])
        rows = sounds.listing(self.settings, "reactions", "", 0)
        self.assertEqual([r["name"] for r in rows["rows"]], ["CLAPS_M_1", "CROWD_CHEER_01", "DUGOUT_9"])
        by = {r["name"]: r for r in rows["rows"]}
        self.assertEqual((by["CROWD_CHEER_01"]["codec"], by["CROWD_CHEER_01"]["channels"]), ("SADPCM", 4))
        self.assertTrue(by["DUGOUT_9"]["needs_vgmstream"])
        self.assertFalse(by["CROWD_CHEER_01"]["needs_vgmstream"])
        self.assertEqual(by["CLAPS_M_1"]["codec"], "ATRAC9")
        other = sounds.listing(self.settings, "other", "", 0)["rows"]
        self.assertEqual(other[0]["folder"], "STADIUM_STREAMS/BIOMES/LOOPS")
        self.assertEqual(sounds.listing(self.settings, "reactions", "cheer", 0)["rows"][0]["id"], REACT)
        self.assertEqual(sounds.listing(self.settings, "banks", "", 0)["rows"][0]["name"], "BP00_BG")
        with self.assertRaises(sounds.SoundError):
            sounds.listing(self.settings, "nope", "", 0)

    def test_archive_folders_lines_and_paging(self):
        top = sounds.archive(self.settings, ARCH + ".SKX", "", "", 0)
        self.assertEqual([f["name"] for f in top["folders"]], ["Pauses", "Ump_A", "Ump_B"])
        self.assertEqual(top["folders"][1]["count"], 3)
        self.assertEqual(top["rows"], [])
        self.assertIsNone(top["problem"])
        ball = sounds.archive(self.settings, ARCH + ".SKX", "Ump_A/Ball", "", 0)
        self.assertEqual([(r["name"], r["script"], r["kind"]) for r in ball["rows"]],
                         [("BALL_01", "Ball one.", "clip"), ("BALL_02", "Ball two.", "empty")])
        self.assertEqual(ball["rows"][0]["id"], ARCH + ".SKX#2")
        self.assertEqual(ball["rows"][0]["codec"], "SADPCM")
        found = sounds.archive(self.settings, ARCH + ".SKX", "", "out", 0)
        self.assertEqual([r["name"] for r in found["rows"]], ["OUT_01"])
        self.assertTrue(found["rows"][0]["needs_vgmstream"])
        # cached on disk: a second manager reads the index without walking the archive
        sounds.forget()
        with mock.patch("app.audio.skx.walk_clips", side_effect=AssertionError("walked again")):
            self.assertEqual(len(sounds.archive(self.settings, ARCH + ".SKX", "Ump_B/Out", "", 0)["rows"]), 1)
        paged = sounds.archive(self.settings, ARCH + ".SKX", "", "_0", 0, limit=2)
        self.assertEqual((len(paged["rows"]), paged["more"]), (2, True))

    def test_info_and_reasons(self):
        info = sounds.info(self.settings, REACT, None)
        self.assertEqual((info["kind"], info["codec"], info["channels"], info["playable"], info["can_replace"]),
                         ("stream", "SADPCM", 4, True, True))
        info = sounds.info(self.settings, ARCH + ".SKX#1", None)
        self.assertEqual((info["kind"], info["script"], info["can_replace"]), ("clip", "Strike!", False))
        self.assertIn("inside an archive", info["replace_why"])
        pause = sounds.info(self.settings, ARCH + ".SKX#0", None)
        self.assertFalse(pause["playable"])
        self.assertIn("pause of 250 ms", pause["why"])
        self.assertIn("vgmstream", sounds.info(self.settings, CLAP, None)["why"])
        bank_info = sounds.info(self.settings, BANK, None)
        self.assertFalse(bank_info["can_replace"])
        self.assertIn("list below", bank_info["replace_why"])   # bank sounds are replaced one by one in the list
        atrac = sounds.info(self.settings, REACT9, None)   # written as SADPCM (the game plays it: phase 10c)
        self.assertEqual((atrac["can_replace"], atrac["replace_why"]), (True, None))
        self.assertNotIn("Mod the Show", sounds.NOT_IN_ARCHIVE)
        for bad in ("NSW/UI/A.TXT", "NSW/AUDIO/MLBAUDIO.BUS", ARCH + ".SKX#99", ARCH + ".SKX#x", "../x.XVAG"):
            with self.assertRaises((sounds.SoundError, gamefiles.GameFileError)):
                sounds.info(self.settings, bad, None)

    def test_needs_vgmstream_sentence(self):
        dec = sounds.Decoder()
        for sid in (REACT9, CLAP, BANK, ARCH + ".SKX#4"):
            with self.assertRaises(sounds.SoundError) as ctx:
                dec.play(self.settings, sid)
            self.assertEqual(str(ctx.exception), sounds.NEEDS_VGMSTREAM)

    def test_vgmstream_found_in_tools_or_setting(self):
        exe = self.root / "tools" / "vgmstream" / "vgmstream-cli.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        with mock.patch.object(sounds, "_tools_vgmstream", return_value=exe):
            self.assertEqual(sounds.vgmstream(self.settings), exe)
        other = self.root / "elsewhere" / "vgmstream-cli.exe"
        other.parent.mkdir()
        other.write_bytes(b"MZ")
        s = dataclasses.replace(self.settings, vgmstream=other.parent)
        self.assertEqual(sounds.vgmstream(s), other)
        s = dataclasses.replace(self.settings, vgmstream=other)
        self.assertEqual(sounds.vgmstream(s), other)
        self.assertIsNone(sounds.vgmstream(self.settings))
        self.assertEqual(config.check_value("vgmstream", None), None)

    def test_vgmstream_runs_with_no_window_for_atrac9_and_clips(self):
        exe = self.root / "vgm" / "vgmstream-cli.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"MZ")
        s = dataclasses.replace(self.settings, vgmstream=exe)
        calls = []

        def fake_run(argv, **kw):
            calls.append((argv, kw))
            out = Path(argv[argv.index("-o") + 1])
            out.write_bytes(fx.wav(bytes(4), 1, 48000, 16))
            return mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch("subprocess.run", side_effect=fake_run):
            dec = sounds.Decoder()
            st = dec.play(s, ARCH + ".SKX#4")
            st = self.wait(dec, st)
            self.assertIsNone(st["error"])
            self.assertTrue(dec.wav_path(s, ARCH + ".SKX#4").is_file())
            argv, kw = calls[0]
            self.assertEqual(argv[0], str(exe))
            self.assertIn("-i", argv)
            src = Path(argv[-1])
            self.assertTrue(kw["creationflags"] & getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0)
                            or not hasattr(__import__("subprocess"), "CREATE_NO_WINDOW"))
            self.assertFalse(src.exists())          # the clip copied out for vgmstream is gone again
            st = self.wait(dec, dec.play(s, BANK))
            self.assertIsNone(st["error"])
        self.assertIn("-s", calls[-1][0])

    def test_bank_count_in_the_background_once(self):
        exe = self.root / "vgm" / "vgmstream-cli.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"MZ")
        s = dataclasses.replace(self.settings, vgmstream=exe)
        runs = []

        def fake_run(argv, **kw):
            runs.append(argv)
            return mock.Mock(returncode=0, stdout="stream count: 7", stderr="")
        with mock.patch("subprocess.run", side_effect=fake_run):
            first = sounds.bank_sounds(s, BANK)
            end = time.time() + 10
            while sounds.bank_sounds(s, BANK) is None and time.time() < end:
                time.sleep(0.02)
            self.assertIsNone(first)
            self.assertEqual(sounds.bank_sounds(s, BANK), 7)
        self.assertEqual(len(runs), 1)
        self.assertIn("-m", runs[0])

    def wait(self, dec, st):
        end = time.time() + 30
        while st["running"] and time.time() < end:
            time.sleep(0.05)
            st = dec.status(st["job"])
        return st

    @unittest.skipUnless(HAS_NUMPY, "numpy is not installed")
    def test_play_job_joins_and_caches(self):
        dec = sounds.Decoder()
        first = dec.play(self.settings, REACT)
        second = dec.play(self.settings, REACT)
        self.assertEqual(first["job"], second["job"])
        st = self.wait(dec, second)
        self.assertIsNone(st["error"])
        path = dec.wav_path(self.settings, REACT)
        self.assertTrue(path.is_file())
        self.assertTrue(str(path).startswith(str(self.root / "state" / "cache" / "sounds")))
        again = dec.play(self.settings, REACT)
        self.assertFalse(again["running"])
        self.assertTrue(again["ready"])
        clip = self.wait(dec, dec.play(self.settings, ARCH + ".SKX#2"))
        self.assertIsNone(clip["error"])
        import wave
        with wave.open(str(dec.wav_path(self.settings, ARCH + ".SKX#2"))) as w:
            self.assertEqual((w.getnchannels(), w.getframerate(), w.getnframes()), (1, 44100, 32 * 168))

    def test_export_original_of_archive_clip(self):
        out = sounds.export_original(self.settings, ARCH + ".SKX#2")
        self.assertEqual(out.parent, self.exports / "Sounds")
        self.assertEqual(out.name, "BALL_01.xvag")
        self.assertEqual(xvag.parse(out.read_bytes()).length, len(out.read_bytes()))
        out = sounds.export_original(self.settings, REACT)
        self.assertEqual(out.read_bytes(), (self.game / "game" / "romfs" / REACT).read_bytes())
        with self.assertRaises(sounds.SoundError):
            sounds.export_original(self.settings, ARCH + ".SKX#0")
        # a clip whose length runs past the end of the archive is cut at the end of the file
        src = sounds.resolve(self.settings, ARCH + ".SKX#4")
        src.sample["clip"]["length"] = 10 ** 9
        with mock.patch.object(sounds, "resolve", return_value=src):
            out = sounds.export_original(self.settings, ARCH + ".SKX#4")
        size = (self.game / "game" / "romfs" / (ARCH + ".SKX")).stat().st_size
        self.assertEqual(out.stat().st_size, size - src.sample["clip"]["offset"])

    @unittest.skipUnless(HAS_NUMPY, "numpy is not installed")
    def test_export_wav_needs_the_wav_made(self):
        dec = sounds.Decoder()
        res = sounds.export_wav(self.settings, dec, REACT)
        self.assertIn("job", res)
        self.wait(dec, res["job"])
        res = sounds.export_wav(self.settings, dec, REACT)
        self.assertEqual(Path(res["saved_to"]).name, "CROWD_CHEER_01.wav")

    @unittest.skipUnless(HAS_NUMPY, "numpy is not installed")
    def test_replace_writes_romfs_part(self):
        up = self.root / "up.bin"
        up.write_bytes(fx.wav(struct.pack("<2h", 1000, -1000) * 4410, 2, 44100, 16))
        romfs = self.root / "mods" / "My Sounds" / "romfs"
        made = sounds.make_replacement(self.settings, REACT, up)
        out = sounds.put_replacement(self.settings, romfs, REACT, made["file"])
        self.assertEqual(out, romfs / REACT)
        x = xvag.parse(out.read_bytes())
        self.assertEqual((x.channels, x.rate, x.samples), (4, 48000, 4800))
        self.assertIn("44100 Hz made 48000 Hz", made["note"])
        self.assertFalse(Path(made["file"]).exists())
        self.assertTrue(sounds.info(self.settings, REACT, romfs)["in_mod"])
        dec = sounds.Decoder()
        st = self.wait(dec, dec.play(self.settings, REACT, romfs))
        self.assertIsNone(st["error"])
        # the game file is untouched
        self.assertEqual((self.game / "game" / "romfs" / REACT).read_bytes(), game_files()[REACT])

    @unittest.skipUnless(HAS_NUMPY, "numpy is not installed")
    def test_replace_atrac9_stream_makes_sadpcm(self):
        up = self.root / "up.bin"
        up.write_bytes(fx.wav(struct.pack("<h", 3000) * 4800, 1, 48000, 16))
        romfs = self.root / "mods" / "My Sounds" / "romfs"
        made = sounds.make_replacement(self.settings, REACT9, up)
        out = sounds.put_replacement(self.settings, romfs, REACT9, made["file"])
        data = out.read_bytes()
        x = xvag.parse(data)
        self.assertEqual((x.codec, x.channels, x.rate, x.samples, x.block), (xvag.SADPCM, 2, 48000, 4800, 16))
        self.assertEqual(data[8:12], xvag.SADPCM_HEAD)
        self.assertNotIn(b"a9in", dict(x.chunks))
        self.assertEqual(dict(x.chunks)[b"md5 "], fx.MD5)
        self.assertIn("1 channel made 2", made["note"])

    def test_replace_refusals(self):
        up = self.root / "up.bin"
        up.write_bytes(fx.wav(bytes(400), 1, 48000, 16))
        for sid in (ARCH + ".SKX#1", CLAP, BANK):
            with self.assertRaises(sounds.SoundError):
                sounds.check_replace(self.settings, sid, up)
        sounds.check_replace(self.settings, REACT9, up)
        with mock.patch.object(sounds.xvag, "read", return_value=mock.Mock(codec=0x08)):   # an MP3 stream
            with self.assertRaises(sounds.SoundError) as ctx:
                sounds.check_replace(self.settings, REACT, up)
        self.assertEqual(str(ctx.exception), sounds.CANT_WRITE)
        bad = self.root / "bad.bin"
        bad.write_bytes(b"ID3 an mp3")
        with self.assertRaises(sounds.SoundError) as ctx:
            sounds.check_replace(self.settings, REACT, bad)
        self.assertIn("WAV", str(ctx.exception))
        sounds.check_replace(self.settings, REACT, up)
        self.assertFalse((self.root / "mods").exists())

    def test_put_back_removes_part(self):
        romfs = self.root / "m" / "romfs"
        (romfs / REACT).parent.mkdir(parents=True)
        (romfs / REACT).write_bytes(b"x")
        self.assertTrue(sounds.put_back(self.settings, romfs, REACT))
        self.assertFalse((romfs / "NSW").exists())
        self.assertFalse(sounds.put_back(self.settings, romfs, REACT))
        with self.assertRaises(sounds.SoundError):
            sounds.put_back(self.settings, romfs, ARCH + ".SKX#1")

    def test_bank_waves(self):
        got = sounds.bank_waves(self.settings, BANK)
        self.assertEqual((got["bank"], got["label"]), (BANK, "BP00_BG"))
        rows = {r["name"]: r for r in got["sounds"]}
        self.assertEqual(list(rows), ["Bat1_v3_07.wav", "Bat Crack Hard_01.wav", "Loop_Amb.wav", "GoBack.wav",
                                      "Bad:Name.wav", "Shower.wav", "Stats In T1 .wav", " Lead.wav", "NoExt",
                                      "Bench_01.wav"])
        self.assertEqual((rows["Bat1_v3_07.wav"]["codec"], rows["Bat1_v3_07.wav"]["can_replace"]), ("PCM", True))
        self.assertEqual((rows["Bat Crack Hard_01.wav"]["channels"], rows["Bat Crack Hard_01.wav"]["can_replace"]),
                         (2, True))
        self.assertIn("repeats in the game", rows["Loop_Amb.wav"]["replace_why"])
        self.assertIn("repeats in the game", rows["Shower.wav"]["replace_why"])
        self.assertEqual([r["key"] for r in got["sounds"]], [f"#{i}" for i in range(len(got["sounds"]))])
        self.assertIn("can't write", rows["GoBack.wav"]["replace_why"])
        self.assertEqual(rows["Bad:Name.wav"]["file"], "#4.wav")
        self.assertEqual(rows["Bat1_v3_07.wav"]["file"], "Bat1_v3_07.wav")
        with self.assertRaises(sounds.SoundError):
            sounds.bank_waves(self.settings, REACT)

    @unittest.skipUnless(HAS_NUMPY, "numpy is not installed")
    def test_replace_bank_sound_writes_into_mod(self):
        up = self.root / "up.bin"
        up.write_bytes(fx.wav(struct.pack("<h", 2000) * 4410, 1, 44100, 16))
        root = self.root / "mods" / "My Sounds" / "sounds"
        made = sounds.replace_bank_sound(self.settings, root, BANK, "bat crack hard_01", up)
        out = root / BANK / "Bat Crack Hard_01.wav"
        self.assertEqual(made["saved"], f"sounds/{BANK}/Bat Crack Hard_01.wav")
        info = sounds.wav.read_header(out)
        self.assertEqual((info.channels, info.rate, info.bits, info.frames), (2, 48000, 16, 4800))
        self.assertIn("1 channel made 2", made["note"])
        self.assertEqual(sorted(p.name for p in (self.root / "state" / "cache" / "sounds").iterdir()
                                if p.suffix == ".wav"), [])
        idx = sounds.replace_bank_sound(self.settings, root, BANK, "#4", up)        # a name a file can't have
        self.assertTrue((root / BANK / "#4.wav").is_file())
        self.assertEqual(idx["saved"], f"sounds/{BANK}/#4.wav")
        self.assertEqual((self.game / "game" / "romfs" / BANK).read_bytes(), game_bank())

    def test_one_name_rule_round_trip(self):
        # I1: the file a sound gets is found again by the layer's name rule, odd spaces and no extension included
        from app import layer
        from app.audio import bnk
        bank = bnk.read(game_bank())
        for w in bank.waves:
            if sounds._why_not_bank(w):
                continue
            name = sounds.bank_file_name(w, bank)
            self.assertIn(w, bank.find(layer.sound_name(name)), name)

    def test_shared_name_with_a_sound_that_cant_be_replaced_gets_a_number(self):
        # I2: "Bench_01.wav" twice, one PCM and one looping part of itself: the PCM row is "#<n>.wav" and works
        rows = [r for r in sounds.bank_waves(self.settings, BANK)["sounds"] if r["name"] == "Bench_01.wav"]
        ok = [r for r in rows if r["can_replace"]]
        self.assertEqual(len(ok), 1)
        self.assertEqual(ok[0]["file"], f"#{ok[0]['index']}.wav")
        rel, found, name = sounds._bank_target(self.settings, BANK, ok[0]["key"])
        self.assertEqual((len(found), name), (1, f"#{ok[0]['index']}.wav"))
        with self.assertRaises(sounds.SoundError):
            sounds._bank_target(self.settings, BANK, "Bench_01")

    def test_put_back_by_number_keeps_the_name_file(self):
        # M6: putting back "#n" removes "#n.wav" only, not the file of the name (it may cover other copies)
        root = self.root / "m" / "sounds"
        (root / BANK).mkdir(parents=True)
        (root / BANK / "Bat1_v3_07.wav").write_bytes(b"x")
        (root / BANK / "#0.wav").write_bytes(b"x")
        self.assertTrue(sounds.put_back_bank_sound(self.settings, root, BANK, "#0"))
        self.assertTrue((root / BANK / "Bat1_v3_07.wav").is_file())
        self.assertFalse((root / BANK / "#0.wav").exists())

    def test_bank_replace_refusals_make_no_mod(self):
        up = self.root / "up.bin"
        up.write_bytes(fx.wav(bytes(400), 1, 48000, 16))
        root = self.root / "mods" / "My Sounds" / "sounds"
        for rel, key, words in ((BANK, "Nope", "no sound called"), (BANK, "Shower", "repeats in the game"),
                                (BANK, "GoBack", "can't write"), (REACT, "x", "not a sound bank"),
                                (BANK, "#99", "no sound called")):
            with self.assertRaises(sounds.SoundError) as ctx:
                sounds.replace_bank_sound(self.settings, root, rel, key, up)
            self.assertIn(words, str(ctx.exception))
        bad = self.root / "bad.bin"
        bad.write_bytes(b"ID3 an mp3")
        with self.assertRaises(sounds.SoundError) as ctx:
            sounds.replace_bank_sound(self.settings, root, BANK, "Bat1_v3_07", bad)
        self.assertIn("WAV", str(ctx.exception))
        self.assertFalse((self.root / "mods").exists())

    def test_put_back_bank_sound(self):
        root = self.root / "m" / "sounds"
        (root / BANK).mkdir(parents=True)
        (root / BANK / "Bat1_v3_07.wav").write_bytes(b"x")
        self.assertTrue(sounds.put_back_bank_sound(self.settings, root, BANK, "BAT1_V3_07.WAV"))
        self.assertFalse((root / "NSW").exists())
        self.assertFalse(sounds.put_back_bank_sound(self.settings, root, BANK, "Bat1_v3_07"))

    def test_saving_kind_sounds(self):
        self.assertEqual(saving.KINDS["sounds"], "My Sounds")
        self.assertEqual(saving.WORKSPACES["sounds"], "Sounds")
        t = saving.target(self.settings, "sounds", [])
        self.assertEqual((t.name, t.created), ("My Sounds", True))

    def test_put_back_by_name_keeps_number_files(self):
        # round 2: putting back by name takes out the name's own file only; another copy's "#n.wav" stays
        root = self.root / "m" / "sounds"
        (root / BANK).mkdir(parents=True)
        (root / BANK / "Bat1_v3_07.wav").write_bytes(b"x")
        (root / BANK / "#0.wav").write_bytes(b"x")
        self.assertTrue(sounds.put_back_bank_sound(self.settings, root, BANK, "Bat1_v3_07"))
        self.assertFalse((root / BANK / "Bat1_v3_07.wav").exists())
        self.assertTrue((root / BANK / "#0.wav").is_file())


if __name__ == "__main__":
    unittest.main()
