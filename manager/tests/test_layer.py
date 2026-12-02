"""The game-file layer: planning each game file from the mods in order."""
import unittest

from app import layer, library
from tests.fixtures import PackFixture

TEAMS, PLAYERS = "FRONTEND/STATS/TEAMS.BIN", "FRONTEND/STATS/PLAYERS.BIN"


class Planning(PackFixture):
    def plan(self, *ids, game_paths=None):
        by_id = {m.id: m for m in self.all_mods()}
        return layer.targets([by_id[i] for i in ids], game_paths)

    def test_later_mod_wins_whole_file(self):
        self.pack("a", {TEAMS: b"from a"})
        self.pack("b", {TEAMS: b"from b"})
        plan = self.plan("a", "b")
        self.assertEqual(layer.build(plan[TEAMS], b"orig").read_bytes(), b"from b")
        self.assertEqual(layer.wins(plan), {"b": {"a": 1}})

    def test_same_file_different_case_is_one_file(self):
        self.pack("a", {"frontend/stats/teams.bin": b"a"})
        self.pack("b", {TEAMS: b"b"})
        plan = self.plan("a", "b")
        self.assertEqual(list(plan), [TEAMS])
        self.assertEqual(plan[TEAMS].rel, TEAMS)
        self.assertEqual(len(plan[TEAMS].parts), 2)

    def test_game_spelling_comes_from_the_index(self):
        self.pack("a", {"frontend/stats/teams.bin": b"a"})
        plan = self.plan("a", game_paths={TEAMS: "/Frontend/Stats/Teams.BIN"})
        self.assertEqual(plan[TEAMS].rel, "Frontend/Stats/Teams.BIN")

    def test_roster_bins_same_size_merge_bytes(self):
        self.pack("a", {PLAYERS: b"XXAAAAAA"})
        self.pack("b", {PLAYERS: b"AAAAAAYY"})
        plan = self.plan("a", "b")
        self.assertEqual(layer.build(plan[PLAYERS], b"AAAAAAAA"), b"XXAAAAYY")
        self.assertTrue(plan[PLAYERS].merged)
        self.assertEqual(layer.wins(plan), {})

    def test_roster_bins_contested_byte_later_wins(self):
        self.pack("a", {PLAYERS: b"XAAAAAAA"})
        self.pack("b", {PLAYERS: b"ZAAAAAAA"})
        plan = self.plan("a", "b")
        self.assertEqual(layer.build(plan[PLAYERS], b"AAAAAAAA"), b"ZAAAAAAA")

    def test_roster_bins_of_different_sizes_later_wins(self):
        self.pack("a", {PLAYERS: b"XXAAAAAA"})
        self.pack("b", {PLAYERS: b"BBBBBBBBBB"})
        plan = self.plan("a", "b")
        result = layer.build(plan[PLAYERS], b"AAAAAAAA")
        self.assertEqual(result.read_bytes(), b"BBBBBBBBBB")
        self.assertFalse(plan[PLAYERS].merged)
        self.assertEqual(layer.wins(plan), {"b": {"a": 1}})

    def test_merge_over_many_blocks(self):
        base = b"A" * (layer.BLOCK * 3 + 5)
        self.pack("a", {PLAYERS: b"X" + base[1:]})
        self.pack("b", {PLAYERS: base[:-1] + b"Y"})
        plan = self.plan("a", "b")
        self.assertEqual(layer.build(plan[PLAYERS], base), b"X" + base[1:-1] + b"Y")

    def test_input_hash_changes_with_order_and_content(self):
        self.pack("a", {TEAMS: b"from a"})
        self.pack("b", {TEAMS: b"from b"})
        ab = layer.input_hash(self.plan("a", "b")[TEAMS])
        ba = layer.input_hash(self.plan("b", "a")[TEAMS])
        self.assertNotEqual(ab, ba)
        self.assertEqual(ab, layer.input_hash(self.plan("a", "b")[TEAMS]))
        (self.settings.mods / "a" / "romfs" / TEAMS).write_bytes(b"changed")
        self.assertNotEqual(ab, layer.input_hash(self.plan("a", "b")[TEAMS]))

    def test_order_is_library_order_not_author_order(self):
        self.pack("a", {TEAMS: b"from a"})
        self.pack("b", {TEAMS: b"from b"})
        ordered = library.ordered(self.all_mods(), self.settings)
        plan = layer.targets(ordered)
        self.assertEqual([p.mod_id for p in plan[TEAMS].parts], [m.id for m in ordered])
        winner = ordered[-1]
        self.assertEqual(layer.build(plan[TEAMS], b"").read_bytes(),
                         (winner.romfs / TEAMS).read_bytes())


if __name__ == "__main__":
    unittest.main()


import json
from pathlib import Path
from unittest import mock

from app import packs
from tests.fixtures import GAME_FILES, OTHER


class Sync(PackFixture):
    def run_sync(self, *ids):
        by_id = {m.id: m for m in self.all_mods()}
        layer.sync(self.settings, [by_id[i] for i in ids], lambda line: None)

    def state(self, mod_id, *ids):
        by_id = {m.id: m for m in self.all_mods()}
        return layer.mod_state(self.settings, by_id[mod_id], [by_id[i] for i in ids])

    def game_bytes(self, rel):
        return (self.romfs / rel).read_bytes()

    def layer_dir(self):
        return self.game / "mod-backups" / "_layer"

    def test_first_sync_backs_up_and_writes(self):
        self.pack("a", {TEAMS: b"from a"})
        self.run_sync("a")
        self.assertEqual(self.game_bytes(TEAMS), b"from a")
        self.assertEqual((self.layer_dir() / "romfs" / TEAMS).read_bytes(), GAME_FILES[TEAMS])
        entry = json.loads((self.layer_dir() / "layer.json").read_text())["files"][TEAMS]
        self.assertEqual(entry["original"], packs.sha256_bytes(GAME_FILES[TEAMS]))
        self.assertEqual(entry["built"], packs.sha256_bytes(b"from a"))
        self.assertEqual(entry["from"], ["a"])
        self.assertEqual(self.game_bytes(OTHER), GAME_FILES[OTHER])

    def test_switch_off_puts_original_back_and_drops_backup(self):
        self.pack("a", {TEAMS: b"from a"})
        self.run_sync("a")
        self.run_sync()
        self.assertEqual(self.game_bytes(TEAMS), GAME_FILES[TEAMS])
        self.assertFalse(self.layer_dir().exists())

    def test_dropping_one_of_two_keeps_the_other(self):
        self.pack("a", {TEAMS: b"from a"})
        self.pack("b", {PLAYERS: b"from b"})
        self.run_sync("a", "b")
        self.run_sync("b")
        self.assertEqual(self.game_bytes(TEAMS), GAME_FILES[TEAMS])
        self.assertEqual(self.game_bytes(PLAYERS), b"from b")
        self.assertFalse((self.layer_dir() / "romfs" / TEAMS).exists())
        self.assertTrue((self.layer_dir() / "romfs" / PLAYERS).exists())

    def test_index_sizes_follow(self):
        self.pack("a", {TEAMS: b"a much longer replacement"})
        self.run_sync("a")
        self.assertEqual(self.tsv_sizes()["/" + TEAMS], len(b"a much longer replacement"))
        self.run_sync()
        self.assertEqual(self.tsv_sizes()["/" + TEAMS], len(GAME_FILES[TEAMS]))

    def test_second_sync_changes_nothing(self):
        self.pack("a", {TEAMS: b"from a"})
        self.run_sync("a")
        before = self.snapshot()
        by_id = {m.id: m for m in self.all_mods()}
        self.assertFalse(layer.needs_sync(self.settings, [by_id["a"]]))
        with mock.patch("app.packs._put") as put:
            self.run_sync("a")
        put.assert_not_called()
        self.assertEqual(self.snapshot(), before)

    def test_needs_sync(self):
        self.pack("a", {TEAMS: b"from a"})
        by_id = {m.id: m for m in self.all_mods()}
        self.assertTrue(layer.needs_sync(self.settings, [by_id["a"]]))
        self.assertFalse(layer.needs_sync(self.settings, []))
        self.run_sync("a")
        self.assertTrue(layer.needs_sync(self.settings, []))

    def test_foreign_change_refuses_and_changes_nothing(self):
        self.pack("a", {TEAMS: b"from a"})
        self.run_sync("a")
        (self.romfs / TEAMS).write_bytes(b"someone else")
        packs.forget_hashes()
        before = self.snapshot()
        with self.assertRaises(layer.LayerError) as ctx:
            self.run_sync()
        self.assertIn("was changed by something else since the manager last wrote it", str(ctx.exception))
        self.assertEqual(self.snapshot(), before)
        self.assertTrue((self.layer_dir() / "romfs" / TEAMS).exists())

    def test_missing_game_file_refuses(self):
        self.pack("a", {TEAMS: b"from a", "NO/SUCH.BIN": b"x"})
        before = self.snapshot()
        with self.assertRaises(layer.LayerError) as ctx:
            self.run_sync("a")
        self.assertIn("replaces NO/SUCH.BIN, which this game does not have, so it was not switched on.",
                      str(ctx.exception))
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.layer_dir().exists())

    def test_rerun_after_crash_between_backup_and_write(self):
        self.pack("a", {TEAMS: b"from a"})
        real = packs._put

        def put(src, dest, durable=False):
            if not durable:
                raise OSError("power cut")
            real(src, dest, durable)
        with mock.patch("app.packs._put", side_effect=put), self.assertRaises(OSError):
            self.run_sync("a")
        self.assertEqual(self.game_bytes(TEAMS), GAME_FILES[TEAMS])
        self.assertTrue((self.layer_dir() / "layer.json").exists())
        self.run_sync("a")
        self.assertEqual(self.game_bytes(TEAMS), b"from a")
        self.run_sync()
        self.assertEqual(self.game_bytes(TEAMS), GAME_FILES[TEAMS])

    def test_crash_mid_write_leaves_tmp_only(self):
        self.pack("a", {TEAMS: b"from a"})
        real = packs._replace

        def replace(tmp, dest):
            if dest == self.romfs / TEAMS:
                raise OSError("cut")
            real(tmp, dest)
        with mock.patch("app.packs._replace", side_effect=replace), self.assertRaises(OSError):
            self.run_sync("a")
        self.assertEqual(self.game_bytes(TEAMS), GAME_FILES[TEAMS])
        self.assertEqual([p.name for p in self.romfs.rglob("*.modtmp")], [])
        self.run_sync("a")
        self.assertEqual(self.game_bytes(TEAMS), b"from a")

    def test_written_but_not_recorded_is_not_foreign(self):
        self.pack("a", {TEAMS: b"from a"})
        self.run_sync("a")
        path = self.layer_dir() / "layer.json"
        data = json.loads(path.read_text())
        data["files"][TEAMS]["built"] = packs.sha256_bytes(GAME_FILES[TEAMS])
        data["files"][TEAMS]["pending"] = packs.sha256_bytes(b"from a")
        path.write_text(json.dumps(data))
        self.run_sync()   # an interrupted run's record: the game holds the pending file
        self.assertEqual(self.game_bytes(TEAMS), GAME_FILES[TEAMS])

    def test_mod_state_on_off_older_partly(self):
        self.pack("a", {TEAMS: b"from a", PLAYERS: b"a players"})
        self.assertEqual(self.state("a", "a"), "off")
        self.run_sync("a")
        self.assertEqual(self.state("a", "a"), "on")
        self.assertEqual(self.state("a"), "older")   # recorded, no longer wanted
        (self.settings.mods / "a" / "romfs" / TEAMS).write_bytes(b"from a, v2")
        packs.forget_hashes()
        self.assertEqual(self.state("a", "a"), "older")
        self.run_sync("a")
        self.assertEqual(self.state("a", "a"), "on")
        self.pack("b", {TEAMS: b"from b"})
        by_id = {m.id: m for m in self.all_mods()}
        self.assertEqual(layer.mod_state(self.settings, by_id["a"], [by_id["a"], by_id["b"]]), "older")
        (self.settings.mods / "a" / "romfs" / OTHER).parent.mkdir(parents=True, exist_ok=True)
        (self.settings.mods / "a" / "romfs" / OTHER).write_bytes(b"new file")
        by_id = {m.id: m for m in self.all_mods()}
        self.assertEqual(layer.mod_state(self.settings, by_id["a"], [by_id["a"]]), "partly")

    def old_backup(self, mod_id, rel, pack_bytes):
        old = self.game / "mod-backups" / mod_id
        (old / "romfs" / rel).parent.mkdir(parents=True)
        (old / "romfs" / rel).write_bytes(GAME_FILES[rel])
        (old / "record.json").write_text(json.dumps({"mod": mod_id, "name": mod_id, "files": [
            {"path": rel, "original": packs.sha256_bytes(GAME_FILES[rel]),
             "pack": packs.sha256_bytes(pack_bytes)}]}))
        (self.romfs / rel).write_bytes(pack_bytes)
        packs.forget_hashes()
        return old

    def test_migrates_old_pack_backup(self):
        self.pack("a", {TEAMS: b"from a"})
        old = self.old_backup("a", TEAMS, b"from a")
        self.run_sync("a")
        self.assertFalse(old.exists())
        self.assertEqual((self.layer_dir() / "romfs" / TEAMS).read_bytes(), GAME_FILES[TEAMS])
        self.assertEqual(self.game_bytes(TEAMS), b"from a")
        self.run_sync()
        self.assertEqual(self.game_bytes(TEAMS), GAME_FILES[TEAMS])

    def test_migration_refuses_a_damaged_old_backup(self):
        self.pack("a", {TEAMS: b"from a"})
        old = self.old_backup("a", TEAMS, b"from a")
        (old / "romfs" / TEAMS).write_bytes(b"not the original")
        with self.assertRaises(layer.LayerError):
            self.run_sync("a")
        self.assertTrue(old.exists())
        self.assertFalse(self.layer_dir().exists())

    def test_restore_all_puts_stock_back(self):
        self.pack("a", {TEAMS: b"from a"})
        self.pack("b", {PLAYERS: b"from b"})
        self.run_sync("a", "b")
        layer.restore_all(self.settings, lambda line: None)
        for rel, data in GAME_FILES.items():
            self.assertEqual(self.game_bytes(rel), data)
        self.assertFalse(self.layer_dir().exists())
        self.assertEqual(self.tsv_sizes()["/" + TEAMS], len(GAME_FILES[TEAMS]))

    def test_restore_all_says_what_it_put_back(self):
        lines = []
        layer.restore_all(self.settings, lines.append)        # nothing recorded: nothing to put back
        self.assertFalse(any(line.startswith("0 ") for line in lines), lines)
        self.assertIn("No more game files needed putting back.", lines)
        self.pack("a", {TEAMS: b"from a"})
        self.run_sync("a")
        lines = []
        layer.restore_all(self.settings, lines.append)
        self.assertIn("1 original game file put back.", lines)

    def test_mark_mergeable_uses_sizes(self):
        self.pack("a", {PLAYERS: b"XXAAAAAA"})
        self.pack("b", {PLAYERS: b"AAAAAAYY"})
        by_id = {m.id: m for m in self.all_mods()}
        plan = layer.targets([by_id["a"], by_id["b"]])
        layer.mark_mergeable(plan, {PLAYERS: 8})
        self.assertTrue(plan[PLAYERS].merged)
        layer.mark_mergeable(plan, {PLAYERS: 9})
        self.assertFalse(plan[PLAYERS].merged)

    # ---- review round 1 ----
    def failing_put(self, fail_on):
        """A _put that raises on the Nth non-durable (game) write, counting from 1."""
        real, count = packs._put, [0]

        def put(src, dest, durable=False):
            if not durable:
                count[0] += 1
                if count[0] == fail_on:
                    raise OSError("cut")
            real(src, dest, durable)
        return mock.patch("app.packs._put", side_effect=put)

    def test_two_interrupted_runs_with_different_inputs_then_success(self):
        self.pack("a", {TEAMS: b"from a"})
        self.pack("b", {PLAYERS: b"from b"})
        with self.failing_put(2), self.assertRaises(OSError):   # TEAMS written, PLAYERS not
            self.run_sync("a", "b")
        self.assertEqual(self.game_bytes(TEAMS), b"from a")
        (self.settings.mods / "a" / "romfs" / TEAMS).write_bytes(b"from a v2")
        packs.forget_hashes()
        with self.failing_put(1), self.assertRaises(OSError):   # fails before anything is written
            self.run_sync("a", "b")
        self.run_sync("a", "b")
        self.assertEqual(self.game_bytes(TEAMS), b"from a v2")
        self.assertEqual(self.game_bytes(PLAYERS), b"from b")
        self.run_sync()
        for rel, data in GAME_FILES.items():
            self.assertEqual(self.game_bytes(rel), data)

    def test_pack_updated_since_install_migrates(self):
        self.pack("a", {TEAMS: b"new pack bytes"})
        old = self.old_backup("a", TEAMS, b"old pack")
        self.run_sync("a")
        self.assertFalse(old.exists())
        self.assertEqual(self.game_bytes(TEAMS), b"new pack bytes")
        self.run_sync()
        self.assertEqual(self.game_bytes(TEAMS), GAME_FILES[TEAMS])

    def test_switched_off_pack_with_foreign_game_file_refuses(self):
        self.pack("a", {TEAMS: b"from a"})
        old = self.old_backup("a", TEAMS, b"from a")
        (self.romfs / TEAMS).write_bytes(b"a game update")
        packs.forget_hashes()
        before = self.snapshot()
        by_id = {m.id: m for m in self.all_mods()}
        with self.assertRaises(layer.LayerError):
            layer.sync(self.settings, [], lambda line: None, all_mods=list(by_id.values()))
        with self.assertRaises(layer.LayerError):   # a pack that is not in the library at all
            layer.sync(self.settings, [], lambda line: None)
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(old.exists())
        self.assertFalse(self.layer_dir().exists())

    def test_stray_backup_message_names_the_one_file(self):
        self.pack("a", {TEAMS: b"from a"})
        stray = self.layer_dir() / "romfs" / TEAMS
        stray.parent.mkdir(parents=True)
        stray.write_bytes(b"something else")
        with self.assertRaises(layer.LayerError) as ctx:
            self.run_sync("a")
        self.assertIn("delete that one backup file", str(ctx.exception))
        self.assertEqual(self.game_bytes(TEAMS), GAME_FILES[TEAMS])

    def test_dropped_file_already_original_needs_no_backup(self):
        self.pack("a", {TEAMS: b"from a"})
        self.run_sync("a")
        (self.romfs / TEAMS).write_bytes(GAME_FILES[TEAMS])   # the original is back already
        (self.layer_dir() / "romfs" / TEAMS).unlink()
        packs.forget_hashes()
        self.run_sync()
        self.assertEqual(self.game_bytes(TEAMS), GAME_FILES[TEAMS])
        self.assertFalse(self.layer_dir().exists())

    def test_recorded_file_missing_from_game_is_rebuilt(self):
        self.pack("a", {TEAMS: b"from a"})
        self.run_sync("a")
        (self.romfs / TEAMS).unlink()
        packs.forget_hashes()
        self.run_sync("a")
        self.assertEqual(self.game_bytes(TEAMS), b"from a")
        self.run_sync()
        self.assertEqual(self.game_bytes(TEAMS), GAME_FILES[TEAMS])

    def test_recorded_built_is_the_games_real_hash(self):
        self.pack("a", {TEAMS: b"from a"})
        self.run_sync("a")
        entry = json.loads((self.layer_dir() / "layer.json").read_text())["files"][TEAMS]
        self.assertEqual(entry["built"], packs.file_hash(self.romfs / TEAMS, fresh=True))
        self.assertNotIn("pending", entry)

    def test_old_pack_record_is_removed_first(self):
        self.pack("a", {TEAMS: b"from a"})
        old = self.old_backup("a", TEAMS, b"from a")
        real = layer.shutil.rmtree
        seen = []

        def spy(path, *args, **kw):
            seen.append((Path(path), (Path(path) / "record.json").exists()))
            real(path, *args, **kw)
        with mock.patch("app.layer.shutil.rmtree", side_effect=spy):
            self.run_sync("a")
        self.assertIn((old, False), seen)

    def test_restore_all_moves_old_pack_backups_first(self):
        self.pack("a", {TEAMS: b"from a"})
        self.old_backup("a", TEAMS, b"from a")
        layer.restore_all(self.settings, lambda line: None, self.all_mods())
        self.assertEqual(self.game_bytes(TEAMS), GAME_FILES[TEAMS])
        self.assertFalse((self.game / "mod-backups" / "a").exists())
        self.assertFalse(self.layer_dir().exists())

    def test_mod_state_older_when_recorded_on_files_it_no_longer_has(self):
        self.pack("a", {TEAMS: b"from a"})
        self.run_sync("a")
        (self.settings.mods / "a" / "romfs" / TEAMS).unlink()
        (self.settings.mods / "a" / "romfs" / PLAYERS).write_bytes(b"a players")
        self.assertEqual(self.state("a", "a"), "older")
