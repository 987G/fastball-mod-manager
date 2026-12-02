"""The layer's manager-owned game file: the Start-up Switches as BOOT/CONFIG_MAIN_USER.TXT."""
import dataclasses
import json
import unittest

from app import applier, codemods, layer, packs
from tests.fixtures import PackFixture

REL = "BOOT/CONFIG_MAIN_USER.TXT"


class StartupLayerTests(PackFixture):
    def setUp(self):
        super().setUp()
        self.settings = dataclasses.replace(self.settings, developer_tools=True)   # SETTINGS' Developer tools on

    def sync(self, mods_in_order=()):
        lines = []
        layer.sync(self.settings, list(mods_in_order), lines.append)
        packs.forget_hashes()
        return lines

    def record(self) -> dict:
        path = self.game / "mod-backups" / "_layer" / "layer.json"
        return json.loads(path.read_text(encoding="utf-8"))["files"] if path.is_file() else {}

    def test_startup_file_created_and_removed(self):
        self.assertFalse(layer.needs_sync(self.settings, []))
        codemods.set_startup(self.settings, "NoTips", True)
        self.assertTrue(layer.needs_sync(self.settings, []))
        self.assertTrue(layer.own_pending(self.settings))
        self.sync()
        game_file = self.romfs / REL
        self.assertEqual(game_file.read_text(encoding="utf-8"), codemods.startup_text(["NoTips"]))
        entry = self.record()[packs.key(REL)]
        self.assertEqual((entry["original"], entry["from"]), (layer.ABSENT, [layer.OWN]))
        self.assertFalse((self.game / "mod-backups" / "_layer" / "romfs" / REL).exists())
        self.assertFalse(layer.needs_sync(self.settings, []))
        self.assertFalse(layer.own_pending(self.settings))
        self.assertNotIn(layer.OWN, layer.recorded_mods(self.settings))
        index = self.tsv.read_bytes()
        codemods.set_startup(self.settings, "FastLoad", True)
        self.sync()
        self.assertIn("FastLoad", game_file.read_text(encoding="utf-8"))
        codemods.set_startup(self.settings, "NoTips", False)
        codemods.set_startup(self.settings, "FastLoad", False)
        self.assertTrue(layer.own_pending(self.settings))
        self.sync()
        self.assertFalse(game_file.exists())
        self.assertFalse((self.game / "mod-backups" / "_layer").exists())
        self.assertEqual(self.tsv.read_bytes(), index)   # no index line for a file the game never had

    def test_existing_user_file_backed_up_and_restored(self):
        game_file = self.romfs / REL
        game_file.parent.mkdir(parents=True)
        game_file.write_bytes(b"FastPlay\n")
        codemods.set_startup(self.settings, "NoTips", True)
        self.sync()
        self.assertEqual(game_file.read_text(encoding="utf-8"), codemods.startup_text(["NoTips"]))
        self.assertEqual((self.game / "mod-backups" / "_layer" / "romfs" / REL).read_bytes(), b"FastPlay\n")
        codemods.set_startup(self.settings, "NoTips", False)
        self.sync()
        self.assertEqual(game_file.read_bytes(), b"FastPlay\n")

    def test_restore_all_removes_created_file(self):
        codemods.set_startup(self.settings, "NoCrowd", True)
        self.sync()
        layer.restore_all(self.settings, lambda line: None)
        self.assertFalse((self.romfs / REL).exists())
        self.assertFalse((self.game / "mod-backups" / "_layer").exists())

    def test_changed_created_file_refuses(self):
        codemods.set_startup(self.settings, "NoCrowd", True)
        self.sync()
        (self.romfs / REL).write_bytes(b"edited by hand\n")
        packs.forget_hashes()
        codemods.set_startup(self.settings, "NoCrowd", False)
        with self.assertRaises(layer.LayerError):
            self.sync()
        self.assertEqual((self.romfs / REL).read_bytes(), b"edited by hand\n")
        with self.assertRaises(layer.LayerError):
            layer.restore_all(self.settings, lambda line: None)
        self.assertEqual((self.romfs / REL).read_bytes(), b"edited by hand\n")

    def test_together_with_a_game_file_mod(self):
        self.pack("roster", {"FRONTEND/STATS/TEAMS.BIN": b"modded teams"})
        codemods.set_startup(self.settings, "NoTips", True)
        self.sync([self.mod("roster")])
        self.assertEqual((self.romfs / "FRONTEND/STATS/TEAMS.BIN").read_bytes(), b"modded teams")
        self.assertTrue((self.romfs / REL).is_file())
        codemods.set_startup(self.settings, "NoTips", False)
        self.sync([self.mod("roster")])
        self.assertFalse((self.romfs / REL).exists())
        self.assertEqual((self.romfs / "FRONTEND/STATS/TEAMS.BIN").read_bytes(), b"modded teams")

    def test_play_steps_write_it(self):
        codemods.set_startup(self.settings, "NoTips", True)
        steps = applier.plan(set(), self.all_mods(), self.settings)
        self.assertEqual(steps, [applier.SYNC])
        applier.apply(steps, self.all_mods(), self.settings, lambda line: None, selected=set())
        self.assertTrue((self.romfs / REL).is_file())


if __name__ == "__main__":
    unittest.main()
