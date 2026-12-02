"""HOME's game card (app/gamecard.py)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import config, gamecard, layer, mods
from tests import make_game


class GameCardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.game = make_game(root / "game")
        self.settings = config.Settings(game=self.game, mods=root / "mods", state=root / "state",
                                        build_out=root / "build")
        (root / "mods" / "pack").mkdir(parents=True)
        (root / "mods" / "pack" / "mod.json").write_text(json.dumps({"name": "Big Pack"}), encoding="utf-8")
        self.all_mods = mods.load_all(self.settings)

    def test_card_reads_install_record_and_playtime(self):
        (self.game / "fastball-install.json").write_text(json.dumps({
            "format": 1, "release": "0.2.1+74d3f93",
            "steps": {"build": {"finished": "2026-11-24T18:36:45Z"}}}), encoding="utf-8")
        (self.game / "profile").mkdir()
        (self.game / "profile" / "playtime.txt").write_text("total_seconds 11395\n", encoding="utf-8")
        card = gamecard.card(self.settings, set(), self.all_mods, {})
        self.assertEqual(card["files"], "stock")
        self.assertEqual((card["fastball"], card["built"]), ("0.2.1+74d3f93", "2026-11-24"))
        self.assertEqual(card["play_seconds"], 11395)
        self.assertEqual(card["exe"], str(self.game / "mlb.exe"))
        self.assertFalse(card["combined"])
        self.assertEqual(card["profile"], str(self.game / "profile"))

    def test_card_without_files(self):
        card = gamecard.card(self.settings, set(), self.all_mods, {})
        self.assertEqual((card["fastball"], card["built"], card["play_seconds"]), (None, None, None))
        (self.game / "fastball-install.json").write_text("[1, 2]", encoding="utf-8")
        (self.game / "profile").mkdir()
        (self.game / "profile" / "playtime.txt").write_text("garbage", encoding="utf-8")
        card = gamecard.card(self.settings, set(), self.all_mods, {})
        self.assertEqual((card["fastball"], card["play_seconds"]), (None, None))

    def test_no_game(self):
        settings = config.Settings(game=self.game.parent / "nothing", mods=self.settings.mods,
                                   state=self.settings.state)
        self.assertEqual(gamecard.card(settings, set(), self.all_mods, {})["files"], "none")

    def test_modded_from_layer_record(self):
        with mock.patch.object(layer, "recorded_mods", return_value={"pack"}):
            card = gamecard.card(self.settings, set(), self.all_mods, {})
        self.assertEqual((card["files"], card["modded"]), ("modded", ["Big Pack"]))

    def test_modded_from_script_status(self):
        card = gamecard.card(self.settings, set(), self.all_mods, {"pack": True, "other": None})
        self.assertEqual(card["modded"], ["Big Pack"])

    def test_combined_exe(self):
        settings = config.Settings(game=self.game, mods=self.settings.mods, state=self.settings.state,
                                   build_out=self.settings.build_out, always_combined_exe=True)
        card = gamecard.card(settings, set(), self.all_mods, {})
        self.assertTrue(card["combined"])
        self.assertEqual(card["exe"], str(self.settings.build_out / "mlb.exe"))


class StateTests(unittest.TestCase):
    def test_state_carries_the_card(self):
        from app import server
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = config.Settings(game=make_game(root / "game"), mods=root / "mods", state=root / "state",
                                       build_out=root / "build")
            with mock.patch("app.procs.running_games", return_value=[]):
                app = server.App(settings, root / "state" / "settings.json")
                card = app.state(False)["game_card"]
        self.assertEqual((card["files"], card["exe"]), ("stock", str(root / "game" / "mlb.exe")))


if __name__ == "__main__":
    unittest.main()
