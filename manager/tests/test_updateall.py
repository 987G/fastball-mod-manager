"""app/updateall.py: UPDATE EVERYTHING, and its API in app/server.py.

A manager folder, a setup and a game in a temp folder, told apart by the small files the steps are read from. The four
tools behind the steps (selfupdate, fastball, releases.install, builder) have their own tests; here fakes stand in that
change those files as the real ones do, so what is left is always worked out by the real code."""
import dataclasses
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from app import __main__ as app_main
from app import builder, config, fastball, launcher, releases, selfupdate, server, toolkit, updateall
from tests import make_game

R1, R2 = "2026.12.11", "2026.12.12"
F1, F2, F3 = "0.2.1+74d3f93", "0.2.2+4bb5a02", "0.3.0+1234567"
SHA = "0" * 64
NEWER = {"release": R2, "fastball": F2, "fastball_changed": True, "page": "x"}


def write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


class UpdateAllCase(unittest.TestCase):
    """The state before an update: manager R1, setup and game on F1, one mod with code and the runtime from R1."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.manager, self.setup_dir = self.root / "manager", self.root / "Fastball"
        self.state, self.game = self.manager / "state", make_game(self.root / "MLB The Show 26")
        self.settings = dataclasses.replace(
            config.Settings(), game=self.game, setup=self.setup_dir, mods=self.manager / "mods", state=self.state,
            runtime_dir=self.manager / "runtime", build_out=self.manager / "builds" / "current")
        write(self.manager / "python" / "pythonw.exe", "MZ")
        self.set_manager(R1)
        self.set_setup(F1)
        self.set_game(F1)
        self.set_mods(R1)
        write(self.settings.mods / "alpha" / "mod.json", {"name": "Alpha", "runtime": {
            "branch": "br/alpha", "env_on": {}, "env_off": {}}})
        self.built = False
        self.calls, self.fail, self.during = [], {}, {}   # what ran; step -> its error; step -> called inside it
        self.offline = False
        self.warnings = []
        self.running_games, self.free = [], 100 << 30
        self.index_changes = {}
        patches = {
            (config, "MANAGER"): self.manager, (selfupdate, "download"): self.fake_manager,
            (selfupdate, "start_updater"): self.fake_start_updater, (fastball, "get"): self.fake_get,
            (fastball, "swap"): self.fake_swap, (fastball, "rebuild"): self.fake_rebuild,
            (releases, "install"): self.fake_install, (releases, "_open"): self.fake_open,
            (builder, "build"): self.fake_build, (builder, "state"): lambda _s: {"up_to_date": self.built},
            (updateall, "RESTART_WAIT"): 0, (fastball, "_drive"): lambda path: ("C:", self.free),
            (fastball.procs, "running_games"): lambda: self.running_games,
            (fastball.procs, "running_programs"): lambda names: []}
        for (where, name), value in patches.items():
            patch = mock.patch.object(where, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(fastball.begin)

    # -- the files each step is read from ------------------------------------------------------------------------
    def set_manager(self, tag, fastball_release=None):
        write(self.manager / "release.json", {"repo": "owner/name", "tag": tag,
                                              "fastball": fastball_release or (F1 if tag == R1 else F2)})

    def set_setup(self, version):
        for rel in fastball.NEEDED:
            write(self.setup_dir / rel / ("x" if rel.startswith("runtime/") else ""), "x")
        write(self.setup_dir / "VERSION", version + "\n")

    def set_game(self, release):
        write(self.game / "fastball-install.json", {"release": release, "steps": {}})

    def set_mods(self, release, *ids):
        write(self.state / "installed.json", {i: release for i in ids or ("alpha",)})
        write(self.settings.runtime_dir / releases.RUNTIME_MARK, {"release": release, "sha256": SHA})

    def no_mods(self):
        write(self.state / "installed.json", {})
        (self.settings.runtime_dir / releases.RUNTIME_MARK).unlink()
        (self.settings.mods / "alpha" / "mod.json").unlink()

    def index(self, release=R2, fastball_release=F2) -> dict:
        version = fastball_release.split("+")[0]
        file = f"Fastball-{version}-windows.zip"
        entry = {"file": "x.zip", "sha256": SHA, "size": 1}
        doc = {"release": release, "fastball": fastball_release, "runtime": dict(entry),
               "mods": [dict(entry, id="alpha", name="Alpha")],
               "manager": {"file": f"ShowModManager-{release}.zip", "sha256": SHA, "size": 5},
               "fastball_setup": {"version": version, "file": file, "size": 1 << 27, "sha256": SHA,
                                  "url": f"https://github.com/sam110411/fastball/releases/download/v{version}/{file}"}}
        doc.update(self.index_changes)
        return {k: v for k, v in doc.items() if v is not None}

    def journal(self) -> dict | None:
        path = self.state / "update-all.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    @staticmethod
    def unreadable():
        """Path.read_text while another program holds the journal."""
        real = Path.read_text

        def read_text(path, *args, **kwargs):
            if path.name == "update-all.json":
                raise PermissionError("in use")
            return real(path, *args, **kwargs)
        return read_text

    # -- stand-ins for the tools ---------------------------------------------------------------------------------------
    def ran(self, name):
        self.calls.append(name)
        if name in self.during:
            self.during[name]()
        if name in self.fail:
            raise self.fail[name]

    def fake_open(self, src, name):
        import io
        if self.offline:
            raise OSError("no route to host")
        self.assertEqual(name, "index.json")
        release = src.rstrip("/").rsplit("/", 1)[1]
        return io.BytesIO(json.dumps(self.index(release, F1 if release == R1 else F2)).encode())

    def fake_manager(self, _settings, newer, _log, manager=None, progress=None):
        progress(f"Downloading release {newer['release']} of the manager", 1_000_000, 5_000_000)
        self.ran("manager")
        write(self.manager / ".update-new" / "release.json", {"tag": newer["release"]})
        write(self.state / selfupdate.READY, {"release": newer["release"]})
        return "ready"

    def fake_start_updater(self, _settings):
        self.ran("updater")

    def fake_get(self, _settings, entry, _log, progress=None):
        progress(f"Downloading Fastball {entry['version']}", 1_000_000, entry["size"])
        self.ran("get")
        progress(f"Downloading Fastball {entry['version']}", entry["size"], entry["size"])
        return self.root / "new"

    def fake_swap(self, _settings, _new, _log):
        self.ran("swap")
        self.set_setup(F2)

    def fake_rebuild(self, _settings, _log, progress, options=(), on_log=None):
        if fastball._cancelled:
            raise fastball.Stopped(fastball.STOPPED)
        progress("Compiling", 3, 9)
        self.ran("rebuild")
        self.set_game(F2)
        return self.warnings

    def fake_install(self, ids, index, _settings, _log, progress=None):
        self.assertEqual(ids, [])   # only the mods the player has
        progress("Downloading the mods", 1, 2_000_000)
        self.ran("install")
        self.set_mods(index["release"])

    def fake_build(self, branches, _settings, log, optional=frozenset()):
        self.assertEqual(branches, [])
        log("[gen] emitted 200/400 chunks, 3s")
        self.during.get("gen", lambda: None)()
        log("[17/361] CC gen/x.c")
        self.ran("build")
        self.built = True

    # -- shorthands ----------------------------------------------------------------------------------------------------
    def offer(self, newer=None, index=None):
        return updateall.offer(self.settings, index, newer)

    def run_job(self, newer=None, session=None, **changes):
        self.session = session or launcher.Session()
        self.session.set("downloading", "")
        self.job = updateall.Run(self.settings, self.session, newer,
                                 changes.pop("take_out", lambda *_args: self.ran("take_out")),
                                 changes.pop("restart", lambda: self.ran("restart")), **changes)
        return self.job()

    def failed(self, *text, newer=None, **changes) -> str:
        with self.assertRaises(updateall.UpdateFailed) as caught:
            self.run_job(newer, **changes)
        message = str(caught.exception).splitlines()[0]
        for part in text:
            self.assertIn(part, message)
        return message


class StepsTests(UpdateAllCase):
    def steps(self, newer=None, index=None):
        return updateall.steps(self.settings, index or self.index(), newer)

    def test_the_order(self):
        self.assertEqual(self.steps(NEWER), ["manager", "fastball", "mods", "build"])

    def test_finished_steps_are_read_from_the_files(self):
        self.set_manager(R2)
        self.assertEqual(self.steps(NEWER), ["fastball", "mods", "build"])
        self.set_setup(F2)
        self.assertEqual(self.steps(), ["fastball", "mods", "build"])   # the game is not on it yet
        self.set_game(F2)
        self.assertEqual(self.steps(), ["mods", "build"])
        self.set_mods(R2)
        self.assertEqual(self.steps(), ["build"])
        self.built = True
        self.assertEqual(self.steps(), [])

    def test_a_setup_that_was_cut_short_is_still_to_do(self):
        self.set_setup(F2)
        self.set_game(F2)
        (self.setup_dir / ".update" / "old-20261221-120000").mkdir(parents=True)
        for rel in ("VERSION", "python/python.exe"):
            with self.subTest(rel):
                self.set_setup(F2)
                (self.setup_dir / rel).unlink()
                self.assertIn("fastball", self.steps())

    def test_a_newer_fastball_is_left_alone(self):
        for which in (self.set_setup, self.set_game):
            with self.subTest(which.__name__):
                self.set_setup(F1)
                self.set_game(F1)
                which(F3)
                self.assertEqual(self.steps(NEWER), ["manager", "mods"])   # the build would refuse to run
                self.set_manager(R2)
                self.assertIsNone(self.offer())
                self.set_manager(R1)

    def test_another_build_of_the_same_fastball_is_updated(self):
        self.set_setup("0.2.2+0000000")
        self.assertIn("fastball", self.steps())

    def test_no_mods(self):
        self.no_mods()
        self.assertEqual(self.steps(NEWER), ["manager", "fastball"])

    def test_mods_that_change_no_code_need_no_build(self):
        write(self.settings.mods / "alpha" / "mod.json", {"name": "Alpha"})
        self.assertEqual(self.steps(NEWER), ["manager", "fastball", "mods"])
        write(self.state / "selection.json", [])
        self.assertEqual(self.steps(NEWER), ["manager", "fastball", "mods"])

    def test_a_retired_mod_that_is_still_there_is_nothing_to_update(self):
        write(self.settings.mods / "all-equipment" / "mod.json", {"name": "All Equipment"})
        self.set_manager(R2)
        self.set_setup(F2)
        self.set_game(F2)
        self.set_mods(R2)
        self.built = True
        write(self.state / "installed.json", {"alpha": R2, "all-equipment": R1})
        self.assertEqual(self.steps(), [])
        write(self.state / "installed.json", {"alpha": R1, "all-equipment": R1})
        self.assertEqual(self.steps(), ["mods", "build"])
        self.assertIsNone(updateall._dropped(self.settings, self.index()))   # it does not ask to remove it first

    def test_a_folder_that_is_no_setup_is_never_updated(self):
        self.settings.setup = self.root / "Downloads"
        write(self.root / "Downloads" / "a.txt", "mine")
        self.set_game(F2)
        self.assertNotIn("fastball", self.steps())


class OfferTests(UpdateAllCase):
    def test_a_newer_release(self):
        self.assertEqual(self.offer(NEWER), {"steps": ["manager", "fastball", "mods", "build"], "cannot": None,
                                             "resume": False})
        self.assertEqual(self.offer(NEWER, self.index()), self.offer(NEWER))

    def test_another_fastball_than_the_mods_need(self):
        self.set_manager(R2)
        self.assertEqual(self.offer()["steps"], ["fastball", "mods", "build"])

    def test_nothing_to_offer(self):
        self.assertIsNone(self.offer())
        write(self.state / "installed.json", {"alpha": "2026.12.1"})   # GET MODS' update line, not this button
        self.assertIsNone(self.offer())

    def test_no_fastball_and_no_game_yet(self):
        self.settings.setup = None
        (self.game / "fastball-install.json").unlink()
        self.set_manager(R2)
        self.no_mods()
        self.assertIsNone(self.offer())

    def test_a_developer_copy_gets_none(self):
        write(self.manager / ".git", "gitdir: x")
        self.assertIsNone(self.offer(NEWER))
        (self.manager / ".git").unlink()
        (self.root / "clone" / ".git").mkdir(parents=True)
        for changes in ({"recomp": self.root / "clone"}, {"release_source": "D:\\test"}):
            with self.subTest(changes):
                self.assertIsNone(updateall.offer(dataclasses.replace(self.settings, **changes), None, NEWER))
        (self.manager / "release.json").unlink()
        self.assertIsNone(self.offer(NEWER))

    def test_cannot_is_only_about_the_managers_own_step_while_that_is_ahead(self):
        # the new manager says the rest after its restart, and may know better
        self.free = 1 << 30
        self.assertIsNone(self.offer(NEWER, self.index())["cannot"])
        self.settings.setup = self.root / "nothing here"
        self.assertIsNone(self.offer(NEWER, self.index())["cannot"])
        self.settings.setup = self.setup_dir
        (self.setup_dir / ".git").mkdir()
        self.assertIsNone(self.offer(NEWER, self.index())["cannot"])
        write(self.state / "installed.json", "{broken")
        self.assertIsNone(self.offer(NEWER, self.index())["cannot"])
        self.index_changes = {"manager": None}
        self.assertEqual(self.offer(NEWER, self.index())["cannot"], selfupdate.NO_CHECKED_ZIP)

    def test_cannot_no_room(self):
        self.set_manager(R2)
        self.free = 1 << 30
        for index in (None, self.index()):
            with self.subTest(index is None):
                said = self.offer(index=index)["cannot"]
                self.assertEqual(said, None if index is None else mock.ANY)   # the size is in the list only
        self.assertIn("GB free on drive C:", said)

    def test_cannot_no_setup_folder(self):
        self.set_manager(R2)
        self.settings.setup = None
        self.assertEqual(self.offer()["cannot"], toolkit.SETUP_UNSET)
        self.settings.setup = self.root / "nothing here"
        self.assertIn(str(self.settings.setup), self.offer()["cannot"])

    def test_cannot_a_copy_of_fastballs_source(self):
        self.set_manager(R2)
        (self.setup_dir / ".git").mkdir()
        self.assertIn("source code", self.offer()["cannot"])

    def test_cannot_the_manager_has_no_python_of_its_own(self):
        (self.manager / "python" / "pythonw.exe").unlink()
        self.assertIn("no Python of its own", self.offer(NEWER)["cannot"])

    def test_cannot_mods_the_release_no_longer_has(self):
        self.set_manager(R2)
        self.set_mods(R1, "alpha", "beta", "gamma")
        write(self.settings.mods / "beta" / "mod.json", {"name": "Beta Mod"})
        said = self.offer(index=self.index())["cannot"]
        self.assertIn("no longer has Beta Mod and gamma", said)
        self.assertIn("remove them", said)
        # a newer manager may know how to deal with it, so it is not kept from the player
        self.set_manager(R1)
        self.assertIsNone(self.offer(NEWER, self.index())["cannot"])

    def test_cannot_a_release_without_a_setup_entry_says_how_to_do_it_by_hand(self):
        self.set_manager(R2)
        self.index_changes = {"fastball_setup": None}
        self.assertIn("holding Shift and press Update", self.offer(index=self.index())["cannot"])
        self.set_manager(R1)
        self.index_changes = {"fastball_setup": {"kind": "something newer"}}
        self.assertIsNone(self.offer(NEWER, self.index())["cannot"])

    def test_the_list_of_another_release_is_not_used(self):
        self.set_manager(R2)
        self.assertIsNotNone(self.offer(index=self.index(R1, F1)))   # needs F2 (release.json), not F1

    def test_a_journal_offers_to_go_on(self):
        self.set_manager(R2)
        self.set_setup(F2)
        self.set_game(F2)
        write(self.state / "update-all.json", {"release": R2, "step": "mods"})
        self.assertEqual(self.offer(), {"steps": ["mods", "build"], "cannot": None, "resume": True})
        write(self.state / "update-all.json", {"release": R1, "step": "mods"})   # another release's
        self.assertIsNone(self.offer())

    def test_a_damaged_journal_is_none(self):
        self.set_manager(R2, F1)
        for text in ("", "[]", '{"release": 5, "step": "mods"}', '{"release": "2026.12.12", "step": "dance"}'):
            with self.subTest(text):
                write(self.state / "update-all.json", text)
                self.assertIsNone(self.offer())


class RunTests(UpdateAllCase):
    def test_the_manager_step_ends_this_manager(self):
        seen = []
        self.during["restart"] = lambda: seen.append((self.job.restarting, self.journal(), self.session.message))
        self.assertEqual(self.run_job(NEWER), updateall.CLOSING)
        self.assertEqual(self.calls, ["manager", "updater", "restart"])
        plan = ["manager", "fastball", "mods", "build"]
        self.assertEqual(seen, [(True, {"release": R2, "step": "manager", "steps": plan, "warnings": []},
                                 updateall.CLOSING)])

    def test_the_new_manager_does_the_rest(self):
        self.run_job(NEWER)
        self.set_manager(R2)   # as updater.py
        self.calls.clear()
        shown = []
        for step in ("get", "rebuild", "install", "gen", "build"):
            self.during[step] = lambda: shown.append(self.session.snapshot()["progress"])
        message = self.run_job()
        self.assertEqual(self.calls, ["get", "swap", "rebuild", "take_out", "install", "build"])
        self.assertEqual(message, f"Everything is up to date: release {R2} with Fastball 0.2.2.")
        self.assertIsNone(self.journal())
        self.assertIsNone(self.offer())
        self.assertEqual([(p["step"], p["steps"], p["title"], p["text"], p["done"], p["total"]) for p in shown], [
            (2, 4, "Updating Fastball", "Downloading Fastball 0.2.2 (MB)", 1.0, 134.2),
            (2, 4, "Updating Fastball", "Compiling", 3, 9),
            (3, 4, "Updating your mods", "Downloading the mods (MB)", 0.0, 2.0),
            (4, 4, "Building the game with your mods", "Translating the code to C", 200, 400),
            (4, 4, "Building the game with your mods", "Compiling", 17, 361)])

    def test_a_downloaded_manager_is_not_downloaded_again(self):
        write(self.manager / ".update-new" / "release.json", {"tag": R2})
        write(self.state / selfupdate.READY, {"release": R2})
        self.run_job(NEWER)
        self.assertEqual(self.calls, ["updater", "restart"])

    def test_fastball_is_checked_against_what_the_mods_need_not_their_old_runtime(self):
        self.set_manager(R2)
        self.warnings = ["DLSS could not be\n  downloaded."]
        self.assertIn("Fastball's setup said: DLSS could not be downloaded.", self.run_job())
        self.set_setup(F1)
        with mock.patch.object(fastball, "rebuild", lambda *_a, **_k: []):   # it said ok, and the game is as it was
            self.set_game(F1)
            self.failed("Updating Fastball stopped: The mods need Fastball 0.2.2")

    def test_a_failure_names_the_step_and_the_next_press_goes_on_from_it(self):
        self.set_manager(R2)
        cases = [("get", fastball.FastballError("no net."), "Updating Fastball stopped: no net.", ["get"]),
                 ("rebuild", fastball.FastballError("mlb.exe is in use."), "Updating Fastball stopped: mlb.exe",
                  ["get", "swap", "rebuild"]),
                 ("install", releases.ReleaseError("cut off."), "Updating your mods stopped: cut off.",
                  ["rebuild", "take_out", "install"]),   # the setup is in place: only its installer runs again
                 ("build", builder.BuildFailed("clang\nline 2"), "Building the game with your mods stopped: clang",
                  ["take_out", "install", "build"])]
        for step, error, said, calls in cases:
            with self.subTest(step):
                self.calls.clear()
                self.fail = {step: error}
                self.failed(said)
                self.assertEqual(self.calls, calls)
                self.assertEqual(self.offer()["resume"], True)
        self.assertEqual(self.journal()["step"], "build")
        self.fail, self.calls = {}, []
        self.run_job()
        self.assertEqual(self.calls, ["build"])
        self.assertIsNone(self.journal())

    def test_an_unexpected_error_has_its_kind_in_front(self):
        self.set_manager(R2)
        self.fail = {"get": ZeroDivisionError("x")}
        self.failed("Updating Fastball stopped: ZeroDivisionError: x")

    def test_warnings_of_the_fastball_step_survive_a_later_failure(self):
        self.set_manager(R2)
        self.warnings, self.fail = ["Card pictures failed."], {"install": releases.ReleaseError("cut off.")}
        self.failed()
        self.fail = {}
        self.assertIn("Card pictures failed.", self.run_job())

    def test_no_network_keeps_the_journal(self):
        self.set_manager(R2)
        write(self.state / "update-all.json", {"release": R2, "step": "manager", "steps": ["manager", "fastball"]})
        self.offline = True
        self.failed("Updating Fastball stopped: Cannot get the release's list of mods")
        self.assertEqual(self.journal()["step"], "fastball")   # so the next start does not go on by itself
        self.assertEqual(updateall.at_start(self.settings, None)[0], "idle")
        self.assertTrue(self.offer()["resume"])
        self.assertEqual(self.calls, [])

    def test_a_running_game_changes_nothing(self):
        self.set_manager(R2)
        self.running_games = [{"pid": 5, "exe": str(self.game / "mlb.exe")}]
        self.failed("Updating Fastball stopped: MLB The Show 26 is running; close the game")
        self.assertEqual(self.calls, [])
        self.assertIsNotNone(self.journal())

    def test_no_room_is_found_before_anything_is_downloaded(self):
        self.free = 1 << 30
        self.run_job(NEWER)   # the manager's own step does not need it
        self.set_manager(R2)
        self.calls.clear()
        self.failed("Updating Fastball stopped", "GB free on drive C:")
        self.assertEqual(self.calls, [])
        self.assertTrue(self.offer()["resume"])

    def test_mods_the_release_no_longer_has_are_found_before_anything_changes(self):
        self.set_manager(R2)
        self.set_mods(R1, "alpha", "beta")
        self.failed("Updating your mods stopped: Release 2026.12.12 no longer has beta")
        self.assertEqual(self.calls, [])
        self.assertEqual(json.loads((self.state / "installed.json").read_text()), {"alpha": R1, "beta": R1})

    def test_a_list_that_names_another_release_is_refused(self):
        self.set_manager(R2)
        self.index_changes = {"release": R1}
        self.failed(f"names release {R1}")

    def test_a_journal_that_cannot_be_written_starts_nothing(self):
        self.set_manager(R2)
        with mock.patch.object(config, "write_json_atomic", side_effect=OSError("disk full")):
            self.failed("update-all.json cannot be written", "disk full")
        self.assertEqual(self.calls, [])

    def test_the_old_managers_journal_is_used_while_github_does_not_answer(self):
        write(self.state / "update-all.json", {"release": R2, "step": "manager"})
        self.assertEqual(self.offer()["steps"][0], "manager")
        self.run_job()   # `newer` is not known yet
        self.assertEqual(self.calls, ["manager", "updater", "restart"])

    def test_only_what_was_checked_is_said(self):
        self.set_manager(R2)
        self.settings.setup = None   # no Fastball of its own: nothing says it is up to date
        (self.game / "fastball-install.json").unlink()
        write(self.settings.mods / "alpha" / "mod.json", {"name": "Alpha"})
        write(self.state / "update-all.json", {"release": R2, "step": "mods"})
        self.assertEqual(self.run_job(), f"The manager and your mods are from release {R2} now.")
        self.no_mods()
        self.assertEqual(self.run_job(), f"The manager is from release {R2} now.")

    def test_a_mod_json_that_cannot_be_read_fails_the_build(self):
        self.set_manager(R2)
        self.set_setup(F2)
        self.set_game(F2)
        self.set_mods(R2)
        write(self.settings.mods / "alpha" / "mod.json", "{broken")
        write(self.state / "update-all.json", {"release": R2, "step": "build"})
        self.failed("Building the game with your mods stopped: mod 'alpha': cannot read")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.offer(), {"steps": ["build"], "cannot": None, "resume": True})

    def test_nothing_left_after_the_manager_step_needs_no_network(self):
        self.run_job(NEWER)
        self.set_manager(R2)
        self.set_setup(F2)
        self.set_game(F2)
        self.set_mods(R2)
        self.built = self.offline = True
        self.assertEqual(updateall.at_start(self.settings, "The manager is now release x."), ("go on", None))
        self.assertEqual(self.run_job(), f"Everything is up to date: release {R2} with Fastball 0.2.2.")
        self.assertIsNone(self.journal())

    def test_a_journal_that_cannot_be_deleted_at_the_end_is_no_failure(self):
        self.set_manager(R2)
        with mock.patch.object(config, "remove_file", side_effect=PermissionError("in use")):
            self.assertIn("Everything is up to date", self.run_job())
            self.assertIn("in use", "\n".join(self.session.snapshot()["log"]))
            self.assertIsNotNone(self.journal())
            self.assertEqual(updateall.at_start(self.settings, None), (None, None))   # quiet, also when still held
            self.assertIsNone(self.offer())
        self.assertEqual(updateall.at_start(self.settings, None), (None, None))
        self.assertIsNone(self.journal())

    def test_the_job_looks_at_every_file_and_the_page_only_once(self):
        self.set_manager(R2)
        self.set_setup(F2)
        new = self.setup_dir / ".update" / "Fastball-0.2.2"
        files = {"VERSION": len(F2) + 1, "installer/x.py": 1}
        write(self.setup_dir / "installer" / "x.py", "x")
        write(self.setup_dir / "VERSION", F2 + "\n")
        files["VERSION"] = (self.setup_dir / "VERSION").stat().st_size
        write(new / fastball.MARK, {"sha256": SHA, "files": files})
        with mock.patch.object(fastball, "_missing", wraps=fastball._missing) as looked:
            for _ in range(4):
                self.assertEqual(self.offer(index=self.index())["steps"], ["fastball", "mods", "build"])
            self.assertLessEqual(looked.call_count, 2)
            self.set_game(F2)   # and with nothing to offer
            for _ in range(4):
                self.assertIsNone(self.offer(index=self.index()))
            self.assertLessEqual(looked.call_count, 2)
            self.set_game(F1)
        (self.setup_dir / "installer" / "x.py").unlink()
        self.run_job()
        self.assertEqual(self.calls[:3], ["get", "swap", "rebuild"])

    def test_a_journal_that_cannot_be_read_is_not_taken_for_none(self):
        self.set_manager(R2)
        write(self.state / "update-all.json", {"release": R2, "step": "build", "steps": ["build"]})
        with mock.patch.object(Path, "read_text", self.unreadable()):
            with self.assertRaises(updateall.UpdateFailed) as caught:
                self.run_job()
        self.assertIn("update-all.json cannot be read (in use)", str(caught.exception))
        self.assertIn("close what is using it, or delete that file, then try again", str(caught.exception))
        self.assertEqual(self.journal()["step"], "build")

    # -- stop -----------------------------------------------------------------------------------------------------------
    def test_stop_during_a_download(self):
        self.set_manager(R2)
        self.during["get"] = lambda: self.job.stop()
        self.assertEqual(self.run_job(), updateall.STOPPED)
        self.assertEqual(self.calls, ["get"])
        self.assertIsNone(self.journal())
        self.assertFalse(self.offer()["resume"])   # still offered: the Fastball is another one

    def test_stop_during_the_swap_finishes_it_and_starts_nothing_after(self):
        self.set_manager(R2)
        self.during["swap"] = lambda: self.job.stop()
        self.assertEqual(self.run_job(), updateall.STOPPED)
        self.assertEqual(self.calls, ["get", "swap"])
        self.assertEqual(fastball._version(self.setup_dir), F2)
        self.assertTrue(self.offer())   # the game is still to be built for it: not GET MODS' yet
        self.assertIsNone(self.journal())

    def test_a_swap_that_fails_after_stop_still_says_so(self):
        self.set_manager(R2)
        self.during["swap"] = lambda: self.job.stop()
        self.fail["swap"] = fastball.FastballError("a mix of old and new files")
        self.failed("a mix of old and new files")

    def test_stop_between_the_check_and_the_installers_start(self):
        self.set_manager(R2)
        real = self.fake_rebuild

        def rebuild(*args, **kwargs):
            self.job.stop()
            return real(*args, **kwargs)
        with mock.patch.object(fastball, "rebuild", rebuild):
            self.assertEqual(self.run_job(), updateall.STOPPED)
        self.assertNotIn("rebuild", self.calls)

    def test_stop_after_the_fastball_step_says_that_the_mods_are_still_to_do(self):
        self.set_manager(R2)
        for step in ("rebuild", "take_out"):
            with self.subTest(step):
                self.set_game(F1)
                self.during = {step: lambda: self.job.stop()}
                message = self.run_job()
                self.assertTrue(message.startswith(updateall.STOPPED))
                self.assertIn("press GET MODS", message)
        self.set_mods(R2)
        self.set_game(F1)
        self.during = {"rebuild": lambda: self.job.stop()}
        self.assertEqual(self.run_job(), updateall.STOPPED)

    def test_a_stop_is_forgotten_by_the_next_job(self):
        self.set_manager(R2)
        self.during["swap"] = lambda: self.job.stop()
        self.run_job()
        self.during = {}
        self.assertIn("Everything is up to date", self.run_job())

    def test_stop_during_the_build_lets_it_finish(self):
        self.set_manager(R2)
        self.during["gen"] = lambda: self.job.stop()
        self.assertIn("Everything is up to date", self.run_job())
        self.assertIsNone(self.journal())

    def test_stop_while_the_manager_closes(self):
        self.during["restart"] = lambda: self.job.stop()
        self.run_job(NEWER)
        self.assertIsNone(self.journal())
        self.set_manager(R2)
        self.assertEqual(updateall.at_start(self.settings, "The manager is now release x."), (None, None))


class AtStartTests(UpdateAllCase):
    def start(self, updated=None, **journal):
        write(self.state / "update-all.json", journal)
        return updateall.at_start(self.settings, updated)

    def test_the_new_manager_goes_on(self):
        self.set_manager(R2)
        self.assertEqual(self.start("The manager is now release 2026.12.12.", release=R2, step="manager"),
                         ("go on", None))

    def test_the_old_manager_that_came_back_says_so_and_stops(self):
        action, line = self.start("The update could not be put in place.", release=R2, step="manager")
        self.assertEqual((action, line), ("error", "Updating the manager stopped: The update could not be put in place."))
        self.assertTrue(self.offer(NEWER)["resume"])

    def test_closed_in_the_middle_of_a_step(self):
        self.assertEqual(self.start(release=R2, step="manager")[0], "idle")
        self.set_manager(R2)
        for step in ("fastball", "mods", "build"):
            with self.subTest(step):
                action, line = self.start(release=R2, step=step)
                self.assertEqual(action, "idle")
                self.assertIn("GO ON UPDATING", line)
                self.assertIsNotNone(self.journal())

    def test_what_is_not_this_managers_is_dropped(self):
        for journal in ({"release": R2, "step": "mods"}, {"release": "2026.12.1", "step": "manager"}, {}):
            with self.subTest(journal):
                self.assertEqual(self.start(**journal), (None, None))
                self.assertIsNone(self.journal())
        write(self.manager / ".git", "gitdir: x")
        self.assertEqual(self.start(release=R1, step="manager"), (None, None))

    def test_an_updater_that_is_still_working_is_not_a_failure(self):
        for manager in (R1, R2):
            with self.subTest(manager):
                self.set_manager(manager)
                self.assertEqual(self.start(selfupdate.STILL_UPDATING, release=R2, step="manager"), (None, None))
                self.assertIsNotNone(self.journal())

    def test_manager_files_that_may_be_mixed_never_go_on(self):
        said = f"{selfupdate.UNDO_FAILED}; your old files are in {self.manager}."
        for manager in (R1, R2):
            with self.subTest(manager):
                self.set_manager(manager)
                self.assertEqual(self.start(said, release=R2, step="manager"), (None, None))
                self.assertIsNotNone(self.journal())

    def test_a_release_json_that_cannot_be_read_deletes_nothing(self):
        write(self.manager / "release.json", "{broken")
        self.assertEqual(updateall.at_start(self.settings, None), (None, None))   # no update was begun
        action, line = self.start("The manager is now release x.", release=R2, step="manager")
        self.assertEqual(action, "error")
        self.assertIn("release.json is damaged", line)
        self.assertIsNone(updateall.offer(self.settings, None, NEWER, tidy=True))
        self.assertEqual(self.journal()["release"], R2)
        self.assertEqual(updateall.forget(self.settings), updateall.STOPPED)   # the player's own STOP still does
        with self.assertRaises(updateall.UpdateFailed) as caught:
            self.run_job()
        self.assertIn("release.json is damaged", str(caught.exception))

    def test_a_journal_that_cannot_be_read_stays(self):
        self.set_manager(R2)
        write(self.state / "update-all.json", {"release": R2, "step": "mods"})
        with mock.patch.object(Path, "read_text", self.unreadable()):
            action, line = updateall.at_start(self.settings, None)
        self.assertEqual(action, "error")
        self.assertIn("cannot be read (in use)", line)
        self.assertIn("close what is using it, or delete that file, then start the manager again", line)
        self.assertEqual(self.journal()["step"], "mods")

    def test_nothing_left_is_dropped(self):
        self.built = True
        self.assertEqual(self.start(release=R1, step="build"), (None, None))
        self.assertIsNone(self.journal())


class ApiTests(UpdateAllCase):
    def setUp(self):
        super().setUp()
        self.app = server.App(self.settings, self.state / "settings.json", web=self.root)
        self.httpd = server.make_server(self.app, 0)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        for name in ("refresh_in_background", "finish_quit"):
            patch = mock.patch.object(self.app, name)
            setattr(self, name, patch.start())
            self.addCleanup(patch.stop)

    def request(self, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body),
                         {} if body is None else {"Content-Type": "application/json"})
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read())
        finally:
            conn.close()

    def state_now(self):
        body = self.request("/api/state")[1]
        return body["update_all"], body["session"]

    def wait(self):
        deadline = time.monotonic() + 10
        while self.app.session.status in launcher.BUSY or self.app.updating:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)

    def test_offered_run_and_done(self):
        self.set_manager(R2)
        offered, session = self.state_now()
        self.assertEqual(offered, {"steps": ["fastball", "mods", "build"], "cannot": None, "resume": False,
                                   "running": False, "stopping": False, "restarting": False})
        self.assertIsNone(session["progress"])
        inside, go = threading.Event(), threading.Event()
        self.during["get"] = lambda: (inside.set(), go.wait(10))
        code, body = self.request("/api/update/all", {})
        self.assertEqual((code, body), (202, {"status": "downloading", "message": mock.ANY}))
        self.assertTrue(inside.wait(10))
        running, session = self.state_now()
        self.assertEqual(running, {"steps": ["fastball", "mods", "build"], "cannot": None, "resume": False,
                                   "running": True, "stopping": False, "restarting": False})
        self.assertEqual(session["progress"], {"title": "Updating Fastball", "step": 1, "steps": 3,
                                               "text": "Downloading Fastball 0.2.2 (MB)", "done": 1.0, "total": 134.2,
                                               "left": None})
        for path, sent in (("/api/play", {}), ("/api/build", {}), ("/api/get-mods", {"ids": []}),
                           ("/api/settings", {"port": 8700}), ("/api/remove-mod", {"id": "alpha"}), ("/api/quit", {}),
                           ("/api/update/all", {}), ("/api/update/download", {}), ("/api/update/apply", {}),
                           ("/api/restore", {}), ("/api/backup-profile", {})):
            with self.subTest(path):
                if path == "/api/update/download":
                    self.app._newer = dict(NEWER)
                code, body = self.request(path, sent)
                self.assertEqual(code, 409, body)
                self.assertIn("everything is being updated", body["error"].lower())
        self.app._newer = None
        self.assertFalse(self.app.quit.is_set())
        go.set()
        self.wait()
        done, session = self.state_now()
        self.assertIsNone(done)
        self.assertEqual((session["status"], session["message"], session["progress"]),
                         ("idle", f"Everything is up to date: release {R2} with Fastball 0.2.2.", None))
        self.finish_quit.assert_not_called()

    def test_failed_then_stopped(self):
        self.set_manager(R2)
        self.fail["install"] = releases.ReleaseError("The download was cut off; try again.")
        self.request("/api/update/all", {})
        self.wait()
        offered, session = self.state_now()
        self.assertEqual(offered, {"steps": ["mods", "build"], "cannot": None, "resume": True, "running": False,
                                   "stopping": False, "restarting": False})
        self.assertEqual((session["status"], session["message"], session["progress"]),
                         ("error", "Updating your mods stopped: The download was cut off; try again.", None))
        self.assertEqual(self.request("/api/update/all/stop", {}), (200, {"status": "stopped"}))
        offered, session = self.state_now()
        self.assertIsNone(offered)   # the mods alone are GET MODS'
        self.assertEqual(session["status"], "idle")
        self.assertTrue(session["message"].startswith(updateall.STOPPED))
        self.assertIn("press GET MODS", session["message"])   # Fastball is done, and the mods are for the old one

    def test_the_line_after_a_stop_promises_only_finished_steps(self):
        # a half-done Fastball download is deleted and starts over (fastball.get)
        self.assertEqual(updateall.STOPPED, "The update was stopped; the steps that were finished are kept.")

    def test_stop_while_it_runs(self):
        self.set_manager(R2)
        inside, go = threading.Event(), threading.Event()
        self.during["get"] = lambda: (inside.set(), go.wait(10))
        self.request("/api/update/all", {})
        self.assertTrue(inside.wait(10))
        self.assertEqual(self.request("/api/update/all/stop", {}), (200, {"status": "stopping"}))
        self.assertTrue(self.state_now()[0]["stopping"])
        go.set()
        self.wait()
        self.assertEqual(self.app.session.message, updateall.STOPPED)

    def test_refused_with_nothing_begun(self):
        self.assertEqual(self.request("/api/update/all", {}), (409, {"error": "There is nothing to update."}))
        self.set_manager(R2)
        self.settings.setup = None
        self.assertEqual(self.request("/api/update/all", {}), (409, {"error": toolkit.SETUP_UNSET}))
        self.settings.setup = self.setup_dir
        self.running_games = [{"pid": 5, "exe": str(self.game / "mlb.exe")}]
        self.assertEqual(self.request("/api/update/all", {}),
                         (409, {"error": "MLB The Show 26 is running; close the game, then try again."}))
        self.running_games = []
        self.app.session.set("building", "x")
        self.assertIn("the game is being built", self.request("/api/update/all", {})[1]["error"])
        self.assertIsNone(self.journal())
        self.assertEqual(self.calls, [])

    def test_the_new_manager_goes_on_without_a_press(self):
        self.app._newer = dict(NEWER)
        self.assertEqual(self.request("/api/update/all", {})[0], 202)
        self.wait()
        self.finish_quit.assert_called_once_with()
        self.set_manager(R2)   # updater.py put it in place, and starts it
        self.calls.clear()
        self.app._newer = None
        self.app.go_on_updating(f"The manager is now release {R2}.")
        self.wait()
        self.assertEqual(self.calls, ["get", "swap", "rebuild", "install", "build"])
        self.assertIn("Everything is up to date", self.app.session.message)

    def test_what_the_start_had_to_say_ends_the_closing_sentence(self):
        said = []
        for name, broken in (("done", None), ("failed", updateall.UpdateFailed("It stopped: odd\nmore of it"))):
            with self.subTest(name):
                self.set_manager(R2)
                write(self.state / "update-all.json", {"release": R2, "step": "manager"})
                with mock.patch.object(updateall.Run, "__call__", side_effect=broken, return_value="All done."):
                    self.app.go_on_updating(f"The manager is now release {R2}.", lambda: said.append(1) or "The mod moved.")
                    self.wait()
                self.assertEqual(self.app.session.message, f"{'All done.' if name == 'done' else 'It stopped: odd'} The mod moved.")
        self.assertEqual(len(said), 2)   # asked at the end, not at the start

    def test_what_the_start_had_to_say_stays_beside_an_update_that_is_not_finished(self):
        self.set_manager(R2)
        with mock.patch.object(updateall, "at_start", return_value=("idle", "Not finished.")):
            self.app.go_on_updating("x", lambda: "The mod moved.")
        self.assertEqual(self.app.session.message, "Not finished. The mod moved.")

    def test_the_old_manager_that_came_back_does_not_go_on(self):
        write(self.state / "update-all.json", {"release": R2, "step": "manager"})
        self.app.go_on_updating("The update could not be put in place (in use); the manager is as it was.")
        self.assertIsNone(self.app.updating)
        self.assertEqual(self.app.session.status, "error")
        self.assertIn("Updating the manager stopped: The update could not be put in place", self.app.session.message)
        self.assertEqual(self.calls, [])

    def test_nothing_about_a_journal_keeps_the_manager_from_starting(self):
        self.set_manager(R2)
        for name, step in (("Run", "manager"), ("at_start", "mods")):
            with self.subTest(name), mock.patch.object(updateall, name, side_effect=PermissionError("in use")):
                write(self.state / "update-all.json", {"release": R2, "step": step})
                self.app.go_on_updating(None)
                self.assertEqual(self.app.session.status, "error")
                self.assertIn("in use", self.app.session.message)

    def test_a_journal_that_cannot_be_deleted_does_not_break_the_page_or_stop(self):
        self.built = True
        write(self.state / "update-all.json", {"release": R1, "step": "build"})
        with mock.patch.object(updateall, "drop", side_effect=PermissionError("in use")):
            self.assertIsNone(self.state_now()[0])
        self.set_manager(R2)
        self.during["get"] = lambda: self.assertRaises(PermissionError, self.stop_locked)
        self.request("/api/update/all", {})
        self.wait()
        self.assertEqual(self.app.session.message, updateall.STOPPED)
        self.assertTrue(fastball._cancelled)
        self.assertIsNone(self.journal())

    def stop_locked(self):
        with mock.patch.object(updateall, "drop", side_effect=PermissionError("in use")):
            self.app.updating.stop()

    def test_a_journal_with_nothing_left_goes_away(self):
        self.built = True
        write(self.state / "update-all.json", {"release": R1, "step": "build"})
        self.assertIsNone(self.state_now()[0])
        self.assertIsNone(self.journal())

    def test_a_journal_that_cannot_be_read_is_not_deleted_by_the_page(self):
        self.set_manager(R2)
        self.set_setup(F2)
        self.set_game(F2)
        write(self.state / "update-all.json", {"release": R2, "step": "mods"})
        with mock.patch.object(Path, "read_text", self.unreadable()):
            self.assertIsNone(self.state_now()[0])
        self.assertTrue(self.state_now()[0]["resume"])

    def test_an_update_that_ends_while_play_asks(self):
        class Ends:
            """app.updating: a run at the first look, None after it."""
            looks = 0

            def __get__(self, app, _owner):
                self.looks += 1
                return "run" if self.looks == 1 else None

            def __set__(self, app, value):
                pass
        for name in ("play", "build"):
            with self.subTest(name), mock.patch.object(server.App, "updating", Ends(), create=True), \
                    mock.patch.object(launcher, "start", return_value=None):
                code, body = getattr(self.app, name)()   # goes on as if no update had been there
                self.assertEqual((name, code), (name, 409 if name == "play" else 202))
        self.wait()

    def test_the_check_for_a_newer_release_keeps_its_list(self):
        def newer_release(_settings, _info, last, seen):
            seen(self.index())
            return NEWER
        self.index_changes = {"manager": None}
        with mock.patch.object(releases, "newer_release", newer_release):
            self.app.check_newer()
        self.assertEqual(self.state_now()[0]["cannot"], selfupdate.NO_CHECKED_ZIP)   # only that list says so


class MainTests(UpdateAllCase):
    def main(self, **patches):
        path = self.state / "settings.json"
        config.save(self.settings, path)
        with mock.patch.object(app_main, "SETTINGS", path), \
                mock.patch.object(app_main.server, "make_server", return_value=mock.Mock()) as made, \
                mock.patch.object(app_main.builtin, "ensure"), mock.patch.object(app_main, "open_window"), \
                mock.patch.object(app_main, "wait_for_exit"), \
                mock.patch.object(app_main.server.App, "refresh_in_background"), \
                mock.patch.object(app_main.server.App, "check_newer_in_background"):
            self.assertEqual(app_main.main(), 0)
        return made.call_args.args[0]

    def downloaded_all_equipment(self):
        write(self.settings.mods / "all-equipment" / "mod.json", {"name": "All Equipment"})
        write(self.state / "installed.json", {"all-equipment": R1})

    def test_main_takes_the_all_equipment_mod_over(self):
        self.downloaded_all_equipment()
        write(self.state / "selection.json", [])
        app = self.main()
        self.assertFalse((self.settings.mods / "all-equipment").exists())
        self.assertEqual((app.session.status, app.session.message),
                         ("idle", "The All Equipment mod is now SETTINGS > OFFLINE EXTRAS, and your equipment stays as "
                                  "it is."))
        self.assertEqual(self.main().session.message, "")

    def test_main_says_that_the_items_are_still_unlocked(self):
        """The mod was switched off and not played since: PLAY would have locked them, and nothing does now."""
        self.downloaded_all_equipment()
        write(self.state / "selection.json", [])
        with mock.patch.object(app_main.extras, "_have", return_value=app_main.extras._Have(3, 3, False, False, False, False)):
            app = self.main()
        self.assertEqual(app.session.message, "The All Equipment mod is now SETTINGS > OFFLINE EXTRAS. The mod was off, but "
                                              "the equipment is still unlocked; you can change that there.")

    def test_main_says_that_play_unlocks_what_the_mod_had_not_yet(self):
        self.downloaded_all_equipment()
        write(self.state / "selection.json", ["all-equipment"])   # on, and never played
        self.assertEqual(self.main().session.message, "The All Equipment mod is now SETTINGS > OFFLINE EXTRAS, and the "
                                                      "next PLAY unlocks all the equipment.")

    def test_main_says_both_that_it_is_new_and_that_the_mod_moved(self):
        for said, status in ((f"The manager is now release {R2}.", "idle"),
                             (f"{app_main.selfupdate.UNDO_FAILED} (in use).", "error")):
            with self.subTest(said), mock.patch.object(app_main.selfupdate, "recover", return_value=said):
                self.downloaded_all_equipment()
                write(self.state / "selection.json", ["all-equipment"])
                app = self.main()
                self.assertEqual((app.session.status, app.session.message),
                                 (status, f"{said} The All Equipment mod is now SETTINGS > OFFLINE EXTRAS, and the next PLAY "
                                          "unlocks all the equipment."))

    def test_the_line_about_the_mod_is_true_when_it_is_said(self):
        """UPDATE EVERYTHING goes on by itself after the start and unlocks the items at its end."""
        self.downloaded_all_equipment()
        write(self.state / "selection.json", ["all-equipment"])
        with mock.patch.object(app_main.server.App, "go_on_updating") as go_on:
            self.main()
        said = go_on.call_args.args[1]
        self.assertIn("the next PLAY unlocks all the equipment", said())
        with mock.patch.object(app_main.extras, "_have", return_value=app_main.extras._Have(3, 3, True, True, False, False)):
            self.assertEqual(said(), "The All Equipment mod is now SETTINGS > OFFLINE EXTRAS, and all the equipment is "
                                     "unlocked.")

    def test_a_take_over_that_goes_wrong_does_not_keep_the_manager_from_starting(self):
        with mock.patch.object(app_main.extras, "take_over", side_effect=RuntimeError("odd")):
            self.assertEqual(self.main().session.message, "")
        self.assertIn("RuntimeError: odd", (self.state / "logs" / "manager.log").read_text(encoding="utf-8"))

    def test_main_goes_on_with_what_the_updater_said(self):
        path = self.state / "settings.json"
        config.save(self.settings, path)
        with mock.patch.object(app_main, "SETTINGS", path), \
                mock.patch.object(app_main.server, "make_server", return_value=mock.Mock()), \
                mock.patch.object(app_main.selfupdate, "recover", return_value="said"), \
                mock.patch.object(app_main.builtin, "ensure"), mock.patch.object(app_main, "open_window"), \
                mock.patch.object(app_main, "wait_for_exit"), \
                mock.patch.object(app_main.server.App, "refresh_in_background"), \
                mock.patch.object(app_main.server.App, "check_newer_in_background"), \
                mock.patch.object(app_main.server.App, "go_on_updating") as go_on:
            self.assertEqual(app_main.main(), 0)
        go_on.assert_called_once_with("said", mock.ANY)
        self.assertEqual(go_on.call_args.args[1](), "")


if __name__ == "__main__":
    unittest.main()
