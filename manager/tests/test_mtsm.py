import json
import shutil
import unittest
from pathlib import Path
from unittest import mock

from app import launcher, library, mtsm, packs
from tests.fixtures import GAME_FILES, OTHER, PLAYERS, PackFixture, TEAMS

MARK = "# Written by Mod the Show Manager (Code Mods, Developer)."


class MtsmCase(PackFixture):
    def setUp(self):
        super().setUp()
        self.mts_mods = self.game / "mods"
        self.backup = self.game / "mod-backup"
        self.startup = self.romfs / "BOOT" / "CONFIG_MAIN_USER.TXT"
        self.log = []

    def mts_mod(self, folder, files=None, manifest=None):
        path = self.mts_mods / folder
        path.mkdir(parents=True, exist_ok=True)
        (path / "mod.json").write_text(json.dumps(manifest or {"name": folder}), encoding="utf-8")
        for rel, data in (files or {}).items():
            (path / "romfs" / rel).parent.mkdir(parents=True, exist_ok=True)
            (path / "romfs" / rel).write_bytes(data)
        return path

    def mts_state(self, order, disabled=()):
        (self.mts_mods / "modtheshow.json").write_text(
            json.dumps({"order": order, "disabled": list(disabled)}), encoding="utf-8")

    def mts_backup(self, rel, original):
        """MTSM replaced game file `rel`: its original sits in mod-backup, the game has other bytes."""
        b = self.backup / rel
        b.parent.mkdir(parents=True, exist_ok=True)
        b.write_bytes(original)
        (self.backup / "applied.json").write_text(json.dumps({"mods": [["x", "y"]]}), encoding="utf-8")
        (self.romfs / rel).write_bytes(b"changed by mts, longer than before")

    def mts_exe(self):
        (self.game / "mlb.exe").write_bytes(b"patched exe")
        (self.game / "mlb.original.exe").write_bytes(b"original exe")

    def mts_startup(self, text):
        self.startup.parent.mkdir(parents=True, exist_ok=True)
        self.startup.write_bytes(text.encode())


class FindTests(MtsmCase):
    def test_find_none_on_clean_game(self):
        self.assertIsNone(mtsm.find(self.settings))

    def test_find_reads_order_and_disabled(self):
        self.mts_mod("A")
        self.mts_mod("B")
        self.mts_state(["B", "A"], ["A"])
        self.mts_backup(PLAYERS, GAME_FILES[PLAYERS])
        self.mts_exe()
        self.mts_startup(MARK + "\r\nFastPlay\r\n")
        found = mtsm.find(self.settings)
        self.assertEqual(found.order, ["B", "A"])
        self.assertEqual(found.disabled, {"A"})
        self.assertEqual(sorted(p.name for p in found.mods), ["A", "B"])
        self.assertEqual(found.backups, [PLAYERS])
        self.assertTrue(found.exe_swapped)
        self.assertTrue(found.startup_file)

    def test_find_foreign_startup_file_is_not_a_mark(self):
        self.mts_startup("FastPlay\n")
        self.assertIsNone(mtsm.find(self.settings))


class BringInTests(MtsmCase):
    def test_bring_in_copies_and_orders(self):
        self.mts_mod("A", {OTHER: b"a"})
        self.mts_mod("B", {OTHER: b"b"})
        self.mts_mod("C", {OTHER: b"c"})
        self.mts_state(["C", "A", "B"], ["B"])
        ids = mtsm.bring_in(self.settings, self.log.append)
        self.assertEqual(sorted(ids), ["A", "B", "C"])
        self.assertEqual((self.settings.mods / "A" / "romfs" / OTHER).read_bytes(), b"a")
        self.assertTrue((self.mts_mods / "A" / "mod.json").is_file())  # MTSM's folders stay
        order = [m.id for m in library.ordered(self.all_mods(), self.settings)]
        self.assertEqual(order[-3:], ["C", "A", "B"])
        chosen = json.loads((self.settings.state / "selection.json").read_text())
        self.assertEqual(sorted(chosen), ["A", "C"])  # B was off in MTSM

    def test_bring_in_skips_identical_and_numbers_different(self):
        self.mts_mod("Same", {OTHER: b"1"})
        self.mts_mod("Diff", {OTHER: b"1"})
        self.mts_state(["Same", "Diff"])
        shutil.copytree(self.mts_mods / "Same", self.settings.mods / "Same")
        (self.settings.mods / "Diff").mkdir()
        (self.settings.mods / "Diff" / "mod.json").write_text('{"name": "Mine"}')
        ids = mtsm.bring_in(self.settings, self.log.append)
        self.assertEqual(ids, ["Diff (2)"])
        self.assertTrue((self.settings.mods / "Diff (2)" / "romfs" / OTHER).is_file())

    def test_bring_in_keeps_blocked_mods_off(self):
        self.mts_mod("Tex", {OTHER: b"x"})
        self.mts_mod("Plain", {OTHER: b"x"})
        self.mts_state(["Tex", "Plain"])
        with mock.patch("app.mods.blocked_reason",
                        side_effect=lambda m: "blocked" if m.id == "Tex" else None):
            ids = mtsm.bring_in(self.settings, self.log.append)
        self.assertEqual(sorted(ids), ["Plain", "Tex"])
        self.assertEqual(json.loads((self.settings.state / "selection.json").read_text()), ["Plain"])

    def test_bring_in_skips_mods_that_run_programs(self):
        self.mts_mod("Runs", manifest={"name": "Runs", "server": {"cmd": "x"}})
        self.mts_mod("Fine")
        self.mts_state(["Runs", "Fine"])
        self.assertEqual(mtsm.bring_in(self.settings, self.log.append), ["Fine"])
        self.assertIn("Skipped Runs: it runs programs.", self.log)
        self.assertFalse((self.settings.mods / "Runs").exists())

    def test_bring_in_marks_code_mods(self):
        from app import codemods
        folder = self.mts_mod("Coded", manifest={"name": "Coded", "author": "Elsewhere"})
        (folder / "code").mkdir()
        (folder / "code" / "a.patch").write_text("set a MLB_A 0\n", encoding="utf-8")
        self.mts_mod("Fine")
        self.mts_state(["Coded", "Fine"])
        self.assertEqual(sorted(mtsm.bring_in(self.settings, self.log.append)), ["Coded", "Fine"])
        self.assertEqual(codemods.load_state(self.settings)["imported"], ["Coded"])


class UndoTests(MtsmCase):
    def test_undo_restores_files_and_exe(self):
        self.mts_backup(PLAYERS, GAME_FILES[PLAYERS])
        self.mts_exe()
        self.mts_startup(MARK + "\r\nFastPlay\r\n")
        mtsm.undo(self.settings, self.log.append)
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), GAME_FILES[PLAYERS])
        self.assertEqual((self.game / "mlb.exe").read_bytes(), b"original exe")
        self.assertEqual((self.game / "mlb.mtsm.exe").read_bytes(), b"patched exe")
        self.assertFalse((self.game / "mlb.original.exe").exists())
        self.assertFalse(self.startup.exists())
        self.assertFalse(self.backup.exists())
        self.assertIn(f"{len(GAME_FILES[PLAYERS])}\t0\t/{PLAYERS}",
                      self.tsv.read_text().replace("\t0\t", "\t0\t"))
        self.assertFalse((self.settings.state / "mtsm-undo.json").exists())
        self.assertIsNone(mtsm.find(self.settings))

    def test_undo_replaces_older_mtsm_exe(self):
        self.mts_exe()
        (self.game / "mlb.mtsm.exe").write_bytes(b"older")
        mtsm.undo(self.settings, self.log.append)
        self.assertEqual((self.game / "mlb.mtsm.exe").read_bytes(), b"patched exe")

    def test_undo_keeps_foreign_startup_file(self):
        self.mts_backup(PLAYERS, GAME_FILES[PLAYERS])
        self.mts_startup("FastPlay\n")
        mtsm.undo(self.settings, self.log.append)
        self.assertEqual(self.startup.read_text(), "FastPlay\n")

    def test_undo_refuses_while_game_runs(self):
        self.mts_backup(PLAYERS, GAME_FILES[PLAYERS])
        with mock.patch("app.procs.running_games", return_value=[{"pid": 1, "exe": "x"}]):
            with self.assertRaises(mtsm.MtsmError):
                mtsm.undo(self.settings, self.log.append)
        self.assertNotEqual((self.romfs / PLAYERS).read_bytes(), GAME_FILES[PLAYERS])

    def test_undo_refuses_path_outside_romfs_and_changes_nothing(self):
        self.mts_backup(PLAYERS, GAME_FILES[PLAYERS])
        with mock.patch("app.mtsm._backup_rels", return_value=[PLAYERS, "../../evil.bin"]):
            with self.assertRaises(mtsm.MtsmError) as ctx:
                mtsm.undo(self.settings, self.log.append)
        self.assertIn("outside", str(ctx.exception))
        self.assertNotEqual((self.romfs / PLAYERS).read_bytes(), GAME_FILES[PLAYERS])

    def test_undo_refuses_unreadable_backup_and_changes_nothing(self):
        self.mts_backup(PLAYERS, GAME_FILES[PLAYERS])
        self.mts_backup(TEAMS, GAME_FILES[TEAMS])
        real = packs.file_hash

        def hash_(path, fresh=False):
            if Path(path).name == "TEAMS.BIN" and "mod-backup" in str(path):
                raise PermissionError("locked")
            return real(path, fresh)
        with mock.patch("app.packs.file_hash", side_effect=hash_):
            with self.assertRaises(mtsm.MtsmError):
                mtsm.undo(self.settings, self.log.append)
        self.assertNotEqual((self.romfs / PLAYERS).read_bytes(), GAME_FILES[PLAYERS])

    def test_undo_rerun_after_crash(self):
        self.mts_backup(PLAYERS, GAME_FILES[PLAYERS])
        self.mts_backup(TEAMS, GAME_FILES[TEAMS])
        self.mts_exe()
        real_put, calls = packs._put, []

        def put(src, dest, durable=False):
            if not str(dest).endswith(".BIN"):
                return real_put(src, dest, durable)  # the index's one-time copy
            calls.append(Path(dest).name)
            if len(calls) == 2:
                raise OSError("power cut")
            return real_put(src, dest, durable)
        with mock.patch("app.packs._put", side_effect=put):
            with self.assertRaises(OSError):
                mtsm.undo(self.settings, self.log.append)
        self.assertTrue((self.settings.state / "mtsm-undo.json").is_file())
        calls.clear()
        with mock.patch("app.packs._put", side_effect=put):
            mtsm.undo(self.settings, self.log.append)
        self.assertEqual(len(calls), 1)  # the file already put back is not copied again
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), GAME_FILES[PLAYERS])
        self.assertEqual((self.romfs / TEAMS).read_bytes(), GAME_FILES[TEAMS])
        self.assertEqual((self.game / "mlb.exe").read_bytes(), b"original exe")
        self.assertFalse(self.backup.exists())
        self.assertFalse((self.settings.state / "mtsm-undo.json").exists())

    def test_undo_rerun_after_crash_between_exe_renames(self):
        self.mts_exe()
        real, count = mtsm._rename, []

        def replace(a, b):
            count.append(1)
            if len(count) == 2:
                raise OSError("power cut")
            return real(a, b)
        with mock.patch("app.mtsm._rename", side_effect=replace):
            with self.assertRaises(OSError):
                mtsm.undo(self.settings, self.log.append)
        self.assertFalse((self.game / "mlb.exe").exists())
        mtsm.undo(self.settings, self.log.append)
        self.assertEqual((self.game / "mlb.exe").read_bytes(), b"original exe")
        self.assertEqual((self.game / "mlb.mtsm.exe").read_bytes(), b"patched exe")


class FixRoundTests(MtsmCase):
    def test_stale_journal_after_mtsm_applies_again(self):
        self.mts_backup(PLAYERS, GAME_FILES[PLAYERS])
        self.mts_backup(TEAMS, GAME_FILES[TEAMS])
        real_put, n = packs._put, []

        def put(src, dest, durable=False):
            if str(dest).endswith(".BIN"):
                n.append(1)
                if len(n) == 2:
                    raise OSError("power cut")
            return real_put(src, dest, durable)
        with mock.patch("app.packs._put", side_effect=put):
            with self.assertRaises(OSError):
                mtsm.undo(self.settings, self.log.append)
        # MTSM applies again: the backup of the first file now holds other bytes, game file changed again
        (self.backup / PLAYERS).write_bytes(b"newer original")
        (self.romfs / PLAYERS).write_bytes(b"mts again, different")
        mtsm.undo(self.settings, self.log.append)
        self.assertEqual((self.romfs / PLAYERS).read_bytes(), b"newer original")
        self.assertEqual((self.romfs / TEAMS).read_bytes(), GAME_FILES[TEAMS])

    def test_undo_refuses_links_in_backup(self):
        self.mts_backup(PLAYERS, GAME_FILES[PLAYERS])
        target = self.tmp_dir() / "elsewhere"
        target.mkdir()
        try:
            (self.backup / "link").symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("cannot make links here")
        with self.assertRaises(mtsm.MtsmError):
            mtsm.undo(self.settings, self.log.append)
        self.assertNotEqual((self.romfs / PLAYERS).read_bytes(), GAME_FILES[PLAYERS])
        self.assertTrue(target.is_dir())

    def tmp_dir(self):
        return self.game.parent

    def test_bring_in_leaves_unreadable_selection_alone(self):
        self.mts_mod("A", {OTHER: b"a"})
        self.mts_state(["A"])
        self.settings.state.mkdir(parents=True, exist_ok=True)
        path = self.settings.state / "selection.json"
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(mtsm.bring_in(self.settings, self.log.append), ["A"])
        self.assertEqual(path.read_text(encoding="utf-8"), "{not json")
        self.assertIn("Your mod selection file can't be read, so the brought-in mods stay switched off.",
                      self.log)


class PlayGateTests(MtsmCase):
    def test_play_refuses_file_mtsm_changed(self):
        self.pack("Rosters", {PLAYERS: b"mine"})
        self.mts_backup(PLAYERS, GAME_FILES[PLAYERS])
        with self.assertRaises(launcher.PlayStopped) as ctx:
            launcher._play({"Rosters"}, self.settings, launcher.Session(), [])
        self.assertEqual(str(ctx.exception), f"Mod the Show Manager changed {PLAYERS}. "
                         "Press UNDO ITS CHANGES on HOME first, then Play again.")

    def test_play_ignores_backup_of_other_files(self):
        self.pack("Rosters", {PLAYERS: b"mine"})
        self.mts_backup(OTHER, GAME_FILES[OTHER])
        self.assertIsNone(launcher.mtsm_block({"Rosters"}, self.all_mods(), self.settings))


if __name__ == "__main__":
    unittest.main()
