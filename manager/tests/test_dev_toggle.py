"""SETTINGS' Developer tools: while it is off the Developer mod is out of sight (MODS, HOME, CODE MODS, GET MODS) and out
of the game at Play, and the CODE MODS start-up switches are neither shown nor written into the game."""
import dataclasses
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from app import builtin, codemods, config, launcher, layer, mods, server
from app.music import state as music_state
from tests import make_game

DEV = "developer"


def write_mod(root: Path, mod_id: str, manifest: dict, patch: str | None = None) -> None:
    folder = root / mod_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "mod.json").write_text(json.dumps(manifest), encoding="utf-8")
    if patch is not None:
        (folder / "code").mkdir(exist_ok=True)
        (folder / "code" / "a.patch").write_text(patch, encoding="utf-8")


class SettingTests(unittest.TestCase):
    def test_off_by_default_checked_saved_and_loaded(self):
        self.assertIs(config.Settings().developer_tools, False)
        self.assertIs(config.check_value("developer_tools", True), True)
        with self.assertRaises(ValueError):
            config.check_value("developer_tools", "yes")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            config.save(config.Settings(developer_tools=True), path)
            self.assertIs(config.load(path).developer_tools, True)

    def test_hidden_ids(self):
        self.assertEqual(mods.hidden_ids(config.Settings()), {DEV})
        self.assertEqual(mods.hidden_ids(config.Settings(developer_tools=True)), set())


class StartupFileTests(unittest.TestCase):
    def test_ticks_kept_but_not_written_while_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            on = config.Settings(state=Path(tmp) / "state", developer_tools=True)
            off = dataclasses.replace(on, developer_tools=False)
            codemods.set_startup(on, "NoTips", True)
            self.assertIsNone(codemods.startup_file(off))
            self.assertEqual(layer.own_parts(off), [])
            self.assertEqual(codemods.startup_names(off), ["NoTips"])     # kept for when it is turned on again
            self.assertIsNotNone(codemods.startup_file(on))
            self.assertEqual([rel for rel, _ in layer.own_parts(on)], [codemods.STARTUP_REL])


class PlayTests(unittest.TestCase):
    def test_play_leaves_the_developer_mod_out_while_off(self):
        seen = []
        with mock.patch.object(launcher, "_play", lambda selected, *a, **k: seen.append(set(selected))):
            session = launcher.Session()
            launcher.play({"alpha", DEV}, config.Settings(), session)
            launcher.play({"alpha", DEV}, config.Settings(developer_tools=True), session)
        self.assertEqual(seen, [{"alpha"}, {"alpha", DEV}])

    def test_apply_only_leaves_it_out_too(self):
        seen = []
        with mock.patch.object(launcher, "_apply_files", lambda selected, *a, **k: seen.append(set(selected))):
            launcher.apply_only({"alpha", DEV}, config.Settings(), launcher.Session())
        self.assertEqual(seen, [{"alpha"}])


class ServerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.mods = root / "mods"
        write_mod(self.mods, "alpha", {"name": "Alpha", "order": 10}, "set alpha_set MLB_ALPHA 0\n")
        write_mod(self.mods, DEV, {"name": "Developer", "order": 81}, "set dev_set MLB_DEV 0\n")
        self.state = root / "state"
        self.state.mkdir()
        (self.state / "selection.json").write_text(json.dumps(["alpha", DEV]), encoding="utf-8")
        web = root / "web"
        web.mkdir()
        (web / "index.html").write_text("<p>hi</p>", encoding="utf-8")
        settings = dataclasses.replace(config.Settings(), game=make_game(root / "game"), mods=self.mods,
                                       state=self.state, build_out=root / "build", build_wt=root / "build-wt")
        for p in (mock.patch("app.builder.state", return_value={"exe": None, "built_from": None, "needed": {},
                                                                 "up_to_date": False, "last_error": None}),
                  mock.patch("app.procs.running_games", return_value=[]),
                  mock.patch("app.config.drive_candidates", return_value=[])):
            p.start()
            self.addCleanup(p.stop)
        self.app = server.App(settings, self.state / "settings.json", web=web)
        self.httpd = server.make_server(self.app, 0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def tools(self, on: bool):
        self.app.settings = dataclasses.replace(self.app.settings, developer_tools=on)

    def request(self, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method="GET" if body is None else "POST",
                                     headers={} if body is None else {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as err:
            with err:
                return err.code, json.loads(err.read() or b"null")

    def selection(self):
        return json.loads((self.state / "selection.json").read_text(encoding="utf-8"))

    def test_state_hides_it_while_off(self):
        code, body = self.request("/api/state")
        self.assertEqual(code, 200, body)
        self.assertEqual([m["id"] for m in body["mods"]], ["alpha"])
        self.assertEqual(body["selected"], ["alpha"])
        self.tools(True)
        body = self.request("/api/state")[1]
        self.assertEqual([m["id"] for m in body["mods"]], ["alpha", DEV])
        self.assertEqual(body["selected"], ["alpha", DEV])

    def test_switching_it_refused_while_off_and_its_line_kept(self):
        code, _ = self.request("/api/select", {"id": DEV, "on": False})
        self.assertEqual(code, 400)
        self.assertEqual(self.selection(), ["alpha", DEV])
        self.assertEqual(self.request("/api/select", {"id": "alpha", "on": False})[0], 200)
        self.assertEqual(self.selection(), [DEV])
        self.assertEqual(self.request("/api/library/all", {"on": False})[0], 200)
        self.assertEqual(self.selection(), [DEV])
        self.tools(True)
        self.assertEqual(self.request("/api/select", {"id": DEV, "on": False})[0], 200)
        self.assertEqual(self.selection(), [])

    def test_play_leaves_it_out(self):
        seen = []
        with mock.patch.object(launcher, "start", lambda selected, *a, **k: seen.append(set(selected))):
            self.request("/api/play", {})
            self.tools(True)
            self.request("/api/play", {})
        self.assertEqual(seen, [{"alpha"}, {"alpha", DEV}])

    def test_code_screen_hides_its_sets_and_the_startup_box(self):
        body = self.request("/api/code")[1]
        self.assertEqual({r["mod"] for r in body["sets"]}, {"alpha"})
        self.assertIs(body["startup"]["shown"], False)
        code, reply = self.request("/api/code/switch", {"mod": DEV, "name": "dev_set", "on": True})
        self.assertEqual(code, 404, reply)
        code, reply = self.request("/api/code/startup", {"name": "NoTips", "on": True})
        self.assertEqual(code, 400)
        self.assertIn("Developer tools", reply["error"])
        self.assertEqual(codemods.startup_names(self.app.settings), [])
        self.tools(True)
        body = self.request("/api/code")[1]
        self.assertEqual({r["mod"] for r in body["sets"]}, {"alpha", DEV})
        self.assertIs(body["startup"]["shown"], True)
        self.assertEqual(self.request("/api/code/startup", {"name": "NoTips", "on": True})[0], 200)

    def test_get_mods_does_not_offer_it(self):
        index = {"release": "2026.12.2", "mods": [{"id": "alpha", "name": "Alpha", "version": "1", "size": 1},
                                                   {"id": DEV, "name": "Developer", "version": "1", "size": 1}]}
        with mock.patch("app.releases.fetch_index", return_value=index), \
                mock.patch("app.releases.release_info", return_value=None), \
                mock.patch("app.releases.installed", return_value={}), \
                mock.patch.object(server.App, "check_newer_in_background"):
            code, body = self.request("/api/catalog")
            self.assertEqual(code, 200, body)
            self.assertEqual([m["id"] for m in body["mods"]], ["alpha"])
            code, _ = self.request("/api/get-mods", {"ids": [DEV]})
            self.assertEqual(code, 400)

    def test_settings_api_saves_it(self):
        code, body = self.request("/api/settings", {"developer_tools": True})
        self.assertEqual(code, 200, body)
        self.assertIs(body["developer_tools"], True)
        self.assertIs(config.load(self.state / "settings.json").developer_tools, True)
        self.assertEqual([m["id"] for m in self.request("/api/state")[1]["mods"]], ["alpha", DEV])


class BuiltinDeveloperTests(unittest.TestCase):
    def test_installed_off_beside_music_plus(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "manager" / "builtin"
            for mod_id, name in (("walkup-music", "Music+"), (DEV, "Developer")):
                write_mod(src, mod_id, {"name": name, "version": "1", "patches": "patches.txt"} if mod_id == DEV
                          else {"name": name, "version": "0.1"})
            (src / DEV / "patches.txt").write_text("", encoding="utf-8")
            settings = config.Settings(mods=Path(tmp) / "mods", state=Path(tmp) / "state")
            write_mod(settings.mods, "alpha", {"name": "Alpha"})
            self.assertEqual(builtin.ensure(settings, src), [DEV, "walkup-music"])
            for mod_id in (DEV, "walkup-music"):
                self.assertTrue((settings.mods / mod_id / "mod.json").is_file())
            selection = json.loads((settings.state / "selection.json").read_text(encoding="utf-8"))
            self.assertEqual(selection, ["alpha"])             # both start off
            self.assertEqual(music_state.load(settings, "builtin", None), {DEV: "1", "walkup-music": "0.1"})
            self.assertEqual(builtin.ensure(settings, src), [])
            # Music+'s PUT MUSIC+ BACK still works with Developer beside it
            import shutil
            shutil.rmtree(settings.mods / "walkup-music")
            self.assertTrue(builtin.restore(settings, "walkup-music", src))
            self.assertTrue((settings.mods / DEV / "mod.json").is_file())


if __name__ == "__main__":
    unittest.main()
