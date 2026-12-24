"""Phase 3 settings: text size, animations, folders and help (open), and finding the Fastball setup folder."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import actions, config
from tests import REAL_SETUP_BASES, make_game


def make_setup(path: Path, version: str = "0.2.1+74d3f93", dest: Path | None = None) -> Path:
    for rel in ("recomp/gen.py", "tools/build.py", "python/python.exe"):
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text("x", encoding="utf-8")
    (path / "VERSION").write_text(version + "\n", encoding="utf-8")
    if dest is not None:
        (path / "launcher.json").write_text(json.dumps({"dest": str(dest)}), encoding="utf-8")
    return path


class LookSettingsTests(unittest.TestCase):
    def test_defaults(self):
        settings = config.Settings()
        self.assertEqual((settings.text_size, settings.animations, settings.plain_background), ("normal", True, False))

    def test_values_checked(self):
        self.assertEqual(config.check_value("text_size", "large"), "large")
        self.assertIs(config.check_value("animations", False), False)
        self.assertIs(config.check_value("plain_background", True), True)
        for key, bad in (("text_size", "huge"), ("text_size", 3), ("animations", "no"), ("plain_background", "yes")):
            with self.assertRaises(ValueError):
                config.check_value(key, bad)

    def test_saved_and_loaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            config.save(config.Settings(text_size="xlarge", animations=False, plain_background=True), path)
            loaded = config.load(path)
        self.assertEqual((loaded.text_size, loaded.animations, loaded.plain_background), ("xlarge", False, True))


class SetupFinderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.game = make_game(self.root / "Games" / "MLB The Show 26")
        self.settings_path = self.root / "state" / "settings.json"
        self.settings = config.Settings(game=self.game, state=self.root / "state")

    def bases(self, *paths):
        return mock.patch.object(config, "setup_bases", lambda settings: list(paths))

    def test_finds_the_one_that_installed_this_game(self):
        make_setup(self.root / "Downloads" / "MLBTS-Setup-0.3.0", "0.3.0+aaa")
        mine = make_setup(self.root / "Downloads" / "MLBTS-Setup-0.2.1", dest=self.game)
        with self.bases(self.root / "Downloads"):
            self.assertEqual(config.find_setup(self.settings), mine)

    def test_newest_version_otherwise(self):
        make_setup(self.root / "Downloads" / "MLBTS-Setup-0.2.0", "0.2.0+bbb")
        newer = make_setup(self.root / "Downloads" / "Fastball 0.2.1", "0.2.1+ccc")
        make_setup(self.root / "Downloads" / "unrelated-name")
        with self.bases(self.root / "Downloads"):
            self.assertEqual(config.find_setup(self.settings), newer)

    def test_none_found(self):
        (self.root / "Downloads" / "MLBTS-broken").mkdir(parents=True)
        with self.bases(self.root / "Downloads", self.root / "missing"):
            self.assertIsNone(config.find_setup(self.settings))

    def test_adopted_and_saved_once(self):
        found = make_setup(self.root / "MLBTS-Setup", dest=self.game)
        with self.bases(self.root):
            new = config.with_found_setup(self.settings, self.settings_path)
        self.assertEqual(new.setup, found)
        self.assertEqual(config.load(self.settings_path).setup, found)
        log = (self.root / "state" / "logs" / "manager.log").read_text(encoding="utf-8")
        self.assertIn("Setup folder", log)

    def test_a_working_setup_is_never_changed(self):
        mine = make_setup(self.root / "mine")
        make_setup(self.root / "MLBTS-Other", dest=self.game)
        settings = config.Settings(game=self.game, setup=mine, state=self.root / "state")
        with self.bases(self.root):
            self.assertIs(config.with_found_setup(settings, self.settings_path), settings)
        self.assertFalse(self.settings_path.exists())

    def test_a_fastball_with_another_layout_is_never_changed(self):
        mine = self.root / "mine"
        mine.mkdir()
        (mine / "Fastball.exe").write_text("MZ")
        (mine / "VERSION").write_text("0.9.0+1234567")
        make_setup(self.root / "MLBTS-Other", dest=self.game)
        settings = config.Settings(game=self.game, setup=mine, state=self.root / "state")
        with self.bases(self.root):
            self.assertIs(config.with_found_setup(settings, self.settings_path), settings)

    def test_a_setup_that_was_being_updated_is_never_swapped_for_another(self):
        """The PC restarted while Fastball's files were being swapped: python is missing, the rest is its own."""
        mine = make_setup(self.root / "mine")
        (mine / "python" / "python.exe").unlink()
        make_setup(self.root / "MLBTS-Other", dest=self.game)
        settings = config.Settings(game=self.game, setup=mine, state=self.root / "state")
        for mark in (mine / ".update" / "old-20261221-120000", self.root / "state" / config.UPDATE_ALL):
            with self.subTest(mark.name), self.bases(self.root):
                if mark.suffix:
                    mark.parent.mkdir(exist_ok=True)
                    mark.write_text("{}")
                else:
                    mark.mkdir(parents=True)
                self.assertIs(config.with_found_setup(settings, self.settings_path), settings)
                mark.unlink() if mark.suffix else mark.rmdir()
        self.assertFalse(self.settings_path.exists())
        with self.bases(self.root):
            self.assertNotEqual(config.with_found_setup(settings, self.settings_path).setup, mine)

    def test_the_game_folder_is_not_swapped_during_an_update_either(self):
        (self.game / "mlb.exe").unlink()   # the installer was stopped while it was making it again
        other = make_game(self.root / "Other")
        (self.root / "state").mkdir()
        with mock.patch.object(config, "drive_candidates", return_value=[other]):
            self.assertEqual(config.game_to_adopt(self.settings), other)
            (self.root / "state" / config.UPDATE_ALL).write_text("{}")
            self.assertIsNone(config.game_to_adopt(self.settings))

    def test_real_bases_look_in_the_usual_places(self):
        with mock.patch.object(config, "home_folders", return_value=[self.root / "home"]):
            bases = REAL_SETUP_BASES(self.settings)
        self.assertIn(self.root / "home", bases)
        self.assertIn(self.game.parent, bases)
        self.assertIn(config.MANAGER.parent, bases)


class OpenTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.settings = config.Settings(game=make_game(self.root / "game"), state=self.root / "state")

    def test_backups_folder(self):
        path = actions.folder_for("backups", self.settings, {}, self.root)
        self.assertEqual(path, self.root / "game" / "mod-backups")

    def test_help_and_report_pages(self):
        from app import server
        with mock.patch("app.procs.running_games", return_value=[]):
            app = server.App(self.settings, self.root / "state" / "settings.json")
        with mock.patch("os.startfile") as start:
            self.assertEqual(app.open({"what": "help"})["opened"],
                             f"https://github.com/{config.PROJECT_REPO}#readme")
            here = self.root / "guides"   # the copy beside the manager (a release's guides/, the dev tree's docs/public)
            here.mkdir()
            with mock.patch("app.server.GUIDES", (here,)):
                self.assertEqual(app.open({"what": "guides"})["opened"], str(here))
            with mock.patch("app.server.GUIDES", (self.root / "none",)):   # none here: the project's page
                self.assertEqual(app.open({"what": "guides"})["opened"],
                                 f"https://github.com/{config.PROJECT_REPO}/tree/HEAD/guides#readme")
            with self.assertRaises(actions.ActionError):
                app.open({"what": "manager-log"})   # no log yet
            log = self.root / "state" / "logs" / "manager.log"
            log.parent.mkdir(parents=True)
            log.write_text("x")
            self.assertEqual(app.open({"what": "manager-log"})["opened"], str(log))
        self.assertEqual(start.call_count, 4)


if __name__ == "__main__":
    unittest.main()
