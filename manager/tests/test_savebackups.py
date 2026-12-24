"""app/savebackups.py: the automatic copies of the saves, and putting one back. Every profile here is made up."""
import dataclasses
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from app import config, savebackups

UID = "0123456789abcdef0123456789abcdef"
SAVES = {"account.uid": b"x" * 16, "playtime.txt": b"total_seconds 5\n", "tutorials-seen.txt": b"RTTS_Goals\n",
         f"save/{UID}/CARR0001/SAVE_000": b"career one" * 50, f"save/{UID}/CARR0001/SAVEINFO": b"info",
         f"save/{UID}/SETT0001/SAVE_000": b"settings", "cache/0/PXP_SAVE.BIN": b"xp", "cache/0/INV_81": b"inventory",
         "offline-packages/state.json": b"{}", "offline-packages/dd-state.json": b'{"team": 1}',
         "something-new.dat": b"a file of a later Fastball"}
REST = {"profile.lock": b"", "temp/x": b"t", "save-tx/work/CARR0001/SAVE_000": b"working copy",
        "save-backup/20260101-000000-000/CARR0001/SAVE_000": b"older", "save-before-import/2026/CARR/SAVE_000": b"old",
        "cache/0/UI_DOWNLOAD/card.png": b"picture" * 1000, "cache/0/User_LIVE_ROSTERS.zip": b"zip",
        "cache/0/TEXTURE_CACHE.XML": b"<x/>", "cache/0/FS_Debug": b"d", "shot-15.png": b"png", "shot-15-1-hdr.png": b"png",
        "offline-packages/cert.pem": b"cert", "offline-packages/key.pem": b"key",
        "offline-packages/dd-trace/2026/1.json": b"trace"}


def fill(folder: Path, files: dict) -> None:
    for rel, data in files.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_bytes(data)


def tree(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(Path(folder).rglob("*")) if p.is_file()}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.game = self.root / "MLB The Show 26"
        self.profile = self.game / "profile"
        fill(self.profile, {**SAVES, **REST})
        self.settings = dataclasses.replace(config.Settings(), game=self.game, state=self.root / "state")
        self.log = []

    def make(self, profile=None, why="before a test", **more):
        return savebackups.make(self.settings, profile or self.profile, why, self.log.append, **more)

    def change(self, text):
        (self.profile / "playtime.txt").write_text(text)

    def autos(self):
        folder = self.game / savebackups.FOLDER
        return sorted(p.name for p in folder.iterdir() if p.is_dir()) if folder.is_dir() else []

    def restore(self, backup_id, **more):
        return savebackups.restore(self.settings, self.profile, backup_id, self.log.append, **more)

    def first_id(self):
        return savebackups.listing(self.settings, self.profile)[0]["id"]


class MakeTests(Case):
    def test_the_saves_are_copied_and_what_the_game_makes_again_is_not(self):
        path = self.make()
        self.assertEqual(path.parent, self.game / savebackups.FOLDER)
        self.assertRegex(path.name, r"^profile-auto-\d{8}-\d{6}$")
        got = tree(path)
        got.pop(savebackups.MARK)
        self.assertEqual(got, SAVES)
        self.assertEqual(tree(self.profile), {**SAVES, **REST})   # the profile itself is only read

    def test_a_finished_save_that_waits_is_the_newest_one_and_is_kept(self):
        fill(self.profile, {"save-tx/ready-0000000004/CARR0001/SAVE_000": b"newest"})
        self.assertIn("save-tx/ready-0000000004/CARR0001/SAVE_000", tree(self.make()))

    def test_nothing_changed_makes_no_second_one(self):
        self.assertIsNotNone(self.make())
        self.assertIsNone(self.make())
        fill(self.profile, {"cache/0/UI_DOWNLOAD/new.png": b"1", "shot-9.png": b"2"})
        self.assertIsNone(self.make())   # none of that is in a backup
        self.change("total_seconds 9\n")
        self.assertIsNotNone(self.make())
        self.assertEqual(len(self.autos()), 2)

    def test_a_backup_that_lost_a_file_does_not_count(self):
        (self.make() / "account.uid").unlink()
        self.assertIsNotNone(self.make())

    def test_no_profile_or_an_empty_one_is_nothing_to_back_up(self):
        self.assertIsNone(self.make(self.game / "profile-none"))
        (self.game / "profile-empty").mkdir()
        self.assertIsNone(self.make(self.game / "profile-empty"))
        self.assertEqual(self.autos(), [])

    def test_the_newest_five_stay_and_nothing_else_is_ever_deleted(self):
        folder = self.game / savebackups.FOLDER
        fill(folder / "profile-auto-20200101-000000", {"mine.txt": b"no marker"})
        fill(folder / "my own copy", {savebackups.MARK: b'{"kind": "auto", "profile": "profile"}'})
        fill(self.game / "profile-backup-20200101-000000", {"account.uid": b"the player's"})
        other = self.game / "profile-other"
        fill(other, SAVES)
        self.make(other)
        made = []
        for n in range(8):
            self.change(f"total_seconds {n}\n")
            made.append(self.make().name)
        names = self.autos()
        self.assertEqual([n for n in names if n in made], sorted(made[-5:]))
        self.assertIn("profile-auto-20200101-000000", names)
        self.assertIn("my own copy", names)
        self.assertEqual(sum(n.startswith("profile-other-auto-") for n in names), 1)
        self.assertTrue((self.game / "profile-backup-20200101-000000" / "account.uid").exists())

    def test_a_clock_that_went_back_does_not_delete_the_new_one(self):
        with mock.patch.object(savebackups.time, "time", return_value=4e9):
            for n in range(5):
                self.change(f"total_seconds {n}\n")
                self.make()
        self.change("total_seconds 77\n")
        self.assertTrue(self.make().is_dir())

    def test_the_order_is_by_a_counter_not_the_clock(self):
        with mock.patch.object(savebackups.time, "time", return_value=4e9):   # the PC's clock ran ahead for a while
            for n in range(5):
                self.change(f"total_seconds {n}\n")
                self.make()
        for n in range(3):
            self.change(f"total_seconds 7{n}\n")
            self.make(why=f"later {n}")
        self.assertEqual(savebackups.last(self.settings, self.profile)["why"], "later 2")
        self.assertEqual([b["why"] for b in savebackups.listing(self.settings, self.profile)][:3], ["later 2", "later 1", "later 0"])
        self.assertEqual(len(self.autos()), 5)

    def test_a_copy_that_lost_a_file_on_the_way_is_no_backup(self):
        real = savebackups._copy

        def loses(src, dst, **more):
            real(src, dst, **more)
            if dst.name == "account.uid":
                dst.unlink()   # as another manager's clearing up did
        with mock.patch.object(savebackups, "_copy", loses), self.assertRaises(savebackups.BackupError):
            self.make()
        self.assertEqual(self.autos(), [])

    def test_a_copy_that_lost_its_marker_is_no_backup(self):
        real = savebackups._copy

        def loses(src, dst, **more):
            real(src, dst, **more)
            for mark in (self.game / savebackups.FOLDER).glob("*/" + savebackups.MARK):
                mark.unlink()
        with mock.patch.object(savebackups, "_copy", loses), self.assertRaises(savebackups.BackupError):
            self.make()
        self.assertEqual(self.autos(), [])

    def test_two_managers_take_turns(self):
        with savebackups._Lock(self.settings), mock.patch.object(savebackups, "PATIENCE", 0.2):
            with self.assertRaises(savebackups.BackupError) as caught:
                self.make()
            self.assertIn("another copy of the manager", str(caught.exception))
            with self.assertRaises(savebackups.BackupError):
                self.restore("auto:x")
        self.assertIsNotNone(self.make())

    def test_play_does_not_wait_for_the_disk_at_every_file(self):
        with mock.patch.object(savebackups.os, "fsync", wraps=os.fsync) as fsync:
            self.make()
        self.assertEqual(fsync.call_count, 1)   # the marker

    def test_old_leftovers_go_before_the_room_is_measured(self):
        left = self.game / savebackups.FOLDER / "profile-auto-20260101-000000.partial"
        fill(left, {savebackups.MARK: json.dumps({"kind": "auto", "profile": "profile"}).encode(), "x": b"1"})
        (left.parent / "profile-auto-20260101-000001.partial").mkdir()   # stopped before the marker was written
        with mock.patch.object(savebackups.shutil, "disk_usage",
                               side_effect=lambda _p: SimpleNamespace(free=0 if left.exists() else 1e12)):
            self.assertIsNotNone(self.make())
        self.assertEqual(len(self.autos()), 1)

    def test_no_room(self):
        with mock.patch.object(savebackups.shutil, "disk_usage", return_value=SimpleNamespace(free=3_000_000)):
            with self.assertRaises(savebackups.BackupError) as caught:
                self.make()
        self.assertIn("3 MB free", str(caught.exception))
        self.assertEqual(self.autos(), [])

    def test_a_failed_copy_leaves_nothing_and_the_next_one_works(self):
        with mock.patch.object(savebackups.shutil, "copyfileobj", side_effect=OSError("disk trouble")):
            with self.assertRaises(savebackups.BackupError) as caught:
                self.make()
        self.assertNotIn("\n", str(caught.exception))
        self.assertEqual(self.autos(), [])
        self.assertIsNotNone(self.make())

    def test_a_copy_that_was_cut_short_is_no_backup_and_goes_away(self):
        folder = self.game / savebackups.FOLDER
        fill(folder / "profile-auto-20260101-000000.partial",
             {savebackups.MARK: json.dumps({"kind": "auto", "profile": "profile"}).encode(), "account.uid": b"half"})
        fill(folder / "profile-auto-20260101-000001.partial", {"account.uid": b"no marker: not ours to delete"})
        self.assertEqual(savebackups.listing(self.settings, self.profile), [])
        self.make()
        self.assertFalse((folder / "profile-auto-20260101-000000.partial").exists())
        self.assertTrue((folder / "profile-auto-20260101-000001.partial").exists())

    def test_saves_that_change_while_they_are_copied(self):
        real = savebackups.scan
        seen = []

        def moving(folder):
            seen.append(1)
            self.change(f"total_seconds {len(seen)}{'0' * len(seen)}\n")
            return real(folder)
        with mock.patch.object(savebackups, "scan", moving), self.assertRaises(savebackups.BackupError):
            self.make()
        self.assertEqual(self.autos(), [])

    @unittest.skipUnless(os.name == "nt", "Windows locks")
    def test_a_profile_a_game_uses_is_not_copied(self):
        import ctypes
        create = ctypes.windll.kernel32.CreateFileW
        create.restype = ctypes.c_void_p
        handle = create(str(self.profile / "profile.lock"), 0xC0000000, 0, None, 4, 0, None)   # as the game holds it
        try:
            with self.assertRaises(savebackups.BackupError):
                self.make()
        finally:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))

    def test_a_profile_of_the_players_own_choice(self):
        away = self.root / "other drive" / "my saves"
        fill(away, SAVES)
        path = self.make(away)
        self.assertEqual(path.parent, self.game / savebackups.FOLDER)
        self.assertRegex(path.name, r"^my saves-auto-")
        self.assertEqual(savebackups.listing(self.settings, self.profile), [])
        self.assertEqual(len(savebackups.listing(self.settings, away)), 1)

    def test_two_profiles_of_one_name_are_kept_apart(self):
        away = self.root / "away" / "profile"
        fill(away, SAVES)
        self.make(away)
        self.make()
        self.assertEqual([len(savebackups.listing(self.settings, p)) for p in (away, self.profile)], [1, 1])

    def test_a_game_folder_that_was_moved_keeps_its_backups(self):
        self.make()
        moved = self.root / "moved"
        self.game.rename(moved)
        settings = dataclasses.replace(self.settings, game=moved)
        self.assertEqual(len(savebackups.listing(settings, moved / "profile")), 1)


class WhenTests(Case):
    def mods(self, **versions):
        return [SimpleNamespace(id=k, version=v, profile="own" if k == "bundle" else None) for k, v in versions.items()]

    def play(self, selected, all_mods, profile=None):
        warning, started = savebackups.before_play(self.settings, all_mods, selected, profile or self.profile,
                                                   self.log.append)
        started()
        return warning

    def test_play_makes_one_when_the_mods_that_are_on_change(self):
        both = self.mods(a="1", b="1")
        self.assertEqual(self.play({"a"}, both), "")
        self.assertEqual(len(self.autos()), 1)
        self.change("total_seconds 6\n")
        self.play({"a"}, both)
        self.assertEqual(len(self.autos()), 1)   # the same mods
        self.play({"a", "b"}, both)
        self.assertEqual(len(self.autos()), 2)
        self.change("total_seconds 7\n")
        self.play({"a", "b"}, self.mods(a="1", b="2"))   # a new version of one
        self.assertEqual(len(self.autos()), 3)

    def test_a_play_that_did_not_start_the_game_does_not_count(self):
        savebackups.before_play(self.settings, self.mods(a="1"), {"a"}, self.profile, self.log.append)
        self.change("total_seconds 6\n")
        self.play({"a"}, self.mods(a="1"))
        self.assertEqual(len(self.autos()), 2)

    def test_play_goes_on_when_it_fails_and_tries_again_next_time(self):
        with mock.patch.object(savebackups, "make", side_effect=savebackups.BackupError("the drive is full.")):
            said = self.play({"a"}, self.mods(a="1"))
        self.assertEqual(said, "Your saves were not backed up this time: the drive is full.")
        self.assertEqual(self.play({"a"}, self.mods(a="1")), "")
        self.assertEqual(len(self.autos()), 1)

    def test_even_an_unexpected_failure_never_stops_play(self):
        with mock.patch.object(savebackups, "make", side_effect=RuntimeError("odd")):
            self.assertIn("odd", self.play({"a"}, self.mods(a="1")))

    def test_switched_off(self):
        self.settings.auto_save_backups = False
        self.assertEqual(self.play({"a"}, self.mods(a="1")), "")
        savebackups.before_change(self.settings, self.mods(a="1"), "before x", self.log.append)
        self.assertEqual(self.autos(), [])

    def test_the_player_is_told_while_it_runs(self):
        told = []
        for _ in range(2):
            _said, started = savebackups.before_play(self.settings, self.mods(a="1"), {"a"}, self.profile, self.log.append,
                                                     tell=lambda: told.append(len(self.autos())))
            started()
        self.assertEqual(told, [0])   # before the copy, and not when there is none to make

    def test_a_change_of_the_game_covers_every_profile(self):
        fill(self.game / "profile-bundle", SAVES)
        fill(self.game / "profile-gone", SAVES)   # of a mod that is not here
        savebackups.before_change(self.settings, self.mods(bundle="1"), "before x", self.log.append)
        self.assertEqual([n.split("-auto-")[0] for n in self.autos()], ["profile", "profile-bundle"])
        away = self.root / "away"
        fill(away, SAVES)
        self.settings.profile_override = away
        savebackups.before_change(self.settings, self.mods(bundle="1"), "before x", self.log.append)
        self.assertEqual([n.split("-auto-")[0] for n in self.autos()], ["away", "profile", "profile-bundle"])

    def test_a_change_of_the_game_is_told_of_a_failure(self):
        with mock.patch.object(savebackups.shutil, "disk_usage", return_value=SimpleNamespace(free=0)), \
                self.assertRaises(savebackups.BackupError):
            savebackups.before_change(self.settings, [], "before x", self.log.append)

    def test_the_last_one(self):
        self.assertIsNone(savebackups.last(self.settings, self.profile))
        self.make(why="before Fastball was updated")
        last = savebackups.last(self.settings, self.profile)
        self.assertEqual(last["why"], "before Fastball was updated")
        self.assertGreater(last["when"], 1e9)


class RestoreTests(Case):
    def setUp(self):
        super().setUp()
        self.make()
        self.old = first = self.first_id()
        fill(self.profile, {f"save/{UID}/CARR0001/SAVE_000": b"changed", f"save/{UID}/CARR0002/SAVE_000": b"new career",
                            "save-tx/ready-0000000009/CARR0001/SAVE_000": b"would win over the backup"})
        self.now = tree(self.profile)
        self.assertTrue(first.startswith("auto:"))

    def saves(self):
        return {k: v for k, v in tree(self.profile).items() if k not in REST}

    def test_the_saves_come_back_whole_and_the_pictures_stay(self):
        self.restore(self.old)
        self.assertEqual(self.saves(), SAVES)
        got = tree(self.profile)
        for rel in ("cache/0/UI_DOWNLOAD/card.png", "offline-packages/key.pem", "shot-15.png",
                    "save-backup/20260101-000000-000/CARR0001/SAVE_000", "save-before-import/2026/CARR/SAVE_000"):
            self.assertIn(rel, got)
        self.assertFalse(any(k.startswith("save-tx/") for k in got))   # a waiting save would win over the restored one
        self.assertEqual([p.name for p in self.game.iterdir() if p.name.startswith("profile")], ["profile"])

    def test_the_present_saves_are_backed_up_first(self):
        self.restore(self.old)
        backups = savebackups.listing(self.settings, self.profile)
        self.assertEqual(len(backups), 2)
        self.assertEqual(backups[0]["why"], "before a backup was put back")
        self.restore(backups[0]["id"])
        self.assertEqual(tree(self.profile)[f"save/{UID}/CARR0002/SAVE_000"], b"new career")

    def test_also_with_the_automatic_ones_switched_off(self):
        self.settings.auto_save_backups = False
        self.restore(self.old)
        self.assertEqual(len(self.autos()), 2)

    def test_without_a_backup_of_the_present_saves_nothing_happens(self):
        with mock.patch.object(savebackups, "_make", side_effect=savebackups.BackupError("the drive is full.")), \
                self.assertRaises(savebackups.BackupError):
            self.restore(self.old)
        self.assertEqual(tree(self.profile), self.now)

    def test_the_oldest_of_five_can_be_restored(self):
        for n in range(4):
            self.change(f"total_seconds {n}\n")
            self.make()
        self.change("total_seconds 99\n")
        self.restore(self.old)
        self.assertEqual(self.saves(), SAVES)
        self.assertIn(self.old.split(":")[1], self.autos())

    def test_a_backup_the_player_made(self):
        shutil.copytree(self.profile, self.game / "profile-backup-20260102-030405")
        shutil.copytree(self.profile, self.game / "profile-rtts-backup-20260102-030405")   # of another profile
        yours = [b for b in savebackups.listing(self.settings, self.profile) if b["yours"]]
        self.assertEqual([b["id"] for b in yours], ["yours:profile-backup-20260102-030405"])
        fill(self.profile, {f"save/{UID}/CARR0002/SAVE_000": b"later"})
        self.restore(yours[0]["id"])
        self.assertEqual(tree(self.profile)[f"save/{UID}/CARR0002/SAVE_000"], b"new career")
        self.assertTrue((self.game / "profile-backup-20260102-030405" / "account.uid").exists())

    def test_a_profile_that_is_gone(self):
        shutil.rmtree(self.profile)
        self.restore(self.old)
        self.assertEqual(self.saves(), SAVES)

    def test_ids_that_are_no_backup(self):
        for bad in (None, 5, "", "auto:", "auto:../profile", "yours:..", "yours:profile", "auto:nothing",
                    r"auto:C:\Windows", "auto:profile-auto-20200101-000000"):
            with self.subTest(bad), self.assertRaises(savebackups.BackupError):
                self.restore(bad)
        self.assertEqual(tree(self.profile), self.now)

    def test_a_damaged_backup_is_refused(self):
        (self.game / savebackups.FOLDER / self.old.split(":")[1] / "account.uid").unlink()
        with self.assertRaises(savebackups.BackupError):
            self.restore(self.old)
        self.assertEqual(tree(self.profile), self.now)

    def test_cut_short_anywhere_leaves_the_old_or_the_new_saves(self):
        """The power goes at every rename, copy, link and delete in turn; the next start of the manager settles it."""
        class Cut(BaseException):
            pass
        steps = done = 0
        while not done:
            steps += 1
            fresh = self.root / f"try{steps}"
            shutil.copytree(self.game, fresh)
            settings = dataclasses.replace(self.settings, game=fresh)
            left = [steps]

            def cut(real):
                def call(*args, **kwargs):
                    left[0] -= 1
                    if left[0] == 0:
                        raise Cut
                    if left[0] < 0:
                        raise Cut   # a process that is gone does nothing more
                    return real(*args, **kwargs)
                return call
            patches = [mock.patch.object(savebackups, name, cut(getattr(savebackups, name)))
                       for name in ("_rename", "_copy", "_link", "_remove", "_write")]
            for p in patches:
                p.start()
            try:
                savebackups.restore(settings, fresh / "profile", self.old, self.log.append)
                done = 1
            except Cut:
                pass
            finally:
                for p in patches:
                    p.stop()
            savebackups.finish(settings, self.log.append)
            got = tree(fresh / "profile")
            old = {k: v for k, v in self.now.items() if k not in REST}
            self.assertIn({k: v for k, v in got.items() if k not in REST}, (old, SAVES), f"step {steps}")
            self.assertIn("cache/0/UI_DOWNLOAD/card.png", got)
            self.assertEqual([p.name for p in fresh.iterdir() if p.name.startswith("profile")], ["profile"], f"step {steps}")
            shutil.rmtree(fresh)
        self.assertGreater(steps, 20)

    def test_a_game_that_began_a_new_profile_in_between_loses_nothing(self):
        real = savebackups._rename

        def stop(src, dst):
            if str(src).endswith(savebackups.STAGED):
                raise KeyboardInterrupt
            real(src, dst)
        with mock.patch.object(savebackups, "_rename", stop), self.assertRaises(KeyboardInterrupt):
            self.restore(self.old)
        self.assertFalse(self.profile.exists())
        fill(self.profile, {"account.uid": b"a new one"})
        savebackups.finish(self.settings, self.log.append)
        self.assertEqual(self.saves(), SAVES)
        [kept] = self.game.glob("profile-backup-*")
        self.assertEqual(tree(kept), {"account.uid": b"a new one"})

    def test_the_saves_of_a_moment_ago_are_never_the_ones_deleted(self):
        with mock.patch.object(savebackups.time, "time", return_value=4e9):
            for n in range(5):
                self.change(f"total_seconds {n}\n")
                self.make()
        for changed in (True, False):   # False: the present saves are in a backup already, so none is made
            with self.subTest(changed):
                oldest = savebackups.listing(self.settings, self.profile)[-1]["id"]
                if changed:
                    fill(self.profile, {f"save/{UID}/CARR0009/SAVE_000": b"of a moment ago"})
                now = {k: v for k, v in tree(self.profile).items() if not savebackups.leave_out(k)}
                self.restore(oldest)
                held = []
                for path in (self.game / savebackups.FOLDER).glob("profile-auto-*"):
                    held.append({k: v for k, v in tree(path).items() if k != savebackups.MARK})
                self.assertIn(now, held)
                self.assertEqual(len(held), 5)
                self.make()

    def test_a_new_profile_in_the_way_of_both_renames_costs_nothing(self):
        real = savebackups._rename

        def rename(src, dst):
            # the old saves are aside, the new ones not in place: the game is started by hand. By name: restore() names
            # the folder in full where TEMP may be a short 8.3 path (GitHub's PCs)
            if Path(dst).name == self.profile.name:
                fill(self.profile, {"account.uid": b"a new one"})
                raise PermissionError("in use")
            real(src, dst)
        old = tree(self.profile)
        with mock.patch.object(savebackups, "_rename", rename), self.assertRaises(savebackups.BackupError):
            self.restore(self.old)
        self.assertEqual(tree(Path(f"{self.profile}{savebackups.ASIDE}")), old)
        savebackups.finish(self.settings, self.log.append)
        self.assertEqual(self.saves(), SAVES)
        [kept] = self.game.glob("profile-backup-*")
        self.assertEqual(tree(kept), {"account.uid": b"a new one"})

    def cut_between_the_renames(self, profile=None):
        profile = profile or self.profile
        real = savebackups._rename

        def stop(src, dst):
            if str(src).endswith(savebackups.STAGED):
                raise KeyboardInterrupt
            real(src, dst)
        with mock.patch.object(savebackups, "_rename", stop), self.assertRaises(KeyboardInterrupt):
            savebackups.restore(self.settings, profile, savebackups.listing(self.settings, profile)[0]["id"], self.log.append)
        self.assertFalse(profile.exists())

    def test_a_damaged_note_while_the_saves_are_aside(self):
        for text in (b"", b"\0" * 60, b"{"):
            with self.subTest(text):
                self.cut_between_the_renames()
                (self.game / savebackups.FOLDER / savebackups.NOTE).write_bytes(text)
                savebackups.finish(self.settings, self.log.append)
                self.assertEqual(tree(self.profile), self.now)   # the old ones: whether the new were whole is not known
                self.assertEqual([p.name for p in self.game.iterdir() if p.name.startswith("profile")], ["profile"])

    def test_a_lock_that_cannot_be_opened_is_a_sentence_and_no_crash(self):
        self.cut_between_the_renames()
        with mock.patch.object(savebackups._Lock, "__enter__", side_effect=PermissionError("held")), \
                self.assertRaises(savebackups.BackupError) as said:
            savebackups.finish(self.settings, self.log.append)
        self.assertIn("not finished", str(said.exception))
        savebackups.finish(self.settings, self.log.append)   # and it goes on once nothing holds it
        self.assertTrue(self.profile.is_dir())

    def test_before_a_change_a_cut_restore_is_ended_first(self):
        self.cut_between_the_renames()
        with mock.patch.object(savebackups, "_finish", side_effect=savebackups.BackupError("held")), \
                self.assertRaises(savebackups.BackupError):   # so that the page asks, instead of going on without a copy
            savebackups.before_change(self.settings, [], "before a test", self.log.append)
        savebackups.before_change(self.settings, [], "before a test", self.log.append)
        self.assertTrue(self.profile.is_dir())
        self.assertFalse((self.game / savebackups.FOLDER / savebackups.NOTE).exists())

    def test_a_drive_that_is_not_connected_keeps_the_note(self):
        away = self.root / "stick" / "saves"
        fill(away, SAVES)
        self.settings.profile_override = away
        self.make(away)
        self.cut_between_the_renames(away)
        (self.root / "stick").rename(self.root / "unplugged")
        note = self.game / savebackups.FOLDER / savebackups.NOTE
        for damaged in (False, True):
            if damaged:
                note.write_bytes(b"")
            with self.assertRaises(savebackups.BackupError):
                savebackups.finish(self.settings, self.log.append)
            self.assertTrue(note.exists())
        (self.root / "unplugged").rename(self.root / "stick")
        savebackups.finish(self.settings, self.log.append)
        self.assertEqual(tree(away), SAVES)
        self.assertFalse(note.exists())

    def test_saves_on_a_missing_drive_do_not_stop_a_game_with_others(self):
        away = self.root / "stick" / "saves"
        fill(away, SAVES)
        self.settings.profile_override = away
        self.make(away)
        self.cut_between_the_renames(away)
        (self.root / "stick").rename(self.root / "unplugged")
        self.settings.profile_override = None
        savebackups.finish(self.settings, self.log.append, playing=self.profile)
        self.assertTrue((self.game / savebackups.FOLDER / savebackups.NOTE).exists())
        with self.assertRaises(savebackups.BackupError):   # its note is still needed, so no other restore begins
            self.restore(self.first_id())
        self.assertEqual(tree(self.profile), self.now)

    def test_a_new_profile_never_counts_as_the_restored_one(self):
        self.cut_between_the_renames()
        shutil.rmtree(Path(f"{self.profile}{savebackups.STAGED}"))
        fill(self.profile, {"account.uid": b"a new one"})
        savebackups.finish(self.settings, self.log.append)
        self.assertEqual(tree(self.profile), self.now)

    def test_a_read_only_file_blocks_nothing(self):
        import stat
        for rel in ("shot-15.png", "cache/0/UI_DOWNLOAD/card.png", "profile.lock"):
            (self.profile / rel).chmod(stat.S_IREAD)
        for _ in range(2):
            self.restore(self.old)
            self.assertEqual([p.name for p in self.game.iterdir() if p.name.startswith("profile")], ["profile"])
        for path in self.game.rglob("*"):
            if path.is_file():
                path.chmod(stat.S_IWRITE)

    def test_a_restore_is_on_the_disk_when_it_is_done(self):
        with mock.patch.object(savebackups.os, "fsync", wraps=os.fsync) as fsync:
            self.restore(self.old)
        self.assertGreaterEqual(fsync.call_count, 2 * len(SAVES))   # the present saves' backup, and the restored ones

    def test_a_file_that_is_held_leaves_the_old_saves(self):
        def held(src, dst):
            raise PermissionError("in use")
        with mock.patch.object(savebackups, "_rename", held), self.assertRaises(savebackups.BackupError):
            self.restore(self.old)
        savebackups.finish(self.settings, self.log.append)
        self.assertEqual(tree(self.profile), self.now)

    def test_folders_of_those_names_that_are_not_ours_stay(self):
        fill(self.game / ("profile" + savebackups.STAGED), {"mine.txt": b"1"})
        with self.assertRaises(savebackups.BackupError):
            self.restore(self.old)
        self.assertTrue((self.game / ("profile" + savebackups.STAGED) / "mine.txt").exists())
        self.assertEqual(tree(self.profile), self.now)

    def test_a_damaged_note_of_a_restore_deletes_nothing(self):
        note = self.game / savebackups.FOLDER / savebackups.NOTE
        for text in ("", "{", "[]", '{"profile": 5}', json.dumps({"profile": str(self.root / "elsewhere"), "phase": "x"})):
            note.write_text(text)
            savebackups.finish(self.settings, self.log.append)
            self.assertEqual(tree(self.profile), self.now)


if __name__ == "__main__":
    unittest.main()
