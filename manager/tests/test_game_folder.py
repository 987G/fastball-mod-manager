"""The manager finds the game Fastball installed, and says plainly when the Game folder holds none."""
import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tests
from tests import make_game
from app import config, launcher, server

PROBLEM = ("There is no game in the Game folder ({}). In SETTINGS, set Game folder to the folder "
           "Fastball installed the game into (the one with mlb.exe).")
MOD = {"id": "alpha", "name": "Alpha", "description": "d", "version": "1",
       "files": {"cwd": "{mod}", "install": ["x"], "uninstall": ["x"], "status": ["x"],
                 "installed_when": "yes"}}


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.drive_game = self.root / "Games" / "MLB The Show 26"
        # never scan the real drives: the drive list is one temp folder (or none)
        self.drives = mock.patch("app.config.drive_candidates", return_value=[])
        self.drives.start()
        self.addCleanup(self.drives.stop)
        self.wrong = self.root / "wrong"
        self.setup = self.root / "setup"
        self.setup.mkdir()
        self.settings_path = self.root / "state" / "settings.json"
        self.settings = dataclasses.replace(
            config.Settings(), game=self.wrong, setup=self.setup, mods=self.root / "mods",
            state=self.root / "state", build_out=self.root / "build", build_wt=None)

    def log(self) -> str:
        path = self.root / "state" / "logs" / "manager.log"
        return path.read_text(encoding="utf-8") if path.exists() else ""


class IsGameFolderTests(Base):
    def test_needs_both_exe_and_romfs(self):
        exe_only, romfs_only = self.root / "a", self.root / "b"
        exe_only.mkdir()
        (exe_only / "mlb.exe").write_bytes(b"MZ")
        (romfs_only / "game" / "romfs").mkdir(parents=True)
        both = make_game(self.root / "c")
        self.assertFalse(config.is_game_folder(exe_only))
        self.assertFalse(config.is_game_folder(romfs_only))
        self.assertTrue(config.is_game_folder(both))
        self.assertFalse(config.is_game_folder(self.root / "missing"))

    def test_exe_must_be_a_file_and_romfs_a_folder(self):
        path = self.root / "d"
        (path / "mlb.exe").mkdir(parents=True)
        (path / "game").mkdir()
        (path / "game" / "romfs").write_bytes(b"")
        self.assertFalse(config.is_game_folder(path))

    def test_never_raises(self):
        with mock.patch.object(Path, "is_file", side_effect=OSError("denied")):
            self.assertFalse(config.is_game_folder(self.root))


class FindGameTests(Base):
    def test_order_launcher_json_then_mlbts_then_drives(self):
        by_json = make_game(self.root / "json")
        mlbts = make_game(self.setup / "MLBTS")
        on_drive = make_game(self.drive_game)
        (self.setup / "launcher.json").write_text(json.dumps({"dest": str(by_json), "x": 1}), encoding="utf-8")
        with mock.patch("app.config.drive_candidates", return_value=[on_drive]):
            self.assertEqual(config.find_game(self.settings), by_json)
            (self.setup / "launcher.json").unlink()
            self.assertEqual(config.find_game(self.settings), mlbts)
            (mlbts / "mlb.exe").unlink()
            self.assertEqual(config.find_game(self.settings), on_drive)

    def test_bad_launcher_json_is_skipped(self):
        mlbts = make_game(self.setup / "MLBTS")
        for text in ("not json", "[1, 2]", '{"dest": 5}', '{"dest": ""}', "{}",
                     json.dumps({"dest": str(self.root / "nowhere")})):
            (self.setup / "launcher.json").write_text(text, encoding="utf-8")
            self.assertEqual(config.find_game(self.settings), mlbts, text)

    def test_unreadable_launcher_json_is_skipped(self):
        mlbts = make_game(self.setup / "MLBTS")
        (self.setup / "launcher.json").mkdir()  # reading a folder raises OSError
        self.assertEqual(config.find_game(self.settings), mlbts)

    def test_setup_none_skips_setup_sources(self):
        make_game(self.setup / "MLBTS")
        self.assertIsNone(config.find_game(dataclasses.replace(self.settings, setup=None)))

    def test_nothing_found_is_none(self):
        self.assertIsNone(config.find_game(self.settings))


class FixedDrivesTests(unittest.TestCase):
    def test_keeps_the_fixed_drives(self):
        kinds = {"C": 3, "D": 5, "E": 3}  # 3 = fixed, 5 = optical
        with mock.patch("ctypes.windll", create=True) as windll:
            windll.kernel32.GetDriveTypeW.side_effect = lambda root: kinds.get(root[0], 1)
            self.assertEqual(tests.REAL_FIXED_DRIVES(), ["C", "E"])

    def test_falls_back_to_c(self):
        with mock.patch("ctypes.windll", create=True) as windll:
            windll.kernel32.GetDriveTypeW.side_effect = OSError("no")
            self.assertEqual(tests.REAL_FIXED_DRIVES(), ["C"])
            windll.kernel32.GetDriveTypeW.side_effect = RuntimeError("odd")
            self.assertEqual(tests.REAL_FIXED_DRIVES(), ["C"])

    def test_candidates_are_games_folders(self):
        with mock.patch("app.config.fixed_drives", return_value=["F"]):
            self.assertEqual(config.drive_candidates(), [Path(r"F:\Games\MLB The Show 26")])


class WithFoundGameTests(Base):
    def test_a_real_game_is_never_replaced(self):
        mine = make_game(self.root / "mine")
        make_game(self.setup / "MLBTS")
        settings = dataclasses.replace(self.settings, game=mine)
        self.assertIs(config.with_found_game(settings, self.settings_path), settings)
        self.assertFalse(self.settings_path.exists())
        self.assertEqual(self.log(), "")

    def test_a_wrong_game_is_replaced_saved_and_logged(self):
        found = make_game(self.setup / "MLBTS")
        new = config.with_found_game(self.settings, self.settings_path)
        self.assertEqual(new.game, found)
        self.assertEqual(json.loads(self.settings_path.read_text(encoding="utf-8"))["game"], str(found))
        self.assertEqual(self.log().count(f"Game folder: found the game Fastball installed at {found}"), 1)

    def test_nothing_found_leaves_settings_alone(self):
        self.assertIs(config.with_found_game(self.settings, self.settings_path), self.settings)
        self.assertFalse(self.settings_path.exists())

    def test_a_missing_drive_keeps_the_setting(self):
        make_game(self.setup / "MLBTS")
        settings = dataclasses.replace(self.settings, game=Path(r"F:\Games\MLB The Show 26"))
        # Only F: answers as missing, so nothing here touches the real F: drive. The temp MLBTS
        # game is still found, so the setting stays only because its drive is missing.
        real_game, real_exists = config.is_game_folder, Path.exists

        def is_game(path):
            return False if str(path).upper().startswith("F:") else real_game(path)

        def exists(path):
            return False if str(path).upper().startswith("F:") else real_exists(path)

        with mock.patch("app.config.is_game_folder", side_effect=is_game):
            with mock.patch.object(Path, "exists", exists):
                self.assertIsNotNone(config.find_game(settings))   # a game to switch to is there
                self.assertIs(config.with_found_game(settings, self.settings_path), settings)
        self.assertFalse(self.settings_path.exists())


class AppTests(Base):
    def setUp(self):
        super().setUp()
        mod = self.root / "mods" / "alpha"
        mod.mkdir(parents=True)
        (mod / "mod.json").write_text(json.dumps(MOD), encoding="utf-8")
        for target, value in (("app.builder.state", {}), ("app.procs.running_games", []),
                              ("app.applier.is_installed", True)):
            patch = mock.patch(target, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)
        refresh = mock.patch.object(server.App, "refresh_in_background")  # no thread outlives a test
        refresh.start()
        self.addCleanup(refresh.stop)

    def app(self, settings=None) -> server.App:
        return server.App(settings or self.settings, self.settings_path)

    def test_state_says_it_plainly_and_blocks_play(self):
        state = self.app().state(refresh=False)
        sentence = PROBLEM.format(self.wrong)
        self.assertEqual(state["game_problem"], sentence)
        self.assertEqual(state["play_block"], config.NO_GAME_PLAY)

    def test_state_has_no_problem_with_a_game(self):
        game = make_game(self.root / "game-ok")
        state = self.app(dataclasses.replace(self.settings, game=game)).state(refresh=False)
        self.assertIsNone(state["game_problem"])
        self.assertIsNone(state["play_block"])

    def test_refresh_skips_status_scripts(self):
        app = self.app()
        with mock.patch("app.applier.is_installed", side_effect=AssertionError("ran")) as run:
            app.refresh_installed()
            state = app.state(refresh=False)
        run.assert_not_called()
        mod = state["mods"][0]
        self.assertIsNone(mod["installed"])
        self.assertIsNone(mod["status_error"])

    def test_play_is_refused_with_the_sentence(self):
        app = self.app()
        status, body = app.play()
        self.assertEqual(status, 409)
        self.assertEqual(body["error"], config.NO_GAME_PLAY)
        self.assertEqual(app.session.snapshot()["status"], "idle")

    def test_launcher_start_refuses(self):
        session = launcher.Session()
        self.assertIsNone(launcher.start(set(), self.settings, session))
        self.assertEqual((session.status, session.message), ("idle", ""))  # nothing left to stick

    def test_app_start_switches_to_the_found_game(self):
        found = make_game(self.setup / "MLBTS")
        app = self.app()
        self.assertEqual(app.settings.game, found)
        self.assertEqual(json.loads(self.settings_path.read_text(encoding="utf-8"))["game"], str(found))

    def test_saving_a_changed_game_checks_the_mods_again(self):
        app = self.app()
        good = make_game(self.root / "good")
        refresh = server.App.refresh_in_background
        app.update_settings({"packages_port": 10011})
        refresh.assert_not_called()
        app.update_settings({"game": str(good)})
        refresh.assert_called_once()

    def test_one_save_looks_for_the_game_once(self):
        app = self.app()
        with mock.patch("app.config.find_game", return_value=None) as find:
            app.update_settings({"packages_port": 10011})
        find.assert_called_once()

    def test_download_and_remove_are_refused_without_a_game(self):
        app = self.app()
        for call, body in ((app.get_mods, {"ids": []}), (app.remove_mod, {"id": "alpha"})):
            with self.subTest(call.__name__),                     mock.patch("app.applier.is_installed", side_effect=AssertionError("ran")):
                status, answer = call(body)
                self.assertEqual((status, answer), (409, {"error": config.NO_GAME_PLAY}))
                self.assertEqual(app.session.snapshot()["status"], "idle")

    def test_update_settings_with_a_new_setup_fills_in_game(self):
        app = self.app()
        self.assertEqual(app.settings.game, self.wrong)
        other = self.root / "other-setup"
        found = make_game(other / "MLBTS")
        status, body = app.update_settings({"setup": str(other)})
        self.assertEqual(status, 200)
        self.assertEqual(app.settings.game, found)
        self.assertEqual(body["game"], str(found))
        self.assertIsNone(app.state(refresh=False)["game_problem"])


if __name__ == "__main__":
    unittest.main()
