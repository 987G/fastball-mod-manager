"""SETTINGS > GAME DISPLAY (app/display.py) and its endpoints."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import config, display
from tests import make_game

GAME_CFG = (b"# mlb.cfg - settings\r\n# a comment\r\nMLB_SAMPLER=off\r\n\r\n"
            b"# --- Set in the in-game menu (F1) ---\r\nMLB_FULLSCREEN=1\r\n"
            b"MLB_RENDER_SCALE=150 ; menu\r\nMLB_SHARPNESS=80\r\n")


class DisplayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.game = make_game(root / "game")
        self.build = root / "build"
        self.build.mkdir()
        self.settings = config.Settings(game=self.game, build_out=self.build, state=root / "state")
        (self.game / "mlb.cfg").write_bytes(GAME_CFG)
        (self.build / "mlb.cfg").write_bytes(b"PERF_OVERLAY=full\nFULLSCREEN=0\n")
        running = mock.patch("app.procs.running_games", return_value=[])
        running.start()
        self.addCleanup(running.stop)

    def test_reads_values_and_defaults(self):
        got = display.read(self.settings, self.game)
        self.assertEqual({k: got[k] for k in display.ROWS},
                         {"fullscreen": True, "fps": "off", "render_scale": "150", "sharpness": 80})
        got = display.read(self.settings, self.build)
        self.assertEqual((got["fullscreen"], got["fps"], got["render_scale"], got["sharpness"]),
                         (False, "full", "150", 80))   # RENDER_SCALE: the game's, which the build would get
        self.assertEqual(got["file"], str(self.build / "mlb.cfg"))
        got = display.read(self.settings, self.game.parent / "elsewhere")   # no mlb.cfg there: the game's
        self.assertEqual(got["file"], str(self.game / "mlb.cfg"))

    def test_sets_existing_and_adds_missing(self):
        display.write(self.settings, {"fullscreen": False, "fps": "fps", "render_scale": "125", "sharpness": 55})
        text = (self.game / "mlb.cfg").read_bytes()
        self.assertIn(b"MLB_FULLSCREEN=0\r\n", text)
        self.assertIn(b"MLB_RENDER_SCALE=125 ; menu\r\n", text)   # its own comment kept
        self.assertIn(b"MLB_SHARPNESS=55\r\n", text)
        self.assertTrue(text.startswith(b"# mlb.cfg - settings\r\n# a comment\r\nMLB_SAMPLER=off\r\n"))
        self.assertTrue(text.endswith(display.HEADING + b"\r\nMLB_PERF_OVERLAY=fps\r\n"))
        self.assertEqual(display.read(self.settings, self.game)["fps"], "fps")

    def test_keeps_lf_endings_and_a_backup_once(self):
        (self.build / "mlb.cfg").write_bytes(b"PERF_OVERLAY=full # menu\nFULLSCREEN=0\n")
        display.write(self.settings, {"fps": "fps", "sharpness": 20})
        self.assertEqual((self.build / "mlb.cfg").read_bytes(),
                         b"PERF_OVERLAY=fps # menu\nFULLSCREEN=0\n\n" + display.HEADING + b"\nMLB_SHARPNESS=20\n")
        backup = self.game / display.BACKUP
        self.assertEqual(backup.read_bytes(), GAME_CFG)
        self.assertEqual((self.build / display.BACKUP).read_bytes(), b"PERF_OVERLAY=full # menu\nFULLSCREEN=0\n")
        display.write(self.settings, {"fps": "off"})
        self.assertEqual(backup.read_bytes(), GAME_CFG)   # the first one stays

    def test_mixed_endings_kept_per_line(self):
        (self.game / "mlb.cfg").write_bytes(b"A=1\r\nMLB_SHARPNESS=80\nB=2")
        display.write(self.settings, {"sharpness": 5})
        self.assertEqual((self.game / "mlb.cfg").read_bytes(), b"A=1\r\nMLB_SHARPNESS=5\nB=2")

    def test_build_without_a_key_shows_the_games(self):
        got = display.read(self.settings, self.build)   # the build's cfg has no RENDER_SCALE or SHARPNESS
        self.assertEqual(got["render_scale"], "150")
        self.assertEqual(got["fps"], "full")          # its own value wins where it has one

    def test_writes_both_files(self):
        written = display.write(self.settings, {"fps": "off"})
        self.assertEqual(written, [str(self.game / "mlb.cfg"), str(self.build / "mlb.cfg")])
        self.assertEqual((self.build / "mlb.cfg").read_bytes(), b"PERF_OVERLAY=off\nFULLSCREEN=0\n")

    def test_no_build_cfg_only_the_game(self):
        (self.build / "mlb.cfg").unlink()
        self.assertEqual(display.write(self.settings, {"sharpness": 10}), [str(self.game / "mlb.cfg")])
        self.assertFalse((self.build / "mlb.cfg").exists())

    def test_keeps_bom_and_crlf(self):
        (self.game / "mlb.cfg").write_bytes(b"\xef\xbb\xbfFULLSCREEN=1\r\n")
        display.write(self.settings, {"fullscreen": False})
        self.assertEqual((self.game / "mlb.cfg").read_bytes(), b"\xef\xbb\xbfFULLSCREEN=0\r\n")

    def test_bad_values_refused(self):
        before = (self.game / "mlb.cfg").read_bytes()
        for changes in ({"fps": "fast"}, {"sharpness": 101}, {"sharpness": "50"}, {"fullscreen": 1},
                        {"render_scale": "200"}, {"vsync": "1"}, {}, [1]):
            with self.assertRaises(display.DisplayError):
                display.write(self.settings, changes)
        self.assertEqual((self.game / "mlb.cfg").read_bytes(), before)

    def test_refused_while_game_runs_changes_nothing(self):
        before = [(p, p.read_bytes()) for p in (self.game / "mlb.cfg", self.build / "mlb.cfg")]
        with mock.patch("app.procs.running_games",
                        return_value=[{"pid": 5, "exe": str(self.build / "mlb.exe")}]):
            with self.assertRaises(display.DisplayError) as caught:
                display.write(self.settings, {"fps": "fps"})
        self.assertIn("Close the game", str(caught.exception))
        for path, data in before:
            self.assertEqual(path.read_bytes(), data)

    def test_game_without_cfg_gets_one(self):
        (self.game / "mlb.cfg").unlink()
        display.write(self.settings, {"fps": "fps"})
        self.assertEqual((self.game / "mlb.cfg").read_bytes(), display.HEADING + b"\nMLB_PERF_OVERLAY=fps\n")
        self.assertFalse((self.game / display.BACKUP).exists())   # nothing to back up


class DisplayEndpointTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        game = make_game(root / "game")
        (game / "mlb.cfg").write_bytes(b"MLB_FULLSCREEN=1\n")
        from app import server
        running = mock.patch("app.procs.running_games", return_value=[])
        running.start()
        self.addCleanup(running.stop)
        self.settings = config.Settings(game=game, mods=root / "mods", state=root / "state",
                                        build_out=root / "build")
        self.app = server.App(self.settings, root / "state" / "settings.json")

    def test_get_and_set(self):
        self.assertTrue(self.app.display_get()["fullscreen"])
        code, reply = self.app.display_set({"fullscreen": False})
        self.assertEqual(code, 200)
        self.assertFalse(reply["fullscreen"])
        code, reply = self.app.display_set({"fps": "nope"})
        self.assertEqual(code, 409)
        self.assertIn("error", reply)


if __name__ == "__main__":
    unittest.main()
