"""A game the mods' code isn't made for (update 1.0.15, or built by Fastball 0.2.2 for a processor without AVX2): a
plain sentence instead of a failed translation, before any game file changes. Found by a player on 1.0.15, whose Play
stopped at "module has 97f24a72, the patch expects 52800021"."""
import dataclasses
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import builder, config, launcher, server
from tests import make_game
from tests.nso_fixtures import make_nso, words

OLD, NEW, ODD = b"the 1.0.15 code", b"the 1.0.20 code", b"some other code"
MAINS = {hashlib.sha256(OLD).hexdigest(): "1.0.15", hashlib.sha256(NEW).hexdigest(): "1.0.20"}
LONG = ("Your game is on update 1.0.15; to use mods that change its code, run Fastball's setup again with the 1.0.20 "
        "update.")
SHORT = "Your game is on update 1.0.15; the mods need 1.0.20."


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.game = make_game(self.root / "game")
        self.main = self.game / "game" / "exefs" / "main"
        self.main.parent.mkdir(parents=True)
        for patch in (mock.patch.dict(config.GAME_MAINS, MAINS, clear=True), mock.patch.dict(config._versions, clear=True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.settings = config.Settings(game=self.game, mods=self.root / "mods", state=self.root / "state",
                                        build_out=self.root / "build", setup=self.root / "setup")
        for mod_id, extra in (("coder", {"patches": "patches.txt"}), ("plain", {})):
            folder = self.root / "mods" / mod_id
            folder.mkdir(parents=True)
            (folder / "patches.txt").write_text("", encoding="utf-8")
            (folder / "mod.json").write_text(json.dumps({"name": mod_id, "description": "", **extra}), encoding="utf-8")


class ProblemTests(Base):
    def test_the_real_fingerprints(self):   # Fastball's tools/data/expected-1.0.15.json and expected-1.0.20.json
        source = Path(config.__file__).read_text(encoding="utf-8")
        self.assertIn('"0553e7661b20ff1d3628ee044f8e87001d22a16a3bd9367d91ecc83cbc16879d": "1.0.20"', source)
        self.assertIn('"9bbdacf90d2c5a27ee7dc21467476f3448676a738290f94e8aa9d81e14f1270b": "1.0.15"', source)

    def test_1_0_15_is_named_and_1_0_20_and_unknown_code_are_fine(self):
        self.assertIsNone(config.code_problem(self.settings))   # no code at all: game_problem's or the build's to say
        for data, version, problem in ((OLD, "1.0.15", (LONG, SHORT)), (NEW, "1.0.20", None), (ODD, None, None)):
            self.main.write_bytes(data)
            config._versions.clear()
            self.assertEqual(config.game_version(self.settings), version)
            self.assertEqual(config.code_problem(self.settings), problem)

    def test_the_code_is_read_once_until_it_changes(self):
        self.main.write_bytes(OLD)
        with mock.patch("app.config.hashlib.file_digest", wraps=hashlib.file_digest) as digest:
            for _ in range(3):
                config.game_version(self.settings)
            self.assertEqual(digest.call_count, 1)
            self.main.write_bytes(NEW)   # the update installed: seen without a restart
            os.utime(self.main, (1, 1))
            self.assertEqual(config.game_version(self.settings), "1.0.20")

    def test_a_game_built_without_avx2(self):
        self.main.write_bytes(NEW)
        record = self.game / "fastball-install.json"
        for doc, bad in (({"steps": {"build": {"cpu": "v2"}}}, True), ({"steps": {"build": {"cpu": "v3"}}}, False),
                         ({"steps": {"build": {}}}, False), ([], False), ({"steps": None}, False)):
            record.write_text(json.dumps(doc), encoding="utf-8")
            problem = config.code_problem(self.settings)
            self.assertEqual(problem is not None and "AVX2" in problem[0], bad, doc)


class PlayTests(Base):
    def test_build_and_play_say_it_before_anything_changes(self):
        self.main.write_bytes(OLD)
        with self.assertRaises(builder.BuildFailed) as failed:
            builder.build([], self.settings, lambda line: None)
        self.assertEqual(str(failed.exception), LONG)
        session = launcher.Session()
        with mock.patch.object(launcher, "_apply_files") as apply_files:
            launcher.play({"coder"}, self.settings, session)
        apply_files.assert_not_called()
        self.assertEqual((session.status, session.message), ("error", LONG))

    def test_play_without_code_mods_still_starts_the_game(self):
        self.main.write_bytes(OLD)
        with mock.patch.object(launcher, "_apply_files", side_effect=launcher.PlayStopped("reached")):
            session = launcher.Session()
            launcher.play({"plain"}, self.settings, session)
        self.assertEqual(session.message, "reached")

    def test_home_and_the_line_under_play(self):
        app = server.App(self.settings, self.root / "state" / "settings.json")
        with mock.patch("app.procs.running_games", return_value=[]), mock.patch("app.builder.state", return_value={}):
            for data, chosen, problem, block in ((OLD, ["coder"], LONG, SHORT), (OLD, ["plain"], LONG, None),
                                                 (NEW, ["coder"], None, None)):
                self.main.write_bytes(data)
                config._versions.clear()
                with mock.patch.object(server.App, "selected", return_value=chosen):
                    state = app.state(refresh=False)
                self.assertEqual((state["code_problem"], state["play_block"]), (problem, block), (data, chosen))


    def test_no_avx2_stops_a_build_and_a_play_and_is_shown(self):
        self.main.write_bytes(NEW)
        (self.game / "fastball-install.json").write_text(json.dumps({"steps": {"build": {"cpu": "v2"}}}), encoding="utf-8")
        with self.assertRaisesRegex(builder.BuildFailed, "without AVX2"):
            builder.build([], self.settings, lambda line: None)
        session = launcher.Session()
        launcher.play({"coder"}, self.settings, session)
        self.assertIn("without AVX2", session.message)
        app = server.App(self.settings, self.root / "state" / "settings.json")
        with mock.patch("app.procs.running_games", return_value=[]), mock.patch("app.builder.state", return_value={}), \
                mock.patch.object(server.App, "selected", return_value=["coder"]):
            self.assertIn("without AVX2", app.state(refresh=False)["play_block"])

    def test_always_the_combined_exe_does_not_block_the_games_own(self):
        self.main.write_bytes(OLD)
        settings = dataclasses.replace(self.settings, always_combined_exe=True)
        selected, used, problem = launcher.code_ready({"plain"}, launcher.mods.load_all(settings), settings)
        self.assertIsNone(problem)
        self.assertEqual(launcher.exe_for(selected, launcher.mods.load_all(settings), used), self.game / "mlb.exe")
        self.assertIsNotNone(launcher.code_ready({"coder"}, launcher.mods.load_all(settings), settings)[2])
        self.main.write_bytes(NEW)
        config._versions.clear()
        self.assertIs(launcher.code_ready({"plain"}, [], settings)[1], settings)   # the right game: as set

    def test_a_running_game_keeps_its_own_reason(self):
        self.main.write_bytes(OLD)
        app = server.App(self.settings, self.root / "state" / "settings.json")
        game = [{"pid": 7, "exe": str(self.game / "mlb.exe")}]
        with mock.patch("app.procs.running_games", return_value=game), mock.patch("app.builder.state", return_value={}), \
                mock.patch.object(server.App, "selected", return_value=["coder"]):
            self.assertNotEqual(app.state(refresh=False)["play_block"], SHORT)


class CantRunTests(Base):
    def test_a_mod_home_shows_as_off_does_not_block_play(self):
        """A patch-only mod whose code isn't in this game has no switch on HOME: PLAY starts the game's own exe."""
        data = make_nso(words(*range(0x100, 0x140)))
        self.main.write_bytes(data)
        with mock.patch.dict(config.GAME_MAINS, {hashlib.sha256(data).hexdigest(): "1.0.15"}):
            (self.root / "mods" / "coder" / "patches.txt").write_text(
                "set leash MLB_LEASH 1\nsite leash main 10 deadbeef d503201f\n", encoding="utf-8")
            all_mods = launcher.mods.load_all(self.settings)
            self.assertEqual(launcher.codemods.cant_run_ids(self.settings, all_mods), {"coder"})
            self.assertTrue(launcher.uses_combined_exe({"coder"}, all_mods, self.settings))
            selected, settings, problem = launcher.code_ready({"coder"}, all_mods, self.settings)
            self.assertEqual((selected, problem), (set(), None))
            self.assertEqual(launcher.exe_for(selected, all_mods, settings), self.game / "mlb.exe")
            app = server.App(self.settings, self.root / "state" / "settings.json")
            with mock.patch("app.procs.running_games", return_value=[]), \
                    mock.patch.object(server.App, "selected", return_value=["coder"]):
                state = app.state(refresh=False)
            self.assertEqual((state["play_block"], state["game_card"]["combined"]), (None, False))


class ContentTests(unittest.TestCase):
    """Diamond Dynasty's downloads (packages/content) are linked into the build, not copied a second time."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src, self.dst = Path(tmp.name) / "src", Path(tmp.name) / "dst"
        (self.src / "content" / "cards").mkdir(parents=True)
        (self.src / "server.py").write_text("server", encoding="utf-8")
        self.card = self.src / "content" / "cards" / "1.webp"
        self.card.write_bytes(b"card")

    def sync(self):
        return builder.sync_packages(self.src, self.dst, lambda line: None)

    def test_linked_once_and_again_when_replaced(self):
        copy = self.dst / "content" / "cards" / "1.webp"
        self.assertEqual(self.sync(), (2, 0))
        self.assertTrue(os.path.samefile(self.card, copy))
        self.assertFalse(os.path.samefile(self.src / "server.py", self.dst / "server.py"))
        self.assertEqual(self.sync(), (0, 0))
        old = self.src.parent / "old.webp"   # another name for the first card: never written to
        os.link(copy, old)
        new = self.card.with_suffix(".tmp")
        new.write_bytes(b"new card")
        os.replace(new, self.card)
        self.assertEqual(self.sync(), (1, 0))
        self.assertEqual((copy.read_bytes(), old.read_bytes()), (b"new card", b"card"))
        self.card.unlink()
        self.assertEqual(self.sync(), (0, 1))

    def test_a_file_in_use_is_named_and_nothing_is_left(self):
        self.sync()
        self.card.write_bytes(b"other card")
        os.utime(self.card, (5, 5))
        with mock.patch("app.builder.os.replace", side_effect=PermissionError(13, "in use", "x.new", None, "x")):
            with self.assertRaises(builder.BuildFailed) as failed:
                self.sync()
        self.assertIn("1.webp in", str(failed.exception))
        self.assertEqual([p.name for p in (self.dst / "content" / "cards").iterdir()], ["1.webp"])

    def test_a_big_copy_says_so_first(self):
        lines = []
        with mock.patch.object(builder, "MANY_FILES", 1):
            builder.sync_packages(self.src, self.dst, lines.append)
            self.assertIn("getting 2 files", lines[0])
            lines.clear()
            builder.sync_packages(self.src, self.dst, lines.append)
        self.assertEqual(lines, [])

    def test_copied_where_links_cannot_be_made(self):
        with mock.patch("app.builder.os.link", side_effect=OSError("no links here")):
            self.sync()
        copy = self.dst / "content" / "cards" / "1.webp"
        self.assertEqual(copy.read_bytes(), b"card")
        self.assertFalse(os.path.samefile(self.card, copy))


if __name__ == "__main__":
    unittest.main()
