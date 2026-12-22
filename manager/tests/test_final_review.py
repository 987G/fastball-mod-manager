"""Fixes from the final whole-branch review of plan 1a (cross-module problems). The game side goes
through the real layer on a fake game folder; only the Recycle Bin call and the release downloader
are stood in for."""
import ctypes
import dataclasses
import json
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

from app import applier, config, layer, launcher, mods, mtsm, server, transfer
from tests.fixtures import GAME_FILES, OTHER, PLAYERS, TEAMS, PackFixture


class AppCase(PackFixture):
    def setUp(self):
        super().setUp()
        self.settings_path = self.settings.state / "settings.json"
        patch = mock.patch("app.config.drive_candidates", return_value=[])
        patch.start()
        self.addCleanup(patch.stop)
        self.app = server.App(self.settings, self.settings_path)
        self.settings = self.app.settings
        self.app.refresh_in_background = lambda: None
        self.state = Path(self.settings.state)

    def select(self, ids):
        config.write_json_atomic(self.state / "selection.json", ids)

    def selection(self):
        return json.loads((self.state / "selection.json").read_text(encoding="utf-8"))

    def downloaded(self, records):
        config.write_json_atomic(self.state / "installed.json", records)

    def runtime_mod(self, folder, **extra):
        path = self.settings.mods / folder
        path.mkdir(parents=True)
        (path / "mod.json").write_text(json.dumps(
            {"name": folder, "runtime": {"env_on": {}, "env_off": {}}, **extra}), encoding="utf-8")


class NoFilesTests(AppCase):
    """C1: a mod with no file steps and no game-file parts has nothing in the game."""

    def test_in_game_is_false_without_files(self):
        self.runtime_mod("rt")
        new = self.settings.mods / "Empty"
        new.mkdir()
        (new / "mod.json").write_text(json.dumps({"name": "Empty", "author": "", "version": "1"}),
                                      encoding="utf-8")
        for mod in self.all_mods():
            self.assertFalse(applier.in_game(mod, self.settings, self.all_mods()), mod.id)
            self.assertFalse(applier.is_installed(mod, self.settings), mod.id)

    def test_remove_a_runtime_only_and_an_empty_mod(self):
        self.runtime_mod("rt")
        (self.settings.mods / "Empty").mkdir()
        (self.settings.mods / "Empty" / "mod.json").write_text(json.dumps({"name": "Empty"}),
                                                              encoding="utf-8")
        self.select([])
        for mod_id in ("rt", "Empty"):
            with mock.patch.object(transfer, "to_recycle_bin") as bin_:
                transfer.remove_mod(mod_id, self.settings)
            bin_.assert_called_once_with(self.settings.mods / mod_id)

    def test_remove_off_over_a_mix_goes_all_the_way(self):
        self.pack("Gone", {PLAYERS: b"gone players"})
        self.runtime_mod("rt")
        (self.settings.mods / "Empty").mkdir()
        (self.settings.mods / "Empty" / "mod.json").write_text(json.dumps({"name": "Empty"}),
                                                              encoding="utf-8")
        self.pack("Stay", {TEAMS: b"stay teams"})
        self.select(["Stay"])
        with mock.patch.object(transfer, "to_recycle_bin") as bin_:
            result = self.app.remove_off()
        self.assertEqual(sorted(result["removed"]), ["Empty", "Gone", "rt"])
        self.assertEqual(result["kept"], [])
        self.assertEqual(bin_.call_count, 3)


class RemoveKeepsWhatIsInTheGameTests(AppCase):
    """I2: remove and update take a mod out of the layer with the mods the layer holds, after
    Play's own checks."""

    def setUp(self):
        super().setUp()
        self.pack("A", {PLAYERS: b"A players, a long one"})
        self.pack("B", {PLAYERS: b"B players, a longer one!"})
        self.pack("C", {TEAMS: b"C teams"})
        self.downloaded({"A": "2026.11.1"})
        self.go({"A", "B"})   # C is switched on below but never played
        self.select(["B", "C"])

    def remove(self):
        with mock.patch("app.releases.remove") as remove:
            result = self.app._remove_mod(self.settings, "A")
        return result, remove

    def test_the_other_mod_stays_and_unplayed_mods_wait(self):
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), b"B players, a longer one!")
        _, remove = self.remove()
        remove.assert_called_once()
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), b"B players, a longer one!")
        self.assertEqual((self.romfs / TEAMS).read_bytes(), GAME_FILES[TEAMS])   # C waits for Play
        self.assertNotIn("A", layer.recorded_mods(self.settings))

    def test_refuses_when_mtsm_changed_a_file_the_kept_mods_write(self):
        backup = self.game / "mod-backup" / PLAYERS
        backup.parent.mkdir(parents=True)
        backup.write_bytes(b"mtsm's idea of the original")
        before = self.snapshot()
        with self.assertRaises(server._Stopped) as caught:
            self.remove()
        self.assertIn("Mod the Show Manager changed", str(caught.exception))
        self.assertNotIn("layer", str(caught.exception).lower().replace("player", ""))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.selection(), ["B", "C"])
        self.assertIn("A", layer.recorded_mods(self.settings))

    def test_update_takes_out_with_the_same_checks(self):
        index = {"release": "2026.11.2", "mods": []}
        backup = self.game / "mod-backup" / PLAYERS
        backup.parent.mkdir(parents=True)
        backup.write_bytes(b"mtsm's idea of the original")
        before = self.snapshot()
        with self.assertRaises(server._Stopped) as caught:
            self.app._take_out_before_update(index, self.settings, lambda line: None)
        self.assertEqual(self.snapshot(), before)
        self.assertIn("Nothing was downloaded", str(caught.exception))

    def test_update_takes_only_the_updated_mod_out(self):
        index = {"release": "2026.11.2", "mods": []}
        self.app._take_out_before_update(index, self.settings, lambda line: None)
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), b"B players, a longer one!")
        self.assertEqual((self.romfs / TEAMS).read_bytes(), GAME_FILES[TEAMS])
        self.assertNotIn("A", layer.recorded_mods(self.settings))


class RestoreTests(AppCase):
    """I3: putting the game back writes the selection only after it worked."""

    def setUp(self):
        super().setUp()
        self.pack("A", {PLAYERS: b"A players, a long one"})
        self.runtime_mod("rt", needs=["A"])
        self.go({"A"})
        self.select(["A", "rt"])

    def test_a_refusal_leaves_the_ticks_and_the_files(self):
        (self.romfs / PLAYERS).write_bytes(b"somebody else wrote this")
        before = self.snapshot()
        with self.assertRaises(applier.StepFailed):
            self.app._restore(self.settings)
        self.assertEqual(self.selection(), ["A", "rt"])
        self.assertEqual(self.snapshot(), before)

    def test_success_puts_the_originals_back_then_writes_the_selection(self):
        self.assertEqual(self.app._restore(self.settings), "The game is back to its original files.")
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), GAME_FILES[PLAYERS])
        self.assertEqual(self.selection(), ["rt"])   # it needs A, which is off: Play says so later
        self.assertFalse(self.backups().exists())

    def test_it_says_that_the_offline_extras_stay(self):
        for found in ({"equipment": "owned"}, {"equipment": "packs", "diamond_dynasty": True}, {"unfinished": True}):
            state = {"equipment": "game", "diamond_dynasty": False, "unfinished": False, **found}
            with self.subTest(found), mock.patch.object(server.extras, "state", return_value=state):
                self.assertEqual(self.app._restore(self.settings),
                                 "The game is back to its original files, except for what you chose in SETTINGS > OFFLINE "
                                 "EXTRAS.")


class SourceModTests(AppCase):
    """I4: dev-mode source mods are never recycled; the bin warns before a permanent delete."""

    def dev(self):
        (self.game / ".git").mkdir()
        self.app.settings = dataclasses.replace(self.app.settings, recomp=self.game)
        self.settings = self.app.settings
        self.assertEqual(config.mode(self.settings), "dev")

    def test_remove_off_keeps_a_source_mod(self):
        self.runtime_mod("src")
        self.pack("Plain", {TEAMS: b"p"})
        self.select([])
        self.dev()
        with mock.patch.object(transfer, "to_recycle_bin") as bin_:
            result = self.app.remove_off()
        self.assertEqual(result["removed"], ["Plain"])
        self.assertEqual(result["kept"], [{"id": "src",
                                           "why": "src is one of your mod sources, so it is not removed here."}])
        bin_.assert_called_once_with(self.settings.mods / "Plain")

    def test_remove_one_refuses_a_source_mod(self):
        self.runtime_mod("src")
        self.select([])
        self.dev()
        with mock.patch.object(transfer, "to_recycle_bin") as bin_:
            with self.assertRaises(server.BadRequest) as caught:
                self.app.remove_one({"id": "src"})
        self.assertIn("one of your mod sources", str(caught.exception))
        bin_.assert_not_called()

    def test_dev_patch_only_and_script_sources_are_kept(self):
        patch = self.settings.mods / "pat"
        patch.mkdir()
        (patch / "p.txt").write_text("x", encoding="utf-8")
        (patch / "mod.json").write_text(json.dumps({"name": "pat", "patches": "p.txt"}), encoding="utf-8")
        script = self.settings.mods / "scr"
        script.mkdir()
        (script / "mod.json").write_text(json.dumps({"name": "scr", "files": {
            "cwd": "{mod}", "install": ["x"], "uninstall": ["x"], "status": ["x"],
            "installed_when": "y"}}), encoding="utf-8")
        self.pack("Plain", {TEAMS: b"p"})
        self.select([])
        self.dev()
        with mock.patch.object(transfer, "to_recycle_bin") as bin_,                 mock.patch("app.applier.is_installed", return_value=False):
            result = self.app.remove_off()
            for mod_id in ("pat", "scr"):
                with self.assertRaises(transfer.TransferError) as caught:
                    transfer.remove_mod(mod_id, self.settings)
                self.assertIn("one of your mod sources", str(caught.exception))
        self.assertEqual(result["removed"], ["Plain"])
        self.assertEqual(sorted(k["id"] for k in result["kept"]), ["pat", "scr"])

    def test_dev_downloaded_mod_with_patches_is_removable(self):
        patch = self.settings.mods / "pat"
        patch.mkdir()
        (patch / "p.txt").write_text("x", encoding="utf-8")
        (patch / "mod.json").write_text(json.dumps({"name": "pat", "patches": "p.txt"}), encoding="utf-8")
        self.downloaded({"pat": "2026.11.1"})
        self.select([])
        self.dev()
        with mock.patch("app.releases.remove") as remove:
            transfer.remove_mod("pat", self.settings)
        remove.assert_called_once()

    def test_player_mode_still_removes_a_runtime_mod(self):
        self.runtime_mod("src")
        self.select([])
        with mock.patch.object(transfer, "to_recycle_bin") as bin_:
            transfer.remove_mod("src", self.settings)
        bin_.assert_called_once()

    def test_the_bin_asks_before_a_permanent_delete(self):
        seen = []
        windll = mock.Mock()
        windll.shell32.SHFileOperationW.side_effect = lambda ref: seen.append(ref._obj.fFlags) or 0
        with mock.patch.object(transfer.ctypes, "windll", windll, create=True):
            transfer.to_recycle_bin(self.settings.mods)
        self.assertTrue(seen[0] & transfer.FOF_WANTNUKEWARNING)
        self.assertTrue(seen[0] & transfer.FOF_ALLOWUNDO)
        self.assertEqual(transfer.FOF_WANTNUKEWARNING, 0x4000)


class PartFolderTests(AppCase):
    """I5: a script mod is never given game-file parts by a folder that happens to sit beside it."""

    def make(self, folder, manifest, sub="code"):
        path = self.settings.mods / folder
        (path / sub).mkdir(parents=True)
        (path / sub / "x.txt").write_text("x", encoding="utf-8")
        (path / "mod.json").write_text(json.dumps({"name": folder, **manifest}), encoding="utf-8")
        return mods._load(path)

    def test_script_runtime_and_server_mods_ignore_part_folders(self):
        for key, value in (("files", {"cwd": "{mod}", "install": ["x"], "uninstall": ["x"],
                                      "status": ["x"], "installed_when": "yes"}),
                           ("runtime", {"env_on": {}, "env_off": {}}),
                           ("server", {"cwd": "{mod}", "cmd": ["x"], "ready": "ok"})):
            for sub in ("code", "textures", "rosters", "layouts"):
                with self.subTest(key=key, sub=sub):
                    mod = self.make(f"{key}-{sub}", {key: value}, sub)
                    self.assertIsNone(mods.blocked_reason(mod))
                    self.assertIsNone(getattr(mod, sub))

    def test_patches_mod_picks_its_code_folder_up(self):
        path = self.settings.mods / "pt"
        (path / "code").mkdir(parents=True)
        (path / "textures").mkdir(parents=True)
        (path / "p.txt").write_text("x", encoding="utf-8")
        (path / "mod.json").write_text(json.dumps({"name": "pt", "patches": "p.txt"}), encoding="utf-8")
        mod = mods._load(path)
        self.assertIsNotNone(mod.code)          # both hold code patch files (2a)
        self.assertIsNone(mod.textures)         # other part folders stay ignored beside "patches"

    def test_a_plain_mod_still_picks_the_folder_up(self):
        mod = self.make("plain", {})
        self.assertIsNotNone(mod.code)
        self.assertIsNone(mods.blocked_reason(mod))

    def test_a_named_folder_is_still_taken_with_files(self):
        path = self.settings.mods / "named"
        (path / "mycode").mkdir(parents=True)
        (path / "mod.json").write_text(json.dumps({"name": "named", "code": "mycode",
                                                   "runtime": {"env_on": {}, "env_off": {}}}),
                                       encoding="utf-8")
        self.assertIsNotNone(mods._load(path).code)


class UndoWithLayerTests(AppCase):
    """I6: UNDO ITS CHANGES refuses when the layer keeps a file MTSM backed up differently."""

    def test_refuses_and_changes_nothing(self):
        self.pack("A", {PLAYERS: b"A players, a long one"})
        self.go({"A"})
        backup = self.game / "mod-backup" / PLAYERS
        backup.parent.mkdir(parents=True)
        backup.write_bytes(b"mtsm's idea of the original")
        (self.game / "mlb.original.exe").write_bytes(b"original exe")
        before, backup_before = self.snapshot(), backup.read_bytes()
        with self.assertRaises(mtsm.MtsmError) as caught:
            mtsm.undo(self.settings, lambda line: None)
        self.assertEqual(str(caught.exception), f"The manager is also keeping {PLAYERS}; press PUT THE "
                         "GAME BACK TO HOW IT WAS in SETTINGS first, then UNDO ITS CHANGES.")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(backup.read_bytes(), backup_before)
        self.assertTrue((self.game / "mlb.original.exe").is_file())
        self.assertFalse((self.state / "mtsm-undo.json").exists())

    def mtsm_after_ours(self):
        """The player used this manager first (layer: original S, built A); then MTSM backed up A
        and wrote M."""
        self.pack("A", {PLAYERS: b"A players, a long one"})
        self.go({"A"})
        backup = self.game / "mod-backup" / PLAYERS
        backup.parent.mkdir(parents=True)
        backup.write_bytes(b"A players, a long one")
        (self.romfs / PLAYERS).write_bytes(b"M written by mtsm, other")
        (self.game / "mod-backup" / "applied.json").write_text("{}", encoding="utf-8")

    def test_a_backup_of_what_the_layer_built_goes_through(self):
        self.mtsm_after_ours()
        mtsm.undo(self.settings, lambda line: None)
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), b"A players, a long one")
        launcher.apply_only({"A"}, self.settings, launcher.Session())   # Play's file steps
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), b"A players, a long one")
        self.assertEqual(self.app._restore(self.settings), "The game is back to its original files.")
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), GAME_FILES[PLAYERS])

    def test_put_the_game_back_still_works_first(self):
        self.mtsm_after_ours()
        mtsm.undo(self.settings, lambda line: None)
        self.select(["A"])
        self.app._restore(self.settings)
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), GAME_FILES[PLAYERS])

    def test_agreeing_originals_go_through(self):
        self.pack("A", {PLAYERS: b"A players, a long one"})
        self.go({"A"})
        backup = self.game / "mod-backup" / PLAYERS
        backup.parent.mkdir(parents=True)
        backup.write_bytes(GAME_FILES[PLAYERS])   # the same original the layer saved
        mtsm.undo(self.settings, lambda line: None)
        self.assertFalse((self.game / "mod-backup").exists())


class NewModsStartOffTests(AppCase):
    """I7: with no selection.json a mod added from outside is not on until the player says so."""

    def test_import_zip(self):
        self.pack("Old", {TEAMS: b"old"})
        zpath = Path(tempfile.mkdtemp(dir=self.settings.state.parent)) / "New.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("mod.json", json.dumps({"name": "New"}))
            zf.writestr("romfs/CROSS/OTHER.BIN", b"new")
        self.assertFalse((self.state / "selection.json").exists())
        self.assertEqual(transfer.import_zip(zpath, self.settings), "New")
        self.assertEqual(self.selection(), ["Old"])
        self.assertEqual(self.app.selected(self.all_mods()), ["Old"])

    def test_an_existing_selection_is_left_alone(self):
        self.pack("Old", {TEAMS: b"old"})
        self.select([])
        zpath = Path(tempfile.mkdtemp(dir=self.settings.state.parent)) / "New.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("mod.json", json.dumps({"name": "New"}))
        transfer.import_zip(zpath, self.settings)
        self.assertEqual(self.selection(), [])

    def test_new_mod(self):
        self.pack("Old", {TEAMS: b"old"})
        new_id = self.app.new_mod({"name": "Fresh"})["id"]
        self.assertEqual(self.selection(), ["Old"])
        self.assertNotIn(new_id, self.app.selected(self.all_mods()))


class StrayBackupTests(AppCase):
    """m1: PUT THE GAME BACK checks stray backups like the layer's own tidy-up does."""

    def test_a_differing_stray_stops_the_restore(self):
        stray = self.backups() / "romfs" / TEAMS
        stray.parent.mkdir(parents=True)
        stray.write_bytes(b"maybe the only original")
        with self.assertRaises(layer.LayerError):
            layer.restore_all(self.settings, lambda line: None, [])
        self.assertTrue(stray.is_file())

    def test_an_equal_stray_goes(self):
        stray = self.backups() / "romfs" / TEAMS
        stray.parent.mkdir(parents=True)
        stray.write_bytes(GAME_FILES[TEAMS])
        layer.restore_all(self.settings, lambda line: None, [])
        self.assertFalse(self.backups().exists())


class FilesBlockTests(AppCase):
    def test_play_and_the_shared_helper_agree(self):
        self.pack("A", {"CROSS/NOT_THERE.BIN": b"x"})
        why = launcher.files_block({"A"}, self.all_mods(), self.settings)
        self.assertIn("A cannot go on", why)
        self.assertIsNone(launcher.files_block(set(), self.all_mods(), self.settings))
