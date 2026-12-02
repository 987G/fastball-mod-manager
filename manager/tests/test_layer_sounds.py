"""The layer's "sound" kind: a mod's sounds/<bank>/<sound name>.wav replaces that sound inside the bank at Play."""
import json
import struct
from pathlib import Path

import unittest
from importlib.util import find_spec
from unittest import mock

from app import launcher, layer, mods, packs
from app.audio import bnk

HAS_NUMPY = find_spec("numpy") is not None
from tests import audio_fixtures as fx
from tests.fixtures import PackFixture

BANK = "NSW/AUDIO/GAMEFX_TEST.BNK"


def game_bank() -> bytes:
    return fx.bnk_file([fx.bnk_wave("Bat1_v3_07.wav", 0, 1, 100),
                        fx.bnk_wave("Bat Crack Hard_01.wav", 1, 2, 4000),
                        fx.bnk_wave("Loop_Amb.wav", 1, 1, 4000, loop_start=0),
                        fx.bnk_wave("Catch_v3_01.wav", 0, 1, 64),
                        fx.bnk_wave("Shower.wav", 1, 1, 4000, loop_start=100, loop_end=3000)],
                       ["sfx_streams/thunder.at9"])


def tone(frames: int, channels: int = 1, value: int = 1000, rate: int = 48000) -> bytes:
    return fx.wav(struct.pack("<h", value) * frames * channels, channels, rate, 16)


class SoundLayer(PackFixture):
    def setUp(self):
        super().setUp()
        self.bank = game_bank()
        (self.romfs / BANK).parent.mkdir(parents=True, exist_ok=True)
        (self.romfs / BANK).write_bytes(self.bank)
        with self.tsv.open("ab") as f:
            f.write(f"{len(self.bank)}\t999\t/{BANK}\r\n".encode())
        packs.forget_hashes()

    def sound_mod(self, folder, sounds: dict, name=None):
        return self.pack(folder, {f"{BANK}/{n}": data for n, data in sounds.items()}, {"name": name or folder},
                         sub="sounds")

    def wanted(self, *ids):
        by_id = {m.id: m for m in self.all_mods()}
        return [by_id[i] for i in ids]

    def test_sound_parts(self):
        self.sound_mod("a", {"Bat Crack Hard_01.wav": tone(10, 2), "#3.wav": tone(5)})
        m = self.mod("a")
        self.assertEqual(m.sounds, m.folder / "sounds")
        self.assertIn("Sounds", mods.kinds(m))
        self.assertIsNone(mods.blocked_reason(m))
        parts = layer.sound_parts(m)
        self.assertEqual([(rel, p.kind, p.detail) for rel, p in parts],
                         [(BANK, "sound", "#3"), (BANK, "sound", "bat crack hard_01")])
        self.assertTrue(mods.has_layer_parts(m))

    def test_sound_outside_a_bank_folder_blocks(self):
        self.pack("b", {"NSW/AUDIO/stray.wav": tone(5)}, {"name": "b"}, sub="sounds")
        with self.assertRaisesRegex(layer.LayerError, "not inside a sound bank folder"):
            layer.sound_parts(self.mod("b"))

    def test_build_bank_from_parts(self):
        self.sound_mod("a", {"Bat Crack Hard_01.wav": tone(48000, 2, 7), "Catch_v3_01.wav": tone(10, 1, 9)})
        plan = layer.targets(self.wanted("a"))
        target = plan[packs.key(BANK)]
        built = layer.build(target, self.romfs / BANK)
        b = bnk.read(built)
        crack, catch = b.find("Bat Crack Hard_01")[0], b.find("Catch_v3_01")[0]
        self.assertEqual((crack.codec, crack.channels, crack.samples), (bnk.PCM, 2, 48000))
        self.assertEqual(bnk.pcm_of(b, catch), struct.pack("<h", 9) * 10)
        old = bnk.read(self.bank)
        self.assertEqual(bnk.pcm_of(b, b.waves[0]), bnk.pcm_of(old, old.waves[0]))

    def test_later_mod_wins_per_sound(self):
        self.sound_mod("a", {"Catch_v3_01.wav": tone(10, 1, 1), "Bat1_v3_07.wav": tone(10, 1, 2)})
        self.sound_mod("b", {"CATCH_V3_01.WAV": tone(10, 1, 3)})
        plan = layer.targets(self.wanted("a", "b"))
        target = plan[packs.key(BANK)]
        b = bnk.read(layer.build(target, self.romfs / BANK))
        self.assertEqual(bnk.pcm_of(b, b.find("Catch_v3_01")[0]), struct.pack("<h", 3) * 10)
        self.assertEqual(bnk.pcm_of(b, b.find("Bat1_v3_07")[0]), struct.pack("<h", 2) * 10)
        self.assertTrue(target.merged)
        self.assertEqual(layer.wins(plan), {"b": {"a": 1}})
        self.assertEqual(layer.sound_contest(target, "a"), ([], ["b"]))
        self.assertEqual(layer.sound_changes(self.settings, target, "a"),
                         [{"name": "bat1_v3_07", "note": "this mod's sound"},
                          {"name": "catch_v3_01", "note": "replaced by a later mod"}])

    def test_check_sound_plan_refuses(self):
        long_head = fx.wav(bytes(2 * 8000 * 61), 1, 8000, 16)   # 61 s: refused from its header (M1)
        cases = [({"Nope.wav": tone(10)}, "no sound called nope"),
                 ({"Shower.wav": tone(10)}, "repeats in the game"),
                 ({"Catch_v3_01.wav": long_head}, "60 seconds"),
                 ({"Catch_v3_01.wav": b"not a wav"}, "WAV")]
        for n, (sounds, words) in enumerate(cases):
            self.sound_mod(f"m{n}", sounds, name=f"Mod {n}")
            before = self.snapshot()
            with self.assertRaises(layer.LayerError) as err:
                layer.check_sound_plan(self.settings, self.wanted(f"m{n}"))
            self.assertIn(words.lower(), str(err.exception).lower())
            self.assertIn(f"Mod {n}", str(err.exception))
            why = launcher.files_block({f"m{n}"}, self.all_mods(), self.settings)
            self.assertIn(f"Mod {n}", why)
            with self.assertRaises(layer.LayerError),                     mock.patch.object(layer, "_sound_pcm", side_effect=AssertionError("a sound was read")):
                layer.sync(self.settings, self.wanted(f"m{n}"), lambda line: None)
            self.assertEqual(self.snapshot(), before)

    def test_input_hash_follows_the_wav(self):
        folder = self.sound_mod("a", {"Catch_v3_01.wav": tone(10)})
        target = layer.targets(self.wanted("a"))[packs.key(BANK)]
        first = layer.input_hash(target)
        (folder / "sounds" / BANK / "Catch_v3_01.wav").write_bytes(tone(11))
        packs.forget_hashes()
        self.assertNotEqual(layer.input_hash(layer.targets(self.wanted("a"))[packs.key(BANK)]), first)

    def test_sync_writes_bank_and_restores(self):
        self.sound_mod("a", {"Bat Crack Hard_01.wav": tone(4800, 2, 5)}, name="Aluminum")
        layer.sync(self.settings, self.wanted("a"), lambda line: None)
        b = bnk.read((self.romfs / BANK).read_bytes())
        self.assertEqual(b.find("Bat Crack Hard_01")[0].codec, bnk.PCM)
        self.assertEqual(layer.mod_state(self.settings, self.mod("a"), self.wanted("a")), "on")
        self.assertFalse(layer.needs_sync(self.settings, self.wanted("a")))
        backup = self.backups() / "romfs" / BANK
        self.assertEqual(backup.read_bytes(), self.bank)
        layer.sync(self.settings, [], lambda line: None)
        self.assertEqual((self.romfs / BANK).read_bytes(), self.bank)
        self.assertEqual(layer._read_layer(self.settings), {})
        self.assertFalse(layer._layer_folder(self.settings).exists())

    def test_show_changes_row(self):
        from app import server
        self.sound_mod("a", {"Catch_v3_01.wav": tone(10)}, name="Catches")
        web = Path(self._tmp.name) / "web"
        web.mkdir(exist_ok=True)
        app = server.App(self.settings, self.settings.state / "settings.json", web=web)
        files = app.mod_changes({"id": ["a"]})["files"]
        self.assertEqual(files, [{"path": BANK, "kind": "layout", "merged": False, "wins_over": [], "loses_to": [],
                                  "changes": [{"name": "catch_v3_01", "note": "this mod's sound"}]}])

    def test_missing_bank_is_missing(self):
        self.pack("x", {"NSW/AUDIO/NOPE.BNK/a.wav": tone(5)}, {"name": "x"}, sub="sounds")
        self.assertEqual(layer.missing_files(self.settings, self.mod("x")), ["NSW/AUDIO/NOPE.BNK"])

    def test_manifest_names_sounds_folder(self):
        path = self.pack("n", {f"{BANK}/Catch_v3_01.wav": tone(5)}, {"name": "n", "sounds": "my sounds"},
                         sub="my sounds")
        self.assertEqual(self.mod("n").sounds, path / "my sounds")
        self.assertEqual(json.loads((path / "mod.json").read_text())["sounds"], "my sounds")

    def test_sound_that_repeats_whole_is_refused(self):
        self.sound_mod("a", {"Loop_Amb.wav": tone(480)}, name="Loops")
        with self.assertRaisesRegex(layer.LayerError, "Loops: .*repeats in the game"):
            layer.check_sound_plan(self.settings, self.wanted("a"))

    def test_bank_past_the_cap_refused_before_any_write(self):
        self.sound_mod("a", {"Bat Crack Hard_01.wav": tone(48000, 2)}, name="Big")
        before = self.snapshot()
        with mock.patch.object(bnk, "MAX_BANK", len(self.bank) + 1000):
            with self.assertRaisesRegex(layer.LayerError, "more seconds of sound; Big adds 2.0 seconds"):
                layer.check_sound_plan(self.settings, self.wanted("a"))
            self.assertIn("Big adds", launcher.files_block({"a"}, self.all_mods(), self.settings))
            with self.assertRaises(layer.LayerError):
                layer.sync(self.settings, self.wanted("a"), lambda line: None)
        self.assertEqual(self.snapshot(), before)

    def test_each_bank_built_once_per_play(self):
        self.sound_mod("a", {"Catch_v3_01.wav": tone(10)})
        with mock.patch.object(bnk, "replace", wraps=bnk.replace) as built:
            self.assertIsNone(launcher.files_block({"a"}, self.all_mods(), self.settings))
            layer.sync(self.settings, self.wanted("a"), lambda line: None)
        self.assertEqual(built.call_count, 1)

    @unittest.skipUnless(HAS_NUMPY, "the sound worker needs numpy")
    def test_other_wav_formats_are_converted(self):
        import dataclasses
        from app import config
        self.settings = dataclasses.replace(self.settings, setup=None)
        s8 = fx.wav(bytes([200]) * 4410 * 2, 2, 44100, 8)          # 8-bit stereo 44.1 kHz for a mono sound
        self.sound_mod("a", {"Catch_v3_01.wav": s8})
        layer.check_sound_plan(self.settings, self.wanted("a"))
        layer.sync(self.settings, self.wanted("a"), lambda line: None)
        w = bnk.read((self.romfs / BANK).read_bytes()).find("Catch_v3_01")[0]
        self.assertEqual((w.codec, w.channels, w.samples), (bnk.PCM, 1, 4800))
        self.assertTrue(list((self.settings.state / "cache" / "sounds" / "bank").glob("*.wav")))
        self.assertIsNotNone(config)

    def test_index_and_name_of_one_sound_are_one_contest(self):
        # M4: "#3" and "Catch_v3_01" are the same waveform: the later mod wins it, SHOW CHANGES says so
        self.sound_mod("a", {"#3.wav": tone(10, 1, 1)})
        self.sound_mod("b", {"Catch_v3_01.wav": tone(10, 1, 2)})
        plan = layer.targets(self.wanted("a", "b"))
        layer.resolve_sounds(self.settings, plan)
        target = plan[packs.key(BANK)]
        self.assertEqual(layer.wins(plan), {"b": {"a": 1}})
        self.assertEqual(layer.sound_changes(self.settings, target, "a"),
                         [{"name": "#3", "note": "replaced by a later mod"}])
        self.assertEqual(layer.sound_contest(target, "a"), ([], ["b"]))

    def test_whole_file_mod_named_when_its_copy_is_why(self):
        # M5: "#5" is counted on the game's bank; a whole-file mod's copy lacks it: that mod is named
        self.pack("w", {BANK: fx.bnk_file([fx.bnk_wave("Only.wav", 0, 1, 10)])}, {"name": "Whole Bank"})
        self.sound_mod("s", {"#4.wav": tone(10)}, name="Sounds")
        with self.assertRaisesRegex(layer.LayerError, "Whole Bank's copy of"):
            layer.check_sound_plan(self.settings, self.wanted("w", "s"))

    def test_whole_file_row_says_sounds_go_on_top(self):
        # M7: a later whole bank doesn't win over an earlier mod's sound: the whole-file row says so
        self.sound_mod("s", {"Catch_v3_01.wav": tone(10)}, name="Catches")
        self.pack("w", {BANK: self.bank}, {"name": "Whole Bank"})
        plan = layer.targets(self.wanted("s", "w"))
        target = plan[packs.key(BANK)]
        self.assertEqual(layer.sound_changes(self.settings, target, "w"),
                         [{"name": "the whole file", "note": "this mod's own copy; the sounds of s go on top"}])

    def test_show_changes_counts_by_waveform(self):
        from app import server
        self.sound_mod("a", {"#3.wav": tone(10)}, name="By Number")
        self.sound_mod("b", {"Catch_v3_01.wav": tone(10)}, name="By Name")
        web = Path(self._tmp.name) / "web"
        web.mkdir(exist_ok=True)
        app = server.App(self.settings, self.settings.state / "settings.json", web=web)
        with mock.patch.object(app, "_selected_or_none", return_value={"a", "b"}):
            files = app.mod_changes({"id": ["a"]})["files"]
        self.assertEqual(files[0]["loses_to"] + files[0]["wins_over"], ["By Name"])   # one contest, either way
        lost = files[0]["loses_to"] == ["By Name"]
        self.assertEqual(files[0]["changes"], [{"name": "#3", "note": "replaced by a later mod" if lost
                                                else "this mod's sound"}])

    def test_cap_message_names_every_mod_and_the_room_left(self):
        self.sound_mod("a", {"Bat Crack Hard_01.wav": tone(48000, 2)}, name="Bat Pack")
        self.sound_mod("b", {"Catch_v3_01.wav": tone(48000 * 2)}, name="Ping")
        limit = len(self.bank) + 48000 * 2 * 3                           # room for about 3 s of mono sound
        with mock.patch.object(bnk, "MAX_BANK", limit):
            with self.assertRaises(layer.LayerError) as err:
                layer.check_sound_plan(self.settings, self.wanted("a", "b"))
        text = str(err.exception)
        self.assertIn("Bat Pack and Ping", text)
        self.assertIn("can hold about 3.0 more seconds of sound", text)
        self.assertRegex(text, r"Bat Pack and Ping add \d+(\.\d)? seconds")

    def test_worker_change_rebuilds_and_cache_keeps_only_what_is_used(self):
        folder = self.sound_mod("a", {"Catch_v3_01.wav": tone(10)})
        target = layer.targets(self.wanted("a"))[packs.key(BANK)]
        first = layer.input_hash(target)
        with mock.patch.object(layer, "SOUND_WORKER", (Path(layer.__file__).with_name("texworker.py"),)):
            self.assertNotEqual(layer.input_hash(target), first)
        cache = self.settings.state / "cache" / "sounds" / layer.SOUND_CONVERTED
        cache.mkdir(parents=True)
        (cache / "old0000000000000000000000.wav").write_bytes(b"x")
        layer.sync(self.settings, self.wanted("a"), lambda line: None)
        self.assertEqual(list(cache.glob("*.wav")), [])
        self.assertTrue(folder.exists())

    def test_play_reuses_the_converted_wav(self):
        from app import sounds
        self.sound_mod("a", {"Catch_v3_01.wav": fx.wav(bytes([128]) * 4410, 1, 44100, 8)})
        runs = []

        def fake_worker(settings, job):
            runs.append(job)
            Path(job["out"]).write_bytes(tone(4800))
            return {"ok": True}
        with mock.patch.object(sounds, "_run_worker", side_effect=fake_worker):
            target = layer.targets(self.wanted("a"))[packs.key(BANK)]
            layer.build(target, self.romfs / BANK, self.settings)
            target = layer.targets(self.wanted("a"))[packs.key(BANK)]
            layer.build(target, self.romfs / BANK, self.settings)
            layer.sync(self.settings, self.wanted("a"), lambda line: None)
        self.assertEqual(len(runs), 1)
        cache = self.settings.state / "cache" / "sounds" / layer.SOUND_CONVERTED
        self.assertEqual(len(list(cache.glob("*.wav"))), 1)              # the one in use is kept