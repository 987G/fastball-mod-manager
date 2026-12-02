import dataclasses
import json
import tempfile
import unittest
from pathlib import Path

from app import config, library, mods


def _mod(id_: str, order: int = 0) -> mods.Mod:
    return mods.Mod(id=id_, name=id_, description="", folder=Path(id_), art="", files=None,
                    runtime=None, server=None, profile=None, order=order)


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.settings = dataclasses.replace(config.Settings(), mods=self.tmp / "mods", state=self.tmp / "state")
        self.mods = [_mod("a", 1), _mod("b", 2), _mod("c", 3)]

    def tearDown(self):
        self._tmp.cleanup()

    def ids(self, all_mods=None):
        return [m.id for m in library.ordered(all_mods or self.mods, self.settings)]

    def saved(self):
        return json.loads((self.settings.state / library.LIBRARY).read_text(encoding="utf-8"))["order"]

    def test_default_is_author_order(self):
        self.assertEqual(self.ids(), ["a", "b", "c"])

    def test_move_down_then_saved(self):
        self.assertEqual(library.move(self.mods, self.settings, "a", "down"), ["b", "a", "c"])
        self.assertEqual(self.saved(), ["b", "a", "c"])
        self.assertEqual(self.ids(), ["b", "a", "c"])
        self.assertEqual(library.move(self.mods, self.settings, "a", "top"), ["a", "b", "c"])
        self.assertEqual(library.move(self.mods, self.settings, "a", "bottom"), ["b", "c", "a"])
        self.assertEqual(library.move(self.mods, self.settings, "a", "up"), ["b", "a", "c"])

    def test_new_mod_lands_by_author_order(self):
        library.move([self.mods[0], self.mods[2]], self.settings, "c", "bottom")
        self.assertEqual(self.saved(), ["a", "c"])
        self.assertEqual(self.ids(), ["a", "b", "c"])

    def test_removed_mod_dropped_from_order(self):
        library.move(self.mods, self.settings, "a", "bottom")
        self.assertEqual(self.ids([self.mods[0], self.mods[2]]), ["c", "a"])

    def test_broken_file_falls_back(self):
        self.settings.state.mkdir(parents=True)
        (self.settings.state / library.LIBRARY).write_text("{nope", encoding="utf-8")
        self.assertEqual(self.ids(), ["a", "b", "c"])

    def test_place_appends_in_given_order(self):
        library.place(self.mods, self.settings, ["b", "a"])
        self.assertEqual(self.saved(), ["c", "b", "a"])

    def test_unknown_move_raises(self):
        with self.assertRaises(ValueError):
            library.move(self.mods, self.settings, "zzz", "up")
        with self.assertRaises(ValueError):
            library.move(self.mods, self.settings, "a", "sideways")


if __name__ == "__main__":
    unittest.main()
