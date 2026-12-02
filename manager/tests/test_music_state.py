import json
import tempfile
import unittest
from pathlib import Path

from app import config
from app.music import state


def make(tmp):
    return config.Settings(state=Path(tmp) / "state")


def mod_with(tmp):
    data = Path(tmp) / "mod" / "data"
    data.mkdir(parents=True)
    (data / "overrides.json").write_text('{"1": "a"}', encoding="utf-8")
    (data / "created.json").write_text('{"2": "b"}', encoding="utf-8")
    (data / "walkupdb.json").write_text('{"db": 1}', encoding="utf-8")
    (data / "starts.json").write_text(json.dumps({
        "s1": {"seconds": 12, "method": "user", "confidence": 1},
        "s2": {"seconds": 30, "method": "auto", "confidence": 0.5}}), encoding="utf-8")
    return data.parent


class MusicStateTests(unittest.TestCase):
    def test_save_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = make(tmp)
            self.assertEqual(state.load(s, "picks", {"x": 1}), {"x": 1})
            state.save(s, "picks", {"a": [1, 2]})
            self.assertEqual(state.load(s, "picks", None), {"a": [1, 2]})
            self.assertEqual(state.folder(s), Path(tmp) / "state" / "music")

    def test_load_for_update(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            s = make(tmp)
            self.assertEqual(state.load_for_update(s, "starts", {}), {})          # no file: the default
            f = state.folder(s) / "starts.json"
            f.write_text('{"a": 1}', encoding="utf-8")
            self.assertEqual(state.load_for_update(s, "starts", {}), {"a": 1})
            real = Path.read_text

            def locked(self_, *a, **k):
                if self_.name == "starts.json":
                    raise PermissionError("locked")
                return real(self_, *a, **k)
            with mock.patch.object(Path, "read_text", locked):
                with self.assertRaises(state.Unreadable) as got:
                    state.load_for_update(s, "starts", {})
            self.assertEqual(got.exception.name, "starts")
            self.assertEqual(f.read_text(encoding="utf-8"), '{"a": 1}')        # left as it was
            for bad in ("{oops", "[1, 2]"):                                     # not JSON / not the right kind
                f.write_text(bad, encoding="utf-8")
                self.assertEqual(state.load_for_update(s, "starts", {}), {})
                self.assertFalse(f.exists())
                self.assertEqual((state.folder(s) / "starts.json.bad").read_text(encoding="utf-8"), bad)
            f.write_bytes(b"\xff\xfe{")                                          # not UTF-8 either
            self.assertEqual(state.load_for_update(s, "starts", {}), {})

    def test_one_start_lookup_yours_then_found_then_none(self):
        user, found = {"seconds": 9, "method": "user"}, {"seconds": 4, "method": "preview", "confidence": 1}
        self.assertEqual(state.start_entry({"sub/a.mp3": found}, "sub/a.mp3"), ("sub/a.mp3", found))
        self.assertEqual(state.start_entry({"sub\\a.mp3": found}, "sub/a.mp3"), ("sub\\a.mp3", found))
        self.assertEqual(state.start_entry({"a.mp3": found}, "sub/a.mp3"), ("a.mp3", found))   # old lists: bare name
        # yours wins whatever key it sits under
        self.assertEqual(state.start_entry({"sub/a.mp3": found, "a.mp3": user}, "sub/a.mp3"), ("a.mp3", user))
        for bad in ({"seconds": 3}, {"seconds": "x", "method": "user"}, {"seconds": -1, "method": "user"},
                    {"seconds": float("nan"), "method": "guess"}, 7):
            self.assertIsNone(state.start_entry({"a.mp3": bad}, "a.mp3"), bad)
        self.assertEqual(state.start_seconds({}, "a.mp3"), 0.0)
        self.assertEqual(state.start_seconds({"a.mp3": user}, "a.mp3"), 9.0)

    def test_migrate_moves_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, mod = make(tmp), mod_with(tmp)
            moved = state.migrate(s, mod)
            self.assertEqual(sorted(moved), ["created", "overrides", "starts", "walkupdb"])
            self.assertEqual(state.load(s, "overrides", None), {"1": "a"})
            self.assertEqual(state.load(s, "walkupdb", None), {"db": 1})
            self.assertEqual(list(state.load(s, "starts", None)), ["s1"])
            self.assertTrue((mod / "data" / "overrides.json").exists())
            self.assertEqual(state.migrate(s, mod), [])

    def test_migrate_keeps_existing_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, mod = make(tmp), mod_with(tmp)
            state.save(s, "overrides", {"mine": 1})
            moved = state.migrate(s, mod)
            self.assertNotIn("overrides", moved)
            self.assertEqual(state.load(s, "overrides", None), {"mine": 1})

    def test_migrate_copies_songs_and_keeps_originals(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, mod = make(tmp), mod_with(tmp)
            (mod / "songs" / "sub").mkdir(parents=True)
            (mod / "songs" / "a.mp3").write_bytes(b"A")
            (mod / "songs" / "sub" / "b.mp3").write_bytes(b"B")
            new = state.songs_folder(s)
            (new).mkdir(parents=True)
            (new / "a.mp3").write_bytes(b"mine")
            self.assertIn("songs", state.migrate(s, mod))
            self.assertEqual((new / "a.mp3").read_bytes(), b"mine")
            self.assertEqual((new / "sub" / "b.mp3").read_bytes(), b"B")
            self.assertTrue((mod / "songs" / "a.mp3").exists())

    def test_ensure_migrated_runs_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            s, mod = make(tmp), mod_with(tmp)
            self.assertEqual(len(state.ensure_migrated(s, mod)), 4)
            (state.folder(s) / "overrides.json").unlink()
            self.assertEqual(state.ensure_migrated(s, mod), [])
            self.assertFalse((state.folder(s) / "overrides.json").exists())


class UpdateKeepsSongsTests(unittest.TestCase):
    def test_a_mod_update_keeps_the_songs(self):
        """An update swaps the whole mod folder (releases._commit); the songs live in state, outside it."""
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            s = make(tmp)
            songs = state.songs_folder(s)
            songs.mkdir(parents=True)
            (songs / "keep.mp3").write_bytes(b"mp3")
            mods = Path(tmp) / "mods"
            (mods / "walkup-music").mkdir(parents=True)
            (mods / "walkup-music" / "mod.json").write_text("{}", encoding="utf-8")
            self.assertFalse(songs.is_relative_to(mods))
            shutil.rmtree(mods / "walkup-music")          # what the swap and a removal both end with
            self.assertEqual((songs / "keep.mp3").read_bytes(), b"mp3")


if __name__ == "__main__":
    unittest.main()
