"""Updating the manager in place: app/updater.py (the swap) and app/selfupdate.py (download, start, recover)."""
import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from app import config, releases, selfupdate, updater

REPO = "987G/fastball-mod-manager"


def put(root: Path, files: dict) -> None:
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")


def release_json(tag: str) -> str:
    return json.dumps({"repo": REPO, "tag": tag, "fastball": "0.2.1+74d3f93"})


def tree(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(root.rglob("*")) if p.is_file()}


class UpdaterCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manager = self.root / "manager"
        put(self.manager, {"app/__main__.py": "old", "app/gone.py": "old only", "web/app.js": "old",
                           "python/pythonw.exe": "py", "release.json": release_json("2026.11.9"),
                           "Show Mod Manager.exe": "old exe", "state/settings.json": "{}",
                           "state/logs/manager.log": "", "mods/a/mod.json": "{}", "builds/x": "b",
                           "runtime/r": "r", "notes.txt": "the player's own"})
        self.new = self.manager / updater.NEW
        put(self.new, {"app/__main__.py": "new", "web/app.js": "new", "python/pythonw.exe": "py2",
                       "release.json": release_json("2026.12.1"), "LICENSE": "MIT"})
        self.state = self.manager / "state"
        self.kept = {k: v for k, v in tree(self.manager).items()
                     if k.split("/")[0] in ("state", "mods", "builds", "runtime") or k == "notes.txt"}
        self.before = {k: v for k, v in tree(self.manager).items() if not k.startswith(updater.NEW)}


class SwapTests(UpdaterCase):
    def test_swap_keeps_state_and_mods(self):
        updater.swap(self.manager, self.new, self.state, lambda _t: None)
        now = tree(self.manager)
        for rel, data in self.kept.items():
            self.assertEqual(now[rel], data, rel)
        self.assertEqual(now["app/__main__.py"], "new")
        self.assertNotIn("app/gone.py", now)
        self.assertEqual(now["LICENSE"], "MIT")
        self.assertEqual(now["Show Mod Manager.exe"], "old exe")   # not in the release: left as it was
        self.assertFalse(self.new.exists())
        self.assertFalse((self.manager / updater.OLD).exists())
        self.assertFalse((self.state / updater.JOURNAL).exists())

    def test_the_players_own_zip_folders_are_never_replaced(self):
        self.assertTrue({"shared mods", "saved mods"} <= updater.KEEP)   # SHARE and SAVE AS ZIP write there

    def test_failed_swap_rolls_back(self):
        real = os.replace
        calls = []

        def flaky(src, dst):
            calls.append(src)
            if Path(src) == self.new / "python":
                raise PermissionError("in use")
            return real(src, dst)

        with mock.patch("os.replace", flaky), mock.patch.object(updater, "MOVE_TRIES", 1):
            with self.assertRaises(updater.UpdateError):
                updater.swap(self.manager, self.new, self.state, lambda _t: None)
        now = {k: v for k, v in tree(self.manager).items() if not k.startswith(updater.NEW)}
        self.assertEqual(now, self.before)
        self.assertTrue((self.new / "app" / "__main__.py").is_file())
        self.assertFalse((self.state / updater.JOURNAL).exists())

    def test_recover_after_crash(self):
        real = os.replace

        def crash(src, dst):
            if Path(src) == self.new / "release.json":
                raise KeyboardInterrupt   # the power goes: nothing catches it
            return real(src, dst)

        with mock.patch("os.replace", crash):
            with self.assertRaises(KeyboardInterrupt):
                updater.swap(self.manager, self.new, self.state, lambda _t: None)
        self.assertTrue((self.state / updater.JOURNAL).exists())
        message = selfupdate.recover(config.Settings(state=self.state), lambda _t: None, self.manager)
        self.assertIsNone(message)
        now = {k: v for k, v in tree(self.manager).items() if not k.startswith(updater.NEW)}
        self.assertEqual(now, self.before)

    def test_zip_carrying_state_refused(self):
        put(self.new, {"state/settings.json": "{\"evil\": 1}"})
        with self.assertRaises(updater.UpdateError):
            updater.swap(self.manager, self.new, self.state, lambda _t: None)
        self.assertEqual({k: v for k, v in tree(self.manager).items() if not k.startswith(updater.NEW)},
                         self.before)

    def test_main_waits_swaps_writes_result_and_restarts(self):
        with mock.patch.object(updater, "wait_for_exit", return_value=True), \
                mock.patch("subprocess.Popen") as popen:
            rc = updater.main(["--manager", str(self.manager), "--new", str(self.new), "--state", str(self.state),
                               "--pid", "123"])
        self.assertEqual(rc, 0)
        argv = popen.call_args.args[0]
        self.assertEqual(argv, [str(self.manager / updater.LAUNCHER)])
        result = json.loads((self.state / updater.RESULT).read_text(encoding="utf-8"))
        self.assertEqual(result, {"ok": True, "release": "2026.12.1",
                                  "message": "The manager is now release 2026.12.1."})
        self.assertEqual(selfupdate.recover(config.Settings(state=self.state), lambda _t: None, self.manager),
                         "The manager is now release 2026.12.1.")
        self.assertFalse((self.state / updater.RESULT).exists())

    def test_main_leaves_everything_when_the_manager_stays_open(self):
        with mock.patch.object(updater, "wait_for_exit", return_value=False), \
                mock.patch("subprocess.Popen") as popen:
            self.assertEqual(updater.main(["--manager", str(self.manager), "--new", str(self.new),
                                           "--state", str(self.state), "--pid", "123"]), 1)
        popen.assert_not_called()
        self.assertEqual(tree(self.manager)["app/__main__.py"], "old")
        self.assertEqual(selfupdate.recover(config.Settings(state=self.state), lambda _t: None, self.manager),
                         "The manager did not close, so it was not updated.")

    # --- a write-ahead journal: a crash between a record and its move is put back too ---
    def crash_at(self, src: Path):
        real = os.replace

        def crash(a, b):
            if Path(a) == src:
                raise KeyboardInterrupt
            return real(a, b)
        return mock.patch("os.replace", crash)

    def assert_back_as_before(self):
        message = selfupdate.recover(config.Settings(state=self.state), lambda _t: None, self.manager)
        self.assertIsNone(message)
        now = {k: v for k, v in tree(self.manager).items() if not k.startswith(updater.NEW)}
        self.assertEqual(now, self.before)
        self.assertFalse((self.state / updater.JOURNAL).exists())

    def test_crash_between_record_and_move_out(self):
        with self.crash_at(self.manager / "python"), self.assertRaises(KeyboardInterrupt):
            updater.swap(self.manager, self.new, self.state, lambda _t: None)
        journal = json.loads((self.state / updater.JOURNAL).read_text(encoding="utf-8"))
        self.assertEqual(journal["out"][-1], "python")   # recorded before the move that never happened
        self.assertTrue((self.manager / "python").exists())
        self.assert_back_as_before()

    def test_crash_between_record_and_move_in(self):
        with self.crash_at(self.new / "python"), self.assertRaises(KeyboardInterrupt):
            updater.swap(self.manager, self.new, self.state, lambda _t: None)
        journal = json.loads((self.state / updater.JOURNAL).read_text(encoding="utf-8"))
        self.assertEqual(journal["in"][-1], "python")
        self.assertFalse((self.manager / "python").exists())
        self.assert_back_as_before()

    def test_moved_in_but_not_recorded_still_put_back(self):
        """The reviewer's crash: an item moved in whose "in" record never got written."""
        (self.manager / updater.OLD).mkdir()
        os.replace(self.manager / "web", self.manager / updater.OLD / "web")
        os.replace(self.new / "web", self.manager / "web")
        (self.state / updater.JOURNAL).write_text(json.dumps({
            "manager": str(self.manager), "new": str(self.new), "old": str(self.manager / updater.OLD),
            "out": ["web"], "in": []}), encoding="utf-8")
        self.assert_back_as_before()

    # --- a roll back that cannot finish keeps every file ---
    def test_failed_roll_back_deletes_nothing(self):
        with self.crash_at(self.new / "python"), self.assertRaises(KeyboardInterrupt):
            updater.swap(self.manager, self.new, self.state, lambda _t: None)
        with mock.patch.object(updater, "_move", side_effect=PermissionError("in use")):
            message = selfupdate.recover(config.Settings(state=self.state), lambda _t: None, self.manager)
        self.assertIn("could not be undone by itself", message)
        self.assertIn(str(self.manager / updater.OLD), message)
        self.assertTrue((self.manager / updater.OLD / "python" / "pythonw.exe").is_file())
        self.assertTrue((self.new / "python" / "pythonw.exe").is_file())
        self.assertTrue((self.state / updater.JOURNAL).exists())

    def test_unreadable_journal_deletes_nothing(self):
        (self.manager / updater.OLD / "app").mkdir(parents=True)
        (self.manager / updater.OLD / "app" / "x.py").write_text("old")
        (self.state / updater.JOURNAL).write_text("{broken", encoding="utf-8")
        message = selfupdate.recover(config.Settings(state=self.state), lambda _t: None, self.manager)
        self.assertIn("could not be undone by itself", message)
        self.assertTrue((self.manager / updater.OLD / "app" / "x.py").is_file())
        self.assertTrue(self.new.exists())

    def test_a_reused_pid_does_not_block_recovery(self):
        folder = self.state / selfupdate.UPDATER_DIR
        folder.mkdir()
        (folder / selfupdate.UPDATER_PID).write_text("4242", encoding="utf-8")
        (self.manager / updater.OLD).mkdir()
        with mock.patch.object(updater, "alive", return_value=True), \
                mock.patch.object(updater, "image", return_value=r"C:\Windows\notepad.exe"):
            selfupdate.recover(config.Settings(state=self.state), lambda _t: None, self.manager)
        self.assertFalse(folder.exists())
        self.assertFalse((self.manager / updater.OLD).exists())

    def test_no_new_update_while_a_roll_back_is_pending(self):
        (self.state / updater.JOURNAL).write_text("{}", encoding="utf-8")
        why = selfupdate.can_update(config.Settings(state=self.state), self.manager)
        self.assertTrue(why.startswith(selfupdate.UNDO_FAILED))
        self.new.mkdir(exist_ok=True)
        with self.assertRaises(releases.ReleaseError):
            selfupdate.download(config.Settings(state=self.state), {"release": "2026.12.1"}, lambda _t: None,
                                self.manager)
        self.assertTrue((self.new / "app" / "__main__.py").is_file())   # what the roll back needs is kept

    def test_an_update_that_is_still_being_put_in_place_is_called_that(self):
        folder, settings = self.state / selfupdate.UPDATER_DIR, config.Settings(state=self.state)
        folder.mkdir()
        (folder / selfupdate.UPDATER_PID).write_text("4242", encoding="utf-8")
        (self.state / updater.JOURNAL).write_text("{}", encoding="utf-8")
        with mock.patch.object(updater, "alive", return_value=True), \
                mock.patch.object(updater, "image", return_value=str(folder / "python" / "pythonw.exe")):
            self.assertEqual(selfupdate.can_update(settings, self.manager), selfupdate.STILL_UPDATING)
            self.assertEqual(selfupdate.recover(settings, lambda _t: None, self.manager), selfupdate.STILL_UPDATING)
        self.assertTrue((self.state / updater.JOURNAL).exists())
        with mock.patch.object(updater, "alive", return_value=False):
            self.assertIn(selfupdate.UNDO_FAILED, selfupdate.can_update(settings, self.manager))

    def test_swap_refused_while_an_old_journal_is_there(self):
        (self.state / updater.JOURNAL).write_text("{}", encoding="utf-8")
        with self.assertRaises(updater.UpdateError):
            updater.swap(self.manager, self.new, self.state, lambda _t: None)
        self.assertEqual(tree(self.manager)["app/__main__.py"], "old")

    def test_recover_leaves_a_running_updater_alone(self):
        folder = self.state / selfupdate.UPDATER_DIR
        folder.mkdir()
        (folder / selfupdate.UPDATER_PID).write_text("4242", encoding="utf-8")
        (self.manager / updater.OLD).mkdir()
        ours = str(folder / "python" / "pythonw.exe")
        with mock.patch.object(updater, "alive", return_value=True), \
                mock.patch.object(updater, "image", return_value=ours):
            selfupdate.recover(config.Settings(state=self.state), lambda _t: None, self.manager)
        self.assertTrue(folder.exists())
        self.assertTrue((self.manager / updater.OLD).exists())
        with mock.patch.object(updater, "alive", return_value=False):
            selfupdate.recover(config.Settings(state=self.state), lambda _t: None, self.manager)
        self.assertFalse(folder.exists())


def zip_bytes(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


class SelfUpdateTests(UpdaterCase):
    def setUp(self):
        super().setUp()
        import shutil
        shutil.rmtree(self.new)
        self.settings = config.Settings(state=self.state)
        self.assets = self.root / "assets"
        self.assets.mkdir()
        self.zip = zip_bytes({"app/__main__.py": "new", "web/app.js": "new", "python/pythonw.exe": "py2",
                              "release.json": release_json("2026.12.1")})
        (self.assets / "ShowModManager-2026.12.1.zip").write_bytes(self.zip)
        self.write_index(manager=True)
        patch = mock.patch.object(releases, "_open", lambda src, name: open(self.assets / name, "rb"))
        patch.start()
        self.addCleanup(patch.stop)
        self.newer = {"release": "2026.12.1", "fastball": "0.2.1+74d3f93", "fastball_changed": False, "page": "x"}

    def write_index(self, manager: bool, sha: str | None = None):
        index = {"release": "2026.12.1", "fastball": "0.2.1+74d3f93", "mods": [],
                 "runtime": {"file": "runtime-x.zip", "sha256": "0" * 64, "size": 1}}
        if manager:
            index["manager"] = {"file": "ShowModManager-2026.12.1.zip",
                                "sha256": sha or hashlib.sha256(self.zip).hexdigest(), "size": len(self.zip)}
        (self.assets / "index.json").write_text(json.dumps(index), encoding="utf-8")

    def test_dev_copy_never_updates(self):
        (self.manager / ".git").write_text("gitdir: x")
        self.assertIn("developer copy", selfupdate.can_update(self.settings, self.manager))
        (self.manager / ".git").unlink()
        self.assertIsNone(selfupdate.can_update(self.settings, self.manager))
        (self.manager / "release.json").unlink()
        self.assertIn("developer copy", selfupdate.can_update(self.settings, self.manager))
        with self.assertRaises(releases.ReleaseError):
            selfupdate.download(self.settings, self.newer, lambda _t: None, self.manager)
        self.assertFalse((self.manager / updater.NEW).exists())

    def test_download_checks_sha_and_release(self):
        message = selfupdate.download(self.settings, self.newer, lambda _t: None, self.manager)
        self.assertIn("RESTART TO UPDATE", message)
        self.assertEqual(selfupdate.ready(self.settings, self.manager), "2026.12.1")
        self.assertEqual((self.manager / updater.NEW / "app" / "__main__.py").read_text(), "new")
        self.assertEqual(tree(self.manager)["app/__main__.py"], "old")   # nothing swapped yet

    def test_download_reports_its_progress(self):
        seen, size = [], len(self.zip)
        selfupdate.download(self.settings, self.newer, lambda _t: None, self.manager, lambda *args: seen.append(args))
        text = "Downloading release 2026.12.1 of the manager"
        self.assertEqual(seen, [(text, 0, size), (text, size, size),
                                ("Unpacking release 2026.12.1 of the manager", None, None)])

    def test_an_unknown_kind_of_fastball_setup_does_not_stop_the_managers_own_update(self):
        index = json.loads((self.assets / "index.json").read_text(encoding="utf-8"))
        index["fastball_setup"] = {"kind": "something newer"}   # the new manager understands it
        (self.assets / "index.json").write_text(json.dumps(index), encoding="utf-8")
        selfupdate.download(self.settings, self.newer, lambda _t: None, self.manager)
        self.assertEqual(selfupdate.ready(self.settings, self.manager), "2026.12.1")

    def test_bad_sha_keeps_nothing(self):
        self.write_index(manager=True, sha="1" * 64)
        with self.assertRaises(releases.ReleaseError):
            selfupdate.download(self.settings, self.newer, lambda _t: None, self.manager)
        self.assertFalse((self.manager / updater.NEW).exists())
        self.assertFalse((self.manager / selfupdate.PART).exists())
        self.assertIsNone(selfupdate.ready(self.settings, self.manager))

    def test_index_without_a_checked_manager_entry_refused(self):
        bad_entries = [None, {"file": "ShowModManager-2026.12.1.zip", "size": 5},
                       {"file": "Other-2026.12.1.zip", "sha256": "0" * 64, "size": 5}]
        for entry in bad_entries:
            self.write_index(manager=False)
            if entry is not None:
                index = json.loads((self.assets / "index.json").read_text(encoding="utf-8"))
                index["manager"] = entry
                (self.assets / "index.json").write_text(json.dumps(index), encoding="utf-8")
            with self.assertRaises(releases.ReleaseError) as caught:
                selfupdate.download(self.settings, self.newer, lambda _t: None, self.manager)
            self.assertIn("no checked manager download", str(caught.exception))
            self.assertFalse((self.manager / updater.NEW).exists())
            self.assertIsNone(selfupdate.ready(self.settings, self.manager))

    def test_zip_of_another_release_refused(self):
        self.zip = zip_bytes({"app/__main__.py": "new", "release.json": release_json("2026.11.1")})
        (self.assets / "ShowModManager-2026.12.1.zip").write_bytes(self.zip)
        self.write_index(manager=True)
        with self.assertRaises(releases.ReleaseError):
            selfupdate.download(self.settings, self.newer, lambda _t: None, self.manager)
        self.assertFalse((self.manager / updater.NEW).exists())

    def test_start_updater_copies_python_and_script(self):
        selfupdate.download(self.settings, self.newer, lambda _t: None, self.manager)
        popen = mock.Mock()
        popen.return_value.pid = 777
        selfupdate.start_updater(self.settings, self.manager, popen=popen)
        argv = popen.call_args.args[0]
        folder = self.state / selfupdate.UPDATER_DIR
        self.assertEqual(argv[:2], [str(folder / "python" / "pythonw.exe"), str(folder / "updater.py")])
        self.assertIn(str(self.manager / updater.NEW), argv)
        self.assertTrue((folder / "updater.py").is_file())
        self.assertEqual((folder / selfupdate.UPDATER_PID).read_text(encoding="utf-8"), "777")
        self.assertIsNone(selfupdate.ready(self.settings, self.manager))   # started once only

    def test_start_without_download_refused(self):
        with self.assertRaises(releases.ReleaseError):
            selfupdate.start_updater(self.settings, self.manager, popen=mock.Mock())

    def test_recover_tidies_leftovers(self):
        (self.manager / updater.OLD).mkdir()
        (self.manager / updater.NEW).mkdir()   # not recorded as ready
        (self.state / selfupdate.UPDATER_DIR).mkdir()
        self.assertIsNone(selfupdate.recover(self.settings, lambda _t: None, self.manager))
        for name in (updater.OLD, updater.NEW):
            self.assertFalse((self.manager / name).exists())
        self.assertFalse((self.state / selfupdate.UPDATER_DIR).exists())


if __name__ == "__main__":
    unittest.main()


class UpdateEndpointTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        from app import server
        self.settings = config.Settings(mods=root / "mods", state=root / "state", game=root / "game")
        running = mock.patch("app.procs.running_games", return_value=[])
        running.start()
        self.addCleanup(running.stop)
        self.app = server.App(self.settings, root / "state" / "settings.json")

    def test_this_checkout_never_updates(self):
        code, reply = self.app.update_download()
        self.assertEqual(code, 409)
        self.assertIn("developer copy", reply["error"])
        self.assertEqual(self.app.session.status, "idle")

    def test_apply_without_a_download_refused(self):
        code, reply = self.app.update_apply()
        self.assertEqual(code, 409)
        self.assertFalse(self.app.quit.is_set())

    def test_state_says_why_not(self):
        update = self.app.state(False)["update"]
        self.assertIn("developer copy", update["cannot"])
        self.assertIsNone(update["ready"])
