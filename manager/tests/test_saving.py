"""Saving to (app/saving.py): edits go into an automatic "My ..." mod per kind (MTSM's workspace idea) or into one
mod the player picked."""
import dataclasses
import json
import tempfile
import unittest
from pathlib import Path

from app import config, mods, saving


class SavingTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.settings = dataclasses.replace(config.Settings(), game=root / "game", mods=root / "mods",
                                            state=root / "state")
        self.settings.mods.mkdir()

    def mod(self, folder, manifest):
        path = self.settings.mods / folder
        path.mkdir()
        (path / "mod.json").write_text(json.dumps(manifest), encoding="utf-8")
        return path

    def all_mods(self):
        return mods.load_all(self.settings)

    def test_auto_creates_one_mod_per_kind_and_reuses_it(self):
        t = saving.target(self.settings, "uniforms", self.all_mods())
        self.assertTrue(t.created)
        self.assertEqual(t.folder, self.settings.mods / "My Uniforms")
        self.assertEqual(json.loads((t.folder / "mod.json").read_text(encoding="utf-8")),
                         {"name": "My Uniforms", "author": "", "version": "1", "workspace": "Uniforms"})
        self.assertEqual(t.textures, t.folder / "textures")
        self.assertEqual(t.romfs, t.folder / "romfs")
        again = saving.target(self.settings, "uniforms", self.all_mods())
        self.assertFalse(again.created)
        self.assertEqual(again.mod_id, t.mod_id)
        menus = saving.target(self.settings, "menus", self.all_mods())
        self.assertEqual(menus.name, "My Menus")

    def test_workspace_values_are_mtsms(self):
        self.assertEqual(saving.WORKSPACES, {"uniforms": "Uniforms", "stadiums": "Stadiums", "menus": "Menus",
                                             "bats": "Bats & Gear", "files": "Other", "sounds": "Sounds",
                                             "models": "Other"})
        bats = saving.target(self.settings, "bats", self.all_mods())
        manifest = json.loads((bats.folder / "mod.json").read_text(encoding="utf-8"))
        self.assertEqual((manifest["name"], manifest["workspace"]), ("My Bats", "Bats & Gear"))
        self.mod("Signs", {"name": "Signs", "workspace": "stadiums"})       # any case
        self.assertEqual(saving.target(self.settings, "stadiums", self.all_mods()).mod_id, "Signs")
        self.mod("Odds", {"name": "Odds", "workspace": "OTHER"})
        self.assertEqual(saving.target(self.settings, "files", self.all_mods()).mod_id, "Odds")

    def test_workspace_mod_from_mtsm_is_found(self):
        self.mod("Pinstripes", {"name": "Pinstripes", "workspace": "Uniforms"})
        t = saving.target(self.settings, "uniforms", self.all_mods())
        self.assertFalse(t.created)
        self.assertEqual(t.mod_id, "Pinstripes")

    def test_taken_folder_name_gets_a_number(self):
        self.mod("My Uniforms", {"name": "Not mine", "files": {"install": ["x"]}})
        t = saving.target(self.settings, "uniforms", self.all_mods())
        self.assertEqual(t.folder.name, "My Uniforms (2)")

    def test_one_mod_choice(self):
        self.mod("Mine", {"name": "Mine"})
        saving.set_choice(self.settings, {"mode": "one", "mod": "Mine"}, self.all_mods())
        self.assertEqual(saving.choice(self.settings), {"mode": "one", "mod": "Mine"})
        t = saving.target(self.settings, "bats", self.all_mods())
        self.assertEqual((t.mod_id, t.created), ("Mine", False))
        saving.set_choice(self.settings, {"mode": "auto"}, self.all_mods())
        self.assertEqual(saving.choice(self.settings), {"mode": "auto", "mod": None})

    def test_picked_mod_gone_is_refused(self):
        self.mod("Mine", {"name": "Mine"})
        saving.set_choice(self.settings, {"mode": "one", "mod": "Mine"}, self.all_mods())
        (self.settings.mods / "Mine" / "mod.json").unlink()
        (self.settings.mods / "Mine").rmdir()
        with self.assertRaises(saving.SavingError):
            saving.target(self.settings, "bats", self.all_mods())
        with self.assertRaises(saving.SavingError):
            saving.set_choice(self.settings, {"mode": "one", "mod": "Nope"}, self.all_mods())
        with self.assertRaises(saving.SavingError):
            saving.set_choice(self.settings, {"mode": "sideways"}, self.all_mods())

    def test_release_mods_are_not_editable(self):
        self.mod("released", {"name": "Released"})
        self.mod("script", {"name": "Script", "files": {"install": ["x"]}})
        self.mod("own", {"name": "Own"})
        (self.settings.state).mkdir()
        (self.settings.state / "installed.json").write_text(json.dumps({"released": "0.1"}), encoding="utf-8")
        self.assertEqual([m.id for m in saving.editable(self.settings, self.all_mods())], ["own"])
        with self.assertRaises(saving.SavingError):
            saving.set_choice(self.settings, {"mode": "one", "mod": "released"}, self.all_mods())


if __name__ == "__main__":
    unittest.main()
